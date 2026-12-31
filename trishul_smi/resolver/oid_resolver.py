"""Full OID resolution: rewrite MibObject.oid / .oid_path to absolute numeric paths.

After MibResolver returns a topologically-ordered list of MibModule objects,
this module walks that list in order (dependencies before dependents) and
resolves every object's OID to its full dotted-decimal path by following the
parent-name chain.

The transformer stores only the local numeric arcs in oid_path and captures
the leading name arc (e.g. 'ifMIB' in { ifMIB 1 }) in oid_parent.  Symbolic
parents are looked up in the importing module's *namespace*, in this order:

1. the module's own definitions,
2. the module explicitly named in IMPORTS as the provider of that symbol
   (through the requested→declared alias map, issue #39),
3. well-known SNMP roots,
4. a unique provider already in the resolved closure (legal unimported
   references).

When a symbol is explicitly imported from a non-base module whose resolved
definitions do not contain that symbol, lookup returns None instead of falling
through to an unrelated module in the closure.

A symbol exported by several modules with no explicit import is ambiguous and
is left unresolved.  Mutation is in-place so that formatters always receive
fully-resolved modules without needing access to the full module set.
"""

from __future__ import annotations

from collections import deque

from trishul_smi.models.mib_module import MibModule
from trishul_smi.models.mib_object import MibObject
from trishul_smi.parser._constants import BASE_MIBS
from trishul_smi.resolver.dependency import _tarjan_sccs_iterative, build_dependency_graph

# Well-known OID roots that are built into the SNMP tree.  Modules that
# reference these names (e.g. { mib-2 2 }) never import them explicitly.
WELL_KNOWN_OIDS: dict[str, list[int]] = {
    "iso": [1],
    "ccitt": [0],
    "joint-iso-ccitt": [2],
    "org": [1, 3],
    "dod": [1, 3, 6],
    "internet": [1, 3, 6, 1],
    "directory": [1, 3, 6, 1, 1],
    "mgmt": [1, 3, 6, 1, 2],
    "mib-2": [1, 3, 6, 1, 2, 1],
    "transmission": [1, 3, 6, 1, 2, 1, 10],
    "experimental": [1, 3, 6, 1, 3],
    "private": [1, 3, 6, 1, 4],
    "enterprises": [1, 3, 6, 1, 4, 1],
    "security": [1, 3, 6, 1, 5],
    "snmpV2": [1, 3, 6, 1, 6],
    "snmpDomains": [1, 3, 6, 1, 6, 1],
    "snmpProxys": [1, 3, 6, 1, 6, 2],
    "snmpModules": [1, 3, 6, 1, 6, 3],
    # SNMPv2-MIB well-known nodes (needed to resolve NOTIFICATION-TYPEs that
    # reference snmpTraps without SNMPv2-MIB being in the compiled module set)
    "snmpMIB": [1, 3, 6, 1, 6, 3, 1],
    "snmpMIBObjects": [1, 3, 6, 1, 6, 3, 1, 1],
    "snmpTraps": [1, 3, 6, 1, 6, 3, 1, 1, 5],
}


def resolve_oids(
    modules: list[MibModule],
    *,
    cycle_members: list[str] | None = None,
    resolver_aliases: dict[str, str] | None = None,
) -> None:
    """Mutate every MibObject in *modules* to hold absolute OID paths.

    Modules must be in topological order (dependencies before dependents).
    Before advancing past a circular import component, retry unresolved
    OID parents within that component using qualified import edges (issue #80).
    Objects whose parent cannot be resolved are left unchanged.

    The resolver may provide its cycle-members hint to skip SCC discovery
    entirely for an acyclic closure. Other callers discover components lazily.
    The resolver's authoritative aliases may contain names lost from a module
    after a declared-name collision; use those for intra-SCC qualified edges.
    """
    # Requested name -> declared name for misnamed files, gathered from each
    # module's own record (set by MibResolver._reconcile_name). Lets an
    # import that names a misnamed provider by its *requested* name resolve
    # against the module actually present in the closure (issue #39).
    aliases: dict[str, str] = {}
    for module in modules:
        aliases.update(module.aliases)

    # Module-scoped symbol table: declared module name -> {symbol: abs_path}
    # for every module already processed (topological order → dependencies
    # first). Well-known roots are consulted per-lookup rather than seeded so
    # a module-defined symbol can shadow them per the documented order.
    closure_paths: dict[str, dict[str, list[int]]] = {}
    # Inverted index: symbol -> unique declaring module name, or None when
    # multiple modules in the closure export the same symbol (ambiguous).
    symbol_to_provider: dict[str, str | None] = {}

    # Empty hint: known acyclic closure, no extra graph work. None means
    # caller has no hint; discover SCCs only when an imported parent misses.
    cycle_ends: dict[str, list[MibModule]] | None = {} if cycle_members == [] else None
    cycle_aliases = aliases if resolver_aliases is None else resolver_aliases
    # In a declared-name collision, the winning module carries its own alias
    # only, while dependency sorting uses the resolver's full alias table.
    # When these differ, discover actual SCCs up front: a discarded alias may
    # also be the declared name of an unrelated module, causing a *successful*
    # but wrong lookup instead of a miss. Scope the authoritative table to
    # explicit edges within the same SCC, preserving ordinary acyclic lookup.
    # A fetched base MIB in a cycle can likewise produce an incorrect early
    # well-known/unique-provider fallback for a symbol it actually declares.
    # Find these SCCs before the ordinary pass so that only absent base symbols
    # retain their fallback; declared parents wait for their real provider.
    module_components: dict[str, dict[str, MibModule]] = {}
    if cycle_ends is None and (
        cycle_aliases != aliases
        or (
            any(module.name in BASE_MIBS for module in modules)
            if cycle_members is None
            else not BASE_MIBS.isdisjoint(cycle_members)
        )
    ):
        cycle_ends = _cycle_ends(modules, cycle_aliases, cycle_members)
        for component in cycle_ends.values():
            by_name = {member.name: member for member in component}
            for member in component:
                module_components[member.name] = by_name

    for module in modules:
        import_map = module.import_reverse_map()
        component_by_name = module_components.get(module.name)
        all_objs: list[MibObject] = [
            *module.objects.values(),
            *module.notifications.values(),
        ]
        module_paths: dict[str, list[int]] = {}
        local_names: set[str] = {obj.name for obj in all_objs}
        children_by_parent: dict[str, list[MibObject]] = {}
        queue: deque[str] = deque()

        for obj in all_objs:
            if obj.oid_parent is None:
                if obj.oid_path:
                    obj.oid = ".".join(str(n) for n in obj.oid_path)
                    module_paths[obj.name] = obj.oid_path
                    queue.append(obj.name)
            else:
                children_by_parent.setdefault(obj.oid_parent, []).append(obj)

        # Seed BFS from external parents (those not defined locally in this
        # module). Local definitions take precedence per the documented lookup
        # order, so parents in `local_names` wait for their own resolution.
        for parent_name in list(children_by_parent):
            if parent_name in module_paths or parent_name in local_names:
                continue
            lookup_aliases = aliases
            component_provider = None
            if component_by_name is not None:
                provider = import_map.get(parent_name)
                if provider is not None:
                    component_provider = component_by_name.get(
                        cycle_aliases.get(provider, provider)
                    )
                    if component_provider is not None:
                        lookup_aliases = cycle_aliases
            if component_provider is not None and (
                parent_name in component_provider.objects
                or parent_name in component_provider.notifications
            ):
                parent_path = closure_paths.get(component_provider.name, {}).get(parent_name)
            else:
                parent_path = _lookup_external_parent(
                    parent_name,
                    import_map,
                    closure_paths,
                    symbol_to_provider,
                    lookup_aliases,
                )
            if parent_path is None and cycle_ends is None and parent_name in import_map:
                cycle_ends = _cycle_ends(modules, cycle_aliases, cycle_members)
            if parent_path is not None:
                _resolve_children(
                    children_by_parent.pop(parent_name), parent_path, module_paths, queue
                )

        # Propagate resolved local parents to their children in O(N).
        while queue:
            resolved_name = queue.popleft()
            children = children_by_parent.pop(resolved_name, None)
            if children:
                _resolve_children(children, module_paths[resolved_name], module_paths, queue)

        # Register only resolved symbols; unresolved local arcs are not safe
        # for dependents to consume as absolute paths.
        closure_paths[module.name] = module_paths
        for sym in module_paths:
            if sym not in symbol_to_provider:
                symbol_to_provider[sym] = module.name
            elif symbol_to_provider[sym] != module.name:
                symbol_to_provider[sym] = None

        # Every member of this SCC has now undergone the ordinary local pass.
        # Resolve the remaining qualified chains before a downstream component
        # attempts to consume their OIDs.
        if cycle_ends and module.name in cycle_ends:
            _resolve_cycle(
                cycle_ends[module.name], closure_paths, symbol_to_provider, cycle_aliases
            )


def _resolve_children(
    children: list[MibObject],
    parent_path: list[int],
    module_paths: dict[str, list[int]],
    queue: deque[str],
) -> None:
    # A wide sibling group shares a numeric prefix, not an object's cached oid
    # string. Keep the full-path join for single children (e.g. long chains).
    prefix = ".".join(map(str, parent_path)) if len(children) > 1 else None
    for child in children:
        suffix = child.oid_path
        abs_path = parent_path + suffix
        child.oid_path = abs_path
        if prefix is None:
            child.oid = ".".join(map(str, abs_path))
        elif not suffix:
            child.oid = prefix
        else:
            tail = str(suffix[0]) if len(suffix) == 1 else ".".join(map(str, suffix))
            child.oid = f"{prefix}.{tail}" if prefix else tail
        child.oid_parent = None  # mark resolved; makes re-runs idempotent
        module_paths[child.name] = abs_path
        queue.append(child.name)


def _cycle_ends(
    modules: list[MibModule],
    aliases: dict[str, str],
    cycle_members: list[str] | None,
) -> dict[str, list[MibModule]]:
    """Map each actual cyclic component's last module to its members.

    The hint is a flat list: distinct SCCs must not be treated as one.
    Reuse dependency sorting's alias-aware graph and iterative Tarjan algorithm.
    """
    members = set(cycle_members) if cycle_members is not None else None
    candidates = {
        module.name: module for module in modules if members is None or module.name in members
    }
    graph = build_dependency_graph(candidates, aliases)
    components, cyclic = _tarjan_sccs_iterative(set(candidates), graph)
    cyclic_names = set(cyclic)
    position = {module.name: i for i, module in enumerate(modules)}
    return {
        max(component, key=position.__getitem__): [candidates[name] for name in component]
        for component in components
        if component[0] in cyclic_names
    }


def _resolve_cycle(
    modules: list[MibModule],
    closure_paths: dict[str, dict[str, list[int]]],
    symbol_to_provider: dict[str, str | None],
    aliases: dict[str, str],
) -> None:
    """Propagate resolved OIDs across unresolved, provider-qualified SCC edges.

    Only explicit imports into this component and local parent links can take
    part in the retry. Preserve the earlier pass's unqualified lookup behavior.
    Each child waits for exactly one qualified parent. The ready queue consumes
    each registered edge once; missing symbols and actual OID cycles have no
    seed and remain unresolved.
    """
    member_names = {module.name for module in modules}
    waiting: dict[tuple[str, str], list[tuple[str, MibObject]]] = {}
    for module in modules:
        objects = [*module.objects.values(), *module.notifications.values()]
        local_names = {obj.name for obj in objects}
        imports = module.import_reverse_map()
        for obj in objects:
            parent = obj.oid_parent
            if parent is None:
                continue
            if parent in local_names:
                provider = module.name
            else:
                imported_provider = imports.get(parent)
                if imported_provider is None:
                    continue
                provider = aliases.get(imported_provider, imported_provider)
                if provider not in member_names:
                    continue
            waiting.setdefault((provider, parent), []).append((module.name, obj))

    ready = deque(key for key in waiting if key[1] in closure_paths[key[0]])
    while ready:
        provider, symbol = ready.popleft()
        parent_path = closure_paths[provider][symbol]
        for module_name, child in waiting.pop((provider, symbol), ()):
            abs_path = parent_path + child.oid_path
            child.oid_path = abs_path
            child.oid = ".".join(str(n) for n in abs_path)
            child.oid_parent = None
            closure_paths[module_name][child.name] = abs_path
            if child.name not in symbol_to_provider:
                symbol_to_provider[child.name] = module_name
            elif symbol_to_provider[child.name] != module_name:
                symbol_to_provider[child.name] = None
            key = (module_name, child.name)
            if key in waiting:
                ready.append(key)


def _lookup_external_parent(
    name: str,
    import_map: dict[str, str],
    closure_paths: dict[str, dict[str, list[int]]],
    symbol_to_provider: dict[str, str | None],
    aliases: dict[str, str],
) -> list[int] | None:
    """Resolve an external symbolic OID parent within a module's namespace.

    Lookup order (issue #39): the explicitly imported provider for the symbol
    (through the alias map) → well-known roots → a unique provider in the
    resolved closure. When *name* is explicitly imported from a non-base
    module that does not define *name*, returns None rather than leaking a
    symbol from an unrelated module.
    """
    provider = import_map.get(name)
    if provider is not None:
        provider = aliases.get(provider, provider)
        provider_paths = closure_paths.get(provider)
        if provider_paths is not None and name in provider_paths:
            return provider_paths[name]
        if provider not in BASE_MIBS:
            return None

    well_known = WELL_KNOWN_OIDS.get(name)
    if well_known is not None:
        return well_known

    unique_provider = symbol_to_provider.get(name)
    if unique_provider is not None:
        return closure_paths[unique_provider][name]
    return None

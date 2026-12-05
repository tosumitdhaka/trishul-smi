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


def resolve_oids(modules: list[MibModule]) -> None:
    """Mutate every MibObject in *modules* to hold absolute OID paths.

    Modules must be in topological order (dependencies before dependents).
    Objects whose parent cannot be resolved are left unchanged.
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

    for module in modules:
        import_map = module.import_reverse_map()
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
            parent_path = _lookup_external_parent(
                parent_name,
                import_map,
                closure_paths,
                symbol_to_provider,
                aliases,
            )
            if parent_path is not None:
                for child in children_by_parent.pop(parent_name):
                    abs_path = parent_path + child.oid_path
                    child.oid_path = abs_path
                    child.oid = ".".join(str(n) for n in abs_path)
                    child.oid_parent = None  # mark resolved; makes re-runs idempotent
                    module_paths[child.name] = abs_path
                    queue.append(child.name)

        # Propagate resolved local parents to their children in O(N).
        while queue:
            resolved_name = queue.popleft()
            parent_path = module_paths[resolved_name]
            for child in children_by_parent.pop(resolved_name, ()):
                abs_path = parent_path + child.oid_path
                child.oid_path = abs_path
                child.oid = ".".join(str(n) for n in abs_path)
                child.oid_parent = None
                module_paths[child.name] = abs_path
                queue.append(child.name)

        # Register only resolved symbols; unresolved local arcs are not safe
        # for dependents to consume as absolute paths.
        closure_paths[module.name] = module_paths
        for sym in module_paths:
            if sym not in symbol_to_provider:
                symbol_to_provider[sym] = module.name
            elif symbol_to_provider[sym] != module.name:
                symbol_to_provider[sym] = None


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

"""Dependency graph and topological sort for MIB modules.

Uses Kahn\'s algorithm (heap-based) which:
- Runs in O((V + E) log V)
- Detects cycles by checking if the result length < number of modules
- Produces a deterministic lexicographical order which makes test output
  stable and diffs readable.
"""

from __future__ import annotations

import heapq

from trishul_smi.errors import CircularDependencyError
from trishul_smi.models.mib_module import MibModule


def _tarjan_sccs_iterative(
    remaining: set[str],
    dependents: dict[str, list[str]],
) -> tuple[list[list[str]], list[str]]:
    """Return ``(sccs, cycle_members)`` for the subgraph induced by *remaining*.

    Iterative Tarjan's strongly connected components algorithm — avoids
    ``RecursionError`` on deep dependency chains (>1,000 nodes).
    Each SCC is sorted internally. ``sccs`` are returned in reverse topological
    order of the ``dependents`` graph (i.e. dependencies before dependents once
    reversed).
    """
    index_counter = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    on_stack: set[str] = set()
    scc_stack: list[str] = []
    sccs: list[list[str]] = []
    cycle_nodes: set[str] = set()

    for start in sorted(remaining):
        if start in indices:
            continue
        # Explicit call stack: (node, neighbor_index)
        call_stack: list[tuple[str, int]] = [(start, 0)]
        indices[start] = index_counter
        lowlink[start] = index_counter
        index_counter += 1
        scc_stack.append(start)
        on_stack.add(start)

        while call_stack:
            node, nb_idx = call_stack[-1]
            neighbors = dependents[node]
            if nb_idx < len(neighbors):
                call_stack[-1] = (node, nb_idx + 1)
                dep = neighbors[nb_idx]
                if dep not in remaining:
                    continue
                if dep == node:
                    cycle_nodes.add(node)
                if dep not in indices:
                    indices[dep] = index_counter
                    lowlink[dep] = index_counter
                    index_counter += 1
                    scc_stack.append(dep)
                    on_stack.add(dep)
                    call_stack.append((dep, 0))
                elif dep in on_stack:
                    lowlink[node] = min(lowlink[node], indices[dep])
            else:
                call_stack.pop()
                if lowlink[node] == indices[node]:
                    scc: list[str] = []
                    while True:
                        member = scc_stack.pop()
                        on_stack.remove(member)
                        scc.append(member)
                        if member == node:
                            break
                    scc.sort()
                    if len(scc) > 1:
                        cycle_nodes.update(scc)
                    sccs.append(scc)
                if call_stack:
                    parent = call_stack[-1][0]
                    lowlink[parent] = min(lowlink[parent], lowlink[node])

    return sccs, sorted(cycle_nodes)


def _find_cycle_members(
    remaining: set[str],
    dependents: dict[str, list[str]],
) -> list[str]:
    """Return sorted names of nodes in *remaining* that participate in a cycle.

    Uses iterative Tarjan's strongly connected components algorithm on the
    subgraph induced by *remaining*: a node participates in a cycle iff it
    belongs to an SCC of size >= 2 or has a self-edge ``u -> u``. Downstream
    acyclic dependents of a cycle (SCC of size 1 with no self-loop) are
    excluded.
    """
    _, cycle_members = _tarjan_sccs_iterative(remaining, dependents)
    return cycle_members


def topological_sort_with_cycles(
    modules: dict[str, MibModule],
    aliases: dict[str, str] | None = None,
) -> tuple[list[str], list[str]]:
    """Return ``(ordered_names, cycle_members)`` without aborting on cycles (issue #45).

    All acyclic modules with no cyclic ancestors are sorted first in
    deterministic lexicographical topological order. When cycles exist,
    strongly connected components (including chained cycles and their
    downstream dependents) are emitted in deterministic topological order of
    the condensation DAG, with each cycle SCC sorted lexicographically.

    Args:
        modules: All fully-parsed MibModule objects keyed by name.
        aliases: Requested name -> declared name for misnamed MIB files
            (issue #21). Note: if an alias key collides with a different
            module's declared name, the alias mapping takes precedence.

    Returns:
        Tuple of ``(ordered_names, cycle_members)``. ``cycle_members`` is
        empty when the import graph is acyclic.
    """
    aliases = aliases or {}
    # in_degree[name] = number of distinct imports that are present in `modules`
    in_degree: dict[str, int] = {name: 0 for name in modules}
    # dependents[dep] = list of module names that import `dep`
    dependents: dict[str, list[str]] = {name: [] for name in modules}

    for name, module in modules.items():
        seen_deps: set[str] = set()
        for raw_dep in module.all_imports():
            dep = aliases.get(raw_dep, raw_dep)
            if dep in modules and dep not in seen_deps:
                seen_deps.add(dep)
                in_degree[name] += 1
                dependents[dep].append(name)

    # Seed min-heap with nodes that have no unresolved deps for deterministic
    # lexicographical topological order.
    heap: list[str] = [name for name, deg in in_degree.items() if deg == 0]
    heapq.heapify(heap)
    result: list[str] = []

    while heap:
        node = heapq.heappop(heap)
        result.append(node)
        for dependent in dependents[node]:
            in_degree[dependent] -= 1
            if in_degree[dependent] == 0:
                heapq.heappush(heap, dependent)

    if len(result) == len(modules):
        return result, []

    resolved_set = set(result)
    remaining = {n for n in modules if n not in resolved_set}
    sccs, cycle_members = _tarjan_sccs_iterative(remaining, dependents)

    # Build the condensation DAG over remaining SCCs and emit them in
    # deterministic lexicographical topological order (keyed by SCC[0]).
    node_to_scc: dict[str, int] = {}
    for scc_id, scc in enumerate(sccs):
        for node in scc:
            node_to_scc[node] = scc_id

    scc_in_degree: list[int] = [0] * len(sccs)
    scc_dependents: list[set[int]] = [set() for _ in sccs]
    for node in remaining:
        src_scc = node_to_scc[node]
        for dependent in dependents[node]:
            if dependent not in remaining:
                continue
            dst_scc = node_to_scc[dependent]
            if dst_scc != src_scc and dst_scc not in scc_dependents[src_scc]:
                scc_dependents[src_scc].add(dst_scc)
                scc_in_degree[dst_scc] += 1

    scc_heap: list[tuple[str, int]] = [
        (sccs[scc_id][0], scc_id) for scc_id, deg in enumerate(scc_in_degree) if deg == 0
    ]
    heapq.heapify(scc_heap)

    while scc_heap:
        _, scc_id = heapq.heappop(scc_heap)
        result.extend(sccs[scc_id])
        for dst_scc in scc_dependents[scc_id]:
            scc_in_degree[dst_scc] -= 1
            if scc_in_degree[dst_scc] == 0:
                heapq.heappush(scc_heap, (sccs[dst_scc][0], dst_scc))

    return result, cycle_members


def topological_sort(
    modules: dict[str, MibModule],
    aliases: dict[str, str] | None = None,
) -> list[str]:
    """Return MIB names in dependency order (dependencies before dependents).

    Edges run: dependency → dependent  (compile the dependency first).
    Only edges whose source is present in ``modules`` are counted —
    imports of well-known base MIBs that were not fetched (e.g. SNMPv2-SMI)
    are silently skipped rather than causing an error.

    Args:
        modules: All fully-parsed MibModule objects keyed by name.
        aliases: Requested name -> declared name for misnamed MIB files
            (issue #21). Each import edge is mapped through this map before
            edge counting and cycle detection, so an importer that names a
            misnamed provider by its *requested* name (``IMPORTS z FROM
            ALIAS`` where the file fetched as ``ALIAS`` declares ``Z-MIB``)
            still contributes the ``Z-MIB`` edge — otherwise the provider can
            sort after its importer and its OIDs stay unresolved (issue #39).

    Returns:
        List of module names in safe compilation order.

    Raises:
        CircularDependencyError: If the import graph contains a cycle.
    """
    ordered, cycle_members = topological_sort_with_cycles(modules, aliases)
    if cycle_members:
        resolved_before_cycle = len(modules) - len(cycle_members)
        raise CircularDependencyError(
            f"Circular dependency detected among: {cycle_members}. "
            f"Resolved {resolved_before_cycle}/{len(modules)} modules before deadlock."
        )
    return ordered


def build_dependency_graph(
    modules: dict[str, MibModule],
    aliases: dict[str, str] | None = None,
) -> dict[str, list[str]]:
    """Return a plain adjacency dict for inspection / debugging.

    Keys are module names; values are the names of modules that import the key.
    Only edges within the provided ``modules`` dict are included. Import
    edges are mapped through ``aliases`` (requested -> declared name) the same
    way ``topological_sort`` does, so the graph matches the sort's view.
    """
    aliases = aliases or {}
    graph: dict[str, list[str]] = {name: [] for name in modules}
    for name, module in modules.items():
        seen_deps: set[str] = set()
        for raw_dep in module.all_imports():
            dep = aliases.get(raw_dep, raw_dep)
            if dep in modules and dep not in seen_deps:
                seen_deps.add(dep)
                graph[dep].append(name)
    return graph

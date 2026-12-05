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


def _find_cycle_members(
    remaining: set[str],
    dependents: dict[str, list[str]],
) -> list[str]:
    """Return sorted names of nodes in *remaining* that participate in a cycle.

    Uses Tarjan's strongly connected components algorithm on the subgraph
    induced by *remaining*: a node participates in a cycle iff it belongs to an
    SCC of size >= 2 or has a self-edge ``u -> u``. Downstream acyclic
    dependents of a cycle (SCC of size 1 with no self-loop) are excluded.
    """
    index_counter = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    cycle_nodes: set[str] = set()

    def strongconnect(node: str) -> None:
        nonlocal index_counter
        indices[node] = index_counter
        lowlink[node] = index_counter
        index_counter += 1
        stack.append(node)
        on_stack.add(node)

        for dep in dependents[node]:
            if dep not in remaining:
                continue
            if dep == node:
                cycle_nodes.add(node)
            if dep not in indices:
                strongconnect(dep)
                lowlink[node] = min(lowlink[node], lowlink[dep])
            elif dep in on_stack:
                lowlink[node] = min(lowlink[node], indices[dep])

        if lowlink[node] == indices[node]:
            scc: list[str] = []
            while True:
                member = stack.pop()
                on_stack.remove(member)
                scc.append(member)
                if member == node:
                    break
            if len(scc) > 1:
                cycle_nodes.update(scc)

    for node in sorted(remaining):
        if node not in indices:
            strongconnect(node)

    return sorted(cycle_nodes)


def topological_sort_with_cycles(
    modules: dict[str, MibModule],
    aliases: dict[str, str] | None = None,
) -> tuple[list[str], list[str]]:
    """Return ``(ordered_names, cycle_members)`` without aborting on cycles (issue #45).

    All acyclic modules with no cyclic ancestors are sorted first in
    deterministic lexicographical topological order. When a cycle exists, true
    cycle participants are appended in deterministic sorted order, followed by
    any remaining downstream dependents in topological order.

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
    cycle_members = _find_cycle_members(remaining, dependents)
    cycle_set = set(cycle_members)

    # Append cycle participants in deterministic sorted order, then drain any
    # remaining non-cycle downstream dependents in topological order.
    for node in cycle_members:
        result.append(node)
        resolved_set.add(node)
        for dependent in dependents[node]:
            if dependent not in cycle_set and dependent not in resolved_set:
                in_degree[dependent] -= 1
                if in_degree[dependent] == 0:
                    heapq.heappush(heap, dependent)

    while heap:
        node = heapq.heappop(heap)
        result.append(node)
        resolved_set.add(node)
        for dependent in dependents[node]:
            if dependent not in resolved_set:
                in_degree[dependent] -= 1
                if in_degree[dependent] == 0:
                    heapq.heappush(heap, dependent)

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

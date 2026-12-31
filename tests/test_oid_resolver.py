"""Tests for trishul_smi.resolver.oid_resolver — full OID resolution pass."""

from __future__ import annotations

from trishul_smi.models.mib_module import MibModule
from trishul_smi.models.mib_object import MibObject
from trishul_smi.resolver.oid_resolver import WELL_KNOWN_OIDS, resolve_oids


def _obj(name: str, oid_path: list[int], oid_parent: str | None = None) -> MibObject:
    oid = ".".join(str(n) for n in oid_path)
    return MibObject(
        name=name,
        oid=oid,
        oid_path=oid_path,
        oid_parent=oid_parent,
        object_type="OBJECT-TYPE",
    )


def _module(name: str, objects: dict[str, MibObject]) -> MibModule:
    return MibModule(name=name, language="SMIv2", objects=objects)


# ---------------------------------------------------------------------------
# Well-known seeds
# ---------------------------------------------------------------------------


class TestWellKnownSeeds:
    def test_mib2_in_well_known(self):
        assert "mib-2" in WELL_KNOWN_OIDS
        assert WELL_KNOWN_OIDS["mib-2"] == [1, 3, 6, 1, 2, 1]

    def test_enterprises_in_well_known(self):
        assert WELL_KNOWN_OIDS["enterprises"] == [1, 3, 6, 1, 4, 1]

    def test_internet_in_well_known(self):
        assert WELL_KNOWN_OIDS["internet"] == [1, 3, 6, 1]

    def test_iso_in_well_known(self):
        assert WELL_KNOWN_OIDS["iso"] == [1]

    def test_snmp_modules_in_well_known(self):
        assert "snmpModules" in WELL_KNOWN_OIDS


# ---------------------------------------------------------------------------
# Single-module resolution
# ---------------------------------------------------------------------------


class TestSingleModuleResolution:
    def test_no_parent_leaf_unchanged(self):
        """Object with no oid_parent keeps its oid_path."""
        obj = _obj("internet", [1, 3, 6, 1])
        m = _module("TEST-MIB", {"internet": obj})
        resolve_oids([m])
        assert obj.oid_path == [1, 3, 6, 1]
        assert obj.oid == "1.3.6.1"

    def test_well_known_parent_resolved(self):
        """{ mib-2 1 } → [1,3,6,1,2,1,1]."""
        obj = _obj("system", [1], oid_parent="mib-2")
        m = _module("TEST-MIB", {"system": obj})
        resolve_oids([m])
        assert obj.oid_path == [1, 3, 6, 1, 2, 1, 1]
        assert obj.oid == "1.3.6.1.2.1.1"

    def test_enterprises_child_resolved(self):
        """{ enterprises 99 } → [1,3,6,1,4,1,99]."""
        obj = _obj("myOrg", [99], oid_parent="enterprises")
        m = _module("TEST-MIB", {"myOrg": obj})
        resolve_oids([m])
        assert obj.oid_path == [1, 3, 6, 1, 4, 1, 99]

    def test_chain_within_module(self):
        """Root defined in same module, then child references it."""
        root = _obj("aRoot", [1, 3, 6])
        child = _obj("aChild", [1], oid_parent="aRoot")
        m = _module("A-MIB", {"aRoot": root, "aChild": child})
        resolve_oids([m])
        assert child.oid_path == [1, 3, 6, 1]

    def test_forward_reference_within_module_resolved(self):
        """Objects may reference later definitions within the same module."""
        child = _obj("aChild", [1], oid_parent="aRoot")
        grandchild = _obj("aGrandChild", [1], oid_parent="aChild")
        root = _obj("aRoot", [1, 3, 6])
        m = _module(
            "A-MIB",
            {"aChild": child, "aGrandChild": grandchild, "aRoot": root},
        )
        resolve_oids([m])
        assert child.oid_path == [1, 3, 6, 1]
        assert child.oid == "1.3.6.1"
        assert grandchild.oid_path == [1, 3, 6, 1, 1]
        assert grandchild.oid == "1.3.6.1.1"

    def test_unresolvable_parent_leaves_path_unchanged(self):
        """Object whose parent is not found must not crash; oid_path unchanged."""
        obj = _obj("orphan", [99], oid_parent="noSuchParent")
        m = _module("TEST-MIB", {"orphan": obj})
        resolve_oids([m])
        assert obj.oid_path == [99]

    def test_unresolved_parent_not_registered_as_partial_path(self):
        """Unresolved local arcs must not become fake absolute paths."""
        orphan = _obj("orphan", [99], oid_parent="noSuchParent")
        child = _obj("child", [1], oid_parent="orphan")
        m = _module("TEST-MIB", {"orphan": orphan, "child": child})
        resolve_oids([m])
        assert orphan.oid_path == [99]
        assert orphan.oid_parent == "noSuchParent"
        assert child.oid_path == [1]
        assert child.oid_parent == "orphan"

    def test_resolved_oid_string_matches_path(self):
        obj = _obj("sysDescr", [1], oid_parent="system")
        system = _obj("system", [1], oid_parent="mib-2")
        m = _module("TEST-MIB", {"system": system, "sysDescr": obj})
        resolve_oids([m])
        assert obj.oid == ".".join(str(n) for n in obj.oid_path)


# ---------------------------------------------------------------------------
# Cross-module resolution
# ---------------------------------------------------------------------------


class TestCrossModuleResolution:
    def test_cross_module_child_resolved(self):
        """Module B's object references a name defined in module A."""
        root_obj = _obj("aRoot", [1, 3, 6])
        mod_a = _module("A-MIB", {"aRoot": root_obj})

        child_obj = _obj("bObj", [1], oid_parent="aRoot")
        mod_b = _module("B-MIB", {"bObj": child_obj})

        resolve_oids([mod_a, mod_b])
        assert child_obj.oid_path == [1, 3, 6, 1]
        assert child_obj.oid == "1.3.6.1"

    def test_modules_must_be_in_topo_order(self):
        """A child module listed before its parent leaves the child unresolved."""
        child_obj = _obj("bObj", [1], oid_parent="aRoot")
        mod_b = _module("B-MIB", {"bObj": child_obj})

        root_obj = _obj("aRoot", [1, 3, 6])
        mod_a = _module("A-MIB", {"aRoot": root_obj})

        resolve_oids([mod_b, mod_a])
        # bObj processed before aRoot is known → stays [1]
        assert child_obj.oid_path == [1]

    def test_three_hop_chain(self):
        """grandparent → parent → child resolved across three modules."""
        # gp ::= { iso 3 } → iso=[1], so gp=[1, 3]
        gp = _obj("gp", [3], oid_parent="iso")
        m1 = _module("M1", {"gp": gp})

        parent = _obj("par", [10], oid_parent="gp")
        m2 = _module("M2", {"par": parent})

        child = _obj("ch", [5], oid_parent="par")
        m3 = _module("M3", {"ch": child})

        resolve_oids([m1, m2, m3])
        assert gp.oid_path == [1, 3]
        assert parent.oid_path == [1, 3, 10]
        assert child.oid_path == [1, 3, 10, 5]


# ---------------------------------------------------------------------------
# Notifications resolved as well
# ---------------------------------------------------------------------------


class TestNotificationsResolved:
    def test_notification_parent_resolved(self):
        notif = MibObject(
            name="linkDown",
            oid="3",
            oid_path=[3],
            oid_parent="mib-2",
            object_type="NOTIFICATION-TYPE",
        )
        m = MibModule(name="IF-MIB", language="SMIv2", notifications={"linkDown": notif})
        resolve_oids([m])
        assert notif.oid_path == [1, 3, 6, 1, 2, 1, 3]


# ---------------------------------------------------------------------------
# Idempotency and edge cases
# ---------------------------------------------------------------------------


class TestEdgeCases:
    def test_empty_module_list(self):
        resolve_oids([])  # must not raise

    def test_module_with_no_objects(self):
        m = MibModule(name="EMPTY-MIB", language="SMIv2")
        resolve_oids([m])  # must not raise

    def test_multi_arc_local_path(self):
        """Local arcs [1, 2, 3] appended to parent [1, 3, 6, 1]."""
        obj = _obj("deep", [1, 2, 3], oid_parent="internet")
        m = _module("TEST-MIB", {"deep": obj})
        resolve_oids([m])
        assert obj.oid_path == [1, 3, 6, 1, 1, 2, 3]


# ---------------------------------------------------------------------------
# Module-scoped lookup — issue #39(2)
# ---------------------------------------------------------------------------


class TestModuleScopedLookup:
    """OID parents resolve in the importing module's namespace: own
    definitions → explicitly imported provider → well-known roots → unique
    provider in the resolved closure. The old global symbol-keyed map let the
    last-visited provider win; that must not happen anymore."""

    def _shared_symbol_fixture(self):
        """B-MIB and C-MIB both export ``shared``; A-MIB imports it from
        B-MIB and hangs a child under it."""
        shared_b = _obj("shared", [1], oid_parent="enterprises")  # 1.3.6.1.4.1.1
        mod_b = _module("B-MIB", {"shared": shared_b})
        shared_c = _obj("shared", [5], oid_parent="mib-2")  # 1.3.6.1.2.1.5
        mod_c = _module("C-MIB", {"shared": shared_c})
        child = _obj("aChild", [7], oid_parent="shared")
        mod_a = MibModule(
            name="A-MIB",
            language="SMIv2",
            imports={"B-MIB": ["shared"]},
            objects={"aChild": child},
        )
        return mod_a, mod_b, mod_c, child

    def test_imported_provider_wins_over_other_provider(self):
        mod_a, mod_b, mod_c, child = self._shared_symbol_fixture()
        resolve_oids([mod_b, mod_c, mod_a])
        assert child.oid_path == [1, 3, 6, 1, 4, 1, 1, 7]
        assert child.oid == "1.3.6.1.4.1.1.7"

    def test_imported_provider_wins_regardless_of_visit_order(self):
        """C-MIB visited before the imported B-MIB — the old last-visited-wins
        map would have picked C-MIB's definition here."""
        mod_a, mod_b, mod_c, child = self._shared_symbol_fixture()
        resolve_oids([mod_c, mod_b, mod_a])
        assert child.oid_path == [1, 3, 6, 1, 4, 1, 1, 7]

    def test_each_provider_keeps_its_own_symbol_path(self):
        mod_a, mod_b, mod_c, _child = self._shared_symbol_fixture()
        resolve_oids([mod_b, mod_c, mod_a])
        assert mod_b.objects["shared"].oid_path == [1, 3, 6, 1, 4, 1, 1]
        assert mod_c.objects["shared"].oid_path == [1, 3, 6, 1, 2, 1, 5]

    def test_ambiguous_symbol_without_import_left_unresolved(self):
        """Two providers export ``shared`` and A-MIB imports neither — the
        parent is ambiguous and must stay unresolved."""
        mod_a, mod_b, mod_c, child = self._shared_symbol_fixture()
        mod_a.imports = {}
        resolve_oids([mod_b, mod_c, mod_a])
        assert child.oid_path == [7]
        assert child.oid_parent == "shared"

    def test_imported_provider_mapped_through_alias(self):
        """An import naming a misnamed provider by its REQUESTED name resolves
        against the module that declares that name — even when another
        provider exports the same symbol and the closure alone is ambiguous."""
        shared_b = _obj("shared", [1], oid_parent="enterprises")  # 1.3.6.1.4.1.1
        mod_b = _module("Z-MIB", {"shared": shared_b})
        mod_b.aliases = {"ALIAS": "Z-MIB"}
        shared_c = _obj("shared", [5], oid_parent="mib-2")  # 1.3.6.1.2.1.5
        mod_c = _module("C-MIB", {"shared": shared_c})
        child = _obj("aChild", [7], oid_parent="shared")
        mod_a = MibModule(
            name="A-MIB",
            language="SMIv2",
            imports={"ALIAS": ["shared"]},
            objects={"aChild": child},
        )
        resolve_oids([mod_b, mod_c, mod_a])
        assert child.oid_path == [1, 3, 6, 1, 4, 1, 1, 7]

    def test_well_known_root_wins_over_unique_provider(self):
        """Lookup order pins well-known roots BEFORE the unique-provider
        fallback: a closure provider defining a well-known root name does not
        shadow the root for unimported references."""
        custom = _obj("internet", [9], oid_parent="iso")  # 1.9
        mod_p = _module("P-MIB", {"internet": custom})
        child = _obj("aChild", [1], oid_parent="internet")
        mod_a = _module("A-MIB", {"aChild": child})
        resolve_oids([mod_p, mod_a])
        # Well-known internet (1.3.6.1) wins over P-MIB's unique definition.
        assert child.oid_path == [1, 3, 6, 1, 1]

    def test_own_module_definition_shadows_imported_provider(self):
        """Lookup order pins own-module definitions FIRST: a module that
        redefines an imported symbol resolves against its own definition."""
        own = _obj("shared", [3], oid_parent="enterprises")  # 1.3.6.1.4.1.3
        mod_b = _module("B-MIB", {"shared": _obj("shared", [1], oid_parent="enterprises")})
        child = _obj("aChild", [7], oid_parent="shared")
        mod_a = MibModule(
            name="A-MIB",
            language="SMIv2",
            imports={"B-MIB": ["shared"]},
            objects={"shared": own, "aChild": child},
        )
        resolve_oids([mod_b, mod_a])
        assert child.oid_path == [1, 3, 6, 1, 4, 1, 3, 7]


def test_wide_siblings_do_not_reformat_parent_arcs_per_child(monkeypatch):
    """Bound actual integer conversions, not wall time or a specific helper API."""

    class CountedArc(int):
        calls = 0

        def __str__(self):
            CountedArc.calls += 1
            return str(int(self))

    prefix = [CountedArc(n) for n in (1, 3, 6, 1, 4, 1, 42)]
    for external in (False, True):
        roots = {} if external else {"root": _obj("root", list(prefix))}
        if external:
            monkeypatch.setitem(WELL_KNOWN_OIDS, "root", list(prefix))
        leaves = [_obj(f"leaf{n}", [CountedArc(n)], "root") for n in range(128)]
        module = _module("WIDE-MIB", {**roots, **{obj.name: obj for obj in leaves}})
        CountedArc.calls = 0
        resolve_oids([module])
        # Once for a local root, at most once for the shared prefix, once per suffix.
        assert CountedArc.calls <= (2 - int(external)) * len(prefix) + len(leaves)
        for n, leaf in enumerate(leaves):
            assert leaf.oid == f"1.3.6.1.4.1.42.{n}"
            assert leaf.oid_path == [*prefix, n]


def test_fanout_respects_duplicate_name_winner_and_owns_child_paths():
    # An object and notification can carry the same name in the public IR.
    # Children follow the last registered numeric path, not the first object.
    first = _obj("root", [7])
    last = _obj("root", [1, 3])
    last.object_type = "NOTIFICATION-TYPE"
    empty = _obj("empty", [], "root")
    zero = _obj("zero", [0], "root")
    multi = _obj("multi", [9, 0, 15], "root")
    empty.oid = multi.oid = last.oid = "stale"
    module = _module("DUP-MIB", {"root": first, "empty": empty, "zero": zero, "multi": multi})
    module.notifications["root"] = last

    for _ in range(2):
        resolve_oids([module])
        assert [x.oid for x in (first, last, empty, zero, multi)] == [
            "7",
            "1.3",
            "1.3",
            "1.3.0",
            "1.3.9.0.15",
        ]
        assert [x.oid_path for x in (last, empty, zero, multi)] == [
            [1, 3],
            [1, 3],
            [1, 3, 0],
            [1, 3, 9, 0, 15],
        ]
        assert empty.oid_path is not last.oid_path
        assert all(x.oid_parent is None for x in (empty, zero, multi))


def test_empty_resolved_prefix_does_not_prepend_a_dot(monkeypatch):
    monkeypatch.setitem(WELL_KNOWN_OIDS, "emptyRoot", [])
    empty = _obj("empty", [], "emptyRoot")
    leaf = _obj("leaf", [0, 1], "emptyRoot")
    m = _module("EMPTY-ROOT-MIB", {"empty": empty, "leaf": leaf})
    resolve_oids([m])
    assert (empty.oid, leaf.oid) == ("", "0.1")
    assert empty.oid_path is not WELL_KNOWN_OIDS["emptyRoot"]
    assert leaf.oid_path == [0, 1]

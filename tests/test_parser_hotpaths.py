"""Behavior and deterministic work bounds for common parser paths."""

import pytest
from lark import Token, Tree

from trishul_smi.errors import ParseError
from trishul_smi.parser import transformer as tr


def test_object_type_selects_first_fields_in_one_pass():
    class CountingChildren(list):
        passes = 0

        def __iter__(self):
            self.passes += 1
            return super().__iter__()

    first = [
        tr._SyntaxInfo("", tr._ConstraintInfo("range", [[0, 0]])),
        tr._AccessInfo(""),
        tr._StatusInfo(""),
        tr._DescriptionInfo(""),
        tr._IndexInfo([]),
        tr._AugmentsInfo(""),
        tr._UnitsInfo(""),
    ]
    second = [
        tr._SyntaxInfo("INTEGER"),
        tr._AccessInfo("read-only"),
        tr._StatusInfo("current"),
        tr._DescriptionInfo("later"),
        tr._IndexInfo(["id"]),
        tr._AugmentsInfo("base"),
        tr._UnitsInfo("bytes"),
    ]
    children = CountingChildren(
        [
            Token("UPPER_ID", "VendorLeaf", line=4),
            [],
            ["not-an-oid"],
            *first,
            *second,
            [Tree("number_arc", ["1"]), Tree("name_arc", ["child"])],
            [Tree("number_arc", ["9"])],
        ]
    )
    transformer = tr.MibTransformer(permissive=True)
    obj = transformer.object_type_assignment(children)
    assert obj.syntax == obj.max_access == obj.status == obj.description == ""
    assert obj.index == [] and obj.augments == obj.units == ""
    assert obj.constraints == {"kind": "range", "data": [[0, 0]]}
    assert obj.oid == "1.child" and obj.oid_path == [] and obj.oid_parent is None
    assert len(transformer.warnings) == 2
    assert "OBJECT-TYPE descriptor" in transformer.warnings[0]
    assert "mid-path symbolic OID arc" in transformer.warnings[1]
    assert children.passes == 1


def test_object_type_missing_fields_and_strict_descriptor_order():
    transformer = tr.MibTransformer()
    obj = transformer.object_type_assignment(["leaf"])
    assert obj.syntax is obj.max_access is obj.status is obj.description is None
    assert obj.index is obj.augments is obj.units is obj.constraints is None
    with pytest.raises(ParseError):
        transformer.object_type_assignment(
            [Token("UPPER_ID", "VendorLeaf"), [Tree("number_arc", ["not a number"])]]
        )

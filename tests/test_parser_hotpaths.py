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


@pytest.mark.parametrize("marker", ["FROM SNMPv2-SMI", "MODULE-IDENTITY"])
def test_auto_dialect_uses_early_positive_only(monkeypatch, marker):
    from trishul_smi.parser import smi_parser as smi

    calls = []
    mask = smi._mask_quotes_and_comments

    def track(text):
        calls.append(text)
        return mask(text)

    monkeypatch.setattr(smi, "_mask_quotes_and_comments", track)
    for source in (marker, f'{marker}; DESCRIPTION "tail"', f"{marker}; -- tail"):
        assert smi._detect_dialect(source) == "smiv2"
    assert not calls
    # A caller-supplied mask is authoritative, not a hint.
    assert smi._detect_dialect(marker, _masked="") == "smiv1"
    assert not calls


@pytest.mark.parametrize("marker", ["FROM SNMPv2-SMI", "MAX-ACCESS"])
def test_auto_dialect_prefix_matches_complete_mask(marker):
    from trishul_smi.parser import smi_parser as smi

    for end in (2047, 2048, 2049):
        prefix = " " * (end - len(marker))
        for before in ("", '"quoted ""', "-- hidden ", "-- comment -- ", "\r\n", "α"):
            for after in ("", "x", "-v1", ";", '"tail"', "-- rest", "\r\n"):
                source = prefix + before + marker + after
                assert smi._detect_dialect(source) == smi._detect_dialect(
                    source, _masked=smi._mask_quotes_and_comments(source)
                )


def test_comment_free_parse_failure_retains_original_diagnostic_without_line_scan(monkeypatch):
    from trishul_smi.parser import smi_parser as smi

    source = 'BROKEN-MIB DEFINITIONS ::= BEGIN\r\nleaf OBJECT IDENTIFIER ::= { "bad" }\r\nEND'
    parser = smi.SmiParser()
    with monkeypatch.context() as ctx:
        ctx.setattr(smi, "_normalize_wrapped_comments", lambda text: text)
        with pytest.raises(ParseError) as original:
            parser.parse(source)

    scanned = []
    original_find = smi._find_comment_start

    def track(line, in_quote):
        scanned.append(line)
        return original_find(line, in_quote)

    monkeypatch.setattr(smi, "_find_comment_start", track)
    with pytest.raises(ParseError) as actual:
        parser.parse(source)
    assert str(actual.value) == str(original.value)
    assert vars(actual.value) == vars(original.value)
    assert not scanned


def test_object_type_checks_each_field_independently():
    class StatusAndDescription(tr._StatusInfo, tr._DescriptionInfo):
        pass

    # Match the old independent typed lookups even for overlapping wrapper subclasses.
    obj = tr.MibTransformer().object_type_assignment(
        ["leaf", None, StatusAndDescription("both"), tr._DescriptionInfo("later")]
    )
    assert (obj.status, obj.description) == ("both", "both")

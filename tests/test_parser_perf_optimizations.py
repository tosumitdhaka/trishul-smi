"""Regression & coverage tests for v0.5.5 PR 2 performance optimizations."""

from __future__ import annotations

import threading
from pathlib import Path
from unittest.mock import patch

import orjson
import pytest

from tests.helpers import MockReader
from trishul_smi.errors import ParseError
from trishul_smi.models.mib_module import MibModule
from trishul_smi.output.json_fmt import JsonFormatter, _compact_int_arrays
from trishul_smi.parser.smi_parser import (
    SmiParser,
    _lark_cache_path,
    _mask_quotes_and_comments,
    _strip_macro_bodies,
)
from trishul_smi.resolver.resolver import MibResolver, _parse_wave_batch


class TestRegexMaskingAndMacroFastPath:
    def test_no_quotes_or_comments_fast_path(self) -> None:
        src = "FOO-MIB DEFINITIONS ::= BEGIN\nEND\n"
        assert _mask_quotes_and_comments(src) == src

    def test_multiline_and_crlf_and_unclosed_quote_preserve_length_and_newlines(self) -> None:
        src = 'A "line1\r\n""escaped""\nline3" -- comment\r\nB "unclosed\nstill'
        masked = _mask_quotes_and_comments(src)
        assert len(masked) == len(src)
        for idx, ch in enumerate(src):
            if ch in "\r\n":
                assert masked[idx] == ch
        assert "line1" not in masked
        assert "escaped" not in masked
        assert "comment" not in masked
        assert "unclosed" not in masked
        assert "still" not in masked
        assert masked[0] == "A"

    def test_strip_macro_bodies_fast_path_without_macro_keyword(self) -> None:
        src = "PLAIN-MIB DEFINITIONS ::= BEGIN\nEND\n"
        with patch("trishul_smi.parser.smi_parser._mask_quotes_and_comments") as mock_mask:
            stripped, syms = _strip_macro_bodies(src)
        assert stripped is src
        assert syms == []
        mock_mask.assert_not_called()

    def test_strip_macro_bodies_with_macro_in_comment_returns_original_object(self) -> None:
        src = "COMMENT-MIB DEFINITIONS ::= BEGIN\n-- mentions MACRO here\nEND\n"
        stripped, syms = _strip_macro_bodies(src)
        assert stripped is src
        assert syms == []


class TestInlineLalrTransformerAndLineNumbers:
    def test_lenient_vendor_warning_line_numbers_accurate_without_propagate_positions(self) -> None:
        mib = (
            "WARN-LINES-MIB DEFINITIONS ::= BEGIN\n"  # line 1
            "IMPORTS\n"  # line 2
            "    TEXTUAL-CONVENTION FROM SNMPv2-TC\n"  # line 3
            "    Opaque FROM SNMPv2-SMI ;\n"  # line 4
            "BareOctet ::= TEXTUAL-CONVENTION\n"  # line 5
            "    STATUS current\n"  # line 6
            '    DESCRIPTION "d"\n'  # line 7
            "    SYNTAX OCTET STRING (0..30)\n"  # line 8
            "BareOpaque ::= TEXTUAL-CONVENTION\n"  # line 9
            "    STATUS current\n"  # line 10
            '    DESCRIPTION "d"\n'  # line 11
            "    SYNTAX Opaque (0..10)\n"  # line 12
            "OldBits ::= TEXTUAL-CONVENTION\n"  # line 13
            "    STATUS current\n"  # line 14
            '    DESCRIPTION "d"\n'  # line 15
            "    SYNTAX BIT STRING { alpha(0), beta(1) }\n"  # line 16
            "END\n"
        )
        mod = SmiParser().parse(mib)
        assert any("line 8: OCTET STRING" in w for w in mod.warnings)
        assert any("line 12: Opaque" in w for w in mod.warnings)
        assert any("line 16: 'BIT STRING" in w for w in mod.warnings)

    def test_inline_transformer_state_resets_between_parses(self) -> None:
        noisy_mib = (
            "NOISY-MIB DEFINITIONS ::= BEGIN\n"
            "IMPORTS TEXTUAL-CONVENTION FROM SNMPv2-TC ;\n"
            "BadBits ::= TEXTUAL-CONVENTION\n"
            "    STATUS current\n"
            '    DESCRIPTION "d"\n'
            "    SYNTAX BIT STRING { one(0) }\n"
            "END\n"
        )
        clean_mib = (
            "CLEAN-MIB DEFINITIONS ::= BEGIN\n"
            "IMPORTS MODULE-IDENTITY FROM SNMPv2-SMI ;\n"
            "cleanMib MODULE-IDENTITY\n"
            '    LAST-UPDATED "202001010000Z"\n'
            '    ORGANIZATION "Org"\n'
            '    CONTACT-INFO "c@example.com"\n'
            '    DESCRIPTION "Clean."\n'
            "    ::= { 1 3 }\n"
            "END\n"
        )
        parser = SmiParser()
        mod1 = parser.parse(noisy_mib)
        assert len(mod1.warnings) == 1
        mod2 = parser.parse(clean_mib)
        assert mod2.warnings == []
        assert mod2.referenced_symbols == []


class TestLarkCacheFallback:
    def test_lark_cache_path_returns_none_on_oserror(self) -> None:
        with patch.object(Path, "mkdir", side_effect=OSError("read-only")):
            assert _lark_cache_path("smiv2", "start: 'a'") is None

    def test_lark_cache_path_returns_none_on_runtime_error_and_includes_py_version(self) -> None:
        import sys

        with patch.object(Path, "home", side_effect=RuntimeError("Could not determine home")):
            assert _lark_cache_path("smiv2", "start: 'a'") is None

        path = _lark_cache_path("smiv2", "start: 'a'")
        assert path is not None
        assert f"py{sys.version_info[0]}{sys.version_info[1]}" in Path(path).name

    def test_corrupt_lark_cache_file_is_unlinked_and_falls_back_cleanly(
        self, tmp_path: Path
    ) -> None:
        corrupt = tmp_path / "corrupt.lalr"
        corrupt.write_bytes(b"corrupt lark cache")

        parser = SmiParser()
        parser._get_thread_parser_cache().clear()

        from lark import Lark as RealLark

        calls: list[object] = []

        def _flaky_lark(*args: object, **kwargs: object) -> RealLark:
            calls.append(kwargs.get("cache"))
            if kwargs.get("cache"):
                raise EOFError("corrupt cache file")
            return RealLark(*args, **kwargs)  # type: ignore[arg-type]

        mib = (
            "CACHE-FB-MIB DEFINITIONS ::= BEGIN\n"
            "IMPORTS MODULE-IDENTITY FROM SNMPv2-SMI ;\n"
            "fbMib MODULE-IDENTITY\n"
            '    LAST-UPDATED "202001010000Z"\n'
            '    ORGANIZATION "Org"\n'
            '    CONTACT-INFO "c@example.com"\n'
            '    DESCRIPTION "d"\n'
            "    ::= { 1 3 }\n"
            "END\n"
        )
        with (
            patch("trishul_smi.parser.smi_parser._lark_cache_path", return_value=str(corrupt)),
            patch("trishul_smi.parser.smi_parser.Lark", side_effect=_flaky_lark),
        ):
            mod = parser.parse(mib)
        assert mod.name == "CACHE-FB-MIB"
        assert not corrupt.exists(), "corrupt .lalr cache file should be unlinked"
        assert len(calls) == 2 and calls[0] == str(corrupt) and calls[1] is None


class TestWaveBatchParsing:
    def test_parse_wave_batch_isolates_per_mib_errors(self) -> None:
        valid = (
            "GOOD-MIB DEFINITIONS ::= BEGIN\n"
            "IMPORTS MODULE-IDENTITY FROM SNMPv2-SMI ;\n"
            "goodMib MODULE-IDENTITY\n"
            '    LAST-UPDATED "202001010000Z"\n'
            '    ORGANIZATION "Org"\n'
            '    CONTACT-INFO "c@example.com"\n'
            '    DESCRIPTION "d"\n'
            "    ::= { 1 3 }\n"
            "END\n"
        )
        broken = "BROKEN-MIB DEFINITIONS ::= BEGIN INVALID SYNTAX !!!"
        out = _parse_wave_batch(SmiParser(), [("GOOD-MIB", valid), ("BROKEN-MIB", broken)])
        assert isinstance(out["GOOD-MIB"], MibModule)
        assert isinstance(out["BROKEN-MIB"], ParseError)

    @pytest.mark.asyncio
    async def test_wave_runs_on_single_off_loop_worker_thread(self) -> None:
        loop_tid = threading.get_ident()
        seen_tids: list[int] = []

        class _TrackingParser:
            def __init__(self) -> None:
                self._inner = SmiParser()

            def parse(self, text: str) -> MibModule:
                seen_tids.append(threading.get_ident())
                return self._inner.parse(text)

        mibs = {
            f"WAVE-{i}-MIB": (
                f"WAVE-{i}-MIB DEFINITIONS ::= BEGIN\n"
                "IMPORTS MODULE-IDENTITY FROM SNMPv2-SMI ;\n"
                f"w{i}Mib MODULE-IDENTITY\n"
                '    LAST-UPDATED "202001010000Z"\n'
                '    ORGANIZATION "Org"\n'
                '    CONTACT-INFO "c@example.com"\n'
                '    DESCRIPTION "d"\n'
                f"    ::= {{ 1 {i + 10} }}\n"
                "END\n"
            )
            for i in range(4)
        }
        resolver = MibResolver(MockReader(mibs), _TrackingParser())  # type: ignore[arg-type]
        result = await resolver.resolve(list(mibs.keys()))
        assert result.ok
        assert len(seen_tids) == 4
        assert all(tid != loop_tid for tid in seen_tids)
        assert len(set(seen_tids)) == 1


class TestJsonFormatterOptimizations:
    def test_import_maps_cached_across_modules_in_same_formatter(self) -> None:
        provider_src = (
            "PROV-MIB DEFINITIONS ::= BEGIN\n"
            "IMPORTS TEXTUAL-CONVENTION FROM SNMPv2-TC ;\n"
            "MyEnum ::= TEXTUAL-CONVENTION\n"
            "    STATUS current\n"
            '    DESCRIPTION "d"\n'
            "    SYNTAX INTEGER { up(1), down(2) }\n"
            "END\n"
        )
        consumer_src = (
            "CONS-{i}-MIB DEFINITIONS ::= BEGIN\n"
            "IMPORTS OBJECT-TYPE FROM SNMPv2-SMI\n"
            "    MyEnum FROM PROV-MIB ;\n"
            "obj{i} OBJECT-TYPE\n"
            "    SYNTAX MyEnum\n"
            "    MAX-ACCESS read-only\n"
            "    STATUS current\n"
            '    DESCRIPTION "d"\n'
            "    ::= {{ 1 {i} }}\n"
            "END\n"
        )
        parser = SmiParser()
        prov = parser.parse(provider_src)
        c1 = parser.parse(consumer_src.format(i=1))
        c2 = parser.parse(consumer_src.format(i=2))
        by_name = {m.name: m for m in (prov, c1, c2)}
        fmt = JsonFormatter(modules_by_name=by_name)

        call_count = 0
        orig = MibModule.import_reverse_map

        def _counting(self: MibModule) -> dict[str, str]:
            nonlocal call_count
            call_count += 1
            return orig(self)

        with patch.object(MibModule, "import_reverse_map", _counting):
            fmt.format(prov)
            fmt.format(c1)
            fmt.format(c2)
            # Re-formatting prov hits the cached map on fmt.
            fmt.format(prov)

        assert call_count == 3

    def test_compact_int_arrays_negative_and_single_element(self) -> None:
        payload = {"neg": [-10, 0, 42], "single": [7], "strs": ["a", "b"]}
        raw = orjson.dumps(payload, option=orjson.OPT_INDENT_2)
        compacted = _compact_int_arrays(raw)
        assert b'"neg": [-10, 0, 42]' in compacted
        assert b'"single": [7]' in compacted
        assert b'"strs": [\n' in compacted
        assert orjson.loads(compacted) == payload

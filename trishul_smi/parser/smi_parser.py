"""Public parser API: parse(text) -> MibModule.

Usage::

    # Create parsers freely. Grammar text is cached process-wide, while
    # compiled Lark parser instances are cached per thread so concurrent
    # asyncio.to_thread(...) calls do not share mutable parser state.

    mib = SmiParser().parse(raw_asn1_text)

    # Force a specific dialect:
    parser = SmiParser(dialect="smiv1")

    # From async code (parser.parse is synchronous/CPU-bound):
    mib = await asyncio.to_thread(SmiParser().parse, raw_text)
"""

from __future__ import annotations

import atexit
import contextlib
import hashlib
import importlib.resources
import logging
import os
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, ClassVar, Literal, cast

import lark
from lark import Lark, Tree, UnexpectedInput
from lark.exceptions import VisitError

from trishul_smi.errors import ParseError
from trishul_smi.models.mib_module import MibModule
from trishul_smi.parser._constants import SMIv2_MARKERS
from trishul_smi.parser.transformer import MibTransformer

logger = logging.getLogger(__name__)

# Persistent bounded executor for off-loop parsing. Keeping a small pool of
# long-lived worker threads lets SmiParser's thread-local compiled Lark
# instances survive across asyncio.run() calls instead of rebuilding the LALR
# tables on every event loop teardown.
_PARSE_EXECUTOR = ThreadPoolExecutor(
    max_workers=min(4, os.cpu_count() or 1),
    thread_name_prefix="tsmi-parse",
)
atexit.register(_PARSE_EXECUTOR.shutdown, wait=False)

# Serializes Lark LALR disk cache reads/writes across threads so concurrent
# cold-start workers cannot truncate or race on the same .lalr cache file.
_LARK_CACHE_LOCK = threading.Lock()

_DIALECT = Literal["smiv2", "smiv1", "auto"]

# Dialect detection pattern: SMIv2 markers recognised only as IMPORTS targets
# ("FROM SNMPv2-SMI"). The word-boundary lookarounds keep e.g. "SNMPv2-SMI-v1"
# (the SMIv1 compatibility shim) from matching. The chosen dialect is carried
# into MibModule.language (issue #41): the transformer records "SMIv2" iff the
# SMIv2 grammar was actually used to parse.
_FROM_SMIV2_PATTERN = re.compile(
    r"\bFROM\b\s*(?<![A-Za-z0-9\-])("
    + "|".join(re.escape(m) for m in SMIv2_MARKERS)
    + r")(?![A-Za-z0-9\-])"
)

# SMIv2-only construct keywords. An SMIv1 module never contains these as
# grammar tokens, and detection runs on the masked copy, so mentions inside
# strings/comments cannot trigger the fallback.
_SMIV2_CONSTRUCT_PATTERN = re.compile(
    r"(?<![A-Za-z0-9\-])("
    "MODULE-IDENTITY|OBJECT-IDENTITY|NOTIFICATION-TYPE|MODULE-COMPLIANCE"
    "|AGENT-CAPABILITIES|MAX-ACCESS|TEXTUAL-CONVENTION|OBJECT-GROUP"
    "|NOTIFICATION-GROUP"
    r")(?![A-Za-z0-9\-])"
)

# Strip MACRO body content before LALR parsing.
# MACRO..END blocks contain free-form ASN.1 notation that is not valid grammar input.
# We reduce each to "MACRO-NAME MACRO ::= BEGIN END" (preserving newlines for line numbers).
# Matching runs on a quote/comment-masked copy of the text (see
# _mask_quotes_and_comments) so the words MACRO/END inside DESCRIPTION strings
# or -- comments can neither start nor end a match (issue #11). ASN.1 identifier
# boundaries prevent hyphenated names like FOO-MACRO or MY-END from matching.
_MACRO_BODY_RE = re.compile(
    r"(?<![A-Za-z0-9\-])MACRO(?![A-Za-z0-9\-])\s*::=\s*BEGIN(?![A-Za-z0-9\-])"
    r"(.*?)"
    r"(?<![A-Za-z0-9\-])END(?![A-Za-z0-9\-])",
    re.DOTALL,
)
# LOWER_ID / UPPER_ID tokens (the grammar's identifier terminals), found on
# the masked body content so tokens inside strings/comments are excluded.
_MACRO_BODY_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9\-]*")
_WRAPPED_COMMENT_TEXT_RE = re.compile(r"[a-z][A-Za-z0-9\-]*(?:[ \t]+[A-Za-z0-9][A-Za-z0-9\-]*)*")

# ASN.1 / SMI keywords that must never be absorbed by wrapped-comment
# normalization (e.g. a deeply indented ``foo FROM BAR`` or ``field INTEGER``).
_ASN1_KEYWORDS: frozenset[str] = frozenset(
    {
        "ACCESS",
        "AGENT-CAPABILITIES",
        "APPLICATION",
        "AUGMENTS",
        "BEGIN",
        "BIT",
        "BITS",
        "CHOICE",
        "CONTACT-INFO",
        "CREATION-REQUIRES",
        "DEFINITIONS",
        "DEFVAL",
        "DESCRIPTION",
        "DISPLAY-HINT",
        "END",
        "ENTERPRISE",
        "EXPLICIT",
        "EXPORTS",
        "FROM",
        "GROUP",
        "IMPLICIT",
        "IMPLIED",
        "IMPORTS",
        "INCLUDES",
        "INDEX",
        "INTEGER",
        "LAST-UPDATED",
        "MACRO",
        "MANDATORY-GROUPS",
        "MAX-ACCESS",
        "MIN-ACCESS",
        "MODULE",
        "MODULE-COMPLIANCE",
        "MODULE-IDENTITY",
        "NOTIFICATION-GROUP",
        "NOTIFICATION-TYPE",
        "NOTIFICATIONS",
        "NULL",
        "OBJECT",
        "OBJECT-GROUP",
        "OBJECT-IDENTITY",
        "OBJECT-TYPE",
        "OBJECTS",
        "OCTET",
        "OF",
        "ORGANIZATION",
        "PRIVATE",
        "PRODUCT-RELEASE",
        "REFERENCE",
        "REVISION",
        "SEQUENCE",
        "SIZE",
        "STATUS",
        "STRING",
        "SUPPORTS",
        "SYNTAX",
        "TEXTUAL-CONVENTION",
        "TRAP-TYPE",
        "UNITS",
        "UNIVERSAL",
        "VARIABLES",
        "VARIATION",
        "WRITE-SYNTAX",
    }
)


# Single-pass C-speed matcher for ASN.1 double-quoted strings (including
# multiline strings, "" escapes, and unclosed trailing quotes) and -- comments.
_MASK_QUOTES_COMMENTS_RE = re.compile(r'"(?:[^"]|"")*"?|--[^-\r\n]*(?:-(?!-)[^-\r\n]*)*(?:--)?')
_NON_NEWLINE_RE = re.compile(r"[^\r\n]+")


def _mask_match(match: re.Match[str]) -> str:
    token = match.group(0)
    if "\n" not in token and "\r" not in token:
        return " " * len(token)
    return _NON_NEWLINE_RE.sub(lambda m: " " * len(m.group(0)), token)


def _mask_quotes_and_comments(text: str) -> str:
    """Blank out string-literal and comment contents while keeping length.

    Every character inside a double-quoted string or a ``--`` comment is
    replaced by a space; newlines are kept so line numbers (and macro-body
    newline preservation) stay correct. The result has the same length as
    *text*, so match spans found on it index directly into the original.

    Mirrors the grammar tokenization (smiv1.lark / smiv2.lark):
      QUOTED_STRING : /"(?:[^"]|"")*"/   ASN.1 double-quoted, may span lines,
                                         ``""`` escapes a literal quote,
                                         backslashes are literal characters
      COMMENT       : /--[^-\\r\\n]*(?:-(?!-)[^-\\r\\n]*)*(?:--)?/  paired inline or to EOL
    """
    if '"' not in text and "--" not in text:
        return text
    return _MASK_QUOTES_COMMENTS_RE.sub(_mask_match, text)


def _strip_macro_bodies(
    text: str,
    *,
    _masked: str | None = None,
) -> tuple[str, list[str]]:
    """Return ``(stripped_text, macro_body_symbols)``.

    The stripped text reduces every MACRO body to ``MACRO ::= BEGIN END``
    (newlines preserved); the harvested symbols are the identifier tokens
    found inside those body spans, in first-occurrence order, deduplicated.
    Harvesting runs on the quote/comment-masked body content, so tokens
    inside DESCRIPTION strings or ``--`` comments cannot leak in.
    """
    if "MACRO" not in text:
        return text, []

    masked = _masked if _masked is not None else _mask_quotes_and_comments(text)

    def _keep_newlines(m: re.Match[str]) -> str:
        newlines = "".join(c for c in m.group(1) if c in "\r\n")
        return "MACRO ::= BEGIN" + (newlines if newlines else " ") + "END"

    parts: list[str] = []
    symbols: list[str] = []
    seen: set[str] = set()
    last = 0
    for match in _MACRO_BODY_RE.finditer(masked):
        parts.append(text[last : match.start()])
        parts.append(_keep_newlines(match))
        last = match.end()
        for token in _MACRO_BODY_TOKEN_RE.findall(match.group(1)):
            if token not in seen:
                seen.add(token)
                symbols.append(token)
    if last == 0:
        return text, []
    parts.append(text[last:])
    return "".join(parts), symbols


def _split_line_ending(line: str) -> tuple[str, str]:
    if line.endswith("\r\n"):
        return line[:-2], "\r\n"
    if line.endswith("\n") or line.endswith("\r"):
        return line[:-1], line[-1]
    return line, ""


def _find_comment_start(line: str, in_quote: bool) -> tuple[int, bool]:
    """Return the first ``--`` comment column outside quoted strings.

    Follows ASN.1 string rules: ``""`` inside a string is an escaped quote,
    and backslashes are literal characters (so both ``"foo\\\\"`` and
    ``"C:\\"`` close the string cleanly before any trailing ``--`` comment).
    """
    index = 0
    length = len(line)
    while index < length:
        char = line[index]
        if in_quote:
            if char == '"':
                if index + 1 < length and line[index + 1] == '"':
                    index += 2
                    continue
                in_quote = False
            index += 1
            continue
        if char == '"':
            in_quote = True
            index += 1
            continue
        if char == "-" and index + 1 < length and line[index + 1] == "-":
            return index, in_quote
        index += 1
    return -1, in_quote


def _normalize_wrapped_comments(text: str) -> str:
    """Promote wrapped inline comment continuations to full comment lines.

    Some real-world MIBs wrap the trailing text of an inline ``--`` comment onto
    a later, deeply-indented line without repeating the comment marker. Lark
    then sees the continuation as bare ASN.1 text and fails to parse the file.
    Convert only these narrow continuation lines into explicit comment lines
    while preserving original line counts for parse error reporting.

    Invoked only as a fallback when normal parsing raises ``UnexpectedInput``.
    """
    if "--" not in text:
        return text
    lines = text.splitlines(keepends=True)
    in_quote = False
    index = 0
    while index < len(lines):
        comment_col, in_quote = _find_comment_start(lines[index], in_quote)
        if comment_col <= 0:
            index += 1
            continue

        line_content, _ = _split_line_ending(lines[index])
        # Normalize only trailing inline comments. Indented standalone comment
        # lines are real ASN.1 comments and must not absorb the following code.
        if not line_content[:comment_col].strip():
            index += 1
            continue

        comment_visual_col = len(line_content[:comment_col].expandtabs())

        look_ahead = index + 1
        while look_ahead < len(lines):
            content, line_ending = _split_line_ending(lines[look_ahead])
            stripped = content.strip()
            if not stripped:
                break
            leading = content[: len(content) - len(content.lstrip(" \t"))]
            leading_visual_col = len(leading.expandtabs())
            if (
                leading_visual_col < comment_visual_col
                or not _WRAPPED_COMMENT_TEXT_RE.fullmatch(stripped)
                or any(tok in _ASN1_KEYWORDS for tok in stripped.split())
            ):
                break
            lines[look_ahead] = f"{leading}-- {stripped}{line_ending}"
            look_ahead += 1

        index = look_ahead

    return "".join(lines)


def _load_grammar(name: str) -> str:
    """Load a .lark grammar file from the grammar/ package directory."""
    pkg = importlib.resources.files("trishul_smi.parser.grammar")
    return (pkg / name).read_text(encoding="utf-8")


def _lark_cache_path(dialect: str, grammar: str) -> str | None:
    """Return a Python-, Lark-version-, and grammar-hash-keyed LALR cache path.

    Returns ``None`` when the user cache directory cannot be resolved or created
    (e.g. unset ``$HOME`` raising ``RuntimeError`` or read-only home directory),
    letting Lark fall back cleanly to in-memory compilation.
    """
    try:
        cache_dir = Path.home() / ".cache" / "trishul-smi" / "lark"
        cache_dir.mkdir(parents=True, exist_ok=True)
    except (OSError, RuntimeError):
        return None
    digest = hashlib.sha256(grammar.encode("utf-8")).hexdigest()[:12]
    py_tag = f"py{sys.version_info[0]}{sys.version_info[1]}"
    return str(cache_dir / f"{dialect}_{py_tag}_lark{lark.__version__}_{digest}.lalr")


def _detect_dialect(
    text: str,
    *,
    _masked: str | None = None,
) -> Literal["smiv2", "smiv1"]:
    """Heuristic: SMIv2 if IMPORTS references an SMIv2 module or uses SMIv2 constructs.

    Detection runs on a quote/comment-masked copy of *text* and only
    recognises SMIv2 marker modules as ``FROM <module>`` import targets
    (issue #24) or SMIv2-only construct keywords. The result is the grammar
    that will parse the module and is carried into ``MibModule.language``
    (issue #41), so a comment or DESCRIPTION merely mentioning "SNMPv2-SMI"
    can no longer force the v2 grammar onto an SMIv1 module.
    """
    if _masked is None:
        # Before the first string or comment, the raw and masked text agree.
        # Bound the extra work on SMIv1 and files with long preambles.
        end = min(len(text), 2048)
        quote = text.find('"', 0, end)
        if quote != -1:
            end = quote
        comment = text.find("--", 0, end)
        if comment != -1:
            end = comment
        for pattern in (_FROM_SMIV2_PATTERN, _SMIV2_CONSTRUCT_PATTERN):
            match = pattern.search(text, 0, end)
            # An artificial end would make a trailing negative lookahead pass;
            # e.g. a prefix ending just before the "-v1" in "SNMPv2-SMI-v1".
            if match and (match.end() < end or end == len(text)):
                return "smiv2"
    masked = _masked if _masked is not None else _mask_quotes_and_comments(text)
    if _FROM_SMIV2_PATTERN.search(masked):
        return "smiv2"
    if _SMIV2_CONSTRUCT_PATTERN.search(masked):
        return "smiv2"
    return "smiv1"


class SmiParser:
    """Parses raw ASN.1 MIB text into a MibModule dataclass.

    Args:
        dialect: ``"smiv2"`` (default), ``"smiv1"``, or ``"auto"``
                 (auto-detects from IMPORTS section).

    Performance:
        Lark grammar compilation is expensive (~50–200 ms per
        ``(dialect, algorithm)`` combination). Grammar source text is
        cached process-wide, while compiled ``Lark`` instances are cached
        per thread so concurrent parser use does not share mutable parser
        state across worker threads.
    """

    _grammar_text_cache: ClassVar[dict[str, str]] = {}
    _thread_local: ClassVar[threading.local] = threading.local()

    def __init__(self, dialect: _DIALECT = "auto") -> None:
        self._dialect = dialect

    @classmethod
    def _get_thread_parser_cache(cls) -> dict[str, Lark]:
        cache = getattr(cls._thread_local, "parser_cache", None)
        if cache is None:
            cache = {}
            cls._thread_local.parser_cache = cache
        return cast(dict[str, Lark], cache)

    @classmethod
    def _get_grammar(cls, dialect: Literal["smiv2", "smiv1"]) -> str:
        name = f"{dialect}.lark"
        if name not in cls._grammar_text_cache:
            cls._grammar_text_cache[name] = _load_grammar(name)
        return cls._grammar_text_cache[name]

    def _get_parser(self, dialect: Literal["smiv2", "smiv1"], earley: bool = False) -> Lark:
        key = f"{dialect}:{'earley' if earley else 'lalr'}"
        parser_cache = self._get_thread_parser_cache()
        if key not in parser_cache:
            grammar = self._get_grammar(dialect)
            if earley:
                parser_cache[key] = Lark(
                    grammar,
                    parser="earley",
                    propagate_positions=False,
                    # maybe_placeholder removed in Lark >= 1.2 — do not add back.
                )
            else:
                transformer = MibTransformer(dialect=dialect)
                cache_path = _lark_cache_path(dialect, grammar)
                if cache_path is not None:
                    with _LARK_CACHE_LOCK:
                        try:
                            parser_cache[key] = Lark(
                                grammar,
                                parser="lalr",
                                propagate_positions=False,
                                transformer=transformer,
                                cache=cache_path,
                            )
                            return parser_cache[key]
                        except Exception:  # noqa: BLE001
                            with contextlib.suppress(OSError):
                                Path(cache_path).unlink()
                            logger.debug(
                                "Lark LALR cache load failed for %s; "
                                "removed corrupt cache and rebuilding uncached",
                                dialect,
                            )
                parser_cache[key] = Lark(
                    grammar,
                    parser="lalr",
                    propagate_positions=False,
                    transformer=transformer,
                )
        return parser_cache[key]

    def _try_parse(self, raw: str, *, permissive: bool = False) -> MibModule:
        masked: str | None = None
        if "MACRO" in raw:
            masked = _mask_quotes_and_comments(raw)
            stripped, macro_body_symbols = _strip_macro_bodies(raw, _masked=masked)
            if stripped is not raw:
                masked = None
        else:
            stripped, macro_body_symbols = raw, []

        dialect: Literal["smiv2", "smiv1"] = (
            _detect_dialect(stripped, _masked=masked) if self._dialect == "auto" else self._dialect
        )

        def _finish(tree: Tree[Any]) -> MibModule:
            transformer = MibTransformer(dialect=dialect, permissive=permissive, source=stripped)
            module = transformer.transform(tree)
            # Attach the macro-body token harvest (issue #37) — the lint
            # engine counts import-map-restricted tokens as symbol uses.
            module.macro_body_symbols = macro_body_symbols
            module.parser_warnings = list(module.warnings)
            return module

        try:
            lalr_parser = self._get_parser(dialect, earley=False)
            inline_transformer = getattr(getattr(lalr_parser, "options", None), "transformer", None)
            if isinstance(inline_transformer, MibTransformer):
                inline_transformer.reset(permissive=permissive, source=stripped)
            try:
                parsed = lalr_parser.parse(stripped)
            finally:
                if isinstance(inline_transformer, MibTransformer):
                    inline_transformer.reset()
            if isinstance(parsed, MibModule):
                parsed.macro_body_symbols = macro_body_symbols
                parsed.parser_warnings = list(parsed.warnings)
                return parsed
            return _finish(parsed)
        except UnexpectedInput:
            pass
        except ParseError:
            raise
        except VisitError as exc:
            if isinstance(exc.orig_exc, ParseError):
                raise exc.orig_exc from None
            raise ParseError(f"Unexpected error in LALR parse: {exc}") from exc
        except Exception as exc:
            raise ParseError(f"Unexpected error in LALR parse: {exc}") from exc

        logger.debug("LALR parse failed for %s MIB; falling back to Earley parser", dialect)
        try:
            tree = self._get_parser(dialect, earley=True).parse(stripped)
            return _finish(tree)
        except UnexpectedInput:
            raise
        except ParseError:
            raise
        except VisitError as exc:
            if isinstance(exc.orig_exc, ParseError):
                raise exc.orig_exc from None
            raise ParseError(f"Unexpected error in Earley parse: {exc}") from exc
        except Exception as exc:
            raise ParseError(f"Unexpected error in Earley parse: {exc}") from exc

    def parse(self, text: str, *, permissive: bool = False) -> MibModule:
        """Parse raw ASN.1 text. Raises ParseError on invalid input."""
        try:
            return self._try_parse(text, permissive=permissive)
        except UnexpectedInput as first_exc:
            normalized = _normalize_wrapped_comments(text)
            if normalized != text:
                try:
                    return self._try_parse(normalized, permissive=permissive)
                except UnexpectedInput as exc:
                    from trishul_smi.parser.diagnostics import build_parse_error

                    stripped_norm, _ = _strip_macro_bodies(normalized)
                    d: Literal["smiv2", "smiv1"] = (
                        _detect_dialect(stripped_norm) if self._dialect == "auto" else self._dialect
                    )
                    raise build_parse_error(exc, stripped_norm, d) from exc
            from trishul_smi.parser.diagnostics import build_parse_error

            stripped, _ = _strip_macro_bodies(text)
            d = _detect_dialect(stripped) if self._dialect == "auto" else self._dialect
            raise build_parse_error(first_exc, stripped, d) from first_exc

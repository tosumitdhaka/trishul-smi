"""Error-path-only diagnostic enrichment for MIB parse failures (issue #47).

This module is invoked strictly when ``SmiParser.parse()`` catches a terminal
``lark.UnexpectedInput`` (after both LALR and Earley fail). It never runs on
successful parses and adds zero overhead to the happy path.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from lark import UnexpectedCharacters, UnexpectedEOF, UnexpectedInput, UnexpectedToken

from trishul_smi.errors import ParseError
from trishul_smi.validation import HINT_NOT_A_MIB, is_mib_source

# Maximum number of cleaned expected tokens included in ParseError.expected.
_MAX_EXPECTED_TOKENS = 6

# Friendly display names for Lark terminal identifiers.
_TERMINAL_LABELS: dict[str, str] = {
    "LOWER_ID": "lowercase identifier",
    "UPPER_ID": "uppercase identifier",
    "NUMBER": "number",
    "NEG_NUMBER": "negative number",
    "QUOTED_STRING": "quoted string",
    "HEX_STRING": "hex string",
    "BIN_STRING": "binary string",
    "LBRACE": "'{'",
    "RBRACE": "'}'",
    "LPAR": "'('",
    "RPAR": "')'",
    "LSQB": "'['",
    "RSQB": "']'",
    "COMMA": "','",
    "SEMICOLON": "';'",
    "COLON": "':'",
    "OCTET_KW": "'OCTET'",
    "OPAQUE_KW": "'Opaque'",
    "BIT_KW": "'BIT'",
    "RANGE_MIN": "'MIN'",
    "RANGE_MAX": "'MAX'",
    "$END": "end of file",
}

# Identifiers and keywords that introduce a named-number / BITS enumeration list.
_ENUM_KEYWORDS: frozenset[str] = frozenset({"INTEGER", "BITS", "Integer32"})

# Same masking rules as SmiParser._mask_quotes_and_comments: blank out ASN.1
# double-quoted strings and -- comments while preserving length and newlines.
_MASK_QUOTES_COMMENTS_RE = re.compile(r'"(?:[^"]|"")*"?|--[^-\r\n]*(?:-(?!-)[^-\r\n]*)*(?:--)?')
_NON_NEWLINE_RE = re.compile(r"[^\r\n]+")

_IDENT_AT_START_RE = re.compile(r"[A-Za-z](?:[A-Za-z0-9]|-(?!-))*")
_NUMBER_AT_START_RE = re.compile(r"-?[0-9]+")
_TOKEN_RE = re.compile(r"::=|\.\.|[A-Za-z][A-Za-z0-9\-]*|[0-9]+|[{}(),;\[\]]")
_MODULE_BEGIN_RE = re.compile(
    r"(?<![A-Za-z0-9\-])DEFINITIONS(?![A-Za-z0-9\-])\s*::=\s*BEGIN(?![A-Za-z0-9\-])"
)
_UNDERSCORE_MODULE_HEADER_RE = re.compile(
    r"\A\s*[A-Za-z0-9_\-]+\s+DEFINITIONS\s*::=\s*BEGIN(?![A-Za-z0-9\-])"
)
_WORD_BEGIN_RE = re.compile(r"(?<![A-Za-z0-9\-])BEGIN(?![A-Za-z0-9\-])")
_WORD_END_RE = re.compile(r"(?<![A-Za-z0-9\-])END(?![A-Za-z0-9\-])")

HINT_UPPERCASE_NAMED_NUMBER = (
    "Named-number label must start with a lowercase letter (RFC 2578 §7.1.4)."
)
HINT_UNDERSCORE_IDENTIFIER = (
    "Underscores ('_') are not valid in SMI identifiers or labels (RFC 2578 §3.1)."
)
HINT_MISSING_END = "Unexpected end of file — missing closing 'END' for module definition."
HINT_UPPERCASE_DESCRIPTOR = "Object descriptor must start with a lowercase letter (RFC 2578 §3.1)."
HINT_SEQUENCE_TRAILING_COMMA = "Trailing comma in SEQUENCE definition is not valid SMI syntax."


def _mask_quotes_and_comments(text: str) -> str:
    """Blank out string literals and ``--`` comments while preserving length and newlines."""
    if '"' not in text and "--" not in text:
        return text

    def _replace(match: re.Match[str]) -> str:
        token = match.group(0)
        if "\n" not in token and "\r" not in token:
            return " " * len(token)
        return _NON_NEWLINE_RE.sub(lambda m: " " * len(m.group(0)), token)

    return _MASK_QUOTES_COMMENTS_RE.sub(_replace, text)


def _is_eof_error(exc: UnexpectedInput) -> bool:
    """Return True when *exc* represents an unexpected end-of-file."""
    if isinstance(exc, UnexpectedEOF):
        return True
    if isinstance(exc, UnexpectedToken):
        tok = getattr(exc, "token", None)
        if tok is not None and getattr(tok, "type", None) == "$END":
            return True
    return False


def _raw_expected(exc: UnexpectedInput) -> set[str]:
    """Return the raw set of expected/allowed Lark terminal names."""
    raw: Iterable[str] | None = getattr(exc, "expected", None)
    if not raw:
        raw = getattr(exc, "allowed", None)
    if not raw:
        return set()
    return {str(item) for item in raw if item}


def _clean_expected(raw: set[str]) -> tuple[str, ...]:
    """Convert raw Lark terminal names to a bounded, human-readable tuple."""
    cleaned: set[str] = set()
    for name in raw:
        if name.startswith("__ANON_"):
            continue
        if name in _TERMINAL_LABELS:
            cleaned.add(_TERMINAL_LABELS[name])
        elif name.isidentifier() and name.isupper():
            cleaned.add(f"'{name}'")
        else:
            cleaned.add(name)
    return tuple(sorted(cleaned)[:_MAX_EXPECTED_TOKENS])


def _resolve_position(
    exc: UnexpectedInput,
    source: str,
) -> tuple[int | None, int | None, int | None]:
    """Return ``(line, column, pos_in_stream)`` with normalized EOF coordinates."""
    line_raw = getattr(exc, "line", None)
    col_raw = getattr(exc, "column", None)
    pos_raw = getattr(exc, "pos_in_stream", None)

    line = line_raw if isinstance(line_raw, int) and line_raw >= 1 else None
    column = col_raw if isinstance(col_raw, int) and col_raw >= 1 else None
    pos = pos_raw if isinstance(pos_raw, int) and pos_raw >= 0 else None

    if _is_eof_error(exc) or (line is None and source):
        lines = source.split("\n")
        if lines and lines[-1] == "" and len(lines) > 1:
            line = len(lines) - 1
            last_line = lines[-2].rstrip("\r")
            column = len(last_line) + 1
        elif lines:
            line = len(lines)
            last_line = lines[-1].rstrip("\r")
            column = len(last_line) + 1
        pos = len(source)

    return line, column, pos


def _extract_offending_token(
    exc: UnexpectedInput,
    source: str,
    pos: int | None,
) -> str | None:
    """Extract the offending token at the failure position."""
    if _is_eof_error(exc):
        return "<EOF>"

    if isinstance(exc, UnexpectedToken):
        tok = getattr(exc, "token", None)
        if tok is not None:
            val = str(tok)
            if val:
                return val

    if isinstance(exc, UnexpectedCharacters):
        if pos is not None and 0 <= pos < len(source):
            ch = source[pos]
            if ch == "_":
                return "_"
            if ch.isalpha():
                match = _IDENT_AT_START_RE.match(source, pos)
                if match is not None:
                    return match.group(0)
            if ch.isdigit() or (ch == "-" and pos + 1 < len(source) and source[pos + 1].isdigit()):
                match = _NUMBER_AT_START_RE.match(source, pos)
                if match is not None:
                    return match.group(0)
            if source.startswith("::=", pos):
                return "::="
            if source.startswith("..", pos):
                return ".."
            if not ch.isspace():
                return ch
        char = getattr(exc, "char", None)
        if isinstance(char, str) and char:
            return char

    return None


def _build_excerpt(source: str, line: int | None, column: int | None) -> str | None:
    """Build a compact 2–3 line source excerpt with line numbers and a caret."""
    if line is None or line < 1 or not source:
        return None
    lines = source.split("\n")
    if line > len(lines):
        return None

    target_line = lines[line - 1].rstrip("\r")
    gutter_width = len(str(line))

    out: list[str] = []
    if line > 1:
        prev_line = lines[line - 2].rstrip("\r")
        if prev_line.strip():
            out.append(f"{line - 1:>{gutter_width}} | {prev_line}")

    out.append(f"{line:>{gutter_width}} | {target_line}")

    if column is not None and column >= 1:
        caret_index = min(column - 1, len(target_line))
        prefix = target_line[:caret_index]
        padding = "".join("\t" if ch == "\t" else " " for ch in prefix)
        out.append(f"{' ' * gutter_width} | {padding}^")

    return "\n".join(out)


def _find_enclosing_open_brace(masked: str, pos: int) -> int | None:
    """Scan backwards from *pos* on *masked* to find the nearest unmatched ``{``."""
    depth = 0
    idx = min(pos, len(masked)) - 1
    while idx >= 0:
        ch = masked[idx]
        if ch == "}":
            depth += 1
        elif ch == "{":
            if depth == 0:
                return idx
            depth -= 1
        idx -= 1
    return None


def _is_named_number_context(masked: str, pos: int) -> bool:
    """Return True if *pos* sits inside an ``INTEGER { ... }`` or ``BITS { ... }`` block."""
    brace_pos = _find_enclosing_open_brace(masked, pos)
    if brace_pos is None:
        return False

    before = masked[:brace_pos].rstrip()
    if not before:
        return False

    tokens = _TOKEN_RE.findall(before)
    if not tokens:
        return False

    last_tok = tokens[-1]
    if last_tok in _ENUM_KEYWORDS:
        return True
    return len(tokens) >= 2 and tokens[-2] == "BIT" and last_tok == "STRING"


def _followed_by_open_paren(masked: str, pos: int, token: str) -> bool:
    """Return True if *token* at *pos* is immediately followed by ``(`` (named-number shape)."""
    return masked[pos + len(token) :].lstrip().startswith("(")


def _is_ident_char(ch: str) -> bool:
    return ch.isalnum() or ch == "-"


def _is_underscore_in_identifier(masked: str, pos: int) -> bool:
    """Return True if *pos* is an unmasked ``_`` adjacent to an identifier character."""
    if pos < 0 or pos >= len(masked) or masked[pos] != "_":
        return False
    prev_is_ident = pos > 0 and _is_ident_char(masked[pos - 1])
    next_is_ident = pos + 1 < len(masked) and _is_ident_char(masked[pos + 1])
    return prev_is_ident or next_is_ident


def _is_missing_end(masked: str, raw_expected: set[str]) -> bool:
    """Return True when a module opened with ``DEFINITIONS ::= BEGIN`` lacks ``END``."""
    if not _MODULE_BEGIN_RE.search(masked):
        return False
    if raw_expected:
        return "END" in raw_expected
    if masked.count("{") != masked.count("}"):
        return False
    begins = len(_WORD_BEGIN_RE.findall(masked))
    ends = len(_WORD_END_RE.findall(masked))
    return begins > ends


def _classify_hint(
    exc: UnexpectedInput,
    source: str,
    pos: int | None,
    token: str | None,
    raw_expected: set[str],
) -> str | None:
    """Return a high-confidence contextual hint, or ``None`` if uncertain."""
    masked = _mask_quotes_and_comments(source)

    # 1. Missing closing END on EOF.
    if _is_eof_error(exc) and _is_missing_end(masked, raw_expected):
        return HINT_MISSING_END

    # 2. Non-MIB file/input (missing DEFINITIONS ::= BEGIN header).
    #    Let an underscored module name (e.g. MY_MIB DEFINITIONS ::= BEGIN) fall
    #    through to HINT_UNDERSCORE_IDENTIFIER instead of masking it as non-MIB.
    if not is_mib_source(source) and not _UNDERSCORE_MODULE_HEADER_RE.match(
        masked.lstrip("\ufeff")
    ):
        return HINT_NOT_A_MIB

    # 3. Underscore adjacent to an identifier or label.
    if (
        isinstance(exc, UnexpectedCharacters)
        and pos is not None
        and _is_underscore_in_identifier(masked, pos)
    ):
        return HINT_UNDERSCORE_IDENTIFIER

    # 4. Uppercase-initial named-number / BITS label (e.g. MIMOSA-MMP-ALARM-MIB).
    if (
        pos is not None
        and token is not None
        and len(token) > 0
        and "A" <= token[0] <= "Z"
        and (not raw_expected or "LOWER_ID" in raw_expected)
        and _is_named_number_context(masked, pos)
        and _followed_by_open_paren(masked, pos, token)
    ):
        return HINT_UPPERCASE_NAMED_NUMBER

    return None


def build_parse_error(
    exc: UnexpectedInput,
    source: str,
    dialect: str,
) -> ParseError:
    """Build an enriched :class:`ParseError` from a terminal Lark ``UnexpectedInput``."""
    line, column, pos = _resolve_position(exc, source)
    raw_exp = _raw_expected(exc)
    expected = _clean_expected(raw_exp)
    token = _extract_offending_token(exc, source, pos)
    excerpt = _build_excerpt(source, line, column)
    hint = _classify_hint(exc, source, pos, token, raw_exp)

    loc = f"Line {line if line is not None else '?'}, col {column if column is not None else '?'}"
    token_part = f" (token {token!r})" if token is not None else ""
    parts = [f"Failed to parse MIB ({dialect}). {loc}{token_part}."]

    if hint is not None:
        parts.append(f"Hint: {hint}")
    elif expected:
        parts.append(f"Expected: {', '.join(expected)}")

    if excerpt is not None:
        parts.append(excerpt)

    return ParseError(
        "\n".join(parts),
        line=line,
        column=column,
        token=token,
        expected=expected,
        hint=hint,
        excerpt=excerpt,
    )


def build_uppercase_label_error(
    token: str,
    *,
    line: int | None,
    column: int | None,
    source: str,
    dialect: str,
) -> ParseError:
    """Build an enriched :class:`ParseError` for an uppercase-initial enum/BITS label.

    Used by :class:`MibTransformer` in strict mode (``permissive=False``) so
    strict parses continue to emit the exact issue-#47 diagnostic payload
    (line, column, offending token, RFC 2578 §7.1.4 hint, and source excerpt).
    """
    excerpt = _build_excerpt(source, line, column)
    expected = ("lowercase identifier",)
    hint = HINT_UPPERCASE_NAMED_NUMBER

    loc = f"Line {line if line is not None else '?'}, col {column if column is not None else '?'}"
    parts = [
        f"Failed to parse MIB ({dialect}). {loc} (token {token!r}).",
        f"Hint: {hint}",
    ]
    if excerpt is not None:
        parts.append(excerpt)

    return ParseError(
        "\n".join(parts),
        line=line,
        column=column,
        token=token,
        expected=expected,
        hint=hint,
        excerpt=excerpt,
    )


def build_uppercase_descriptor_error(
    token: str,
    *,
    line: int | None,
    column: int | None,
    source: str,
    dialect: str,
) -> ParseError:
    """Build an enriched :class:`ParseError` for an uppercase-initial object descriptor.

    Used by :class:`MibTransformer` in strict mode (``permissive=False``) when an
    ``OBJECT-TYPE``, ``OBJECT IDENTIFIER``, ``OBJECT-IDENTITY``, ``MODULE-IDENTITY``,
    or OID arc reference starts with an uppercase letter.
    """
    excerpt = _build_excerpt(source, line, column)
    expected = ("lowercase identifier",)
    hint = HINT_UPPERCASE_DESCRIPTOR

    loc = f"Line {line if line is not None else '?'}, col {column if column is not None else '?'}"
    parts = [
        f"Failed to parse MIB ({dialect}). {loc} (token {token!r}).",
        f"Hint: {hint}",
    ]
    if excerpt is not None:
        parts.append(excerpt)

    return ParseError(
        "\n".join(parts),
        line=line,
        column=column,
        token=token,
        expected=expected,
        hint=hint,
        excerpt=excerpt,
    )


def build_sequence_trailing_comma_error(
    *,
    line: int | None,
    column: int | None,
    source: str,
    dialect: str,
) -> ParseError:
    """Build an enriched :class:`ParseError` for a trailing comma in a ``SEQUENCE`` block."""
    return build_token_error(
        ",",
        line=line,
        column=column,
        source=source,
        dialect=dialect,
        expected=("'}'",),
        hint=HINT_SEQUENCE_TRAILING_COMMA,
    )


def build_token_error(
    token: str,
    *,
    line: int | None,
    column: int | None,
    source: str,
    dialect: str,
    expected: tuple[str, ...],
    hint: str,
) -> ParseError:
    """Attach source coordinates and an excerpt to a token rejected in strict mode."""
    excerpt = _build_excerpt(source, line, column)

    loc = f"Line {line if line is not None else '?'}, col {column if column is not None else '?'}"
    parts = [
        f"Failed to parse MIB ({dialect}). {loc} (token {token!r}).",
        f"Hint: {hint}",
    ]
    if excerpt is not None:
        parts.append(excerpt)

    return ParseError(
        "\n".join(parts),
        line=line,
        column=column,
        token=token,
        expected=expected,
        hint=hint,
        excerpt=excerpt,
    )

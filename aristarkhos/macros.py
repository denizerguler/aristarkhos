"""Read user macros (\\newcommand, \\DeclareMathOperator, \\def) from the source."""

from __future__ import annotations

import re
from dataclasses import dataclass

NEWCMD_RE = re.compile(
    r"\\(?:re)?newcommand\*?|\\providecommand\*?|\\DeclareRobustCommand\*?"
)
MATHOP_RE = re.compile(r"\\DeclareMathOperator(\*?)\s*")
DEF_RE = re.compile(r"\\def\s*\\([A-Za-z@]+)\s*(?=\{)")
CS_RE = re.compile(r"\\([A-Za-z@]+)")


@dataclass
class Macro:
    name: str
    nargs: int
    body: str
    default: str | None  # optional first argument's default
    offset: int


def read_group(text: str, i: int, open_: str = "{", close: str = "}") -> tuple[str, int]:
    """``text[i]`` is ``open_``; return (inner text, index after the match)."""
    depth = 0
    j = i
    while j < len(text):
        c = text[j]
        if c == "\\":
            j += 2
            continue
        if c == open_:
            depth += 1
        elif c == close:
            depth -= 1
            if depth == 0:
                return text[i + 1:j], j + 1
        j += 1
    return text[i + 1:], len(text)


def _skip_ws(text: str, i: int) -> int:
    while i < len(text) and text[i].isspace():
        i += 1
    return i


def _read_name(text: str, i: int) -> tuple[str | None, int]:
    i = _skip_ws(text, i)
    if i < len(text) and text[i] == "{":
        inner, i = read_group(text, i)
        m = CS_RE.fullmatch(inner.strip())
        return (m.group(1) if m else None), i
    m = CS_RE.match(text, i)
    if m:
        return m.group(1), m.end()
    return None, i


def parse_macros(text: str) -> dict[str, Macro]:
    macros: dict[str, Macro] = {}
    for m in NEWCMD_RE.finditer(text):
        name, i = _read_name(text, m.end())
        if not name:
            continue
        nargs, default = 0, None
        i = _skip_ws(text, i)
        if i < len(text) and text[i] == "[":
            inner, i = read_group(text, i, "[", "]")
            try:
                nargs = int(inner.strip())
            except ValueError:
                continue
            i = _skip_ws(text, i)
            if i < len(text) and text[i] == "[":
                default, i = read_group(text, i, "[", "]")
                i = _skip_ws(text, i)
        if i >= len(text) or text[i] != "{":
            continue
        body, _ = read_group(text, i)
        macros[name] = Macro(name, nargs, body, default, m.start())
    for m in MATHOP_RE.finditer(text):
        name, i = _read_name(text, m.end())
        i = _skip_ws(text, i)
        if not name or i >= len(text) or text[i] != "{":
            continue
        body, _ = read_group(text, i)
        macros[name] = Macro(name, 0, r"\operatorname{" + body + "}", None, m.start())
    for m in DEF_RE.finditer(text):
        body, _ = read_group(text, m.end())
        macros.setdefault(m.group(1), Macro(m.group(1), 0, body, None, m.start()))
    return macros

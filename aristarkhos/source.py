"""Load a LaTeX project into one flat string, keeping file:line origins.

Comments are removed, ``\\input``/``\\include``/``\\subfile`` are spliced in,
and every character offset of the flat text can be mapped back to the file
and line it came from.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass
from pathlib import Path

INPUT_RE = re.compile(r"\\(?:input|include|subfile)\s*\{([^}]+)\}")


def strip_comment(line: str) -> str:
    """Remove a ``%`` comment, keeping escaped ``\\%``."""
    i = 0
    while True:
        j = line.find("%", i)
        if j < 0:
            return line
        k, n = j - 1, 0
        while k >= 0 and line[k] == "\\":
            n += 1
            k -= 1
        if n % 2 == 0:
            return line[:j]
        i = j + 1


@dataclass
class Source:
    root: Path
    main: str
    text: str
    starts: list[int]
    origins: list[tuple[str, int]]
    body_start: int
    body_end: int

    def loc(self, offset: int) -> tuple[str, int]:
        idx = max(bisect_right(self.starts, offset) - 1, 0)
        return self.origins[idx]

    def where(self, offset: int) -> str:
        f, line = self.loc(offset)
        return f"{f}:{line}"

    def line_no(self, offset: int) -> int:
        """Line index in the flattened text (monotone across files)."""
        return max(bisect_right(self.starts, offset) - 1, 0)


def load(path: str | Path) -> Source:
    path = Path(path).resolve()
    root = path.parent
    pieces: list[tuple[str, int, str]] = []
    _read(path, root, pieces, set())
    starts: list[int] = []
    origins: list[tuple[str, int]] = []
    parts: list[str] = []
    pos = 0
    for f, n, t in pieces:
        starts.append(pos)
        origins.append((f, n))
        parts.append(t)
        pos += len(t) + 1
    text = "\n".join(parts)
    m = re.search(r"\\begin\s*\{document\}", text)
    body_start = m.end() if m else 0
    m = re.search(r"\\end\s*\{document\}", text)
    body_end = m.start() if m else len(text)
    return Source(root, path.name, text, starts, origins, body_start, body_end)


def _resolve(name: str, here: Path, root: Path) -> Path | None:
    for base in (root, here):
        p = base / name
        candidates = [p] if p.suffix else [p.with_suffix(".tex"), p]
        for c in candidates:
            if c.is_file():
                return c.resolve()
    return None


def _read(path: Path, root: Path, out: list, seen: set) -> None:
    if path in seen:
        return
    seen.add(path)
    try:
        rel = str(path.relative_to(root))
    except ValueError:
        rel = str(path)
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return
    for n, raw in enumerate(lines, 1):
        line = strip_comment(raw)
        pos = 0
        for m in INPUT_RE.finditer(line):
            out.append((rel, n, line[pos:m.start()]))
            sub = _resolve(m.group(1).strip(), path.parent, root)
            if sub is not None:
                _read(sub, root, out, seen)
            pos = m.end()
        out.append((rel, n, line[pos:]))

"""Build the symbol table: where each symbol is used, defined and listed."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from .macros import Macro, parse_macros
from .mathscan import Occ, Region, expand, find_regions, parse_region, tokenize
from .source import Source

# Text right before a math region that introduces the symbols in it.
BEFORE_DEF = re.compile(
    r"(?:\blet|\bwhere|\bdenoted?(?:\s+by)?|\bdenotes|\bwe\s+(?:write|denote|call|define|use|set)"
    r"|\bdefine|\bset|\bthroughout,?|\bwrite|\bcalled|\bnamely|\bi\.e\.,?|\bwith|\bfor\s+some|\bfix"
    r"|\bletters?|\bsymbols?)"
    r"\s+(?:(?:an?|the|its|their|our)\s+)?(?:[a-z][a-z-]*\s+){0,3}$"
)
# Text right after a math region that says what the symbols are.
AFTER_DEF = re.compile(
    r"^\s*,?\s*(?:denotes?|stands?\s+for|is\s+(?:called|defined|the|a|an|given)"
    r"|are\s+(?:called|defined|the|given)|be\s+(?:the|a|an)|:=|\\coloneqq)\b"
)
# "a Drinfel'd double $D$": an indefinite noun phrase introduces the symbol.
INDEF_RE = re.compile(r"\b(?:an?|some|any|each|every)\s+(?:[a-z][a-z'-]*,?\s+){0,5}$")
# "the anchor $\rho$": a definite noun phrase names it (weaker).
THE_RE = re.compile(r"\b(?:the|its|their|this|these)\s+(?:[a-z][a-z'-]*,?\s+){1,3}$")
LABEL_AFTER = re.compile(r"^-[A-Za-z]")  # $G$-algebroid, $\sigma$-model
WEAK = {"mention", "typed", "equation", "components"}
DEF_ENVS = re.compile(r"\\begin\s*\{(definition|defn|notation|Definition|Notation)\*?\}")
HEADING_RE = re.compile(r"\\(chapter|section|subsection)\*?\s*(?:\[[^\]]*\])?\s*\{")
GLOSSARY_TITLE = re.compile(
    r"glossary|nomenclature|list\s+of\s+(?:symbols|notation)|table\s+of\s+notation"
    r"|^\s*notation\s*$|^\s*symbols\s*$|index\s+of\s+(?:symbols|notation)",
    re.I,
)
INTRO_TITLE = re.compile(r"^\s*(introduction|overview|summary\s+of\s+results|motivation)\b", re.I)
SENTENCE_SPLIT = re.compile(r"(?<=[.;!?])\s+|\n\s*\n")


@dataclass
class Def:
    pos: int
    snippet: str
    how: str  # text, :=, env, components, apposition (strong); mention, typed, equation (weak)
    display: str = ""

    @property
    def strong(self) -> bool:
        return self.how not in WEAK


@dataclass
class SymbolInfo:
    key: str
    kind: str
    uses: list[Occ] = field(default_factory=list)
    defs: list[Def] = field(default_factory=list)
    glossary: list[int] = field(default_factory=list)
    variants: Counter = field(default_factory=Counter)

    @property
    def first_use(self) -> int | None:
        return self.uses[0].pos if self.uses else None


@dataclass
class Analysis:
    src: Source
    macros: dict[str, Macro]
    regions: list[Region]
    occs: list[Occ]
    symbols: dict[str, SymbolInfo]
    headings: list[tuple[int, str, str]]  # (offset, level, title)
    glossary_span: tuple[int, int] | None
    intro_spans: list[tuple[int, int]]


def _clean(s: str) -> str:
    s = s.replace("~", " ")
    s = re.sub(r"\\(?:emph|textit|textbf|textsf)\s*\{", "", s)
    s = re.sub(r"[{}]", "", s)
    return re.sub(r"\s+", " ", s).lower()


def _headings(text: str, lo: int, hi: int) -> list[tuple[int, str, str]]:
    from .macros import read_group

    out = []
    for m in HEADING_RE.finditer(text, lo, hi):
        title, _ = read_group(text, m.end() - 1)
        title = re.sub(r"\\texorpdfstring\{([^}]*)\}\{[^}]*\}", r"\1", title)
        out.append((m.start(), m.group(1), title))
    return out


def _span_of(headings, idx, hi):
    off, level, _ = headings[idx]
    rank = {"chapter": 0, "section": 1, "subsection": 2}
    for off2, level2, _ in headings[idx + 1:]:
        if rank[level2] <= rank[level]:
            return off, off2
    return off, hi


def _sentence_around(text: str, r: Region, prev_end: int) -> tuple[str, str, str]:
    lo = max(prev_end, r.outer_start - 240)
    before = SENTENCE_SPLIT.split(text[lo:r.outer_start])[-1]
    after_raw = text[r.outer_end:r.outer_end + 240]
    after = SENTENCE_SPLIT.split(after_raw)[0]
    return before, text[r.outer_start:r.outer_end], after


def _snippet(before: str, math: str, after: str, limit: int = 160) -> str:
    s = re.sub(r"\s+", " ", (before + math + after)).strip()
    if len(s) > limit:
        s = s[: limit - 1] + "…"
    return s


def _in_first_column(text: str, r: Region, span: tuple[int, int]) -> bool:
    lo = span[0]
    seg = text[lo:r.outer_start]
    row_start = max(seg.rfind("\\\\"), seg.rfind("\\midrule"), seg.rfind("\\endhead"),
                    seg.rfind("\\toprule"), seg.rfind("\\hline"), seg.rfind("\\endfirsthead"))
    if row_start < 0:
        return False
    return "&" not in seg[row_start:]


def _lhs_heads(text: str, r: Region, occs: list[Occ], rel_pos: int | None) -> set[int]:
    """Indices of occurrences that stand alone in a comma-separated head.

    ``$\\rho,\\rho_A,\\rho_Z$`` and ``$E_p=TM\\oplus\\dots$`` have heads (all three
    rhos; ``E_p``); ``$\\Lambda^5T^*M$`` and ``$TM\\oplus T^*M$`` have none, because
    their pieces are expressions built from several symbols.
    """
    end = rel_pos if rel_pos is not None else r.end
    seg = text[r.start:end]
    pieces: list[tuple[int, int]] = []
    depth, last = 0, 0
    for k, ch in enumerate(seg):
        if ch in "{([":
            depth += 1
        elif ch in "})]":
            depth -= 1
        elif depth <= 0 and (ch == "," or (ch == "+" and rel_pos is None)):
            pieces.append((last, k))
            last = k + 1
    pieces.append((last, len(seg)))
    heads: set[int] = set()
    for a, b in pieces:
        lo, hi = r.start + a, r.start + b
        inside = [n for n, o in enumerate(occs) if lo <= o.pos < hi]
        if len(inside) == 1 and occs[inside[0]].kind == "symbol":
            piece = seg[a:b]
            if not any(op in piece for op in ("\\oplus", "\\otimes", "\\times", "\\circ", "(")):
                heads.add(inside[0])
    return heads


def _split_depth0(seg: str, seps: str) -> list[tuple[int, int]]:
    pieces, depth, last = [], 0, 0
    for k, ch in enumerate(seg):
        if ch in "{([":
            depth += 1
        elif ch in "})]":
            depth -= 1
        elif depth <= 0 and ch in seps:
            pieces.append((last, k))
            last = k + 1
    pieces.append((last, len(seg)))
    return pieces


def _components(text: str, r: Region, occs: list[Occ], rel_pos: int | None) -> set[int]:
    """``$v=V+\\tau_1+\\tau_3$``: the summands of a split section are introduced."""
    if rel_pos is None or text[rel_pos] != "=":
        return set()
    lhs = [n for n, o in enumerate(occs) if o.pos < rel_pos]
    if len(lhs) != 1:
        return set()
    seg = text[rel_pos + 1:r.end]
    nxt = re.search(r"=|,|\\(?:qquad|quad|in|to)\b", seg)
    if nxt:
        seg = seg[:nxt.start()]
    seg = seg.replace("\\oplus", "+     ")  # same length, so offsets survive
    pieces = _split_depth0(seg, "+")
    if len(pieces) < 2:
        return set()
    found: set[int] = set()
    base = rel_pos + 1
    for a, b in pieces:
        inside = [n for n, o in enumerate(occs) if base + a <= o.pos < base + b]
        if len(inside) != 1 or occs[inside[0]].kind != "symbol":
            return set()
        found.add(inside[0])
    return found


SEGMENT_RE = re.compile(r"\\\\|\\qquad|\\quad|&")


def _equation_heads(text: str, r: Region, occs: list[Occ]) -> set[int]:
    """In a display, ``X=...`` with a lone symbol X on the left, per equation."""
    found: set[int] = set()
    body = text[r.start:r.end]
    bounds = [0] + [m.end() for m in SEGMENT_RE.finditer(body)] + [len(body)]
    for a, b in zip(bounds, bounds[1:]):
        seg = body[a:b]
        m = re.search(r"(?<![:<>!])=|\\colon|:(?!=)", seg)
        if not m:
            continue
        lo, hi = r.start + a, r.start + a + m.start()
        inside = [n for n, o in enumerate(occs) if lo <= o.pos < hi]
        lhs = seg[:m.start()].strip().rstrip(":")
        if len(inside) == 1 and occs[inside[0]].kind == "symbol" and "(" not in lhs:
            found.add(inside[0])
    return found


def analyze(src: Source) -> Analysis:
    text = src.text
    macros = parse_macros(text)
    lo, hi = src.body_start, src.body_end
    regions = find_regions(text, lo, hi)
    headings = _headings(text, lo, hi)

    glossary_span = None
    intro_spans: list[tuple[int, int]] = []
    for idx, (_, level, title) in enumerate(headings):
        if glossary_span is None and GLOSSARY_TITLE.search(title):
            glossary_span = _span_of(headings, idx, hi)
        if INTRO_TITLE.search(title):
            intro_spans.append(_span_of(headings, idx, hi))
    m = re.search(r"\\begin\s*\{abstract\}", text[lo:hi])
    if m:
        e = text.find("\\end{abstract}", lo + m.end())
        if e > 0:
            intro_spans.append((lo + m.start(), e))

    def_env_spans = []
    for m in DEF_ENVS.finditer(text, lo, hi):
        e = re.compile(r"\\end\s*\{" + re.escape(m.group(1)) + r"\*?\}").search(text, m.end(), hi)
        if e:
            def_env_spans.append((m.start(), e.end()))

    symbols: dict[str, SymbolInfo] = {}
    all_occs: list[Occ] = []
    prev_end = lo
    prev_mode: str | None = None
    for ri, r in enumerate(regions):
        toks = expand(tokenize(text[r.start:r.end], r.start), macros)
        occs, rel_pos = parse_region(toks)
        before, math, after = _sentence_around(text, r, prev_end)
        prev_region_end = prev_end
        prev_end = r.outer_end
        in_gloss = glossary_span is not None and glossary_span[0] <= r.outer_start < glossary_span[1]
        gloss_entry = in_gloss and _in_first_column(text, r, glossary_span)
        if in_gloss and not gloss_entry:
            continue  # explanations inside the glossary are not uses
        if LABEL_AFTER.match(text[r.outer_end:r.outer_end + 2]):
            continue  # a name such as "$G$-algebroid", not a use of G
        cb = _clean(before).strip()
        opens_clause = len(cb.split()) <= 3
        textual = bool(BEFORE_DEF.search(cb + " ")
                       or (opens_clause and AFTER_DEF.match(_clean(after))))
        rel = text[rel_pos:rel_pos + 7] if rel_pos is not None else ""
        if textual:
            mode = "text"
        elif INDEF_RE.search(cb + " "):
            mode = "apposition"
        elif THE_RE.search(cb + " "):
            mode = "mention"
        elif rel.startswith(("\\in", "\\colon", ":")) and not rel.startswith("\\int"):
            mode = "typed"
        elif prev_mode and (cb in ("", ",", "and", ", and", "or", "resp.")
                            or (cb.startswith((",", "and ")) and len(cb.split()) <= 4)) \
                and r.outer_start - prev_region_end <= 40:
            mode = prev_mode  # "$X$, $Y$ and $Z$": a list continues its introduction
        else:
            mode = None
        prev_mode = mode
        in_env = any(a <= r.outer_start < b for a, b in def_env_spans)
        snippet = None
        heads = _lhs_heads(text, r, occs, rel_pos) if mode else set()
        comps = _components(text, r, occs, rel_pos)
        eqs = _equation_heads(text, r, occs) if r.display else set()
        for n_o, o in enumerate(occs):
            o.region = ri
            all_occs.append(o)
            info = symbols.get(o.key)
            if info is None:
                info = symbols[o.key] = SymbolInfo(o.key, o.kind)
            if gloss_entry:
                info.glossary.append(o.pos)
                continue
            info.uses.append(o)
            info.variants[o.display] += 1
            how = None
            if o.math_def:
                how = ":="
            elif n_o in heads:
                how = mode
            elif n_o in comps:
                # "A decomposition $E=A\\oplus Z$": the summands are introduced too
                how = mode if mode in ("text", "apposition") else "components"
            elif n_o in eqs:
                how = "equation"
            elif in_env:
                how = "env"
            if how:
                if snippet is None:
                    snippet = _snippet(before, math, after)
                if not any(d.pos == r.outer_start and d.display == o.display for d in info.defs):
                    info.defs.append(Def(r.outer_start, snippet, how, o.display))
    return Analysis(src, macros, regions, all_occs, symbols, headings, glossary_span, intro_spans)

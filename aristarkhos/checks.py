"""The obelos checks. Each check yields Obelos records; nothing here prints."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field

from .analyze import Analysis, SymbolInfo


@dataclass
class Obelos:
    code: str
    severity: str  # "warn" or "info"
    key: str
    pos: int
    message: str
    related: list[tuple[int, str]] = field(default_factory=list)  # (offset, note)
    verdict: str | None = None  # "keep" / "drop" from the judge, None if not judged
    judge_reason: str = ""


# Standard notation that needs no introduction in a geometry paper.
STANDARD = {
    "T", "\\Lambda", "\\mathbb{R}", "\\mathbb{C}", "\\mathbb{Z}", "\\mathbb{N}",
    "\\mathbb{Q}", "\\partial", "\\Gamma", "\\Omega", "\\mathbb{R}^+",
}


@dataclass
class Config:
    min_uses: int = 3
    check_lowercase: bool = False
    ignore: set[str] = field(default_factory=lambda: set(STANDARD))
    near_lines: int = 20        # used-before-defined: ignore smaller gaps
    redefine_lines: int = 40    # multiply-defined: ignore definitions closer than this
    glossary_min_uses: int = 15
    only: set[str] | None = None


CODES = {
    "undefined": "used repeatedly, never introduced",
    "used-before-defined": "first used well before it is introduced",
    "multiply-defined": "introduced in several places; check that the meaning is the same",
    "glossary-unused": "listed in the glossary, never used in the text",
    "glossary-missing": "used often, missing from the glossary",
    "spelling-drift": "one symbol written in more than one way",
}



def _tex(key: str) -> str:
    return "\\operatorname{" + key[3:] + "}" if key.startswith("op:") else key


def _ignored(info: SymbolInfo, cfg: Config) -> bool:
    k = info.key
    if k in cfg.ignore:
        return True
    if info.kind == "operator":
        return True
    if not cfg.check_lowercase and len(k) == 1 and k.islower():
        return True
    return False


def _lines_between(a: Analysis, p: int, q: int) -> int:
    return abs(a.src.line_no(q) - a.src.line_no(p))


def _in_intro(a: Analysis, pos: int) -> bool:
    return any(lo <= pos < hi for lo, hi in a.intro_spans)


def run_checks(a: Analysis, cfg: Config) -> list[Obelos]:
    out: list[Obelos] = []

    def want(code: str) -> bool:
        return cfg.only is None or code in cfg.only

    has_glossary = a.glossary_span is not None

    for info in a.symbols.values():
        if _ignored(info, cfg):
            continue
        n = len(info.uses)
        shown = info.variants.most_common(1)[0][0] if info.variants else info.key

        if want("undefined") and n >= cfg.min_uses and not info.defs and not info.glossary:
            out.append(Obelos(
                "undefined", "warn", info.key, info.uses[0].pos,
                f"${info.key}$ is used {n} times (e.g. ${shown}$) but never introduced; first use here",
            ))

        if want("used-before-defined") and info.defs and info.uses:
            body_uses = [u for u in info.uses if not _in_intro(a, u.pos)]
            if body_uses:
                u0 = body_uses[0]
                relevant = [d for d in info.defs
                            if d.strong and d.display in (u0.display, info.key)]
                if relevant:
                    d0 = relevant[0]
                    if u0.pos < d0.pos and _lines_between(a, u0.pos, d0.pos) >= cfg.near_lines:
                        out.append(Obelos(
                            "used-before-defined", "warn", info.key, u0.pos,
                            f"${u0.display}$ is used here but introduced only at {a.src.where(d0.pos)}",
                            [(d0.pos, d0.snippet)],
                        ))

        if want("multiply-defined") and len(info.defs) >= 2:
            by_disp: dict[str, list] = defaultdict(list)
            for d in info.defs:
                if d.strong and not _in_intro(a, d.pos):
                    by_disp[d.display].append(d)
            for disp, defs in by_disp.items():
                sites = []
                for d in defs:
                    if all(_lines_between(a, d.pos, s.pos) >= cfg.redefine_lines for s in sites):
                        sites.append(d)
                if len(sites) >= 2:
                    out.append(Obelos(
                        "multiply-defined", "info", info.key, sites[0].pos,
                        f"${disp}$ is introduced in {len(sites)} places; same meaning everywhere?",
                        [(d.pos, d.snippet) for d in sites],
                    ))

        if want("glossary-unused") and info.glossary and not info.uses:
            out.append(Obelos(
                "glossary-unused", "info", info.key, info.glossary[0],
                f"${info.key}$ is in the glossary but never used in the text",
            ))

    if want("glossary-missing") and has_glossary:
        missing = [
            s for s in a.symbols.values()
            if not _ignored(s, cfg) and not s.glossary and any(d.strong for d in s.defs)
            and len(s.uses) >= cfg.glossary_min_uses
        ]
        if missing:
            missing.sort(key=lambda s: -len(s.uses))
            head = ", ".join(f"${s.key}$ ({len(s.uses)})" for s in missing[:12])
            more = f" and {len(missing) - 12} more" if len(missing) > 12 else ""
            out.append(Obelos(
                "glossary-missing", "info", "", a.glossary_span[0],
                f"{len(missing)} symbols introduced in the text and used ≥{cfg.glossary_min_uses}× "
                f"are not in the glossary: {head}{more}",
                [(d.pos, f"${s.key}$: {d.snippet}") for s in missing
                 for d in [next(d for d in s.defs if d.strong)]],
            ))

    if want("spelling-drift"):
        out.extend(_drift(a, cfg))

    out.sort(key=lambda o: (o.pos, o.code))
    return out


def _single_symbol_macro(mac) -> bool:
    """True for \\newcommand{\\g}{\\mathfrak g}: no arguments, and the body is one symbol."""
    from .mathscan import SKIP_ARGS, parse_symbols, tokenize

    if mac.nargs:
        return False
    toks = tokenize(mac.body)
    if any(t.kind == "cs" and t.val in SKIP_ARGS for t in toks):
        return False  # \\textit{\\tiny E}, \\text{...}
    occs = parse_symbols(toks)
    if len(occs) != 1 or (occs[0].kind == "symbol" and occs[0].display != occs[0].key):
        return False
    return True


def _drift(a: Analysis, cfg: Config) -> list[Obelos]:
    out: list[Obelos] = []
    syms = a.symbols

    def used(k: str) -> int:
        return len(syms[k].uses) if k in syms else 0

    # accent spellings of one symbol: \tilde X vs \widetilde X
    fam: dict[str, set[str]] = defaultdict(set)
    for info in syms.values():
        for u in info.uses[:1]:
            fam[u.family].add(info.key)
    for f, keys in fam.items():
        if len(keys) > 1 and not keys & cfg.ignore:
            ks = sorted(keys)
            first = min(syms[k].uses[0].pos for k in ks)
            out.append(Obelos(
                "spelling-drift", "info", f, first,
                "one symbol, several spellings: " + ", ".join(f"${k}$ ({used(k)}×)" for k in ks),
                [(syms[k].uses[0].pos, k) for k in ks],
            ))

    # one operator written with different commands: \mathrm{pr} vs \operatorname{pr}
    for info in syms.values():
        if info.kind != "operator" or info.key in cfg.ignore:
            continue
        cmds = Counter()
        firsts: dict[str, int] = {}
        for u in info.uses:
            c = u.display.split("{", 1)[0]
            cmds[c] += 1
            firsts.setdefault(c, u.pos)
        if len(cmds) > 1:
            out.append(Obelos(
                "spelling-drift", "info", info.key, min(firsts.values()),
                f"operator {info.key[3:]} written as "
                + ", ".join(f"{c}{{…}} ({n}×)" for c, n in cmds.most_common()),
                [(p, c) for c, p in firsts.items()],
            ))

    # a macro exists for a symbol, but the symbol is also typed out by hand
    for name, mac in a.macros.items():
        if not _single_symbol_macro(mac):
            continue  # \\genpair{#1}{#2}=\\eta(#1,#2) or a text label: not one symbol
        hits = [o for o in a.occs if o.via == name]
        if not hits:
            continue
        keys = {o.key for o in hits}
        if len(keys) != 1:
            continue
        key = next(iter(keys))
        if key in cfg.ignore or key not in syms:
            continue
        raw = [u for u in syms[key].uses if u.via is None]
        if raw:
            out.append(Obelos(
                "spelling-drift", "info", key, raw[0].pos,
                f"\\{name} is a macro for ${_tex(key)}$ ({len(hits)}×), "
                f"but ${_tex(key)}$ is also typed out by hand ({len(raw)}×)",
            ))
    return out

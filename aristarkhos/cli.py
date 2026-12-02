"""Command line: ``aristarkhos paper.tex``."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from . import __version__
from .analyze import analyze
from .checks import CODES, Config, run_checks
from .judge import JUDGED, Judge, JudgeError
from .report import as_gcc, as_html, as_json, glossary, isatty, terminal
from .source import load

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    tomllib = None


def _load_config(root: Path, cfg: Config) -> None:
    path = root / ".aristarkhos.toml"
    if not path.is_file() or tomllib is None:
        return
    data = tomllib.loads(path.read_text(encoding="utf-8")).get("aristarkhos", {})
    cfg.ignore |= set(data.get("ignore", []))
    for k in ("min_uses", "near_lines", "redefine_lines", "glossary_min_uses"):
        if k in data:
            setattr(cfg, k, int(data[k]))
    if "check_lowercase" in data:
        cfg.check_lowercase = bool(data["check_lowercase"])


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="aristarkhos",
        description="Mark notation problems in a LaTeX paper, the way Aristarchus "
                    "marked doubtful lines of Homer with an obelus (÷).",
    )
    p.add_argument("file", help="main .tex file (\\input/\\include are followed)")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("--glossary", choices=["md", "tex"], help="print a notation table instead of obeloi")
    p.add_argument("--only", help="comma-separated checks: " + ", ".join(CODES))
    p.add_argument("--ignore", action="append", default=[], metavar="SYMBOL",
                   help="symbol to skip, e.g. --ignore '\\mathbb{R}' (repeatable)")
    p.add_argument("--min-uses", type=int, help="uses before an undefined symbol is reported (default 3)")
    p.add_argument("--lowercase", action="store_true", help="also check single lowercase letters")
    p.add_argument("--limit", type=int, default=60, help="obeloi to print, 0 for all (default 60)")
    p.add_argument("--judge", choices=["anthropic", "claude"],
                   help="have a language model review the undefined / used-before-defined / "
                        "multiply-defined candidates: 'anthropic' (API, pip install anthropic) "
                        "or 'claude' (the Claude Code command)")
    p.add_argument("--judge-model", help="model for the judge (default claude-opus-5-5)")
    p.add_argument("--candidates", action="store_true",
                   help="without --judge: show the unreviewed candidates too; with --judge: also show "
                        "what the judge kept that is not an overload (less reliable)")
    p.add_argument("--show-dropped", action="store_true",
                   help="with --judge: also show the candidates the judge dropped")
    p.add_argument("--html", metavar="FILE", help="also write a report page with the symbol table to FILE")
    p.add_argument("--gcc", action="store_true",
                   help="print file:line:col: warning: … lines, for editors (VS Code, Vim, Emacs) and CI")
    p.add_argument("--pinpoints", action="store_true",
                   help="check that cited theorem/equation/section numbers exist in the cited "
                        "paper on arXiv (needs the network; cached in ~/.cache/aristarkhos)")
    p.add_argument("-v", "--verbose", action="store_true", help="show related places for every obelos")
    p.add_argument("--color", choices=["auto", "always", "never"], default="auto")
    p.add_argument("--version", action="version", version=f"aristarkhos {__version__}")
    args = p.parse_args(argv)

    path = Path(args.file)
    if not path.is_file():
        p.error(f"no such file: {path}")
    src = load(path)
    cfg = Config()
    _load_config(src.root, cfg)
    cfg.ignore |= set(args.ignore)
    if args.min_uses is not None:
        cfg.min_uses = args.min_uses
    if args.lowercase:
        cfg.check_lowercase = True
    if args.only:
        cfg.only = {c.strip() for c in args.only.split(",")}
        unknown = cfg.only - set(CODES)
        if unknown:
            p.error("unknown check(s): " + ", ".join(sorted(unknown)))

    a = analyze(src)
    if args.glossary:
        print(glossary(a, args.glossary, cfg.min_uses, cfg.ignore))
        return 0
    obeloi = run_checks(a, cfg)
    footer: list[str] = []
    candidates = [o for o in obeloi if o.code in JUDGED]
    if args.judge:
        try:
            judge = Judge(args.judge, args.judge_model, src.root / ".aristarkhos-cache.json")
            verdicts = judge.review(a, obeloi)
        except JudgeError as e:
            print(f"aristarkhos: judge: {e}", file=sys.stderr)
            return 2
        for i, v in verdicts.items():
            o = obeloi[i]
            o.verdict = "keep" if v.keep else "drop"
            o.judge_reason = v.reason
            if v.keep and v.reason.lower().startswith("overload:"):
                # the judge found one symbol standing for different objects: report
                # that as its own kind of obelos, whatever the parser first suspected
                o.code = "overload"
                o.message = f"${o.key}$ stands for different objects in this paper"
                o.severity = "warn"
                o.judge_reason = v.reason.split(":", 1)[1].strip()
        # one overload per symbol: the parser may flag the same symbol at several
        # places, and the judge then finds the same clash each time
        first: dict[str, object] = {}
        for o in obeloi:
            if o.code != "overload":
                continue
            if o.key not in first:
                first[o.key] = o
            else:
                f = first[o.key]
                f.related.append((o.pos, "also flagged here: " + o.judge_reason))
                o.verdict = "merged"
        obeloi = [o for o in obeloi if o.verdict != "merged"]
        dropped = [o for o in candidates if o.verdict not in ("keep", "merged")]
        n_over = sum(o.code == "overload" for o in candidates)
        # in the held-out test only overloads were reliable among the judged codes
        # (17/20 vs 1/5): the judge's other keeps are shown only on request
        weak = [o for o in obeloi if o.verdict == "keep" and o.code in JUDGED]
        if not args.show_dropped:
            obeloi = [o for o in obeloi if o.verdict != "drop"]
        if not (args.candidates or args.show_dropped or args.json):
            obeloi = [o for o in obeloi if o not in weak]
        footer.append(f"\njudge ({judge.model}, {args.judge}): kept {len(candidates) - len(dropped)} "
                      f"of {len(candidates)} candidates ({n_over} overloads, {len(first)} symbols)"
                      + ("" if args.show_dropped else " (--show-dropped to see the rest)")
                      + f"; {judge.calls} new calls"
                      + (f"\n+ {len(weak)} other kept candidates (less reliable): --candidates to see them"
                         if weak and not (args.candidates or args.show_dropped or args.json) else ""))
    elif not args.candidates and not args.json:
        obeloi = [o for o in obeloi if o.code not in JUDGED]
        if candidates:
            footer.append(f"\n+ {len(candidates)} candidates (undefined, used-before-defined, "
                          "multiply-defined) need review: run with --judge, or --candidates to see them")
    if args.pinpoints:
        from .pinpoint import run as run_pinpoints
        print("aristarkhos: checking pinpoint citations on arXiv (cached after the first run)…", file=sys.stderr)
        rep = run_pinpoints(src)
        obeloi += rep.obeloi
        footer.append(f"\npinpoints: {rep.checked} checked, {len(rep.obeloi)} not found; "
                      f"{len(rep.unchecked)} cited works could not be read"
                      + (": " + ", ".join(f"{k} ({w})" for k, w in list(rep.unchecked.items())[:6])
                         + (" …" if len(rep.unchecked) > 6 else "") if rep.unchecked else "")
                      + f"; {rep.requests} requests to arXiv")
    if args.html:
        Path(args.html).write_text(as_html(a, obeloi, footer), encoding="utf-8")
        print(f"aristarkhos: report written to {args.html}", file=sys.stderr)
    if args.gcc:
        print(as_gcc(a, obeloi))
    elif args.json:
        print(as_json(a, obeloi))
    else:
        color = args.color == "always" or (args.color == "auto" and isatty() and not os.environ.get("NO_COLOR"))
        print(terminal(a, obeloi, color, None if args.limit == 0 else args.limit, args.verbose, footer))
    return 1 if any(o.severity == "warn" for o in obeloi) else 0


if __name__ == "__main__":
    sys.exit(main())

"""Development check of the judge against the labels we already have.

usage: python3 eval/dev_judge.py SCRATCH [--backend claude] [--model M]

For every labelled candidate (undefined / used-before-defined / multiply-defined)
in the eval-src (v0.1 run) and eval2-src (v0.2 run) folders under SCRATCH, the
current code re-finds the candidate in the paper, the current judge reviews it,
and the verdict is compared with the label. This is a development set: the
judge prompt is tuned on it, so its numbers are optimistic. The headline number
must come from papers no one has looked at.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from aristarkhos.analyze import analyze  # noqa: E402
from aristarkhos.checks import Config, run_checks  # noqa: E402
from aristarkhos.judge import JUDGED, Judge  # noqa: E402
from aristarkhos.source import load  # noqa: E402

PAPERS = {
    "eval-src": {
        "2610.19170": "homCourRed.tex", "2610.01292": "Lie2oidGravity.tex",
        "2511.04743": "MAIN.tex", "2611.16309": "GenKosmann_manuscript.tex",
    },
    "eval2-src": {
        "2609.35640": "main.tex", "2611.18160": "main_13Nov26,Arxiv1_.tex",
        "2608.22455": "main.tex", "2611.14172": "CBwc.tex",
    },
}


def labelled(folder: Path, pid: str) -> dict[tuple, tuple[str, str]]:
    """(code, symbol, where) -> (label, labeller's reason)."""
    out = json.loads((folder / pid / "out.json").read_text())
    by_n = {o["n"]: o for o in out["obeloi"]}
    smap_path = folder / pid / "out.sheetmap.json"
    smap = json.loads(smap_path.read_text()) if smap_path.exists() else None
    res = {}
    for r in json.loads((folder / "labels" / f"{pid}.json").read_text()):
        n = smap[str(r["item"])]["n"] if smap else r["item"]
        o = by_n.get(n)
        if o is None or o["code"] not in JUDGED or r["label"] == "unsure":
            continue
        res[(o["code"], o["symbol"], o["where"])] = (r["label"], r["reason"])
    return res


def main() -> None:
    scratch = Path(sys.argv[1])
    backend = sys.argv[sys.argv.index("--backend") + 1] if "--backend" in sys.argv else "claude"
    model = sys.argv[sys.argv.index("--model") + 1] if "--model" in sys.argv else None
    tp = fp = tn = fn = 0
    missing = 0
    misses, false_keeps = [], []
    for sub, papers in PAPERS.items():
        folder = scratch / sub
        for pid, main_tex in papers.items():
            labels = labelled(folder, pid)
            a = analyze(load(folder / pid / main_tex))
            obs = run_checks(a, Config())
            target = []
            for o in obs:
                k = (o.code, o.key, a.src.where(o.pos))
                if o.code in JUDGED and k in labels:
                    target.append((o, labels[k]))
            missing += len(labels) - len(target)
            judge = Judge(backend, model, scratch / "dev-judge-cache.json")
            verdicts = judge.review(a, [o for o, _ in target])
            for i, (o, (lab, why)) in enumerate(target):
                v = verdicts.get(i)
                if v is None:
                    continue
                if v.keep and lab == "real":
                    tp += 1
                elif v.keep:
                    fp += 1
                    false_keeps.append(f"{pid} {a.src.where(o.pos)} [{o.code}] {o.key}: judge: {v.reason}")
                elif lab == "real":
                    fn += 1
                    misses.append(f"{pid} {a.src.where(o.pos)} [{o.code}] {o.key}: label: {why}")
                else:
                    tn += 1
            print(f"{pid}: {len(target)} labelled candidates judged", file=sys.stderr)
    print(f"labelled candidates not found by the current code: {missing}")
    print(f"judge keep & real {tp} | keep & false {fp} | drop & real {fn} | drop & false {tn}")
    if tp + fp:
        print(f"precision of kept: {tp / (tp + fp):.0%}")
    if tp + fn:
        print(f"recall of real:    {tp / (tp + fn):.0%}")
    for title, rows in (("real issues dropped:", misses), ("false issues kept:", false_keeps)):
        if rows:
            print("\n" + title)
            for x in rows:
                print("  - " + x[:230])


if __name__ == "__main__":
    main()

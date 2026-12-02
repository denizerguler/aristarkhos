"""Precision of each check from labelled sheets.

usage: python3 eval/score.py labels/*.json

precision = real / (real + false); "unsure" items are counted but left out of
the ratio. The interval is a 95% Wilson score interval, which behaves well for
the small samples we have.
"""

import json
import math
import sys
from collections import defaultdict
from pathlib import Path


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return 0.0, 1.0
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def main() -> None:
    counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    papers: dict[str, dict[str, dict[str, int]]] = {}
    for f in sys.argv[1:]:
        rows = json.loads(Path(f).read_text())
        per = defaultdict(lambda: defaultdict(int))
        for r in rows:
            counts[r["code"]][r["label"]] += 1
            per[r["code"]][r["label"]] += 1
        papers[Path(f).stem] = per
    order = ["undefined", "used-before-defined", "spelling-drift", "multiply-defined",
             "glossary-unused", "glossary-missing"]
    print(f"{'check':22} {'real':>5} {'false':>6} {'unsure':>7}  precision  95% CI")
    tot_r = tot_f = 0
    for code in order + sorted(set(counts) - set(order)):
        if code not in counts:
            continue
        c = counts[code]
        r, f, u = c["real"], c["false"], c["unsure"]
        n = r + f
        lo, hi = wilson(r, n)
        prec = f"{r / n:6.0%}" if n else "   —"
        print(f"{code:22} {r:5} {f:6} {u:7}  {prec:>9}  [{lo:.0%}, {hi:.0%}]")
        if code != "multiply-defined":
            tot_r += r
            tot_f += f
    lo, hi = wilson(tot_r, tot_r + tot_f)
    n = tot_r + tot_f
    print(f"{'all shown by default':22} {tot_r:5} {tot_f:6} {'':7}  {tot_r / n:9.0%}  [{lo:.0%}, {hi:.0%}]")
    print()
    for p, per in papers.items():
        line = ", ".join(f"{c}: {v['real']}/{v['real'] + v['false']}" for c, v in per.items())
        print(f"  {p}: {line}")


if __name__ == "__main__":
    main()

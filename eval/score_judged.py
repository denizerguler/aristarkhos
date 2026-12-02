"""Score a judged run (v0.2): precision of what is shown, and what the judge drops.

usage: python3 eval/score_judged.py EVAL_DIR paper_id [paper_id ...]

EVAL_DIR/<id>/out.json            aristarkhos --judge ... --show-dropped --json
EVAL_DIR/<id>/out.sheetmap.json   written by sheet.py --judged (sheet item -> obelos, verdict)
EVAL_DIR/labels/<id>.json         blind labels for the sheet items

Groups:
  shown/deterministic  checks that are shown without a judge (spelling-drift, glossary-*)
  shown/judge-kept     candidates the judge kept
  dropped (sample)     a stratified sample of candidates the judge dropped
The miss estimate scales each code's real-rate in the dropped sample by the
number of candidates of that code the judge dropped.
"""

import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from score import wilson  # noqa: E402


def main() -> None:
    root = Path(sys.argv[1])
    groups: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    drop_by_code: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    dropped_total: dict[str, int] = defaultdict(int)
    real_examples = []
    for pid in sys.argv[2:]:
        out = json.loads((root / pid / "out.json").read_text())
        for o in out["obeloi"]:
            if o.get("verdict") == "drop":
                dropped_total[o["code"]] += 1
        smap = json.loads((root / pid / "out.sheetmap.json").read_text())
        labels = json.loads((root / "labels" / f"{pid}.json").read_text())
        seen = set()
        for r in labels:
            if r["item"] in seen:
                continue  # a sheet may list an item twice; count it once
            seen.add(r["item"])
            m = smap.get(str(r["item"]))
            if m is None:
                continue
            if m["verdict"] is None:
                g = "shown/deterministic"
            elif m["code"] == "overload":
                g = "shown/overload"
            elif m["verdict"] == "keep":
                g = "shown/judge-kept"
            else:
                g = "dropped (sample)"
                drop_by_code[m["code"]][r["label"]] += 1
                if r["label"] == "real":
                    real_examples.append(f"{pid} item {r['item']} [{m['code']}]: {r['reason']}")
            groups[g][r["label"]] += 1

    print(f"{'group':22} {'real':>5} {'false':>6} {'unsure':>7}  rate   95% CI")
    shown_r = shown_f = 0
    for g in ("shown/deterministic", "shown/judge-kept", "shown/overload", "dropped (sample)"):
        c = groups[g]
        r, f, u = c["real"], c["false"], c["unsure"]
        lo, hi = wilson(r, r + f)
        rate = f"{r / (r + f):5.0%}" if r + f else "   —"
        print(f"{g:22} {r:5} {f:6} {u:7}  {rate}  [{lo:.0%}, {hi:.0%}]")
        if g.startswith("shown"):
            shown_r += r
            shown_f += f
    lo, hi = wilson(shown_r, shown_r + shown_f)
    print(f"{'ALL SHOWN (precision)':22} {shown_r:5} {shown_f:6} {'':7}  "
          f"{shown_r / max(1, shown_r + shown_f):5.0%}  [{lo:.0%}, {hi:.0%}]")
    print()
    print("judge drops, by code (sample real-rate × number dropped = estimated real issues dropped):")
    est = 0.0
    for code, c in drop_by_code.items():
        r, f = c["real"], c["false"]
        rate = r / (r + f) if r + f else 0.0
        lo, hi = wilson(r, r + f)
        e = rate * dropped_total[code]
        est += e
        print(f"  {code:20} sample {r}/{r + f} real [{lo:.0%}, {hi:.0%}], "
              f"dropped {dropped_total[code]} → ≈{e:.0f} real")
    print(f"  total dropped {sum(dropped_total.values())}, estimated real among them ≈{est:.0f}")
    if real_examples:
        print("\nreal issues the judge dropped (sample):")
        for x in real_examples:
            print("  - " + x[:220])


if __name__ == "__main__":
    main()

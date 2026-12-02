"""Make a labelling sheet from an aristarkhos --json run.

usage: python3 eval/sheet.py out.json paper_dir sheet.md [--sample-multiply N] [--seed S]

Every default-visible obelos goes in, plus a random sample of the
multiply-defined notes (hidden by default). Each item gets the source lines
around it so a labeller can judge it without running the tool.
"""

import json
import random
import sys
from pathlib import Path

VISIBLE = {"undefined", "used-before-defined", "spelling-drift", "glossary-unused", "glossary-missing"}


def context(paper: Path, where: str, width: int = 1) -> str:
    f, _, line = where.rpartition(":")
    try:
        lines = (paper / f).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    n = int(line)
    out = []
    for k in range(max(1, n - width), min(len(lines), n + width) + 1):
        t = lines[k - 1].strip()
        if len(t) > 700:
            t = t[:700] + " …"
        out.append(f"{'>' if k == n else ' '} {k}: {t}")
    return "\n".join(out)


def main() -> None:
    out_json, paper_dir, sheet = sys.argv[1:4]
    n_multi = 20
    seed = 2026
    if "--sample-multiply" in sys.argv:
        n_multi = int(sys.argv[sys.argv.index("--sample-multiply") + 1])
    if "--seed" in sys.argv:
        seed = int(sys.argv[sys.argv.index("--seed") + 1])
    data = json.loads(Path(out_json).read_text())
    paper = Path(paper_dir)
    obs = data["obeloi"]
    rng = random.Random(seed)
    if "--judged" in sys.argv:
        # v0.2: everything shown by default (deterministic checks + judge-kept) and a
        # stratified sample of what the judge dropped; the verdict is not shown.
        items = [o for o in obs if o.get("verdict") == "keep"
                 or (o.get("verdict") is None and o["code"] in VISIBLE)]
        for code, k in (("undefined", 3), ("used-before-defined", 3), ("multiply-defined", 2)):
            pool = [o for o in obs if o["code"] == code and o.get("verdict") == "drop"]
            items += rng.sample(pool, min(k, len(pool)))
        n_multi = 0
        rng.shuffle(items)
        for k, o in enumerate(items, 1):
            o["n_sheet"] = k
        Path(out_json).with_suffix(".sheetmap.json").write_text(json.dumps(
            {o["n_sheet"]: {"n": o["n"], "code": o["code"], "verdict": o.get("verdict")} for o in items}))
    else:
        items = [o for o in obs if o["code"] in VISIBLE]
        multi = [o for o in obs if o["code"] == "multiply-defined"]
        items += rng.sample(multi, min(n_multi, len(multi)))
    if "--judged" not in sys.argv:
        items.sort(key=lambda o: o["n"])
    md = [f"# Labelling sheet: {data['file']}", ""]
    for o in items:
        md.append(f"## item {o.get('n_sheet', o['n'])} · {o['code']} · {o['where']}")
        md.append(f"tool says: {o['message']}")
        md.append("```")
        md.append(context(paper, o["where"]))
        md.append("```")
        for r in o["related"][:4]:
            md.append(f"related {r['where']}: {r['note'][:300]}")
            md.append("```")
            md.append(context(paper, r["where"], 0))
            md.append("```")
        md.append("")
    Path(sheet).write_text("\n".join(md), encoding="utf-8")
    print(f"{sheet}: {len(items)} items")


if __name__ == "__main__":
    main()

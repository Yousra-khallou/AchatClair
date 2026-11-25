"""Step 5 - accuracy of the pure_text / scan / mixed classifier, using the 'version' field of truth.json."""
import csv
import json
from collections import Counter

from scripts.LLM.common import RAW, RESULTS

EXPECTED = {"original": "pure_text", "scan_light": "scan", "scan_medium": "scan",
            "photo_hard": "scan", "mixed": "mixed"}

rep = {r["file"]: r["category"] for r in csv.DictReader(open(RESULTS / "conversion_report.csv", encoding="utf-8"))}
conf, wrong, unknown = Counter(), [], []
for tj in sorted(RAW.glob("*/truth.json")):
    t = json.loads(tj.read_text(encoding="utf-8"))
    for d in t.get("documents", []):
        key = f"{tj.parent.name}/{d['file']}"
        got = rep.get(key)
        if got is None:
            continue
        exp = "docx" if d["file"].lower().endswith(".docx") else EXPECTED.get(d.get("version"))
        if exp is None:
            unknown.append((key, d.get("version")))
            continue
        conf[(exp, got)] += 1
        if exp != got:
            wrong.append((key, d.get("version"), got))
n = sum(conf.values())
ok = sum(v for (e, g), v in conf.items() if e == g)
print(f"Classifier accuracy: {ok}/{n} = {100 * ok / max(n, 1):.1f}%\n")
print(f"{'expected (truth)':18s} {'predicted':12s} count")
for (e, g), v in sorted(conf.items()):
    print(f"{e:18s} {g:12s} {v}")
for w in wrong:
    print("MISCLASSIFIED:", w)
if unknown:
    print("Unknown 'version' values (add them to EXPECTED):", unknown[:5])
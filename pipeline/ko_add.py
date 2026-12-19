"""Fold ko/add/n{N}-{cards,sent,ruby}.tsv and ko/add/kanji.tsv into the Korean data.

Added 2026-12-19 for the missing-word update. N3/N2 keep their TSVs as the source
(rows are appended there, then tsv_to_json.py runs); N5/N4 json files are updated directly.
Safe to run twice. Usage:  python -I pipeline/ko_add.py
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
KO = ROOT / "ko"
ADD = KO / "add"


def rows(p):
    if not p.exists():
        return []
    return [tuple(x.strip() for x in l.split("\t", 1)) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


owner = {}
for n in (5, 4, 3, 2):
    for k in json.load(open(ROOT / "out" / f"deck-n{n}.json", encoding="utf-8"))["kanji_list"]:
        owner[k] = n
kanji_rows = rows(ADD / "kanji.tsv")

for n in (5, 4, 3, 2):
    add = {name: rows(ADD / f"n{n}-{name}.tsv") for name in ("cards", "sent", "ruby")}
    add["kanji"] = [(k, v) for k, v in kanji_rows if owner.get(k) == n]
    if n in (3, 2):
        for name, items in add.items():
            p = KO / f"n{n}-{name}.tsv"
            have = {k for k, _ in rows(p)}
            new = [(k, v) for k, v in items if k not in have]
            if new:
                text = p.read_text(encoding="utf-8") if p.exists() else ""
                if text and not text.endswith("\n"):
                    text += "\n"
                p.write_text(text + "".join(f"{k}\t{v}\n" for k, v in new), encoding="utf-8")
        subprocess.run([sys.executable, "-I", str(ROOT / "tsv_to_json.py"), str(n)], check=True)
    else:
        p = KO / f"n{n}.json"
        d = json.load(open(p, encoding="utf-8"))
        d["cards"].update({"j" + k: v for k, v in add["cards"]})
        d["sentences"].update({"j" + k: (None if v == "-" else v) for k, v in add["sent"]})
        d["ruby"].update({"j" + k: v for k, v in add["ruby"]})
        d["kanji"].update(dict(add["kanji"]))
        p.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        print(n, {k: len(v) for k, v in d.items()})
missing = [k for k, _ in kanji_rows if k not in owner]
if missing:
    print("kanji not in any deck:", "".join(missing))

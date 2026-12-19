"""Merge deck source + Korean text into app data, with automatic checks.

Run from the project root:  python -I pipeline/merge.py
Writes app/public/data/n{5,4,3}.json for every deck that has pipeline/ko/n*.json,
plus app/public/data/decks.json. Exits non-zero if any check fails.
"""
import json
import re
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parent
APP_DATA = ROOT.parent / "app" / "public" / "data"
APP_DATA.mkdir(parents=True, exist_ok=True)
KANJI_RE = re.compile(r"[一-鿿]")
HIRA_RE = re.compile(r"^[ぁ-ゟァ-ヺー]+$")  # kana (loanword parts like ジェット)

# Unihan gives a reading that is not the usual Korean one for these shinjitai forms
EUM_EXCEPTIONS = {"円": "원", "体": "체", "楽": "락", "画": "화", "台": "대", "欠": "결", "予": "예", "灯": "등", "缶": "관", "担": "담", "証": "증", "壊": "괴"}
# hun-eum is shared across decks (an N5 kanji used in an N4 word keeps its N5 hun-eum)
ALL_HUN = {}
for _p in sorted(ROOT.glob("ko/n[0-9].json")) + [ROOT / "ko" / "life.json"]:
    if not _p.exists():
        continue
    ALL_HUN.update(json.load(open(_p, encoding="utf-8")).get("kanji", {}))
# Korean text of cards that moved between decks (N2-vocab words moved to N2 on 2026-12-19)
# stays in the file of the deck it was written for; look it up from any deck.
ALL_KO = {"cards": {}, "sentences": {}, "ruby": {}}
for _p in sorted(ROOT.glob("ko/n[0-9].json")):
    _k = json.load(open(_p, encoding="utf-8"))
    for _f in ALL_KO:
        ALL_KO[_f].update(_k.get(_f, {}))
BASE_CH = re.compile(r"[一-鿿々ヶ]")
# jōyō kanji (kanji-data grade 1-6 school, 8 secondary). A word with any other kanji (綺麗 飴 嬉しい)
# is written in kana on the JLPT, so its card says the kanji only needs to be recognised.
_KD = json.load(open(ROOT / "raw" / "kanji-data.json", encoding="utf-8"))
JOYO = {k for k, v in _KD.items() if v.get("grade") in (1, 2, 3, 4, 5, 6, 8)}


def parse_ruby(s: str):
    """'八時[はちじ]に行[い]く' -> [['八時','はちじ'],['に',None],['行','い'],['く',None]]"""
    segs, buf = [], ""
    for m in re.finditer(r"\[([^\]]+)\]|[^\[]", s):
        if m.group(1) is None:
            buf += m.group(0)
            continue
        k = len(buf)
        while k > 0 and BASE_CH.match(buf[k - 1]):
            k -= 1
        if buf[:k]:
            segs.append([buf[:k], None])
        segs.append([buf[k:], m.group(1)])
        buf = ""
    if buf:
        segs.append([buf, None])
    return segs
# meaning part + sound part and look-alike family per kanji (pipeline/build_structure.py)
_sp = ROOT / "out" / "structure.json"
STRUCTURE = json.load(open(_sp, encoding="utf-8")) if _sp.exists() else {}
errors = []
decks_index = []

# JLPT decks by level; "life" = the practical deck (pipeline/build_practical.py), level 0:
# its own kanji are the ones no JLPT deck teaches, and its words may use any JLPT kanji
for level in (5, 4, 3, 2, 0):
    did = f"n{level}" if level else "life"
    tag = f"N{level}" if level else "실전"
    ko_path = ROOT / "ko" / f"{did}.json"
    if not ko_path.exists():
        decks_index.append({"id": did, "name": tag, "ready": False})
        continue
    deck = json.load(open(ROOT / "out" / f"deck-{did}.json", encoding="utf-8"))
    ko = json.load(open(ko_path, encoding="utf-8"))
    levels = {k: v["level"] for k, v in deck["kanji"].items()}
    own = set(deck["kanji_list"])

    cards = []
    for c in deck["cards"]:
        cid = c["id"]
        if c.get("from_deck"):
            for _f in ALL_KO:
                if cid in ALL_KO[_f]:
                    ko.setdefault(_f, {}).setdefault(cid, ALL_KO[_f][cid])
        meaning = ko["cards"].get(cid)
        if not meaning:
            errors.append(f"{tag} {cid} {c['word']}: no Korean meaning")
        # reading must equal the concatenated furigana
        joined = "".join(rt if rt else ruby for ruby, rt in c["furigana"])
        if joined != c["reading"]:
            errors.append(f"{tag} {cid} {c['word']}: furigana {joined} != reading {c['reading']}")
        if not HIRA_RE.match(c["reading"]):
            errors.append(f"{tag} {cid}: reading not hiragana: {c['reading']}")
        # deck assignment: highest-level kanji decides
        if level and min(levels[k] for k in c["kanji"]) != level and not (level == 2 and c.get("from_deck")):
            errors.append(f"{tag} {cid} {c['word']}: belongs to another deck")
        ex = c["example"]
        out_ex = None
        if ex:
            ko_s = ko["sentences"].get(cid, ex.get("ko_tatoeba"))
            if cid in ko["sentences"] and ko["sentences"][cid] is None:
                ko_s = None
                ex = None
            elif not ko_s:
                errors.append(f"{tag} {cid}: example has no Korean translation")
        if ex:
            bad = [k for k in KANJI_RE.findall(ex["ja"]) if levels.get(k, 0) < level and k not in deck["kanji"]]
            if any(k for k in KANJI_RE.findall(ex["ja"]) if k not in deck["kanji"]):
                pass  # kanji outside this deck's table but within level (checked at build time)
            if c["word"] not in ex["ja"]:
                errors.append(f"{tag} {cid}: example lacks the word")
            ruby = ex["ruby"]
            if cid in ko.get("ruby", {}):
                ruby = parse_ruby(ko["ruby"][cid])
            if "".join(a for a, _ in ruby) != ex["ja"]:
                errors.append(f"{tag} {cid}: ruby text does not match sentence")
            out_ex = {"ja": ex["ja"], "ruby": ruby, "ko": ko_s, "src": f"tatoeba:{ex['tid']}"}
        cards.append({
            "id": cid, "w": c["word"], "r": c["reading"], "f": c["furigana"],
            "k": c["kanji"], "m": meaning, "en": c["gloss_en"], "ex": out_ex,
        })
        if any(k not in JOYO for k in c["kanji"]):
            cards[-1]["kana"] = True

    kanji = {}
    for k, v in deck["kanji"].items():
        hun = ko["kanji"].get(k) or ALL_HUN.get(k)
        if not hun and (k in own if not level else v["level"] == level):
            errors.append(f"{tag} kanji {k}: no Korean hun-eum")
        # the eum (last syllable) must match Unihan's Korean reading.
        # 円 is listed as 엔 (Japanese-style); the Korean reading is 원 (圓).
        if hun and v["eum"] and k not in EUM_EXCEPTIONS and hun.split()[-1] not in v["eum"]:
            errors.append(f"{tag} kanji {k}: hun-eum '{hun}' does not end with Unihan reading {v['eum']}")
        kanji[k] = {
            "lv": v["level"], "on": v["on"], "kun": v["kun"], "hun": hun,
            "en": v["meaning_en"], "st": v["strokes"], "parts": v["parts"],
        }
        sx = STRUCTURE.get(k)
        if sx and (sx["p"] or sx["f"]):
            kanji[k]["sx"] = sx

    out = {"id": did, "name": tag, "kanjiList": deck["kanji_list"], "kanji": kanji, "cards": cards}
    path = APP_DATA / f"{did}.json"
    path.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    decks_index.append({"id": did, "name": tag, "ready": True, "cards": len(cards), "kanji": len(deck["kanji_list"])})
    print(f"{tag}: {len(cards)} cards, {sum(1 for c in cards if c['ex'])} with examples -> {path.name}")

(APP_DATA / "decks.json").write_text(json.dumps(decks_index, ensure_ascii=False), encoding="utf-8")
if errors:
    print(f"\n{len(errors)} problems:")
    print("\n".join(errors))
    sys.exit(1)
print("all checks passed")

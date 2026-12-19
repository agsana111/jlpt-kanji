"""Build deck source data (before Korean translation) from verified dictionaries.

Run from the project root:  python -I pipeline/build_decks.py
Reads pipeline/raw/*, writes pipeline/out/deck-n{5,4,3}.json
and pipeline/ko/todo-n{5,4,3}.json (items that need Korean text).
"""
import csv
import json
import math
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent
RAW = ROOT / "raw"
OUT = ROOT / "out"
KO = ROOT / "ko"
OUT.mkdir(exist_ok=True)
KO.mkdir(exist_ok=True)

KANJI_RE = re.compile(r"[一-鿿]")
BAD_FORM_TAGS = {"rK", "sK", "iK", "oK", "ateji"}
BAD_KANA_TAGS = {"ok", "rk", "sk", "ik"}
BAD_SENSE_MISC = {"arch", "obs", "rare", "obsc", "dated", "vulg", "X", "derog"}
# hand-reviewed: JMdict entries that are poor study items (technical senses etc.)
EXCLUDE = {
    "1376600",  # 正 せい (logical true; 10^40)
    "1252050",  # 計 けい (meter; total)
    "1376590",  # 正 せい (logical true)
    "1430580",  # 直 なお (ordinary; doing nothing)
    "1207600",  # 掛け かけ (credit; money owed)
    "2839962",  # 零 ゼロ (katakana reading; 零 れい is kept)
    "1502850",  # 分 ぶ (one-tenth; 3 mm) - 分 ぶん/ふん are kept
    "2423740",  # 無 ぶ (prefix) - 無 む is kept
    "1213870",  # 看護婦 (dated; 看護師 is today's word)
    "2038290",  # 隻 (counter for ships)
    "1576030",  # 一昨昨日 いっさくさくじつ (rare)
    "1693840",  # 御手洗 みたらし (shrine font; お手洗い is in N3)
    "1589250",  # 落し物 (odd spelling of 落とし物)
}


def kata_to_hira(s: str) -> str:
    return "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in s)


def kanji_of(text: str):
    return [c for c in text if KANJI_RE.match(c)]


# ---------------------------------------------------------------- load sources
print("loading kanji levels")
kdata = json.load(open(RAW / "kanji-data.json", encoding="utf-8"))
LEVEL = {k: v["jlpt_new"] for k, v in kdata.items() if v.get("jlpt_new") in (2, 3, 4, 5)}
# kanji-data leaves these without a new-JLPT level although they are basic (old 4級 / 2級);
# without this they and every word using them were missing from the decks (found 2026-11-24)
LEVEL_FIX = {"分": 5, "身": 3, "的": 3, "無": 3, "可": 3, "畑": 2, "坊": 2}
for _k, _v in LEVEL_FIX.items():
    LEVEL.setdefault(_k, _v)
# kanji with an old-JLPT level (4級-2級) but no new one, e.g. 結 案 基 保 健 康 (found 2026-12-19):
# old 3級 -> N4, old 2級 -> N3 if taught by grade 4, else N2
LEVEL_GAP = {}
for _k, _v in kdata.items():
    if _k not in LEVEL and _v.get("jlpt_old") in (2, 3, 4):
        LEVEL_GAP[_k] = 4 if _v["jlpt_old"] >= 3 else (3 if (_v.get("grade") or 9) <= 4 else 2)
LEVEL.update(LEVEL_GAP)
# N5/N4 vocab-list words whose kanji have no lower level (誰 嫌い 驚く 嬉しい ...): seq -> deck.
# Their kanji join that deck, but only these words use them (other words with them stay out).
BASIC_WORDS = {}
BASIC_KANJI = {}
KFREQ = {k: (v.get("freq") or 9999) for k, v in kdata.items()}

print("loading waller vocab lists")
WALLER = {}  # seq -> vocab level (N5-N3 lists; unchanged so the N5-N3 decks stay identical)
for n in (5, 4, 3):
    with open(RAW / f"waller-n{n}.csv", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            WALLER.setdefault(row["jmdict_seq"], n)
# N2 list is only used for words that belong to the N2 deck
with open(RAW / "waller-n2.csv", encoding="utf-8") as f:
    WALLER_N2 = {row["jmdict_seq"] for row in csv.DictReader(f)}

# which decks to (re)write; default all. e.g.  build_decks.py 2
LEVELS = tuple(int(a) for a in sys.argv[1:]) or (5, 4, 3, 2)

print("loading kanjidic2 / kradfile / unihan")
kd = json.load(open(RAW / "kanjidic2-en-3.6.2.json", encoding="utf-8"))
KDIC = {c["literal"]: c for c in kd["characters"]}
KRAD = json.load(open(RAW / "kradfile-3.6.2.json", encoding="utf-8"))["kanji"]
HANGUL = {}
with open(RAW / "Unihan_Readings.txt", encoding="utf-8") as f:
    for line in f:
        if "\tkHangul\t" in line:
            cp, _, val = line.rstrip("\n").split("\t")
            ch = chr(int(cp[2:], 16))
            HANGUL[ch] = [v.split(":")[0] for v in val.split()]

print("loading furigana")
FURI = {}
for x in json.load(open(RAW / "JmdictFurigana.json", encoding="utf-8-sig")):
    FURI[(x["text"], x["reading"])] = [[s["ruby"], s.get("rt")] for s in x["furigana"]]

print("loading sentences")
JPN = {}
with open(RAW / "jpn_sentences.tsv", encoding="utf-8") as f:
    for line in f:
        sid, _, text = line.rstrip("\n").split("\t", 2)
        JPN[sid] = text
KOR = {}
with open(RAW / "kor_sentences.tsv", encoding="utf-8") as f:
    for line in f:
        sid, _, text = line.rstrip("\n").split("\t", 2)
        KOR[sid] = text
J2K = {}
with open(RAW / "jpn-kor_links.tsv", encoding="utf-8") as f:
    for line in f:
        a, b = line.split()
        if b in KOR:
            J2K.setdefault(a, KOR[b])
SENT_BY_KANJI = defaultdict(list)
for sid, text in JPN.items():
    for c in set(kanji_of(text)):
        SENT_BY_KANJI[c].append(sid)

print("loading jmdict")
jm = json.load(open(RAW / "jmdict-examples-eng-3.6.2.json", encoding="utf-8"))
_JM = {e["id"]: e for e in jm["words"]}
for _n in (5, 4):
    with open(RAW / f"waller-n{_n}.csv", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            _e = _JM.get(row["jmdict_seq"])
            if not _e or row["jmdict_seq"] in BASIC_WORDS or row["jmdict_seq"] in EXCLUDE or "uk" in _e["sense"][0]["misc"]:
                continue
            _cf = [k for k in _e["kanji"] if k["common"] and kanji_of(k["text"]) and not (set(k["tags"]) & BAD_FORM_TAGS)]
            if not _cf:
                continue
            _miss = [c for c in kanji_of(_cf[0]["text"]) if c not in LEVEL]
            if not _miss:
                continue
            BASIC_WORDS[row["jmdict_seq"]] = (_n, kanji_of(_cf[0]["text"]))
# a new kanji goes to the deck its word lands in (看護婦 -> 看 is N2, so 護 is N2 too)
for _seq, (_n, _ks) in BASIC_WORDS.items():
    _d = min([_n] + [LEVEL[c] for c in _ks if c in LEVEL])
    for c in _ks:
        if c not in LEVEL:
            BASIC_KANJI[c] = max(BASIC_KANJI.get(c, 0), _d)
LEVEL.update(BASIC_KANJI)
print(" basic words with new kanji:", len(BASIC_WORDS), "kanji:", len(BASIC_KANJI))


def sentence_ok(text: str, level: int) -> bool:
    ks = kanji_of(text)
    return bool(ks) and all(LEVEL.get(c, 0) >= level for c in ks) and 6 <= len(text) <= 28


def freq_of(form: str) -> int:
    ks = kanji_of(form)
    rarest = min(ks, key=lambda c: len(SENT_BY_KANJI[c]))
    return sum(1 for sid in SENT_BY_KANJI[rarest] if form in JPN[sid])


# ---------------------------------------------------------------- candidates
print("collecting candidate words")
CANDS = []
for e in jm["words"]:
    seq = e["id"]
    if seq in EXCLUDE:
        continue
    listed = seq in WALLER or seq in WALLER_N2
    forms = [
        k for k in e["kanji"]
        if kanji_of(k["text"]) and not (set(k["tags"]) & BAD_FORM_TAGS)
        and not re.search(r"[0-9０-９]", k["text"])
    ]
    if not forms:
        continue
    form = next((k for k in forms if k["common"]), None)
    if form is None and listed:
        form = forms[0]
    if form is None:
        continue
    text = form["text"]
    ks = kanji_of(text)
    if any(c not in LEVEL for c in ks):
        continue
    if seq not in BASIC_WORDS and any(c in BASIC_KANJI for c in ks):
        continue
    if len(text) > 5:
        continue
    kana = [
        k for k in e["kana"]
        if not (set(k["tags"]) & BAD_KANA_TAGS)
        and ("*" in k["appliesToKanji"] or text in k["appliesToKanji"])
    ]
    if not kana:
        continue
    kana.sort(key=lambda k: not k["common"])
    if not kana[0]["common"] and not listed:
        continue
    reading = kana[0]["text"]
    senses = [
        s for s in e["sense"]
        if ("*" in s["appliesToKanji"] or text in s["appliesToKanji"])
        and not (set(s["misc"]) & BAD_SENSE_MISC)
    ]
    if not senses:
        continue
    pos = senses[0]["partOfSpeech"]
    if any(p in ("n-pr", "unc") for p in pos):
        continue
    # usually written in kana -> not a kanji study item
    if "uk" in senses[0]["misc"]:
        continue
    # single-kanji words only when they are on a JLPT vocab list
    if len(text) == 1 and not listed:
        continue
    gloss = ["; ".join(g["text"] for g in s["gloss"][:4]) for s in senses[:3]]
    examples = []
    for s in senses:
        for ex in s.get("examples", []):
            ja = next((x["text"] for x in ex["sentences"] if x["lang"] == "jpn"), None)
            en = next((x["text"] for x in ex["sentences"] if x["lang"] == "eng"), None)
            if ja:
                examples.append({"tid": ex["source"]["value"], "ja": ja, "en": en})
    furi = FURI.get((text, reading)) or [[text, reading]]
    level = min(LEVEL[c] for c in ks)
    # N2-list words may now go to any deck (上下 uses N5 kanji): they are JLPT vocab all the same
    waller = WALLER.get(seq)
    if waller is None and seq in WALLER_N2:
        waller = 2
    CANDS.append({
        "seq": seq, "text": text, "reading": reading, "kanji": ks,
        "level": level,
        "waller": waller, "common": form["common"],
        "pos": pos, "gloss": gloss, "examples": examples, "furigana": furi,
    })
print(" candidates:", len(CANDS))


def kanji_reading_in(card, k):
    for ruby, rt in card["furigana"]:
        if k in ruby:
            return (ruby, rt)
    return None


def score(c, level):
    s = 0.0
    if c["waller"] is not None:
        s += 60 if c["waller"] >= level else 35
    if c["common"]:
        s += 15
    s += 8 * math.log1p(c["freq"])
    s -= 4 * max(0, len(c["text"]) - 2)
    return s


# ---------------------------------------------------------------- per deck
import fugashi  # noqa: E402

TAGGER = fugashi.Tagger()


READING_FIX = {"日本": "にほん", "私": "わたし", "私たち": "わたしたち"}


def ruby_tokens(text: str, toks=None):
    out = []
    for w in (toks if toks is not None else TAGGER(text)):
        surf = w.surface
        kana = getattr(w.feature, "kana", None) or ""
        if surf in READING_FIX:
            out.append([surf, READING_FIX[surf]])
            continue
        if not kanji_of(surf) or not kana or kana == "*":
            out.append([surf, None])
            continue
        rt = kata_to_hira(kana)
        # strip shared trailing / leading kana (okurigana)
        head, tail = "", ""
        s, r = surf, rt
        while s and r and s[-1] == r[-1] and not KANJI_RE.match(s[-1]):
            tail = s[-1] + tail
            s, r = s[:-1], r[:-1]
        while s and r and s[0] == r[0] and not KANJI_RE.match(s[0]):
            head += s[0]
            s, r = s[1:], r[1:]
        if head:
            out.append([head, None])
        out.append([s, r])
        if tail:
            out.append([tail, None])
    return out


def sentence_ruby(text, card):
    """Ruby segments; where the tokenizer finds exactly the target word, use the card's furigana."""
    toks = list(TAGGER(text))
    word = card["text"]
    segs = []
    i = 0
    while i < len(toks):
        surf, j = "", i
        while j < len(toks) and len(surf) < len(word):
            surf += toks[j].surface
            j += 1
        if surf == word:
            segs += [list(s) for s in card["furigana"]]
            i = j
            continue
        segs += ruby_tokens("", [toks[i]])
        i += 1
    return segs


def word_used_as(text, card):
    """True if the sentence really uses this word with this reading (tokenizer check)."""
    toks = list(TAGGER(text))
    word, reading = card["text"], card["reading"]
    for i in range(len(toks)):
        t = toks[i]
        base = getattr(t.feature, "orthBase", None)
        kb = getattr(t.feature, "kanaBase", None)
        if base == word and kb and kata_to_hira(kb) == reading:
            return True
        surf, kana = "", ""
        for t2 in toks[i:i + 4]:
            surf += t2.surface
            kana += kata_to_hira(getattr(t2.feature, "kana", None) or "")
            if surf == word:
                if kana == reading:
                    return True
                break
            if len(surf) >= len(word):
                break
    return False


def pick_example(card, level):
    for ex in card["examples"]:
        if card["text"] in ex["ja"] and sentence_ok(ex["ja"], level) and word_used_as(ex["ja"], card):
            return ex
    cands = []
    rarest = min(card["kanji"], key=lambda c: len(SENT_BY_KANJI[c]))
    for sid in SENT_BY_KANJI[rarest]:
        t = JPN[sid]
        if card["text"] in t and sentence_ok(t, level):
            cands.append(((sid not in J2K, abs(len(t) - 14)), sid, t))
    for key, sid, t in sorted(cands)[:40]:
        if word_used_as(t, card):
            return {"tid": sid, "ja": t, "en": None}
    return None


print("computing frequencies")
for c in CANDS:
    c["freq"] = freq_of(c["text"])

# cards already in the app stay exactly where they are (study records point at them)
KEEP = {}
_JM_CARDS = {}
for _n in (5, 4, 3, 2):
    _p = ROOT.parent / "app" / "public" / "data" / f"n{_n}.json"
    if _p.exists():
        _JM_CARDS[_n] = json.load(open(_p, encoding="utf-8"))["cards"]
        KEEP_ORDER = [c["id"][1:] for c in _JM_CARDS[_n]]
        KEEP[_n] = set(KEEP_ORDER)
        KEEP.setdefault("order", {})[_n] = KEEP_ORDER
# their example sentences stay too: the Korean translations in ko/ are keyed to them
PREV_EX = {}
for _n in (5, 4, 3, 2):
    _p = OUT / f"deck-n{_n}.json"
    if _p.exists():
        for _c in json.load(open(_p, encoding="utf-8"))["cards"]:
            PREV_EX[_c["id"]] = _c["example"]

# hand-checked: same kanji reading, but a different everyday word -> keep as its own card
NOT_VARIANT = {"確か", "向こう", "厚かましい"}
PREFER = {"恋"}  # keep 恋 rather than 恋しい


def stem_of(furi, word=None):
    """The kanji readings of a word, when only its kana ending tells it apart from a sibling:
    見る/見せる -> ((見, み),), 出会い/出会う -> ((出, で), (会, あ)). None for other words."""
    word = word or "".join(a for a, _ in furi)
    segs = tuple((a, b) for a, b in furi if b)
    if word in NOT_VARIANT:
        return None
    if not segs or word[0] in "おご" or "の" in word or word.endswith(("さん", "ちゃん", "や")):
        return None  # お金, 湯のみ, 赤ちゃん, 坊や are words of their own
    nk = len(kanji_of(word))
    if nk == 1 and len(segs) == 1:
        return segs
    if nk >= 2 and any(not KANJI_RE.match(ch) for ch in word):
        return segs
    return None


# "one kanji + one reading = one card": 見せる next to 見る, 始める next to 始まる teach the same
# kanji reading again (grammar, not kanji). The later card of such a pair is hidden (2026-12-19);
# its study record stays in the phone's database, the app just no longer shows it.
# Of such a group the verb / i-adjective is kept (歌う over 歌, 白い over 白, 帰る over 帰り),
# then the easier JLPT list, then the more frequent word (見る over 見せる).
CAND_BY_SEQ = {c["seq"]: c for c in CANDS}


def keep_rank(seq):
    c = CAND_BY_SEQ.get(seq)
    if not c:
        return (0, 0, 0, 0, 0)
    pos = c["pos"]
    vadj = any(p.startswith("v") and not p.startswith("vs") for p in pos) or "adj-i" in pos
    return (c["text"] in PREFER, 1 if vadj else 0, c["waller"] or 0, c["freq"], -len(c["text"]))


# the decks as they were before 2026-12-19 decide which cards are hidden, so a rebuild gives the same
# result (later app data no longer has the hidden cards). Ids in deck order.
BEFORE = {int(k[1:]): v for k, v in json.load(open(OUT / "cards-before-2026-12-19.json", encoding="utf-8")).items()}
STEMS, TEXTS, HIDE = set(), {}, set()
_groups = defaultdict(list)
for _n in (5, 4, 3, 2):
    for _id in BEFORE[_n]:
        seq = _id[1:]
        _c = CAND_BY_SEQ[seq]
        TEXTS[_c["text"]] = _c["reading"]
        st = stem_of(_c["furigana"], _c["text"])
        if st:
            _groups[st].append(seq)
            STEMS.add(st)
# cards the app already has (added since) count as taken too, so their variants stay out
APP_IDS = {c["id"] for cs in _JM_CARDS.values() for c in cs}
for _n, _cs in _JM_CARDS.items():
    for _c in _cs:
        TEXTS.setdefault(_c["w"], _c["r"])
        st = stem_of(_c["f"], _c["w"])
        if st:
            STEMS.add(st)
for st, seqs in _groups.items():
    if len(seqs) > 1:
        best = max(seqs, key=keep_rank)
        HIDE.update(x for x in seqs if x != best)
print(" hidden variant cards:", len(HIDE))


def overlaps(c):
    """True if this new word repeats a card we already have."""
    w, r = c["text"], c["reading"]
    if "j" + c["seq"] in APP_IDS:
        return False  # already a card in the app (maybe in another deck now): keep it
    if w in TEXTS:
        return True  # 上 / 金: another JMdict entry with the same spelling
    if ("お" + w) in TEXTS or (w.startswith("お") and w[1:] in TEXTS):
        return True
    for t, tr in TEXTS.items():
        # 火曜 next to 火曜日 (one extra kanji at the end, reading continues the other)
        if len(t) == len(w) + 1 and t.startswith(w) and KANJI_RE.match(t[-1]) and tr.startswith(r):
            return True
        if len(w) == len(t) + 1 and w.startswith(t) and KANJI_RE.match(w[-1]) and r.startswith(tr):
            return True
    st = stem_of(c["furigana"], w)
    return bool(st and st in STEMS)


# N2-vocab words written with easier kanji (公害 給与 体制 in the N3 deck) that were added on
# 2026-12-19 are studied with N2: they go to the end of the N2 deck, not the deck of their kanji.
# Cards that were in a deck before that day stay where they are.
BEFORE = {k: set(v) for k, v in BEFORE.items()}
TO_N2 = []

report = {}
for level in LEVELS:
    deck_kanji = sorted([k for k, v in LEVEL.items() if v == level], key=lambda k: KFREQ.get(k, 9999))
    pool = [c for c in CANDS if c["level"] == level]
    for c in pool:
        c["_score"] = score(c, level)
    pool.sort(key=lambda c: -c["_score"])
    chosen = {c["seq"]: c for c in pool if c["seq"] in KEEP.get(level, set()) and c["seq"] not in HIDE}
    lost = KEEP.get(level, set()) - set(chosen) - HIDE
    if lost:
        print(f"N{level}: {len(lost)} existing cards are no longer candidates:", sorted(lost)[:10])
    for k in deck_kanji:
        if k in BASIC_KANJI:
            continue
        mine = [c for c in pool if k in c["kanji"]]
        already = [c for c in chosen.values() if k in c["kanji"]]
        readings = {kanji_reading_in(c, k) for c in already}
        picks = list(already)
        for c in mine:
            if len(picks) >= 3:
                break
            if c["seq"] in chosen:
                continue
            r = kanji_reading_in(c, k)
            listed = c["waller"] is not None and c["waller"] >= level - 1
            if picks and len(c["text"]) == 1 and not listed:
                continue
            if c["text"].startswith("お") is False and ("お" + c["text"]) in {p["text"] for p in chosen.values()}:
                continue
            if not picks:
                ok = True
            elif r not in readings:
                ok = listed or (c["waller"] is not None and c["freq"] >= 300)
            else:
                ok = len(picks) < 2 and listed and c["_score"] >= 70
            if ok and overlaps(c):
                ok = False
            if ok:
                c["_round"] = len(picks)
                TEXTS[c["text"]] = c["reading"]
                if stem_of(c["furigana"], c["text"]):
                    STEMS.add(stem_of(c["furigana"], c["text"]))
                picks.append(c)
                chosen[c["seq"]] = c
                readings.add(r)
    # words with a kanji that was missing before (分 身 的 ...): every JLPT-listed one, at any list level,
    # so 自分, 気分, 十分 are not skipped just because their kanji's picks were already full
    for c in pool:
        if c["seq"] not in chosen and c["waller"] is not None and any(k in LEVEL_FIX for k in c["kanji"]):
            if ("お" + c["text"]) in {p["text"] for p in chosen.values()} or c["seq"] in HIDE or overlaps(c):
                continue
            TEXTS[c["text"]] = c["reading"]
            if stem_of(c["furigana"], c["text"]):
                STEMS.add(stem_of(c["furigana"], c["text"]))
            c["_round"] = 3
            chosen[c["seq"]] = c
    # core vocab: every same-level JLPT vocab word written with this deck's kanji
    for c in pool:
        if c["waller"] == level and c["seq"] not in chosen:
            if ("お" + c["text"]) in {p["text"] for p in chosen.values()} or c["seq"] in HIDE or overlaps(c):
                continue
            TEXTS[c["text"]] = c["reading"]
            if stem_of(c["furigana"], c["text"]):
                STEMS.add(stem_of(c["furigana"], c["text"]))
            c["_round"] = 3
            chosen[c["seq"]] = c
    # every remaining JLPT-listed word (N5-N2 lists) whose kanji this deck teaches, and the
    # N5/N4 basics with new kanji (誰 嫌い ...); easy lists first, repeats of existing cards skipped
    for c in sorted(pool, key=lambda c: -(c["waller"] or 0)):
        if c["seq"] in chosen or c["seq"] in HIDE or c["waller"] is None:
            continue
        if overlaps(c):
            continue
        c["_round"] = 3
        chosen[c["seq"]] = c
        TEXTS[c["text"]] = c["reading"]
        if stem_of(c["furigana"], c["text"]):
            STEMS.add(stem_of(c["furigana"], c["text"]))
    deck_kanji = [k for k in deck_kanji if k not in BASIC_KANJI or any(k in c["kanji"] for c in chosen.values())]
    missing =[k for k in deck_kanji if not any(k in c["kanji"] for c in chosen.values())]

    cards = []
    # learning order: one word per kanji first, then the second/third words, then extra core vocab;
    # inside a round a word comes after all of its kanji have been introduced.
    def order_key(c):
        idx = max(deck_kanji.index(k) for k in c["kanji"] if k in deck_kanji)
        return (min(c.get("_round", 3), 3), idx)

    # cards already in the app keep their order (it decides which new card comes next); new ones go after them
    old_order = {seq: i for i, seq in enumerate(KEEP.get("order", {}).get(level, []))}
    ordered = sorted((c for c in chosen.values() if c["seq"] in old_order), key=lambda c: old_order[c["seq"]])
    ordered += sorted((c for c in chosen.values() if c["seq"] not in old_order),
                      key=lambda c: (-(c["waller"] or 1), order_key(c)))
    for c in ordered:
        cid = "j" + c["seq"]
        if cid in PREV_EX and c["seq"] in KEEP.get(level, set()):
            prev = PREV_EX[cid]
            ex = None if prev is None else {"tid": prev["tid"], "ja": prev["ja"], "en": prev["en"], "_ruby": prev["ruby"]}
        else:
            ex = pick_example(c, level)
        cards.append({
            "id": "j" + c["seq"],
            "word": c["text"],
            "reading": c["reading"],
            "furigana": c["furigana"],
            "kanji": c["kanji"],
            "pos": c["pos"],
            "gloss_en": c["gloss"],
            "waller": c["waller"],
            "example": None if ex is None else {
                "tid": ex["tid"], "ja": ex["ja"], "ruby": ex.get("_ruby") or sentence_ruby(ex["ja"], c),
                "en": ex["en"], "ko_tatoeba": J2K.get(ex["tid"]),
            },
        })
    if level > 2:
        later = [c for c in cards if c["waller"] == 2 and c["id"] not in BEFORE.get(level, set())]
        TO_N2.extend(dict(c, from_deck=f"N{level}") for c in later)
        cards = [c for c in cards if c not in later]
    else:
        cards += TO_N2
    used = sorted({k for c in cards for k in c["kanji"]})
    kanji = {}
    for k in used:
        rm = KDIC[k]["readingMeaning"]["groups"][0] if KDIC.get(k) and KDIC[k].get("readingMeaning") else {"readings": [], "meanings": []}
        kanji[k] = {
            "level": LEVEL[k],
            "on": [kata_to_hira(r["value"]) for r in rm["readings"] if r["type"] == "ja_on"],
            "kun": [r["value"] for r in rm["readings"] if r["type"] == "ja_kun"],
            "meaning_en": [m["value"] for m in rm["meanings"] if m["lang"] == "en"][:4],
            "eum": HANGUL.get(k) or [r["value"] for r in rm["readings"] if r["type"] == "korean_h"],
            "strokes": KDIC[k]["misc"]["strokeCounts"][0] if KDIC.get(k) else None,
            "parts": [p for p in KRAD.get(k, []) if p != k],
        }
    deck = {"deck": f"N{level}", "kanji_list": deck_kanji, "kanji": kanji, "cards": cards}
    json.dump(deck, open(OUT / f"deck-n{level}.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    todo = {
        "cards": [{"id": c["id"], "word": c["word"], "reading": c["reading"], "gloss_en": c["gloss_en"]} for c in cards],
        "kanji": [{"k": k, "eum": v["eum"], "meaning_en": v["meaning_en"]} for k, v in kanji.items()],
        "sentences": [
            {"id": c["id"], "ja": c["example"]["ja"], "en": c["example"]["en"], "ko_tatoeba": c["example"]["ko_tatoeba"]}
            for c in cards if c["example"]
        ],
    }
    json.dump(todo, open(KO / f"todo-n{level}.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    report[f"N{level}"] = {
        "kanji": len(deck_kanji), "cards": len(cards), "missing_kanji": missing,
        "no_example": sum(1 for c in cards if not c["example"]),
        "per_kanji": round(len(cards) / len(deck_kanji), 2),
    }
print(json.dumps(report, ensure_ascii=False, indent=1))

"""The explanation and lessons of a hadith, word for word from HadeethEnc.com (the Encyclopedia of Translated
Prophetic Hadiths, reviewed by scholars), in English and Urdu. Nothing here is written by us or by an AI.

HadeethEnc's terms: republish without changing, adding to or removing from the text, and name the source. So every
lesson is shown whole (never cut), the description carries the whole explanation and every lesson, and each video
and description credits HadeethEnc.com with a link to the hadith's page.

Each HadeethEnc hadith from al-Bukhari, Muslim or both is matched to our narration by its Arabic: the Prophet's ﷺ
words on HadeethEnc must be found, nearly word for word and in order, in our narration.

  python -m hadith_shorts.explain build      download HadeethEnc (cached in data/hadeethenc) and write the matches
                                              to hadith_shorts/explanations.json (kept in git, used by every run)
"""
import difflib
import json
import re
import sys
import time
from functools import lru_cache
from pathlib import Path

import requests

from config import DATA
from hadith_shorts import source

API = "https://hadeethenc.com/api/v1"
CACHE = DATA / "hadeethenc"
INDEX = Path(__file__).resolve().parent / "explanations.json"
SOURCE = {"en": "HadeethEnc.com (Encyclopedia of Translated Prophetic Hadiths)",
          "ur": "HadeethEnc.com (انسائیکلوپیڈیا آف ٹرانسلیٹڈ پرافیٹک حدیثس)"}
UA = {"User-Agent": "QuranReelMaker/1.0 (https://quranreelmaker.xyz)"}
CREDIT = {"en": "Explanation and lessons: HadeethEnc.com (Encyclopedia of Translated Prophetic Hadiths)",
          "ur": "شرح اور فوائد: HadeethEnc.com (انسائیکلوپیڈیا آف ٹرانسلیٹڈ پرافیٹک حدیثس)"}
# which of our collections each HadeethEnc attribution points to
WHERE = {"agreed upon": ("bukhari", "muslim"), "narrated by al-bukhari": ("bukhari",), "narrated by muslim": ("muslim",)}
MIN_MATCH = 0.9           # share of HadeethEnc's quoted words found, in order, in our narration (long quotes)
EXACT_UNDER = 20          # a shorter quote must be found word for word: one word apart can be another hadith
                          # ("whoever fasts Ramadan" / "whoever stands in prayer in Ramadan")


def good_match(share, n):
    return share >= (1.0 if n < EXACT_UNDER else MIN_MATCH)


def page_url(hid, lang="en"):
    return f"https://hadeethenc.com/{lang}/browse/hadith/{hid}"


def _get(path, **params):
    for attempt in range(4):
        try:
            r = requests.get(f"{API}/{path}/", params=params, headers=UA, timeout=40)
            if r.status_code == 200:
                return r.json()
        except (requests.RequestException, ValueError):
            pass
        time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"HadeethEnc did not answer {path} {params}")


def crawl(log=print):
    """Every HadeethEnc hadith that has English and Urdu, both languages cached as JSON files."""
    CACHE.mkdir(parents=True, exist_ok=True)
    ids = set()
    for cat in (c for c in _get("categories/list", language="en") if not c["parent_id"]):
        page = 1
        while True:
            d = _get("hadeeths/list", language="en", category_id=cat["id"], page=page, per_page=100)
            ids |= {h["id"] for h in d.get("data", []) if {"en", "ur"} <= set(h.get("translations", []))}
            if page >= int((d.get("meta") or {}).get("last_page", page)):
                break
            page += 1
    log(f"{len(ids)} hadiths with English and Urdu")
    from concurrent.futures import ThreadPoolExecutor

    def fetch(job):
        hid, lang = job
        f = CACHE / f"{hid}.{lang}.json"
        if not f.exists():
            tmp = f.with_suffix(".part")
            tmp.write_text(json.dumps(_get("hadeeths/one", language=lang, id=hid), ensure_ascii=False))
            tmp.rename(f)                              # never a half-written file in the cache
            time.sleep(0.2)                            # gently: three at a time at most

    jobs = [(hid, lang) for hid in sorted(ids, key=int) for lang in ("en", "ur")]
    with ThreadPoolExecutor(3) as pool:
        for i, _ in enumerate(pool.map(fetch, jobs), 1):
            if i % 500 == 0:
                log(f"  {i}/{len(jobs)}")
    return sorted(ids, key=int)


_SAME = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي"})


def _words(arabic):
    """Arabic words for comparing two editions: no vowel marks, and the letter forms that editions write
    differently (hamza on alif, alif maqsura, ta marbuta) made the same."""
    return re.findall(r"[ء-ي]+", source.plain(arabic).replace("ـ", "").translate(_SAME))


def quoted(arabic):
    """The Prophet's ﷺ words in HadeethEnc's Arabic: what is inside « » (all of it), else the whole text."""
    parts = re.findall(r"«(.*?)»", arabic, re.S)
    return " ".join(parts) if parts else arabic


def match_share(theirs, ours):
    """Share of their words found in the same order in ours."""
    sm = difflib.SequenceMatcher(None, theirs, ours, autojunk=False)
    return sum(b.size for b in sm.get_matching_blocks()) / max(1, len(theirs))


def _lessons(hints):
    if isinstance(hints, str):
        hints = [hints]
    return [re.sub(r"\s+", " ", h).strip() for h in hints or [] if h and h.strip()]


def build(log=print):
    ids = crawl(log)
    ours = {}                                          # collection -> [(number, words)]
    for col in source.NAMES:
        ar_all, _ = source._edition(col, "ara")
        ours[col] = [(n, _words(h["text"])) for n, h in ar_all.items() if h["text"].strip()]
    vocab = {col: [(n, set(w)) for n, w in rows] for col, rows in ours.items()}
    index, kept = {}, {}
    for hid in ids:
        en = json.loads((CACHE / f"{hid}.en.json").read_text())
        ur = json.loads((CACHE / f"{hid}.ur.json").read_text())
        cols = WHERE.get((en.get("attribution") or "").strip().lower().rstrip("."))
        if not cols or (en.get("grade") or "").lower() not in ("authentic", "sahih"):
            continue
        theirs = _words(quoted(en.get("hadeeth_ar") or ""))
        if len(theirs) < 5:
            continue
        need = set(theirs)
        for col in cols:
            words = dict(ours[col])
            # quick filter on shared words, then the in-order check on the few that are left
            near = [n for n, s in vocab[col] if len(need & s) >= MIN_MATCH * len(need)]
            for n in near:
                share = match_share(theirs, words[n])
                if good_match(share, len(theirs)):
                    ref = f"{col}:{n}"
                    if share > index.get(ref, {}).get("share", 0):
                        index[ref] = {"id": hid, "share": round(share, 3)}
                        kept[hid] = (en, ur)
    content = {hid: {lang: {"title": d.get("title", "").strip(), "explanation": re.sub(r"\s+", " ", d.get("explanation") or "").strip(),
                            "lessons": _lessons(d.get("hints")), "attribution": d.get("attribution"), "grade": d.get("grade")}
                     for lang, d in (("en", en), ("ur", ur))} for hid, (en, ur) in kept.items()}
    INDEX.write_text(json.dumps({"source": "https://hadeethenc.com", "refs": dict(sorted(index.items())),
                                 "hadiths": content}, ensure_ascii=False, indent=0) + "\n", encoding="utf-8")
    log(f"{len(index)} of our narrations have a HadeethEnc explanation ({len(content)} HadeethEnc hadiths)")
    return index


@lru_cache(maxsize=1)
def _index():
    if not INDEX.exists():
        return {"refs": {}, "hadiths": {}}
    return json.loads(INDEX.read_text(encoding="utf-8"))


def for_ref(ref, lang="en"):
    """{'id', 'url', 'title', 'explanation', 'lessons', 'credit'} for a narration, or None if HadeethEnc has none."""
    m = _index()["refs"].get(ref)
    if not m:
        return None
    d = _index()["hadiths"][m["id"]].get(lang)
    if not d or not d["explanation"] or not d["lessons"]:
        return None
    return {**d, "id": m["id"], "url": page_url(m["id"], lang), "credit": CREDIT[lang], "source": SOURCE[lang]}


def video_lessons(e, max_words=45, max_count=3):
    """Whole lessons for the video (never cut): the first ones, in HadeethEnc's order, that fit the time."""
    out, words = [], 0
    for lesson in e["lessons"] if e else []:
        n = len(lesson.split())
        if words + n > max_words:
            if not out:
                continue                               # a long first lesson: try the next one
            break
        out.append(lesson)
        words += n
        if len(out) >= max_count:
            break
    return out


if __name__ == "__main__":
    if sys.argv[1:2] == ["build"]:
        build()
    else:
        print(__doc__)

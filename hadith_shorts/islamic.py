"""Real Islamic footage for the hadith Shorts' background: mosques, minarets, domes, lanterns, the Quran, prayer
beads, the crescent moon, geometric patterns and calligraphy. From Pixabay or Pexels (free to use; credited
anyway), Mixkit (free, no key) or clips the owner downloaded by hand.

No people, ever: a search for "mosque" also finds clips of worshippers, so nothing is used straight from a search.
Every clip is looked at first (a sheet of frames from start to end) and only the ones with no person in any frame
are approved into hadith_shorts/islamic_footage.json (kept in git: the clip's id, subject and credit). The videos
themselves live in data/footage/islamic/ (not in git) and are downloaded again by id when a machine lacks them.

  python -m hadith_shorts.islamic fetch              search Pixabay (PIXABAY_API_KEY) and Pexels (PEXELS_API_KEY)
                                                      and download candidates, each with a frame sheet in
                                                      data/footage/islamic/review/<id>.jpg to look at
  python -m hadith_shorts.islamic add <folder>       candidates from mp4 files downloaded by hand
  python -m hadith_shorts.islamic approve <subject> <id> [<id>...]     approve looked-at clips
  python -m hadith_shorts.islamic mixkit <subject> <number>:<page-slug> ...   approve looked-at Mixkit clips
  python -m hadith_shorts.islamic status             how many approved clips each subject has

Keys (free; never in git): ~/.quranreel-pixabay (pixabay.com/api/docs, shown there once logged in) and
~/.quranreel-pexels.
"""
import json
import os
import random
import subprocess
import sys
from pathlib import Path

import requests

from config import DATA

DIR = DATA / "footage" / "islamic"
REVIEW = DIR / "review"
APPROVED = Path(__file__).resolve().parent / "islamic_footage.json"
API = "https://api.pexels.com/videos"
SEARCH = {   # subject -> searches (people-free subjects; still every clip is looked at before use)
    "mosque": ["mosque dome", "mosque minaret sunset", "mosque architecture", "mosque at night", "minaret sky"],
    "mosque_inside": ["mosque interior", "mosque chandelier", "mosque arches", "mosque ceiling"],
    "lantern": ["ramadan lantern", "arabic lantern", "islamic lantern night"],
    "quran": ["quran", "quran book", "quran pages", "holy quran"],
    "beads": ["prayer beads", "tasbih", "misbaha"],
    "crescent": ["crescent moon", "crescent moon night sky"],
    "pattern": ["islamic pattern", "islamic geometric", "arabic calligraphy", "islamic art"],
    "makkah": ["mecca", "makkah clock tower", "kaaba"],
}
# what a hadith is about -> the subjects that suit it, best first (the rest of the approved subjects follow)
SUBJECTS = [
    (r"pray|prayer|prostrat|mosque|masjid|ablution|wudu|adhan|call to prayer", ["mosque_inside", "mosque", "beads"]),
    (r"qur'?an|recit|verse|surah", ["quran", "lantern", "mosque_inside"]),
    (r"remember|dhikr|glorif|subhan|praise", ["beads", "lantern", "mosque"]),
    (r"fast|ramadan|night|moon|tahajjud|laylat", ["crescent", "lantern", "mosque"]),
    (r"hajj|umrah|ka'?ba|mecca|makkah|pilgrim", ["makkah", "mosque"]),
    (r"knowledge|learn|teach|scholar|book", ["quran", "pattern", "mosque_inside"]),
]
UA = {"User-Agent": "QuranReelMaker/1.0 (https://quranreelmaker.xyz)"}


def _key(name):
    """PIXABAY_API_KEY / PEXELS_API_KEY from the environment, else from ~/.quranreel-pixabay / ~/.quranreel-pexels."""
    k = os.getenv(f"{name.upper()}_API_KEY")
    f = Path.home() / f".quranreel-{name}"
    if not k and f.exists():
        k = f.read_text().strip()
    return k or None


def approved():
    if not APPROVED.exists():
        return {}
    return json.loads(APPROVED.read_text(encoding="utf-8"))


def _file(v):
    """The portrait mp4 nearest 1080 wide."""
    files = [f for f in v.get("video_files", []) if f.get("width") and f.get("height") and f["height"] > f["width"]
             and 700 <= f["width"] <= 1440 and f.get("file_type") == "video/mp4"]
    return min(files, key=lambda f: abs(f["width"] - 1080)) if files else None


def _download(link, out):
    data = requests.get(link, timeout=180, headers=UA)
    data.raise_for_status()
    tmp = out.with_suffix(".part")
    tmp.write_bytes(data.content)
    ok = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name",
                         "-of", "csv=p=0", str(tmp)], capture_output=True, text=True).stdout.strip()
    if not ok:
        tmp.unlink(missing_ok=True)
        return False
    tmp.replace(out)
    return True


def sheet(clip, out, n=8):
    """n frames from start to end, side by side, to look at before approving."""
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(clip)],
                       capture_output=True, text=True)
    dur = float(r.stdout.strip() or 0)
    fps = max(0.05, n / max(dur, 1))
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(clip), "-vf",
                    f"fps={fps:.4f},scale=200:-2,tile={n}x1", "-frames:v", "1", str(out)], check=True)


def _pexels(q):
    """[(id, subject-less meta, download link)] for a Pexels search."""
    r = requests.get(f"{API}/search", headers={"Authorization": _key("pexels"), **UA}, timeout=30,
                     params={"query": q, "orientation": "portrait", "size": "medium", "per_page": 15})
    r.raise_for_status()
    for v in r.json().get("videos", []):
        f = _file(v)
        if f and v.get("duration", 0) >= 7:
            yield f"pexels-{v['id']}", {"by": v.get("user", {}).get("name", ""), "url": v.get("url", ""),
                                        "source": "Pexels"}, f["link"]


def _pixabay_link(hit):
    vids = hit.get("videos") or {}
    for size in ("large", "medium"):                      # 1920 or 1280 wide: enough for a 1080x1920 crop
        v = vids.get(size) or {}
        if v.get("url") and (v.get("height") or 0) >= 720:
            return v["url"]
    return None


def _pixabay(q, vid=None):
    params = {"key": _key("pixabay"), "safesearch": "true"}
    params.update({"id": vid} if vid else {"q": q, "per_page": 20, "video_type": "film"})
    r = requests.get("https://pixabay.com/api/videos/", params=params, headers=UA, timeout=30)
    r.raise_for_status()
    for hit in r.json().get("hits", []):
        link = _pixabay_link(hit)
        if link and hit.get("duration", 0) >= 7:
            yield f"pixabay-{hit['id']}", {"by": hit.get("user", ""), "url": hit.get("pageURL", ""),
                                           "source": "Pixabay"}, link


def _candidate(cid, meta, subject, q, link=None, src=None):
    clip = DIR / f"{cid}.mp4"
    if not clip.exists():
        if src:
            import shutil
            shutil.copyfile(src, clip)
        elif not _download(link, clip):
            return False
    (REVIEW / f"{cid}.json").write_text(json.dumps({**meta, "subject": subject, "query": q}))
    sheet(clip, REVIEW / f"{cid}.jpg")
    return True


def fetch(per_query=5, log=print):
    """Candidates for every subject, each with a frame sheet in data/footage/islamic/review/."""
    REVIEW.mkdir(parents=True, exist_ok=True)
    sources = [f for name, f in (("pixabay", _pixabay), ("pexels", _pexels)) if _key(name)]
    if not sources:
        raise SystemExit("no key: save a Pixabay key in ~/.quranreel-pixabay (or a Pexels key in ~/.quranreel-pexels)")
    known, seen = approved(), set()
    for subject, queries in SEARCH.items():
        for q in queries:
            for search in sources:
                got = 0
                try:
                    for cid, meta, link in search(q):
                        if cid in seen or cid in known:
                            continue
                        seen.add(cid)
                        if _candidate(cid, meta, subject, q, link):
                            got += 1
                        if got >= per_query:
                            break
                except requests.RequestException as e:
                    log(f"{subject} / {q}: search failed ({e.__class__.__name__})")
                log(f"{subject} / {q} ({search.__name__[1:]}): {got} candidates")


def add(folder, log=print):
    """Candidates from mp4 files the owner downloaded by hand (named by their content, so adding twice is harmless)."""
    import hashlib
    REVIEW.mkdir(parents=True, exist_ok=True)
    n = 0
    for f in sorted(Path(folder).expanduser().glob("*")):
        if f.suffix.lower() not in (".mp4", ".mov", ".m4v"):
            continue
        cid = "local-" + hashlib.sha1(f.read_bytes()).hexdigest()[:12]
        meta = {"by": "", "url": "", "source": "Pexels" if "pexels" in f.name.lower() else "",
                "file": f.name}
        if _candidate(cid, meta, "", "", src=f):
            n += 1
    log(f"{n} clips added for review")


def approve(subject, ids):
    data = approved()
    for vid in ids:
        meta = json.loads((REVIEW / f"{vid}.json").read_text())
        data[vid] = {"subject": subject, "by": meta.get("by", ""), "url": meta.get("url", ""),
                     "source": meta.get("source", "")}
    APPROVED.write_text(json.dumps(dict(sorted(data.items())), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def clip(vid):
    """(path, credit) of an approved clip, downloading it again (by its id) if this machine doesn't have it.
    A clip downloaded by hand is only on the Mac that has it."""
    meta = approved().get(vid)
    if not meta:
        return None, None
    out = DIR / f"{vid}.mp4"
    if not out.exists():
        kind, _, num = vid.partition("-")
        try:
            if kind == "mixkit":
                DIR.mkdir(parents=True, exist_ok=True)
                ok = any(_download(_mixkit_link(num, q), out) for q in (1080, 720) if _exists(_mixkit_link(num, q)))
                return (out, _credit(meta)) if ok else (None, None)
            if kind == "pixabay" and _key("pixabay"):
                link = next((l for _, _, l in _pixabay(None, vid=num)), None)
            elif kind == "pexels" and _key("pexels"):
                r = requests.get(f"{API}/videos/{num}", headers={"Authorization": _key("pexels"), **UA}, timeout=30)
                r.raise_for_status()
                link = (_file(r.json()) or {}).get("link")
            else:
                return None, None
            DIR.mkdir(parents=True, exist_ok=True)
            if not link or not _download(link, out):
                return None, None
        except (requests.RequestException, ValueError, KeyError):
            return None, None
    return out, _credit(meta)


def _credit(meta):
    return {"by": meta.get("by", ""), "url": meta.get("url", ""), "source": meta.get("source", "")}


def _mixkit_link(num, q):
    return f"https://assets.mixkit.co/videos/{num}/{num}-{q}.mp4"


def _exists(url):
    try:
        return requests.head(url, headers=UA, timeout=20, allow_redirects=True).status_code == 200
    except requests.RequestException:
        return False


def mixkit(subject, items):
    """Approve Mixkit clips that were looked at frame by frame ("<number>:<page-slug>"); Mixkit's free licence
    allows them in videos, credit not required (given anyway)."""
    data = approved()
    for item in items:
        num, _, slug = item.partition(":")
        data[f"mixkit-{num}"] = {"subject": subject, "by": "Mixkit",
                                 "url": f"https://mixkit.co/free-stock-video/{slug}-{num}/", "source": "Mixkit"}
    APPROVED.write_text(json.dumps(dict(sorted(data.items())), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def pick(english, n, seed):
    """n approved clip ids for a hadith: subjects that suit what it talks about first, a different choice for
    each hadith (seeded), never the same clip twice in one video."""
    import re
    by_subject = {}
    for vid, m in sorted(approved().items()):
        by_subject.setdefault(m["subject"], []).append(vid)
    if not by_subject:
        return []
    low = (english or "").lower()
    order = []
    for rx, subjects in SUBJECTS:
        if re.search(rx, low):
            order += [s for s in subjects if s not in order]
    rng = random.Random(seed)
    rest = [s for s in by_subject if s not in order]
    rng.shuffle(rest)
    order = [s for s in order + rest if s in by_subject]
    pools = {s: rng.sample(v, len(v)) for s, v in by_subject.items()}
    out = []
    while len(out) < n and any(pools.values()):
        for s in order:
            if pools[s] and len(out) < n:
                out.append(pools[s].pop())
    return out


def status():
    counts = {}
    for m in approved().values():
        counts[m["subject"]] = counts.get(m["subject"], 0) + 1
    for s in SEARCH:
        print(f"{s:14} {counts.get(s, 0)} approved")


if __name__ == "__main__":
    cmd = sys.argv[1:2]
    if cmd == ["fetch"]:
        fetch()
    elif cmd == ["add"] and len(sys.argv) > 2:
        add(sys.argv[2])
    elif cmd == ["mixkit"] and len(sys.argv) > 3:
        mixkit(sys.argv[2], sys.argv[3:])
    elif cmd == ["approve"] and len(sys.argv) > 3:
        approve(sys.argv[2], sys.argv[3:])
    elif cmd == ["status"]:
        status()
    else:
        print(__doc__)

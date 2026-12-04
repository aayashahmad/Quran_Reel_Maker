"""Real Islamic footage for the hadith Shorts' background: mosques, minarets, domes, lanterns, the Quran, prayer
beads, the crescent moon, geometric patterns and calligraphy. From Pexels (free to use; credited anyway).

No people, ever: a search for "mosque" also finds clips of worshippers, so nothing is used straight from a search.
Every clip is looked at first (a sheet of frames from start to end) and only the ones with no person in any frame
are approved into hadith_shorts/islamic_footage.json (kept in git: the Pexels id, the subject and the credit).
The videos themselves are downloaded on demand into data/footage/islamic/ (not in git).

  python -m hadith_shorts.islamic fetch      search and download candidates, with a frame sheet for each
                                              (data/footage/islamic/review/<id>.jpg) to look at
  python -m hadith_shorts.islamic approve <subject> <id> [<id>...]     approve looked-at clips
  python -m hadith_shorts.islamic status     how many approved clips each subject has

Needs PEXELS_API_KEY (free: pexels.com/api), saved on the Mac in ~/.quranreel-pexels.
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


def _key():
    k = os.getenv("PEXELS_API_KEY")
    if not k:
        raise SystemExit("PEXELS_API_KEY is not set (save it in ~/.quranreel-pexels)")
    return k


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


def fetch(per_query=6, log=print):
    """Candidates for every subject, each with a frame sheet in data/footage/islamic/review/."""
    REVIEW.mkdir(parents=True, exist_ok=True)
    known = approved()
    seen = set()
    for subject, queries in SEARCH.items():
        for q in queries:
            r = requests.get(f"{API}/search", headers={"Authorization": _key(), **UA}, timeout=30,
                             params={"query": q, "orientation": "portrait", "size": "medium", "per_page": 15})
            r.raise_for_status()
            got = 0
            for v in r.json().get("videos", []):
                vid = str(v["id"])
                if vid in seen or vid in known or v.get("duration", 0) < 7:
                    continue
                f = _file(v)
                if not f:
                    continue
                seen.add(vid)
                clip = DIR / f"{vid}.mp4"
                if not clip.exists() and not _download(f["link"], clip):
                    continue
                (REVIEW / f"{vid}.json").write_text(json.dumps({"subject": subject, "query": q,
                                                                "by": v.get("user", {}).get("name", ""),
                                                                "url": v.get("url", "")}))
                sheet(clip, REVIEW / f"{vid}.jpg")
                got += 1
                if got >= per_query:
                    break
            log(f"{subject} / {q}: {got} candidates")


def approve(subject, ids):
    data = approved()
    for vid in ids:
        meta = json.loads((REVIEW / f"{vid}.json").read_text())
        data[vid] = {"subject": subject, "by": meta["by"], "url": meta["url"]}
    APPROVED.write_text(json.dumps(dict(sorted(data.items())), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def clip(vid):
    """(path, credit) of an approved clip, downloading it again if this machine doesn't have it."""
    meta = approved().get(vid)
    if not meta:
        return None, None
    out = DIR / f"{vid}.mp4"
    if not out.exists():
        if not os.getenv("PEXELS_API_KEY"):
            return None, None
        DIR.mkdir(parents=True, exist_ok=True)
        try:
            r = requests.get(f"{API}/videos/{vid}", headers={"Authorization": os.environ["PEXELS_API_KEY"], **UA},
                             timeout=30)
            r.raise_for_status()
            f = _file(r.json())
            if not f or not _download(f["link"], out):
                return None, None
        except (requests.RequestException, ValueError, KeyError):
            return None, None
    return out, {"by": meta["by"], "url": meta["url"], "source": "Pexels"}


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
    elif cmd == ["approve"] and len(sys.argv) > 3:
        approve(sys.argv[2], sys.argv[3:])
    elif cmd == ["status"]:
        status()
    else:
        print(__doc__)

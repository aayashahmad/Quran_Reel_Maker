"""Post the daily hadith video to Instagram as a Reel (Instagram API with Instagram Login, the official way; it
needs an Instagram Professional account: Business or Creator). Only Instagram: nothing goes to Facebook.

The login is a long-lived access token that the owner makes in their own Meta app and saves on the Mac (never
in git, never printed):

  ~/.quranreel-instagram      {"token": "IGAA..."}          (chmod 600)

The token lasts 60 days; every run refreshes it when it is more than a week old, so it never runs out while the
Mac posts. The video file is uploaded straight to Instagram (resumable upload), so no public link is needed.

  python -m hadith_shorts.instagram check     is the login good? (shows the account, posts nothing)
"""
import json
import os
import sys
import time
from pathlib import Path

import requests

from hadith_shorts import source

CONFIG = Path(os.getenv("INSTAGRAM_CONFIG", str(Path.home() / ".quranreel-instagram")))
VERSION = os.getenv("IG_API_VERSION", "v23.0")
GRAPH = f"https://graph.instagram.com/{VERSION}"
REFRESH_AFTER = 7 * 86400
HASHTAGS = {"en": "#hadith #sahihhadith #sunnah #prophetmuhammad #islam #muslim #islamicreminder #dailyhadith #reels",
            "ur": "#حدیث #hadith #urduhadith #sahihhadith #sunnah #islam #muslim #islamicreminder #reels"}
FOLLOW = {"en": "Follow for one sahih hadith every day 🤍 Share it with someone who needs it.",
          "ur": "روزانہ ایک صحیح حدیث کے لیے فالو کریں 🤍 کسی کو بھیجیں جسے اس کی ضرورت ہو۔"}
NOT_FATWA = {"en": "The hadith as narrated, not a fatwa: for rulings ask a qualified scholar.",
             "ur": "یہ حدیث جیسی روایت ہوئی ویسی ہے، فتویٰ نہیں۔ شرعی مسئلے کے لیے مستند عالم سے پوچھیں۔"}


class InstagramError(Exception):
    pass


def configured():
    return CONFIG.exists()


def _load():
    try:
        c = json.loads(CONFIG.read_text())
    except (OSError, ValueError):
        raise InstagramError(f"{CONFIG} is not valid JSON like {{\"token\": \"...\"}}")
    if not c.get("token"):
        raise InstagramError(f"{CONFIG} has no token")
    return c


def _save(c):
    CONFIG.write_text(json.dumps(c))
    os.chmod(CONFIG, 0o600)


def _check(r):
    """The JSON answer, or an error with Instagram's message (never the request URL: it holds the token)."""
    try:
        d = r.json()
    except ValueError:
        d = {}
    if r.status_code >= 400 or "error" in d:
        err = d.get("error") or {}
        raise InstagramError(f"Instagram answered {r.status_code}: {err.get('message') or r.text[:200]} "
                             f"(code {err.get('code')}, {err.get('error_subcode')})")
    return d


def login():
    """(token, Instagram user id), refreshing the 60-day token when it is a week old."""
    c = _load()
    now = time.time()
    if now - c.get("refreshed", 0) > REFRESH_AFTER:
        try:
            d = _check(requests.get("https://graph.instagram.com/refresh_access_token",
                                    params={"grant_type": "ig_refresh_token", "access_token": c["token"]}, timeout=30))
            c["token"], c["refreshed"] = d["access_token"], now
            c["expires"] = now + int(d.get("expires_in", 0))
            _save(c)
        except (InstagramError, requests.RequestException, KeyError) as e:
            if c.get("expires") and c["expires"] < now:
                raise InstagramError(f"the Instagram token has run out and could not be refreshed ({e})")
            # a token younger than a day can't be refreshed yet: use it as it is
    if not c.get("user_id"):
        d = _check(requests.get(f"{GRAPH}/me", params={"fields": "user_id,username", "access_token": c["token"]},
                                timeout=30))
        c["user_id"], c["username"] = d["user_id"], d.get("username")
        _save(c)
    return c["token"], c["user_id"]


def caption(h, lang, e=None, limit=2200):
    """The Reel's caption: the Prophet's ﷺ words, the reference, HadeethEnc's lessons (whole, with credit, only
    when they fit) and the hashtags. Instagram allows 2,200 characters."""
    words = source.key_words(h, lang, 40)
    said = {"en": "The Prophet ﷺ said:", "ur": "رسول اللہ ﷺ نے فرمایا:"}[lang]
    ref = f"{('صحیح بخاری' if h.collection == 'bukhari' else 'صحیح مسلم')} {h.display_number}" if lang == "ur" else h.citation
    text = h.urdu if lang == "ur" else h.english
    head = [f"{said} “{words}”" if words else ref, "", text, "", f"📖 {ref}", h.url]
    tail = ["", FOLLOW[lang], NOT_FATWA[lang], "", HASHTAGS[lang]]
    blocks = []
    if e:
        title = {"en": "Lessons from this hadith", "ur": "اس حدیث کے فوائد"}[lang]
        src = e.get("source", "HadeethEnc.com")
        blocks.append(["", f"✨ {title}:"] + [f"• {x}" for x in e["lessons"]] + [f"— {src}: {e['url']}"])
        blocks.append(["", f"✨ {title}: {e['url']} — {src}"])
    for block in blocks + [[]]:
        out = "\n".join(head + block + tail)
        if len(out) <= limit:
            return out
    out = "\n".join([head[0], "", f"📖 {ref}", h.url] + tail)
    return out[:limit]


def post_reel(path, text, log=print, wait=900):
    """Upload the video as a Reel and publish it. Returns the Instagram media id."""
    token, uid = login()
    size = Path(path).stat().st_size
    d = _check(requests.post(f"{GRAPH}/{uid}/media", data={"media_type": "REELS", "upload_type": "resumable",
                                                            "caption": text, "share_to_feed": "true",
                                                            "access_token": token}, timeout=60))
    container, uri = d["id"], d.get("uri") or f"https://rupload.facebook.com/ig-api-upload/{VERSION}/{d['id']}"
    with open(path, "rb") as f:
        _check(requests.post(uri, data=f, timeout=600, headers={"Authorization": f"OAuth {token}", "offset": "0",
                                                                "file_size": str(size)}))
    t0 = time.time()
    while True:                                          # Instagram processes the video before it can be published
        s = _check(requests.get(f"{GRAPH}/{container}", params={"fields": "status_code,status", "access_token": token},
                                timeout=30))
        if s.get("status_code") == "FINISHED":
            break
        if s.get("status_code") in ("ERROR", "EXPIRED"):
            raise InstagramError(f"Instagram could not process the video: {s.get('status')}")
        if time.time() - t0 > wait:
            raise InstagramError("Instagram took too long to process the video")
        time.sleep(10)
    d = _check(requests.post(f"{GRAPH}/{uid}/media_publish", data={"creation_id": container, "access_token": token},
                             timeout=60))
    log(f"Instagram Reel published (media {d['id']})")
    return d["id"]


def check():
    if not configured():
        print(f"No Instagram login yet: save your token in {CONFIG} as {{\"token\": \"...\"}}")
        return 1
    token, uid = login()
    d = _check(requests.get(f"{GRAPH}/me", params={"fields": "user_id,username,account_type,media_count",
                                                     "access_token": token}, timeout=30))
    print(f"Instagram login works: @{d.get('username')} ({d.get('account_type')}, {d.get('media_count')} posts), "
          f"user id {uid}. Reels will be posted after each YouTube upload.")
    return 0


if __name__ == "__main__":
    sys.exit(check() if sys.argv[1:2] == ["check"] else print(__doc__) or 0)

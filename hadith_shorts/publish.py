"""YouTube title, description and tags, and the upload (YouTube Data API v3, the same OAuth login as the
Quran poster: token.json locally or the YT_TOKEN_JSON secret on GitHub). Uploads retry temporary errors;
a video is marked 'uploading' before the upload starts, so a crash never leads to a second copy."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from hadith_shorts import settings, source

HASHTAGS = "#SahihHadith #DailyHadith #Hadith #IslamicShorts #Sunnah #Islam #Shorts"


UR_NAMES = {"bukhari": "صحیح بخاری", "muslim": "صحیح مسلم"}
HASHTAGS_UR = "#حدیث #SahihHadith #DailyHadith #UrduHadith #IslamicShorts #Islam #Shorts"


LESSONS_HEAD = {"en": "Lessons from this hadith", "ur": "اس حدیث کے فوائد"}
EXPLAIN_HEAD = {"en": "Explanation", "ur": "شرح"}
READ_MORE = {"en": "The full explanation", "ur": "مکمل شرح"}


def explanation_lines(e, lang, whole=True):
    """HadeethEnc's lessons and explanation, unchanged, with its name and the hadith's page (nothing is cut: when
    the text does not fit, it is left out and the link is given instead)."""
    if not e:
        return []
    src = e.get("source", "HadeethEnc.com")
    head = f"{LESSONS_HEAD[lang]}، {src} سے:" if lang == "ur" else f"{LESSONS_HEAD[lang]}, from {src}:"
    out = ["", head] + [f"• {x}" for x in e["lessons"]]
    if whole:
        out += ["", f"{EXPLAIN_HEAD[lang]}:", e["explanation"]]
    return out + [f"{READ_MORE[lang]}: {e['url']}" if not whole else f"Source: {e['url']}"]


def fit_description(head, tail, e, lang):
    for variant in ((True, True), (True, False), (False, False)):
        block = explanation_lines(e, lang, variant[1]) if variant[0] else (
            ["", f"{READ_MORE[lang]} ({e.get('source', 'HadeethEnc.com')}): {e['url']}"] if e else [])
        desc = "\n".join(l for l in head + block + tail if l is not None)
        if len(desc) <= 4900:
            return desc
    return desc[:4900]


def metadata(h, title, lang="en", explanation=None):
    if lang == "ur":
        return metadata_ur(h, title, explanation)
    yt_title = hook_title(source.key_words(h), f" | {h.citation}") \
        or f"{title} | {h.citation} | Daily Sahih Hadith #Shorts"
    if len(yt_title) > 100:
        yt_title = f"{title} | {h.citation} #Shorts"[:100]
    lines = [f"The Prophet ﷺ said: \"{source.key_words(h, max_words=40)}\"" if source.key_words(h) else
             f"{title}: an authentic hadith from {source.NAMES[h.collection]}.", "",
             h.english, "", h.arabic + (" (the Prophet's ﷺ words, from the full narration)" if h.arabic_is_excerpt else ""), "",
             f"Reference: {h.citation}" + (f", {h.book}" if h.book else ""),
             f"Source: {h.url}",
             f"English translation: {h.translator}. Arabic and English text: {source.DATASET}.",
             "Narration: AI voice (Microsoft Edge neural text-to-speech)." if settings.TTS_ENGINE == "edge" else ""]
    tail = ["", "Follow for one sahih hadith every day. Share it with someone who needs it.", "",
            "This is the hadith as narrated, not a fatwa: for rulings ask a qualified scholar.",
            "", "Make your own Quran reels, free: https://quranreelmaker.xyz", "", HASHTAGS]
    desc = fit_description(lines, tail, explanation, "en")
    tags = ["Sahih Hadith", "Daily Hadith", "Hadith", source.NAMES[h.collection], title.replace("On ", ""),
            "Hadith in English", "Islamic Shorts", "Sunnah", "Prophet Muhammad", "Islam"]
    return yt_title, desc, tags


def hook_title(words, tail):
    """The Prophet's ﷺ words first (what makes someone stop), then the reference: shortened at a word, with …"""
    if not words:
        return None
    room = 100 - len(tail) - 2
    cut = words.endswith("…")
    words = words.replace(" …", "")
    if len(words) > room:
        words, cut = words[:room - 2].rsplit(" ", 1)[0].rstrip(",;:"), True
    if cut:
        words += " …"
    return f"“{words}”{tail}"


def publish_at(day):
    """RFC 3339 time to publish (for a scheduled public video), or None to publish at once."""
    if not settings.PUBLISH_TIME or settings.YOUTUBE_PRIVACY_STATUS != "public" or "#" in day:
        return None                                  # (only the day's first video is scheduled)
    hh, mm = (int(x) for x in settings.PUBLISH_TIME.split(":"))
    tz = ZoneInfo(settings.TIMEZONE)
    when = datetime.fromisoformat(day).replace(hour=hh, minute=mm, tzinfo=tz)
    if when <= datetime.now(tz) + timedelta(minutes=15):
        return None
    return when.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ")


def upload(path, title, desc, tags, thumbnail=None, when=None):
    """Upload and return the video id. Scheduled videos are uploaded private with publishAt (YouTube's rule)."""
    from googleapiclient.discovery import build
    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload
    from youtube_upload import _creds

    status = {"privacyStatus": "private" if when else settings.YOUTUBE_PRIVACY_STATUS, "selfDeclaredMadeForKids": False}
    if when:
        status["publishAt"] = when
    yt = build("youtube", "v3", credentials=_creds(), cache_discovery=False)
    req = yt.videos().insert(part="snippet,status", media_body=MediaFileUpload(str(path), mimetype="video/mp4", resumable=True),
                             body={"snippet": {"title": title, "description": desc, "tags": tags, "categoryId": "27"},
                                   "status": status})
    resp = None
    while resp is None:
        _, resp = req.next_chunk(num_retries=5)       # retries 5xx and network errors with back-off
    vid = resp["id"]
    if thumbnail:
        try:
            yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(thumbnail), mimetype="image/jpeg")).execute()
        except HttpError as e:
            print(f"Thumbnail not set (needs a phone-verified channel): {e.reason if hasattr(e, 'reason') else e}")
    return vid


def metadata_ur(h, title, explanation=None):
    yt_title = hook_title(source.key_words(h, "ur"), f" | {UR_NAMES[h.collection]} {h.display_number}") \
        or f"{title} | {UR_NAMES[h.collection]} {h.display_number} | روزانہ حدیث #Shorts"[:100]
    lines = [f"رسول اللہ ﷺ نے فرمایا: {source.key_words(h, 'ur', 40)}" if source.key_words(h, "ur") else
             f"{title}: {UR_NAMES[h.collection]} سے ایک صحیح حدیث۔", "",
             h.urdu + (" (رسول اللہ ﷺ کے الفاظ، مکمل روایت میں سے)" if h.urdu != h.urdu_full else ""), "",
             h.arabic, "",
             f"حوالہ: {h.citation}" + (f", {h.book}" if h.book else ""),
             f"Source: {h.url}",
             f"Urdu translation: {source.URDU_SOURCE}. Arabic: {source.DATASET}.",
             "Narration: AI voice (Microsoft Edge neural text-to-speech)." if settings.TTS_ENGINE == "edge" else ""]
    tail = ["", "روزانہ ایک صحیح حدیث کے لیے فالو کریں، اور کسی کو بھیجیں جسے اس کی ضرورت ہو۔", "",
            "یہ حدیث جیسی روایت ہوئی ویسی پیش کی گئی ہے، فتویٰ نہیں۔ شرعی مسئلے کے لیے مستند عالم سے پوچھیں۔",
            "", "اپنی قرآن ریل مفت بنائیں: https://quranreelmaker.xyz", "", HASHTAGS_UR]
    tags = ["حدیث", "صحیح حدیث", "Urdu Hadith", "Hadith in Urdu", "Sahih Hadith", "Daily Hadith", source.NAMES[h.collection],
            UR_NAMES[h.collection], "Islamic Shorts", "Islam"]
    return yt_title, fit_description(lines, tail, explanation, "ur"), tags

"""Draws the text layers and puts the video together with FFmpeg: an animated background (the site's own
procedural loops, with a slow camera move and a colour grade per theme), the text layers timed to the narration,
and the narration audio. Output: 1080x1920 H.264 + AAC MP4, plus a thumbnail and a metadata JSON."""
import json
import re
import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw

import backgrounds
import video
from video import font, shape, text_w, wrap, GOLD, GOLD2, WHITE, MUTED
from hadith_shorts import settings, source, themes, tts

W, H = settings.VIDEO_WIDTH, settings.VIDEO_HEIGHT
AR_FONT, EN_FONT, UR_FONT = "Amiri-Regular.ttf", "Amiri-Regular.ttf", "NotoNastaliqUrdu.ttf"
TEXT = {"en": {"head": "DAILY SAHIH HADITH", "excerpt": "(the Prophet's ﷺ words, from the full narration)",
               "share": "Follow for a sahih hadith every day", "said": "The Prophet ﷺ said",
               "lessons": "LESSONS FROM THIS HADITH", "lessons_say": "Lessons from this hadith.",
               "credit": "Explanation and lessons", "more": "Full explanation in the description"},
        "ur": {"head": "روزانہ صحیح حدیث", "excerpt": "(رسول اللہ ﷺ کے الفاظ، مکمل روایت میں سے)",
               "share": "روزانہ ایک صحیح حدیث کے لیے فالو کریں", "said": "رسول اللہ ﷺ نے فرمایا",
               "lessons": "اس حدیث کے فوائد", "lessons_say": "اس حدیث کے فوائد۔",
               "credit": "شرح اور فوائد", "more": "مکمل شرح ڈسکرپشن میں"}}
INTRO, OUTRO = 2.0, 3.5      # the first second decides if a Short is watched: the Prophet's ﷺ words at once
WITH_LESSONS_MAX = 60.0      # with the lessons a Short stays within a minute (whole lessons are left out, never cut)
DIMMED = (165, 185, 175)
FADE = 0.6
# voice polish: remove rumble and hiss, a little less boom, a little more presence (clear words), gentle
# compression, and YouTube's loudness standard (-14 LUFS) so it sounds full on phones
CLEAR_VOICE = ("highpass=f=70,lowpass=f=11000,equalizer=f=180:t=q:w=1:g=-2,equalizer=f=3200:t=q:w=1.2:g=3,"
               "acompressor=threshold=-20dB:ratio=2.5:attack=8:release=120:makeup=2,loudnorm=I=-14:TP=-1.5:LRA=9")


def _fit(text, fname, max_w, max_h, size, min_size, lh, rtl):
    while True:
        f = font(fname, size)
        lines = wrap(text, f, max_w, rtl, "ar" if rtl else None)
        if len(lines) * size * lh <= max_h or size <= min_size:
            return f, size, lines
        size -= 2


def _center(d, text, fname, size, y, color, rtl=False, lang="ar", width=None):
    width = width or W
    f = font(fname, size)
    s = shape(text) if rtl else text
    w = text_w(f, s, rtl, lang)
    d.text(((width - w) / 2, y), s, font=f, fill=color, **(dict(direction="rtl", language=lang) if rtl and video.RAQM else {}))


def _say(d, text, size, y, color, lang, width=None):
    """A centred line in the video's language (Urdu in Nastaliq)."""
    if lang == "ur":
        _center(d, text, UR_FONT, size, y, color, rtl=True, lang="ur", width=width)
    else:
        _center(d, text, EN_FONT, size, y, color, width=width)


def _arabic(d, text, y, max_h, size=58, min_size=36, color=WHITE):
    f, size, lines = _fit(text, AR_FONT, W - 160, max_h, size, min_size, 1.85, True)
    for ln in lines:
        s = shape(ln)
        w = text_w(f, s, True, "ar")
        d.text(((W - w) / 2, y), s, font=f, fill=color, **(dict(direction="rtl", language="ar") if video.RAQM else {}))
        y += int(size * 1.85)
    return y


def _english(d, parts, lit, y, max_h):
    """The whole translation, the part being read in bright white, the rest dimmed."""
    text = " ".join(parts)
    f, size, _ = _fit(text, EN_FONT, W - 150, max_h, 46, 30, 1.45, False)
    space = text_w(f, " ", False)
    line_h = int(size * 1.45)
    words = [(w, i) for i, p in enumerate(parts) for w in p.split()]
    lines, cur, cur_w = [], [], 0
    for w, i in words:
        ww = text_w(f, w, False)
        if cur and cur_w + space + ww > W - 150:
            lines.append((cur, cur_w))
            cur, cur_w = [], 0
        cur_w += (space if cur else 0) + ww
        cur.append((w, i, ww))
    if cur:
        lines.append((cur, cur_w))
    for line, lw in lines:
        x = (W - lw) / 2
        for w, i, ww in line:
            d.text((x, y), w, font=f, fill=WHITE if i == lit else DIMMED if lit is not None else WHITE)
            x += ww + space
        y += line_h
    return y


def _urdu(d, parts, lit, y, max_h):
    """The Urdu translation right to left in Nastaliq, the part being read bright, the rest dimmed."""
    text = " ".join(parts)
    lh = 2.15
    f, size, _ = _fit(text, UR_FONT, W - 150, max_h, 44, 28, lh, True)
    kw = dict(direction="rtl", language="ur") if video.RAQM else {}
    width = lambda s: text_w(f, shape(s), True, "ur")
    space = width("ا ا") - 2 * width("ا")
    words = [(w, i) for i, p in enumerate(parts) for w in p.split()]
    lines, cur, cur_w = [], [], 0
    for w, i in words:
        ww = width(w)
        if cur and cur_w + space + ww > W - 150:
            lines.append((cur, cur_w))
            cur, cur_w = [], 0
        cur_w += (space if cur else 0) + ww
        cur.append((w, i, ww))
    if cur:
        lines.append((cur, cur_w))
    for line, lw in lines:
        x = (W + lw) / 2                                  # right edge: Urdu runs right to left
        for w, i, ww in line:
            x -= ww
            d.text((x, y), shape(w), font=f, fill=WHITE if i == lit else DIMMED if lit is not None else WHITE, **kw)
            x -= space
        y += int(size * lh)
    return y


# ---- speech bubbles (English): the hadith's own words, what is said inside "..." drawn in a bubble ----
BUBBLE_FILL, BUBBLE_DIM = (14, 26, 24, 215), (150, 165, 158)


def bubble_blocks(english, parts):
    """The English as [(kind, [(word, part)])], kind "say" for words inside double quotes (the quote marks
    dropped: the bubble shows it is speech), "tell" for the narration around them. None when the words can't be
    lined up with the spoken parts or nothing is quoted."""
    tokens = english.split()
    owner = [i for i, p in enumerate(parts) for _ in p.split()]
    if len(owner) != len(tokens) or [w for p in parts for w in p.split()] != tokens:
        return None
    blocks, inside = [], False
    for tok, part in zip(tokens, owner):
        n_open, n_plain = tok.count("\u201c"), tok.count('"')
        say = inside or n_open > 0 or (n_plain and not inside and tok.lstrip("(").startswith('"'))
        for ch in tok:                                   # the quote state after this word
            if ch == "\u201c":
                inside = True
            elif ch == "\u201d":
                inside = False
            elif ch == '"':
                inside = not inside
        word = re.sub('["\u201c\u201d]', "", tok) if say else tok
        if not word:
            continue
        kind = "say" if say else "tell"
        if blocks and blocks[-1][0] == kind:
            blocks[-1][1].append((word, part))
        else:
            blocks.append((kind, [(word, part)]))
    if not any(k == "say" for k, _ in blocks):
        return None
    out = []
    for k, ws in blocks:
        merged = []
        for w, i in ws:
            w = re.sub(r":(?=[A-Za-z`'])", ": ", w.replace("(\ufdfa)", "\ufdfa"))   # "Huraira:Allah's" in the source
            if merged and w.startswith("\ufdfa"):
                merged[-1] = (merged[-1][0] + "\u00a0" + w, merged[-1][1])          # ﷺ stays with its word
            else:
                merged.append((w, i))
        out.append((k, merged))
    return out


def _word_lines(f, words, max_w):
    space = text_w(f, " ", False)
    lines, cur, cur_w = [], [], 0
    for w, i in words:
        ww = text_w(f, w, False)
        if cur and cur_w + space + ww > max_w:
            lines.append((cur, cur_w))
            cur, cur_w = [], 0
        cur_w += (space if cur else 0) + ww
        cur.append((w, i, ww))
    if cur:
        lines.append((cur, cur_w))
    return lines, space


def _bubbles(img, d, blocks, lit, y, max_h):
    """Narration as plain lines, each quote in a rounded bubble whose tail points up to the words that
    introduce it. The part being read is bright, the rest dimmed; the size shrinks until all of it fits."""
    pad, gap, inner = 38, 26, W - 150 - 2 * 38
    total = 0
    for size in range(46, 31, -2):                       # never smaller than easy reading on a phone
        f, lh = font(EN_FONT, size), int(size * 1.45)
        laid = []
        for kind, words in blocks:
            lines, space = _word_lines(f, words, inner if kind == "say" else W - 150)
            h_ = len(lines) * lh + (2 * pad if kind == "say" else 0)
            laid.append((kind, lines, space, h_))
        total = sum(h_ for *_, h_ in laid) + gap * (len(laid) - 1)
        if total <= max_h:
            break
    else:
        return None                                      # too long for bubbles: the plain layout instead
    y += max(0, (max_h - total) // 3)                   # a little above the middle of the free space
    for kind, lines, space, h_ in laid:
        if kind == "say":
            x0, x1 = 75, W - 75
            here = any(i == lit for line, _ in lines for _, i, _ in line)
            edge = GOLD2 if here else GOLD
            d.rounded_rectangle([x0, y, x1, y + h_], radius=34, fill=BUBBLE_FILL, outline=edge, width=4 if here else 3)
            tx = W // 2
            d.polygon([(tx - 26, y + 2), (tx + 26, y + 2), (tx, y - 30)], fill=BUBBLE_FILL)   # the tail
            d.line([(tx - 26, y), (tx, y - 30), (tx + 26, y)], fill=edge, width=4 if here else 3)
            ty = y + pad
        else:
            ty = y
        for line, lw in lines:
            x = (W - lw) / 2
            for w, i, ww in line:
                c = (WHITE if i == lit else BUBBLE_DIM) if kind == "say" else (GOLD2 if i == lit else MUTED)
                d.text((x, ty), w, font=f, fill=WHITE if lit is None else c)
                x += ww + space
            ty += lh
        y += h_ + gap
    return y


def _layer():
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    return img, ImageDraw.Draw(img)


def _finish(img, path):
    video.brand(ImageDraw.Draw(img), W, H)
    video.shadowed(img).save(path)


def _citation(h, lang):
    from hadith_shorts.publish import UR_NAMES
    return f"{UR_NAMES[h.collection]} {h.display_number}" if lang == "ur" else h.citation


def intro_layer(h, title, path, lang="en"):
    """The hook: the Prophet's ﷺ own words, big, in the viewer's language (the theme title if they can't be found)."""
    img, d = _layer()
    words = source.key_words(h, lang)
    if not words:
        _say(d, TEXT[lang]["head"], 40, 400 if lang == "ur" else 420, GOLD, lang)
        d.line([(W / 2 - 160, 490), (W / 2 + 160, 490)], fill=GOLD, width=2)
        hook = h.arabic.split("،")[0] if len(h.arabic.split("،")[0].split()) <= 8 else " ".join(h.arabic.split()[:6]) + " …"
        _arabic(d, hook, 600, 420, 84, 56, GOLD2)
        _say(d, title, 72 if lang == "en" else 64, 1110 if lang == "ur" else 1130, WHITE, lang)
        _say(d, _citation(h, lang), 44 if lang == "en" else 40, 1250, MUTED, lang)
        _finish(img, path)
        return
    _say(d, TEXT[lang]["said"], 50 if lang == "en" else 46, 470, GOLD, lang)
    d.line([(W / 2 - 160, 560 if lang == "en" else 580), (W / 2 + 160, 560 if lang == "en" else 580)], fill=GOLD, width=2)
    quoted = f"“{words}”" if lang == "en" else words
    fname, rtl = (UR_FONT, True) if lang == "ur" else (EN_FONT, False)
    f, size, lines = _fit(quoted, fname, W - 150, 640, 84 if lang == "en" else 66, 52 if lang == "en" else 44,
                          1.35 if lang == "en" else 1.9, rtl)
    y = 640
    for ln in lines:
        _center(d, ln, fname, size, y, WHITE, rtl=rtl, lang="ur")
        y += int(size * (1.35 if lang == "en" else 1.9))
    _say(d, _citation(h, lang), 42 if lang == "en" else 40, max(y + 40, 1240), GOLD2, lang)
    _finish(img, path)


def main_layer(h, parts, lit, path, lang="en"):
    img, d = _layer()
    _say(d, TEXT[lang]["head"], 34, 130 if lang == "ur" else 150, GOLD, lang)
    y = _arabic(d, h.arabic, 240, 560 if lang == "ur" else 640)
    if h.arabic_is_excerpt:
        _say(d, TEXT[lang]["excerpt"], 26 if lang == "en" else 24, y + 2, MUTED, lang)
        y += 40 if lang == "en" else 56
    d.line([(W / 2 - 180, y + 24), (W / 2 + 180, y + 24)], fill=GOLD, width=2)
    blocks = bubble_blocks(h.english, parts) if settings.SPEECH_BUBBLES and lang == "en" else None
    if not (blocks and _bubbles(img, d, blocks, lit, y + 96, H - (y + 96) - 330)):
        (_urdu if lang == "ur" else _english)(d, parts, lit, y + 64, H - (y + 64) - 330)
    if lang == "ur":
        _say(d, _citation(h, lang), 32, H - 260, GOLD, lang)
    else:
        _center(d, f"{h.citation}" + (f" · {h.book}" if h.book else ""), EN_FONT, 34, H - 250, GOLD)
    _finish(img, path)


def outro_layer(h, reflection, path, lang="en"):
    img, d = _layer()
    _center(d, h.citation, EN_FONT, 66, 520, GOLD2)
    if h.book:
        _center(d, f"Book of {h.book}" if not h.book.lower().startswith("the book") else h.book, EN_FONT, 38, 620, WHITE)
    _center(d, h.url.replace("https://", ""), EN_FONT, 36, 700, MUTED)
    if lang == "ur":
        _say(d, "اردو ترجمہ: hadith-api کا اردو ایڈیشن", 28, 760, MUTED, lang)
    else:
        _center(d, f"English: {h.translator}", EN_FONT, 30, 770, MUTED)
    if reflection:
        _center(d, "Reflection (not part of the hadith)", EN_FONT, 30, 950, GOLD)
        f, size, lines = _fit(reflection, EN_FONT, W - 200, 240, 44, 32, 1.4, False)
        y = 1000
        for ln in lines:
            w = text_w(f, ln, False)
            d.text(((W - w) / 2, y), ln, font=f, fill=WHITE)
            y += int(size * 1.4)
    _say(d, TEXT[lang]["share"], 50 if lang == "en" else 46, 1340, WHITE, lang)
    _finish(img, path)


def lessons_layer(lessons, shown, lit, path, lang="en"):
    """The lessons as numbered cards (HadeethEnc's words, whole): cards appear one by one as they are read, the
    one being read bright with a gold border, the earlier ones dimmed. The layout is the same on every frame."""
    img, d = _layer()
    ur = lang == "ur"
    _say(d, TEXT[lang]["lessons"], 44 if not ur else 48, 250 if not ur else 230, GOLD, lang)
    d.line([(W / 2 - 200, 340), (W / 2 + 200, 340)], fill=GOLD, width=2)
    fname, lh = (UR_FONT, 2.0) if ur else (EN_FONT, 1.4)
    pad, gap, num_d = 34, 34, 64
    text_w_max = W - 2 * 90 - 2 * pad - num_d - 28
    top, bottom = 400, H - 380
    size = 46 if not ur else 40
    while True:                                          # one size that fits all the cards
        f = font(fname, size)
        wrapped = [wrap(t, f, text_w_max, ur, "ur" if ur else None) for t in lessons]
        heights = [max(num_d, len(ls) * size * lh) + 2 * pad for ls in wrapped]
        if sum(heights) + gap * (len(lessons) - 1) <= bottom - top or size <= 28:
            break
        size -= 2
    y = top + max(0, (bottom - top - sum(heights) - gap * (len(lessons) - 1)) / 3)
    nf = font(EN_FONT, 38)
    kw = dict(direction="rtl", language="ur") if ur and video.RAQM else {}
    for k, (ls, hgt) in enumerate(zip(wrapped, heights)):
        if k >= shown:
            break
        now = k == lit
        x0, x1 = 90, W - 90
        d.rounded_rectangle([x0, y, x1, y + hgt], radius=28, fill=(10, 14, 12, 150 if now else 105),
                            outline=(*GOLD, 255) if now else (*GOLD, 90), width=3 if now else 2)
        cx = x1 - pad - num_d / 2 if ur else x0 + pad + num_d / 2
        cy = y + pad + num_d / 2
        d.ellipse([cx - num_d / 2, cy - num_d / 2, cx + num_d / 2, cy + num_d / 2], fill=GOLD if now else (*GOLD, 120))
        n = str(k + 1)
        d.text((cx - text_w(nf, n, False) / 2, cy - 30), n, font=nf, fill=(20, 16, 10))
        ty = y + pad + (0 if not ur else -6)
        color = WHITE if now or lit is None else DIMMED
        for ln in ls:
            if ur:
                sh = shape(ln)
                tx = x1 - pad - num_d - 28 - text_w(f, sh, True, "ur")
                d.text((tx, ty), sh, font=f, fill=color, **kw)
            else:
                d.text((x0 + pad + num_d + 28, ty), ln, font=f, fill=color)
            ty += int(size * lh)
        y += hgt + gap
    if ur:
        _say(d, TEXT[lang]["credit"] + ":", 30, H - 345, GOLD2, lang)
        _center(d, "HadeethEnc.com", EN_FONT, 32, H - 285, GOLD2)
    else:
        _center(d, f"{TEXT[lang]['credit']}: HadeethEnc.com", EN_FONT, 32, H - 300, GOLD2)
    _say(d, TEXT[lang]["more"], 26 if not ur else 24, H - 225 if not ur else H - 222, MUTED, lang)
    _finish(img, path)


def footage_track(h, tid, parts, layers, work, lang, log=print):
    """A background of real moving footage (Pexels) that follows what the hadith talks about: each caption part
    shows a clip for the things its own words name (Urdu: the things the English translation names, in order),
    with a slow camera move and crossfades. None without PEXELS_API_KEY or when no clip can be had (the
    procedural loop is used then). Returns (path, credits)."""
    import os
    from qissa import footage
    from hadith_shorts import islamic
    if settings.ISLAMIC_FOOTAGE and islamic.approved():
        got = islamic_track(h, layers, work, log)
        if got[0]:
            return got
    if not os.getenv("PEXELS_API_KEY"):
        return None, []
    whole = footage.queries_for(h.english) + [themes.FOOTAGE.get(tid, themes.FOOTAGE["default"])]
    wanted = [whole[0]]                                              # the opening
    for i, p in enumerate(parts):
        own = footage.queries_for(p) if lang == "en" else []
        wanted.append(own[0] if own else whole[min(i, len(whole) - 1)] if lang == "ur" else wanted[-1])
    wanted.append(whole[-1])                                         # the closing: the theme's calm picture
    wanted += [whole[-1]] * (len(layers) - len(wanted))               # (the lessons, before it: the same calm picture)
    pieces, credits, seeds = [], [], {}
    try:
        for k, (q, (_, sec)) in enumerate(zip(wanted, layers)):
            if k and q == wanted[k - 1] and pieces:                  # the same subject goes on: longer piece
                pieces[-1][1] += sec
                continue
            seeds[q] = seeds.get(q, -1) + 1
            clip, credit = footage.clip(q, seeds[q] % 3)
            if not clip:
                clip, credit = footage.clip(whole[-1], 0)
            if not clip:
                return None, []
            if credit and credit not in credits:
                credits.append(credit)
            pieces.append([clip, sec])
        track = _join(pieces, work)
        log(f"Footage: {', '.join(dict.fromkeys(wanted))}")
        return track, credits
    except subprocess.CalledProcessError as e:
        log(f"footage failed ({(e.stderr or b'').decode()[-200:]}); using the animated background")
        return None, []


def _join(pieces, work, blur=2.5, veil=0.4):
    """[(clip, seconds)] -> one background video: a slow zoom in or out on each clip, soft and darkened so the
    text stays easy to read, and crossfades between them."""
    X = 0.6
    files = []
    for k, (clip, sec) in enumerate(pieces):
        length = sec + (X if k < len(pieces) - 1 else 0)
        z = "1.10-0.08*t/%f" % length if k % 2 else "1.02+0.08*t/%f" % length
        out = work / f"bg{k}.mp4"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-stream_loop", "-1", "-i", str(clip), "-t", f"{length:.3f}",
                        "-vf", f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps=30,"
                               f"scale=w='ceil({W}*({z})/2)*2':h='ceil({H}*({z})/2)*2':eval=frame,crop={W}:{H},"
                               f"eq=saturation=0.85:contrast=1.03,gblur=sigma={blur},"
                               f"drawbox=x=0:y=0:w=iw:h=ih:color=black@{veil}:t=fill,setsar=1",
                        "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", str(out)], check=True,
                       capture_output=True)
        files.append(out)
    if len(files) == 1:
        return files[0]
    track = work / "bg.mp4"
    args, chain, prev, t = [], [], "0:v", 0.0
    for f in files:
        args += ["-i", str(f)]
    for k in range(1, len(files)):
        t += pieces[k - 1][1]
        chain.append(f"[{prev}][{k}:v]xfade=transition=fade:duration={X}:offset={t:.3f}[x{k}]")
        prev = f"x{k}"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args, "-filter_complex", ";".join(chain), "-map", f"[{prev}]",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", str(track)], check=True, capture_output=True)
    return track


ISLAMIC_EVERY = 8.0      # a new Islamic clip about every 8 seconds, at a change of text


def islamic_track(h, layers, work, log=print):
    """The background from approved, people-free Islamic footage (mosques, lanterns, the Quran...; see
    hadith_shorts/islamic.py), chosen for what the hadith is about. (None, []) if it can't be made."""
    from hadith_shorts import islamic
    spans = []                                          # layer times grouped into pieces of about 8 seconds
    for _, sec in layers:
        if spans and spans[-1] < ISLAMIC_EVERY:
            spans[-1] += sec
        else:
            spans.append(sec)
    if len(spans) > 1 and spans[-1] < 3:               # no short flash of a clip at the end
        spans[-2] += spans.pop()
    ids = islamic.pick(h.english, len(spans), seed=f"{h.collection}:{h.number}")
    pieces, credits = [], []
    for vid, sec in zip(ids, spans):
        clip, credit = islamic.clip(vid)
        if not clip:
            continue
        pieces.append([clip, sec])
        if credit not in credits:
            credits.append(credit)
    if not pieces:
        return None, []
    if len(pieces) < len(spans):                        # a clip could not be had: the others share its time
        extra = sum(spans) - sum(sec for _, sec in pieces)
        pieces[-1][1] += extra
    try:
        track = _join(pieces, work, blur=1.2, veil=0.45)
    except subprocess.CalledProcessError as e:
        log(f"Islamic footage failed ({(e.stderr or b'').decode()[-200:]}); using another background")
        return None, []
    log(f"Footage (Islamic): {', '.join(islamic.approved()[v]['subject'] for v in ids[:len(pieces)])}")
    return track, credits


def thumbnail(h, title, style, path, lang="en", bg=None):
    frame = Path(path).with_suffix(".bg.png")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", "3", "-i", str(bg or backgrounds.loop(style)), "-frames:v", "1",
                    "-vf", "scale=1280:-2,crop=1280:720", str(frame)], check=True)
    img = Image.open(frame).convert("RGBA")
    frame.unlink()
    over = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(over)
    hook = h.arabic.split("،")[0] if len(h.arabic.split("،")[0].split()) <= 8 else " ".join(h.arabic.split()[:6]) + " …"
    f = font(AR_FONT, 92)
    s = shape(hook)
    while text_w(f, s, True, "ar") > 1160 and f.size > 50:
        f = font(AR_FONT, f.size - 6)
    d.text(((1280 - text_w(f, s, True, "ar")) / 2, 150), s, font=f, fill=GOLD2,
           **(dict(direction="rtl", language="ar") if video.RAQM else {}))
    for text, size, y, color in ((TEXT[lang]["head"], 40, 50, GOLD), (title, 78 if lang == "en" else 70, 400, WHITE),
                                 (h.citation, 46, 545, GOLD)):
        if lang == "ur" and text is not h.citation:
            _center(d, text, UR_FONT, size, y, color, rtl=True, lang="ur", width=1280)
        else:
            _center(d, text, EN_FONT, size, y, color, width=1280)
    Image.alpha_composite(img, video.shadowed(over)).convert("RGB").save(path, "JPEG", quality=90)


def build(h, out_dir, log=print, lang="en", explanation=None):
    """Narration, layers and video for one hadith (with HadeethEnc's lessons when an explanation is given).
    Returns a dict with the files and the scene plan."""
    out_dir = Path(out_dir)
    work = out_dir / "work"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    tid = themes.detect(h.english)
    title = themes.title(tid, lang)
    text = h.urdu if lang == "ur" else h.english
    if not text:
        raise ValueError(f"{h.ref} has no {lang} text to narrate")
    parts = tts.segments(text, 18 if lang == "ur" else 16, lang)
    log(f"Narrating {len(parts)} parts ({settings.TTS_ENGINE})")
    segs, audio = [], []
    arabic = tts.arabic_recording(h) if settings.NARRATION_MODE == "ar_en" else None
    if settings.NARRATION_MODE == "ar_en" and not arabic:
        log("No approved Arabic recording for this hadith: English narration only")
    from hadith_shorts import explain
    lessons = explain.video_lessons(explanation, 60 if lang == "en" else 85) if explanation else []
    spoken = parts + ([TEXT[lang]["lessons_say"]] + lessons if lessons else [])
    files = [work / f"en{i}.mp3" for i in range(len(spoken))]
    if lang == "ur" and settings.URDU_ENGINE == "omni":
        try:
            log("Urdu voice: the Hayatus Sahaba narrator (OmniVoice)")
            tts.speak_omni(spoken, files, log)
        except (tts.TTSError, OSError, subprocess.TimeoutExpired) as e:
            log(f"{e}; using the Asad voice instead")
            for f in files:
                f.unlink(missing_ok=True)
    for p, f in zip(spoken, files):
        secs = tts.duration(f) if f.exists() else tts.speak(p, f, lang)
        segs.append({"text": p, "seconds": secs + settings.PAUSE_SECONDS, "file": f})
    lesson_segs, segs = segs[len(parts):], segs[:len(parts)]
    base = INTRO + sum(s["seconds"] for s in segs) + OUTRO
    while lessons and base + sum(s["seconds"] for s in lesson_segs) > WITH_LESSONS_MAX:
        lessons.pop()                                    # a whole lesson less (the description has them all)
        lesson_segs.pop()
    if not lessons:
        lesson_segs = []
    if lessons:
        log(f"Lessons (HadeethEnc #{explanation['id']}): {len(lessons)} of {len(explanation['lessons'])}")

    plan = themes.scene_plan(h, tid, segs, INTRO, OUTRO)
    style = plan["style"]
    reflection = plan["reflection"] if settings.INCLUDE_REFLECTION else ""

    # text layers and their times
    layers = [(work / "intro.png", INTRO + (tts.duration(arabic) + 0.4 if arabic else 0))]
    intro_layer(h, title, layers[0][0], lang)
    for i, s in enumerate(segs):
        p = work / f"main{i}.png"
        main_layer(h, parts, i, p, lang)
        layers.append((p, s["seconds"]))
    for i, s in enumerate(lesson_segs):                  # the heading, then lesson 1, 2, ...
        p = work / f"lesson{i}.png"
        lessons_layer(lessons, i, i - 1 if i else None, p, lang)
        layers.append((p, s["seconds"]))
    p = work / "outro.png"
    outro_layer(h, reflection if lang == "en" else "", p, lang)
    layers.append((p, OUTRO))
    total = sum(sec for _, sec in layers)
    if total > settings.VIDEO_MAX_SECONDS:
        raise ValueError(f"the video would be {total:.0f}s, more than {settings.VIDEO_MAX_SECONDS:.0f}s")

    track, credits = footage_track(h, tid, parts, layers, work, lang, log)

    lst = work / "layers.txt"
    lst.write_text("".join(f"file '{p.name}'\nduration {sec:.3f}\n" for p, sec in layers) + f"file '{layers[-1][0].name}'\n")

    # audio: (Arabic recording) + English parts with pauses, placed at their layer times
    inputs, chains, t = [], [], INTRO - 0.4
    if arabic:
        inputs += ["-i", str(arabic)]
        chains.append(f"[{len(inputs) // 2 - 1 + 2}:a]adelay={int((INTRO - 0.4) * 1000)}|{int((INTRO - 0.4) * 1000)}[a0]")
        t = INTRO + tts.duration(arabic)
    for s in segs + lesson_segs:
        inputs += ["-i", str(s["file"])]
        k = len(inputs) // 2 - 1 + 2
        chains.append(f"[{k}:a]aresample=44100,adelay={int(t * 1000)}|{int(t * 1000)}[a{len(chains)}]")
        t += s["seconds"]
    mix = "".join(f"[a{i}]" for i in range(len(chains)))
    zoom = {"zoom-in": "1+0.06*t/{T}", "zoom-out": "1.06-0.06*t/{T}", "pan-up": "1.06"}[plan["camera"]].format(T=total)
    bgf = (f"[0:v]scale={W}:{H},fps=30,scale=w='ceil({W}*({zoom})/2)*2':h='ceil({H}*({zoom})/2)*2':eval=frame,"
           f"crop={W}:{H}:x='(iw-{W})/2':y='{'(ih-%d)*(1-t/%f)' % (H, total) if plan['camera'] == 'pan-up' else '(ih-%d)/2' % H}',"
           f"{plan['grade']},vignette=PI/5,setsar=1[bg]")
    if track:                                   # real footage already moves and crossfades: grade it only
        bgf = f"[0:v]scale={W}:{H},fps=30,{plan['grade']},vignette=PI/5,setsar=1[bg]"
    graph = ";".join([bgf, "[1:v]format=rgba[ov]",
                      f"[bg][ov]overlay=0:0:format=auto:eof_action=repeat,fade=t=in:st=0:d=0.15,"
                      f"fade=t=out:st={total - FADE:.3f}:d={FADE},format=yuv420p[v]"] + chains +
                     [f"{mix}amix=inputs={len(chains)}:normalize=0,{CLEAR_VOICE},apad,atrim=0:{total:.3f},"
                      f"afade=t=out:st={total - FADE:.3f}:d={FADE}[a]"])
    mp4 = out_dir / f"{h.collection}_{h.number}{'_ur' if lang == 'ur' else ''}.mp4"
    log("Rendering the video")
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-stream_loop", "-1", "-i", str(track or backgrounds.loop(style)),
           "-f", "concat", "-safe", "0", "-i", str(lst), *inputs, "-filter_complex", graph, "-map", "[v]", "-map", "[a]",
           "-t", f"{total:.3f}", "-r", "30", "-c:v", "libx264", "-preset", "medium", "-crf", "20",
           "-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-movflags", "+faststart", str(mp4)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"ffmpeg failed: {r.stderr[-800:]}")
    thumb = mp4.with_name(mp4.stem + "_thumbnail.jpg")
    thumbnail(h, title, style, thumb, lang, track)
    plan["captions"] = []
    t = layers[0][1]
    for s in segs + lesson_segs:
        plan["captions"].append({"start": round(t, 3), "end": round(t + s["seconds"] - settings.PAUSE_SECONDS, 3), "text": s["text"]})
        t += s["seconds"]
    shutil.rmtree(work, ignore_errors=True)
    return {"video": mp4, "thumbnail": thumb, "seconds": total, "plan": plan, "theme": tid, "title": title,
            "credits": credits, "lessons": lessons}

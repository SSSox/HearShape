"""Timestamped, locally supplied lyrics for a matching recognized track."""

import math
import re
import time
import unicodedata


STAMP = re.compile(r"\[(\d{1,3}):([0-5]\d)(?:[.:](\d{1,3}))?\]")
TAG = re.compile(r"^\[(ti|ar|offset):([^\]]*)\]$", re.I)


def text(value, limit=160):
    if not isinstance(value, str):
        return ""
    return " ".join("".join(c for c in value[:limit * 4]
        if unicodedata.category(c) not in {"Cc", "Cf"} or c in "\t\n").split())[:limit]


def parse_lrc(source, title="", artist="", *, fallback=None):
    tags = {}
    timed = {}
    if not isinstance(source, str) or len(source) > 30000:
        return {}
    for raw in source.splitlines():
        line = raw.strip().lstrip("\ufeff")
        tag = TAG.fullmatch(line)
        if tag:
            tags[tag[1].casefold()] = text(tag[2])
        elif line.startswith("["):
            stamps = list(STAMP.finditer(line))
            if not stamps or stamps[0].start() != 0:
                continue
            lyric = text(line[stamps[-1].end():], 200)
            for stamp in stamps[:12]:
                mins, secs, frac = stamp.groups()
                at = int(mins)*60 + int(secs) + (int(frac)/10**len(frac) if frac else 0)
                if at <= 1800 and len(timed) < 240:
                    timed[at] = lyric
    fallback = fallback or {}
    title = text(title) or tags.get("ti", "") or text(fallback.get("title"))
    artist = text(artist) or tags.get("ar", "") or text(fallback.get("artist"))
    if not (title and artist and timed):
        return {}
    offset = tags.get("offset", "")
    seconds = max(-30, min(30, int(offset)/1000)) if re.fullmatch(r"[+-]?\d{1,8}", offset) else 0
    return {"title": title, "artist": artist, "lines": [[round(max(0, at+seconds), 3), line] for at, line in sorted(timed.items())]}


def normalize_lyrics(raw):
    if not isinstance(raw, dict):
        return {}
    title, artist = text(raw.get("title")), text(raw.get("artist"))
    if not title or not artist or not isinstance(raw.get("lines"), list):
        return {}
    lines = {}
    for item in raw["lines"][:240]:
        if isinstance(item, list) and len(item) == 2 and type(item[0]) in (float, int) and 0 <= item[0] <= 1800:
            lines[round(item[0], 3)] = text(item[1], 200)
    return {"title": title, "artist": artist, "lines": [[at, line] for at, line in sorted(lines.items())]} if lines else {}


def track_matches(track, lyrics):
    return bool(track and lyrics
        and text(track.get("title")).casefold() == lyrics["title"].casefold()
        and text(track.get("artist")).casefold() == lyrics["artist"].casefold())


def clock_position(state, entry, now=None):
    """Use the OS media clock when it belongs to this track, with a match offset as fallback."""
    if not entry:
        return None
    media = getattr(state, "visual_media", None)
    session = media.current_media() if media else None
    if session and session.is_clean_track and track_matches(
        {"title": session.title, "artist": session.artist},
        {"title": text(entry.get("title")), "artist": text(entry.get("artist"))},
    ) and isinstance(session.position, (int, float)) and math.isfinite(session.position):
        return {"at": round(session.position, 2), "playing": session.status == "Playing"}
    offset = entry.get("offset")
    if type(offset) not in (float, int) or not math.isfinite(offset) or not 0 <= offset <= 1800:
        return None
    stamp = time.monotonic() if now is None else now
    anchored = getattr(state, "_visual_clock_anchor", stamp)
    at = offset + max(0, stamp-anchored)
    duration = entry.get("duration")
    if isinstance(duration, (int, float)) and duration > 0:
        at = min(at, duration)
    return {"at": round(at, 2), "playing": True}

"""Track normalization, ambient vs music classification, song equality, and recognition outcome models."""

from __future__ import annotations

from dataclasses import dataclass
import re
import unicodedata

from enrichment import is_safe_cover_url

SHAZAM_SKIPPED = object()
SHAZAM_UNAVAILABLE = object()  # no answer: network error or rate-limit pause, not a "no match"

AMBIENT_TITLE_PATTERNS = re.compile(
    r"(?i)(?:"
    r"\b(?:rainfall|rain\s+sounds?|rain\s+on\s+(?:a|the)?\s*\w+|summer\s+rain|heavy\s+rain|gentle\s+rain|"
    r"soft\s+rain|light\s+rain|rainstorm|thunderstorm|thunder\s+sounds?|distant\s+thunder|"
    r"ocean\s+waves?|sea\s+waves?|water\s+sounds?|waterfall|flowing\s+water|stream\s+sounds?|"
    r"wind\s+sounds?|howling\s+wind|fireplace|crackling\s+fire|campfire|forest\s+sounds?|"
    r"nature\s+sounds?|wooden\s+patio|tin\s+roof|window\s+pane|crickets|birdsong|cicadas|"
    r"white\s+noise|pink\s+noise|brown\s+noise|fan\s+noise|background\s+noise|"
    r"sleep\s+sounds?|relaxing\s+(?:rain\w*|sounds?|ambience|nature|noise|water)|"
    r"ambient\s+(?:rain|noise|sounds?|wind)|sound\s+effects?|sfx|asmr|binaural\s+beats?|"
    r"city\s+ambience|cafe\s+ambience|coffee\s+shop\s+ambience|train\s+sounds?)\b|"
    r"(?:звуки?\s+(?:дождя|природы|воды|ветра|океана|леса|костра|грозы)|шум\s+(?:дождя|моря|леса|ветра)|"
    r"белый\s+шум|розовый\s+шум|коричневый\s+шум|треск\s+камина|звуковой\s+эффект)"
    r")"
)

AMBIENT_ARTIST_PATTERNS = re.compile(
    r"(?i)(?:"
    r"\b(?:sleepy\s+sound|rain\s+sounds?|nature\s+sounds?|white\s+noise|relaxing\s+rain|"
    r"ambient\s+sound|sleep\s+sounds?|sounds?\s+of\s+nature|sound\s+effects?|rain\s+for\s+sleep|"
    r"soothing\s+(?:rain|sounds?|nature)|calming\s+sounds?|asmr|baby\s+sleep|lullaby\s+noise|"
    r"soundscapes?|nature\s+recordings?|field\s+recordings?)\b|"
    r"(?:звуки\s+природы|звуки\s+дождя|белый\s+шум)"
    r")"
)


def classify_track_kind(title: str, artist: str, album: str = "") -> str:
    """Classify a match as 'ambient' (rain/nature/noise/SFX) or 'music' (primary song)."""
    t = (title or "").strip()
    a = (artist or "").strip()
    alb = (album or "").strip()
    if AMBIENT_TITLE_PATTERNS.search(t) or AMBIENT_ARTIST_PATTERNS.search(a):
        return "ambient"
    if alb and AMBIENT_TITLE_PATTERNS.search(alb) and any(
        w in (t + " " + a).lower() for w in ("rain", "storm", "wind", "sleep", "noise", "ambient", "nature", "pt.")
    ):
        return "ambient"
    return "music"


def song(
    title,
    artist,
    source,
    cover: str = "",
    *,
    album: str = "",
    genre: str = "",
    duration: int | float | None = None,
    offset: float | None = None,
    confidence: str = "high",
    confidence_score: float | None = None,
    kind: str | None = None,
    rescue_variant: str = "",
) -> dict | None:
    if not isinstance(title, str) or not title.strip():
        return None
    clean_cover = cover.strip() if isinstance(cover, str) else ""
    if clean_cover and not is_safe_cover_url(clean_cover):
        clean_cover = ""
    clean_title = title.strip()[:300]
    clean_artist = (artist.strip()[:300] if isinstance(artist, str) else "") or "Unknown artist"
    clean_album = album.strip()[:300] if isinstance(album, str) else ""
    clean_genre = genre.strip()[:80] if isinstance(genre, str) else ""
    score = (
        round(min(1.0, max(0.0, float(confidence_score))), 2)
        if isinstance(confidence_score, (int, float))
        else (0.92 if confidence == "high" else (0.72 if confidence == "medium" else 0.55))
    )
    return {
        "title": clean_title,
        "artist": clean_artist,
        "album": clean_album,
        "genre": clean_genre,
        "source": source,
        "cover": clean_cover,
        "duration": int(round(duration)) if isinstance(duration, (int, float)) and duration > 0 else None,
        "offset": round(float(offset), 1) if isinstance(offset, (int, float)) and offset >= 0 else None,
        "confidence": confidence,
        "confidence_score": score,
        "kind": kind if kind in ("music", "ambient") else classify_track_kind(clean_title, clean_artist, clean_album),
        "rescue_variant": rescue_variant or "",
    }


def _norm_song_key(text: str) -> str:
    s = unicodedata.normalize("NFKC", str(text or ""))
    s = s.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    return re.sub(r"\s+", " ", s).strip().casefold()


_FEAT_BRACKET = re.compile(r"\s*[(\[](?:feat|ft|featuring)\b[^)\]]*[)\]]")
_FEAT_TAIL = re.compile(r"\s+(?:feat\.?|ft\.|featuring)\s+.*$")
_ARTIST_SPLIT = re.compile(r"\s*(?:,|;|&|\band\b|\sx\s|\bvs\.?\s)\s*")


def _loose_key(text: str) -> str:
    """Spelling differences between engines: guest credits and punctuation. Version tags stay."""
    key = _norm_song_key(text)
    stripped = _FEAT_TAIL.sub("", _FEAT_BRACKET.sub("", key))
    plain = " ".join(re.sub(r"[^\w\s]", " ", stripped.replace("'", "")).split())
    return plain or key


def _lead_artist(text: str) -> str:
    key = _norm_song_key(text)
    return _loose_key(_ARTIST_SPLIT.split(_FEAT_TAIL.sub("", _FEAT_BRACKET.sub("", key)), maxsplit=1)[0])


_EDITION = r"(?:remaster(?:ed)?|live|radio edit|single version|album version|mono|stereo|bonus track|anniversary)"
_EDITION_TAIL = re.compile(rf"\s+-\s+[^-]*\b{_EDITION}\b.*$|\s*[(\[][^)\]]*\b{_EDITION}\b[^)\]]*[)\]]")


def same_work(first: dict, second: dict) -> bool:
    """Same song, possibly another edition: players add "- Remastered 2011" where Shazam does not."""
    def bare(track: dict) -> dict:
        title = _norm_song_key(track.get("title", ""))
        return {**track, "title": _EDITION_TAIL.sub("", title) or title}

    return same_song(bare(first), bare(second))


def same_artist(first: str, second: str) -> bool:
    return _loose_key(first) == _loose_key(second) or _lead_artist(first) == _lead_artist(second)


def same_song(first: dict | None, second: dict | None) -> bool:
    if not first or not second:
        return False
    if _loose_key(first.get("title", "")) != _loose_key(second.get("title", "")):
        return False
    return same_artist(first.get("artist", ""), second.get("artist", ""))


@dataclass
class RecognitionOutcome:
    action: str                # "match", "layer", "locked_keep", "searching"
    song: dict | None = None
    layer: dict | None = None
    reason: str = ""
    track_changed: bool = False
    retry_in: float = 0.0
    rescue_variant: str = ""
    condition: object = None

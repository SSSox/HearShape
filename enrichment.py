"""Free catalog metadata & artwork enrichment (iTunes Search, Deezer, LRCLIB)."""

import asyncio
from collections import OrderedDict
from difflib import SequenceMatcher
import json
import re
import time
import unicodedata
from urllib.parse import urlparse

import aiohttp

from logging_setup import get_logger

log = get_logger("enrichment")

ALLOWED_COVER_SUFFIXES = (".mzstatic.com", ".dzcdn.net")
ALLOWED_COVER_EXACT = ("images.shazam.com", "coverartarchive.org")
ALLOWED_PREVIEW_SUFFIXES = (".mzstatic.com", ".dzcdn.net", ".apple.com")
MAX_CACHE_SIZE = 500
MAX_RESPONSE_BYTES = 256 * 1024
# LRCLIB answers with twenty full texts at once: about 400 KB for a popular song.
MAX_LYRICS_RESPONSE_BYTES = 2 * 1024 * 1024


CATALOG_SOURCES = {"Shazam", "AudD", "ACRCloud", "AcoustID", "AudioTag", "iTunes", "Deezer", "Lyrics"}
_CJK_CHAR_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")
# Frequent in English lyrics and next to absent from romanised ones.
_ENGLISH_WORD_RE = re.compile(r"(?i)\b(?:the|you|your|and|that|this|with|what|when|just|it|my|of|we|is)\b")
_AD_LIB_RE = re.compile(r"(?i)\b(?:yeah+|yea|yes|oh+|ooh+|woah+|whoa+|na+|la+|da+|uh+|ah+|eh|hey+|mm+|hm+|huh)\b")
# A word made of Japanese syllables only.
_ROMAJI_WORD_RE = re.compile(r"(?:(?:ch|sh|ts|tch|ssh|kk|ss|tt|pp|[kgnhbpmr]y|[kgsztdnhbpmyrwfjv])?[aiueoāīūēō]|n)+")
_KANA_RE = re.compile(r"[぀-ヿ]")
_HAN_RE = re.compile(r"[㐀-鿿]")
_WHISPER_HALLUCINATION_RE = re.compile(
    r"(?i)(?:"
    r"thank\s+you\s+for\s+watching|thanks\s+for\s+watching|please\s+subscribe|like\s+and\s+subscribe|"
    r"subtitles?\s+by|captioned\s+by|amara\.org|www\.[a-z0-9.-]+\.[a-z]{2,}|"
    r"спасибо\s+за\s+просмотр|субтитры\s+(?:сделал|создавал|подготовил)\w*|подписывайтесь\s+на\s+канал|продолжение\s+следует|"
    r"редактор\s+субтитров(?:\s*[а-яё]\.\s*[а-яё]+)?|корректор\s*[а-яё]\.\s*[а-яё]+|"
    r"ご視聴ありがとう(?:ございます|ございました)?|チャンネル登録|高評価|字幕|"
    r"시청해\s*주셔서\s*감사|구독과\s*좋아요"
    r")"
)
COVER_VERSION_RE = re.compile(
    r"(?i)[\(\[\-–—]\s*((?:piano|guitar|acoustic|violin|cello|orchestral|instrumental|karaoke|off[\s-]?vocal|"
    r"8[\s-]?bit|chiptune|lo[\s-]?fi|lofi|synthwave|music\s+box|harp|flute|sax|saxophone|fingerstyle|"
    r"cover|live|unplugged|remix|slowed|sped\s+up|nightcore)[^\)\]]*?)[\)\]]?\s*$"
)


def clean_whisper_lyrics(raw_text: str) -> str:
    """Strip common Whisper silence hallucinations and repetitive loops while keeping genuine lyrics."""
    if not raw_text:
        return ""
    text = _WHISPER_HALLUCINATION_RE.sub(" ", raw_text)
    text = re.sub(r"\[[^\]]*\]|\([^)]*\)|♪|♫|♬", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" .,!?;:-–—…・。、")
    if not text or not re.search(r"\w", text):
        return ""
    # Collapse extreme word repetition hallucinations like "you you you you you"
    words = text.split()
    if len(words) >= 6:
        deduped = []
        run = 1
        for w in words:
            if deduped and w.casefold() == deduped[-1].casefold():
                run += 1
                if run <= 2:
                    deduped.append(w)
            else:
                run = 1
                deduped.append(w)
        text = " ".join(deduped)
    return text.strip()


def _lyric_letters(text: str) -> str:
    """Letters only, katakana folded to hiragana: Whisper and the published text rarely agree on script."""
    text = unicodedata.normalize("NFKC", re.sub(r"\[[\d:.]+\]", " ", text)).casefold()
    text = "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in text)
    return "".join(c for c in text if c.isalnum())


def lyrics_overlap(heard: str, lyrics: str) -> tuple[float, int]:
    """Which part of what was heard occurs in these lyrics: (share, matching fragments)."""
    heard, lyrics = _lyric_letters(heard), _lyric_letters(lyrics)
    # Three kana or hanzi already say a lot; alphabetic languages need twice as many letters.
    size = 3 if len(_CJK_CHAR_RE.findall(heard)) * 2 >= len(heard) else 6
    grams = {heard[i:i + size] for i in range(len(heard) - size + 1)}
    shared = sum(1 for gram in grams if gram in lyrics)
    return (shared / len(grams) if grams else 0.0), shared


# Measured on sung transcriptions: the right song scores 0.11-0.41, other songs up to 0.20.
def lyrics_confirm(heard: str, lyrics: str) -> bool:
    share, shared = lyrics_overlap(heard, lyrics)
    return share >= 0.22 and shared >= 7


def _plain_english(lyrics: str) -> bool:
    """English with no romanised verses in it: an English chorus alone does not make a song English."""
    if len(_ENGLISH_WORD_RE.findall(lyrics)) < len(lyrics.split()) * 0.15:
        return False
    lines = [re.findall(r"[a-zāīūēō]+", line.casefold()) for line in lyrics.splitlines()]
    lines = [words for words in lines if len(words) >= 3]
    romanised = sum(all(_ROMAJI_WORD_RE.fullmatch(word) for word in words) for words in lines)
    return romanised < len(lines) * 0.2


def lyrics_verdict(heard: str, lyrics: str) -> bool | None:
    """Are these this song's words: True, False, or None when the reading cannot tell."""
    if lyrics_confirm(heard, lyrics):
        return True
    letters, text = _lyric_letters(heard), _lyric_letters(lyrics)
    # "oh yeah na na" is in every song and rarely in its published text.
    words = _lyric_letters(_AD_LIB_RE.sub(" ", heard))
    enough = 30 if len(_CJK_CHAR_RE.findall(words)) * 2 >= len(words) else 40
    if len(words) < enough or not text:
        return None
    # Chinese is written two ways and only matching characters count: a low share proves nothing.
    if not _KANA_RE.search(letters + text) and _HAN_RE.search(letters) and _HAN_RE.search(text):
        return None
    # A romanised text cannot be compared with words heard in their own script. A plain English
    # text is not a romanisation, so that really is another song.
    own_script = sum(c > "ɏ" for c in letters) * 2 >= len(letters)
    if own_script and sum(c > "ɏ" for c in text) < 40 and not _plain_english(lyrics):
        return None
    # Four readings of 20 previews: below 0.05 no playing song was called different twice (0.10 dropped one).
    return False if lyrics_overlap(heard, lyrics)[0] < 0.05 else None


def other_script(first: str, second: str) -> bool:
    """One title in Latin letters and one not ("Idol", "アイドル"): perhaps one name written twice."""
    own = [any(c > "ɏ" and c.isalpha() for c in unicodedata.normalize("NFKC", t)) for t in (first, second)]
    return own[0] != own[1]


def same_lyrics(first: str, second: str) -> bool:
    """Whether two published texts are of one song. Either may carry more spellings than the other."""
    a, b = ({s[i:i + 6] for i in range(len(s) - 5)} for s in map(_lyric_letters, (first, second)))
    smaller = min(len(a), len(b))
    # On LRCLIB two titles of one song share 0.9-1.0 of these, two songs of one artist none.
    return smaller >= 50 and len(a & b) >= smaller * 0.5


def is_safe_preview_url(url: str) -> bool:
    if not isinstance(url, str) or not url or len(url) > 2048:
        return False
    try:
        parsed = urlparse(url)
        port = parsed.port  # raises on a port outside 0-65535
    except ValueError:
        return False
    if parsed.scheme != "https" or port or parsed.username or parsed.password:
        return False
    host = (parsed.hostname or "").lower()
    return any(host.endswith(suffix) for suffix in ALLOWED_PREVIEW_SUFFIXES)


def parse_cover_relation(title: str, artist: str = "") -> dict:
    """Detect cover/instrumental/arrangement markers in a track title and extract canonical work name."""
    raw_title = (title or "").strip()
    m = COVER_VERSION_RE.search(raw_title)
    if not m:
        return {"is_cover_version": False, "base_title": raw_title, "version_tag": ""}
    version_tag = m.group(1).strip(" -–—()[]")
    base_title = raw_title[:m.start()].strip(" -–—") or raw_title
    return {
        "is_cover_version": True,
        "base_title": base_title,
        "version_tag": version_tag,
    }


def has_catalog_metadata(track: dict) -> bool:
    provider = str(track.get("source", "")).split(" · ", 1)[0]
    return provider in CATALOG_SOURCES or track.get("catalog_verified") is True


def is_safe_cover_url(url: str) -> bool:
    if not isinstance(url, str) or not url or len(url) > 2048:
        return False
    try:
        parsed = urlparse(url)
        port = parsed.port  # raises on a port outside 0-65535
    except ValueError:
        return False
    if parsed.scheme != "https" or port or parsed.username or parsed.password:
        return False
    host = (parsed.hostname or "").lower()
    if host in ALLOWED_COVER_EXACT:
        return True
    return any(host.endswith(suffix) for suffix in ALLOWED_COVER_SUFFIXES)


def _norm(text: str) -> str:
    text = text.casefold()
    text = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", text)
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _similarity(a: str, b: str) -> float:
    na, nb = _norm(a), _norm(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    if na in nb or nb in na:
        return 0.9
    return SequenceMatcher(None, na, nb).ratio()


async def _read_json_bounded(response: aiohttp.ClientResponse, limit: int = MAX_RESPONSE_BYTES):
    try:
        await response.content.readexactly(limit)
    except asyncio.IncompleteReadError as end:
        return json.loads(end.partial)
    raise ValueError("Metadata response exceeded size limit")


MIN_DISTINCT_LYRIC_WORDS = 4  # fewer different words than this cannot tell one song from another


class MetadataEnricher:
    """Enriches tracks with artwork, album, and duration via free public catalogs."""

    def __init__(self, session: aiohttp.ClientSession | None):
        self.session = session
        self._cache: OrderedDict[tuple[str, str], dict | None] = OrderedDict()
        self._cooldown: dict[str, float] = {}

    def _cache_get(self, key: tuple[str, str]):
        if key in self._cache:
            self._cache.move_to_end(key)
            return True, self._cache[key]
        return False, None

    def catalogs_paused(self) -> bool:
        """True while a cover catalog is waiting out a rate limit or a network error."""
        now = time.monotonic()
        return any(now < self._cooldown.get(name, 0) for name in ("itunes", "deezer"))

    def _cache_put(self, key: tuple[str, str], value: dict | None) -> None:
        self._cache[key] = value
        self._cache.move_to_end(key)
        while len(self._cache) > MAX_CACHE_SIZE:
            self._cache.popitem(last=False)

    async def enrich(self, title: str, artist: str, *, verify_only: bool = False) -> dict | None:
        """Look up cover art, album, canonical naming, and track duration (seconds)."""
        if self.session is None or not title:
            return None
        key = (artist.casefold().strip(), title.casefold().strip())
        hit, cached = self._cache_get(key)
        if hit:
            return cached

        result = await self._lookup_itunes(title, artist)
        if result is None:
            result = await self._lookup_deezer(title, artist)

        # "Nothing found" is remembered only when a catalog really answered: after a 429 or
        # a network error the next call has to ask again, or the track stays without a cover.
        if result is not None or not self.catalogs_paused():
            self._cache_put(key, result)
        if result:
            log.debug(
                "Enriched '%s - %s' via %s (duration=%ss, cover=%s)",
                artist, title, result.get("provider"), result.get("duration"), bool(result.get("cover")),
            )
        elif verify_only:
            log.debug("Verification failed for '%s - %s' (no catalog match)", artist, title)
        return result

    async def _lookup_itunes(self, title: str, artist: str) -> dict | None:
        now = time.monotonic()
        if now < self._cooldown.get("itunes", 0):
            return None
        query = f"{artist} {title}".strip() if artist and artist != "Unknown artist" else title
        try:
            async with self.session.get(
                "https://itunes.apple.com/search",
                params={"term": query[:150], "entity": "song", "limit": "5"},
                allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=4, connect=2, sock_read=3),
            ) as resp:
                if resp.status == 429:
                    self._cooldown["itunes"] = time.monotonic() + 45
                    log.debug("iTunes search rate-limited (429); cooling down 45s")
                    return None
                if resp.status != 200:
                    return None
                data = await _read_json_bounded(resp)
        except (aiohttp.ClientError, TimeoutError, ValueError, json.JSONDecodeError) as err:
            log.debug("iTunes lookup error: %s", type(err).__name__)
            self._cooldown["itunes"] = time.monotonic() + 15
            return None

        best = None
        best_score = 0.0
        for item in data.get("results") or []:
            cand_title = str(item.get("trackName") or "")
            cand_artist = str(item.get("artistName") or "")
            t_sim = _similarity(title, cand_title)
            a_sim = _similarity(artist, cand_artist) if artist and artist != "Unknown artist" else 0.75
            score = 0.65 * t_sim + 0.35 * a_sim
            if t_sim >= 0.55 and a_sim >= 0.45 and score > best_score:
                best_score = score
                best = item

        if not best or best_score < 0.60:
            return None

        art = str(best.get("artworkUrl100") or "")
        if art:
            art = art.replace("100x100bb", "600x600bb")
        if not is_safe_cover_url(art):
            art = ""
        dur_ms = best.get("trackTimeMillis")
        duration = round(dur_ms / 1000.0) if isinstance(dur_ms, (int, float)) and dur_ms > 0 else None
        return {
            "title": str(best.get("trackName") or title).strip()[:300],
            "artist": str(best.get("artistName") or artist).strip()[:300],
            "album": str(best.get("collectionName") or "").strip()[:300],
            "genre": str(best.get("primaryGenreName") or "").strip()[:80],
            "cover": art,
            "duration": duration,
            "preview_url": str(best.get("previewUrl") or "") if is_safe_preview_url(str(best.get("previewUrl") or "")) else "",
            "provider": "iTunes",
            "score": round(best_score, 3),
        }

    async def _lookup_deezer(self, title: str, artist: str) -> dict | None:
        now = time.monotonic()
        if now < self._cooldown.get("deezer", 0):
            return None
        query = f"{artist} {title}".strip() if artist and artist != "Unknown artist" else title
        try:
            async with self.session.get(
                "https://api.deezer.com/search",
                params={"q": query[:150], "limit": "5"},
                allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=4, connect=2, sock_read=3),
            ) as resp:
                if resp.status == 429:
                    self._cooldown["deezer"] = time.monotonic() + 45
                    log.debug("Deezer search rate-limited (429); cooling down 45s")
                    return None
                if resp.status != 200:
                    return None
                data = await _read_json_bounded(resp)
        except (aiohttp.ClientError, TimeoutError, ValueError, json.JSONDecodeError) as err:
            log.debug("Deezer lookup error: %s", type(err).__name__)
            self._cooldown["deezer"] = time.monotonic() + 15
            return None

        best = None
        best_score = 0.0
        for item in data.get("data") or []:
            cand_title = str(item.get("title") or "")
            cand_artist = str((item.get("artist") or {}).get("name") or "")
            t_sim = _similarity(title, cand_title)
            a_sim = _similarity(artist, cand_artist) if artist and artist != "Unknown artist" else 0.75
            score = 0.65 * t_sim + 0.35 * a_sim
            if t_sim >= 0.55 and a_sim >= 0.45 and score > best_score:
                best_score = score
                best = item

        if not best or best_score < 0.60:
            return None

        album_obj = best.get("album") or {}
        art = str(album_obj.get("cover_big") or album_obj.get("cover_medium") or "")
        if not is_safe_cover_url(art):
            art = ""
        dur = best.get("duration")
        duration = int(dur) if isinstance(dur, (int, float)) and dur > 0 else None
        return {
            "title": str(best.get("title") or title).strip()[:300],
            "artist": str((best.get("artist") or {}).get("name") or artist).strip()[:300],
            "album": str(album_obj.get("title") or "").strip()[:300],
            "cover": art,
            "duration": duration,
            "preview_url": str(best.get("preview") or "") if is_safe_preview_url(str(best.get("preview") or "")) else "",
            "provider": "Deezer",
            "score": round(best_score, 3),
        }

    async def search_catalog_previews(self, query: str, *, limit: int = 12) -> list[dict]:
        """Search free public Deezer & iTunes catalogs for studio tracks WITH safe 30s audio preview URLs."""
        if self.session is None:
            return []
        q = re.sub(r"\s+", " ", (query or "").strip())[:140]
        if len(q) < 2:
            return []

        per_source = max(4, min(12, limit))

        async def _deezer() -> list[dict]:
            if time.monotonic() < self._cooldown.get("deezer", 0):
                return []
            try:
                async with self.session.get(
                    "https://api.deezer.com/search",
                    params={"q": q, "limit": str(per_source)},
                    allow_redirects=False,
                    timeout=aiohttp.ClientTimeout(total=4.5, connect=2, sock_read=3.5),
                ) as resp:
                    if resp.status == 429:
                        self._cooldown["deezer"] = time.monotonic() + 45
                        return []
                    if resp.status != 200:
                        return []
                    data = await _read_json_bounded(resp)
            except (aiohttp.ClientError, TimeoutError, ValueError, json.JSONDecodeError):
                return []
            out = []
            for item in data.get("data") or []:
                preview = str(item.get("preview") or "")
                title = str(item.get("title") or "").strip()[:300]
                artist = str((item.get("artist") or {}).get("name") or "").strip()[:300]
                if not title or not is_safe_preview_url(preview):
                    continue
                album_obj = item.get("album") or {}
                art = str(album_obj.get("cover_big") or album_obj.get("cover_medium") or "")
                out.append({
                    "title": title,
                    "artist": artist or "Unknown artist",
                    "album": str(album_obj.get("title") or "").strip()[:300],
                    "cover": art if is_safe_cover_url(art) else "",
                    "duration": int(item["duration"]) if isinstance(item.get("duration"), (int, float)) and item["duration"] > 0 else None,
                    "preview_url": preview,
                    "preview_ext": ".mp3",
                    "provider": "Deezer",
                    "catalog_verified": True,
                })
            return out

        async def _itunes() -> list[dict]:
            if time.monotonic() < self._cooldown.get("itunes", 0):
                return []
            try:
                async with self.session.get(
                    "https://itunes.apple.com/search",
                    params={"term": q, "entity": "song", "limit": str(per_source)},
                    allow_redirects=False,
                    timeout=aiohttp.ClientTimeout(total=4.5, connect=2, sock_read=3.5),
                ) as resp:
                    if resp.status == 429:
                        self._cooldown["itunes"] = time.monotonic() + 45
                        return []
                    if resp.status != 200:
                        return []
                    data = await _read_json_bounded(resp)
            except (aiohttp.ClientError, TimeoutError, ValueError, json.JSONDecodeError):
                return []
            out = []
            for item in data.get("results") or []:
                preview = str(item.get("previewUrl") or "")
                title = str(item.get("trackName") or "").strip()[:300]
                artist = str(item.get("artistName") or "").strip()[:300]
                if not title or not is_safe_preview_url(preview):
                    continue
                art = str(item.get("artworkUrl100") or "").replace("100x100bb", "600x600bb")
                dur_ms = item.get("trackTimeMillis")
                out.append({
                    "title": title,
                    "artist": artist or "Unknown artist",
                    "album": str(item.get("collectionName") or "").strip()[:300],
                    "genre": str(item.get("primaryGenreName") or "").strip()[:80],
                    "cover": art if is_safe_cover_url(art) else "",
                    "duration": round(dur_ms / 1000.0) if isinstance(dur_ms, (int, float)) and dur_ms > 0 else None,
                    "preview_url": preview,
                    "preview_ext": ".m4a",
                    "provider": "iTunes",
                    "catalog_verified": True,
                })
            return out

        dz_res, it_res = await asyncio.gather(_deezer(), _itunes())
        seen: set[tuple[str, str]] = set()
        merged: list[dict] = []
        # Interleave Deezer & iTunes so we get broad coverage
        for pair in zip(dz_res, it_res):
            for item in pair:
                k = (_norm(item["artist"]), _norm(item["title"]))
                if k not in seen:
                    seen.add(k)
                    merged.append(item)
        for item in dz_res[len(it_res):] + it_res[len(dz_res):]:
            k = (_norm(item["artist"]), _norm(item["title"]))
            if k not in seen:
                seen.add(k)
                merged.append(item)
        return merged[:limit]

    async def fetch_lyrics(self, artist: str, title: str) -> str:
        """Published text of a named song from LRCLIB, which can be searched by name but not by words."""
        cache = self.__dict__.setdefault("_lyrics_cache", {})
        key = (artist.casefold(), title.casefold())
        if key in cache:
            return cache[key]
        if self.session is None or time.monotonic() < self._cooldown.get("lrclib", 0):
            return ""
        for params in ({"track_name": title, "artist_name": artist}, {"q": f"{title} {artist}"}):
            try:
                async with self.session.get(
                    "https://lrclib.net/api/search",
                    params=params,
                    headers={"User-Agent": "HearShape/2.0"},
                    allow_redirects=False,
                    timeout=aiohttp.ClientTimeout(total=8, connect=3, sock_read=5),
                ) as resp:
                    if resp.status == 429:
                        self._cooldown["lrclib"] = time.monotonic() + 60
                        return ""
                    items = await _read_json_bounded(resp, MAX_LYRICS_RESPONSE_BYTES) if resp.status == 200 else []
            except (aiohttp.ClientError, TimeoutError, ValueError, json.JSONDecodeError) as err:
                log.debug("LRCLIB lyrics fetch error: %s", type(err).__name__)
                return ""
            # One song often has a kana, a kanji and a romanised text: keep them all.
            texts = [str(it["plainLyrics"]) for it in (items if isinstance(items, list) else [])[:8]
                     if isinstance(it, dict) and it.get("plainLyrics")
                     and _similarity(str(it.get("trackName") or ""), title) >= 0.9]
            if texts:
                if len(cache) >= 32:
                    cache.clear()
                cache[key] = "\n".join(texts)[:20000]
                return cache[key]
        return ""

    async def search_lyrics(self, lyrics_snippet: str) -> dict | None:
        """Search free LRCLIB lyrics index with CJK + RU/EN multi-phrase sliding windows for vocal covers."""
        if self.session is None:
            return None
        cleaned = clean_whisper_lyrics(lyrics_snippet)
        words = cleaned.split()
        cjk_chars = _CJK_CHAR_RE.findall(cleaned)
        is_cjk = len(cjk_chars) >= 8
        # A hook of two or three words sung over and over ("make me, make me") is in a thousand songs:
        # misheard from "Take On Me", it named a song by somebody else. Asked before the search, not after.
        if not is_cjk and len({w for w in _norm(cleaned).split() if len(w) >= 2}) < MIN_DISTINCT_LYRIC_WORDS:
            return None
        now = time.monotonic()
        if now < self._cooldown.get("lrclib", 0):
            return None

        # Build up to 3 overlapping phrase queries so one misheard Whisper word/kanji never breaks the match
        queries: list[str] = []
        if is_cjk:
            compact = re.sub(r"\s+", "", cleaned)
            queries.append(cleaned[:80])
            if len(compact) >= 16:
                mid = len(compact) // 2
                queries.append(compact[:18])
                queries.append(compact[max(0, mid - 9):mid + 9])
                queries.append(compact[-18:])
        else:
            queries.append(cleaned[:150])
            if len(words) >= 8:
                mid = len(words) // 2
                queries.append(" ".join(words[:7]))
                queries.append(" ".join(words[max(0, mid - 3):mid + 4]))
                queries.append(" ".join(words[-7:]))
        dedup_queries: list[str] = []
        for q in queries:
            q = q.strip()
            if q and q not in dedup_queries:
                dedup_queries.append(q)

        all_items: list[dict] = []
        seen_ids: set[tuple[str, str]] = set()
        for q in dedup_queries[:3]:
            try:
                async with self.session.get(
                    "https://lrclib.net/api/search",
                    params={"q": q[:160]},
                    headers={"User-Agent": "HearShape/2.0"},
                    allow_redirects=False,
                    timeout=aiohttp.ClientTimeout(total=5, connect=2, sock_read=4),
                ) as resp:
                    if resp.status == 429:
                        self._cooldown["lrclib"] = time.monotonic() + 60
                        break
                    if resp.status != 200:
                        continue
                    items = await _read_json_bounded(resp, MAX_LYRICS_RESPONSE_BYTES)
                    if isinstance(items, list):
                        for it in items[:8]:
                            if not isinstance(it, dict):
                                continue
                            k = (str(it.get("artistName") or "").casefold(), str(it.get("trackName") or "").casefold())
                            if k not in seen_ids:
                                seen_ids.add(k)
                                all_items.append(it)
                        if len(all_items) >= 10:
                            break
            except (aiohttp.ClientError, TimeoutError, ValueError, json.JSONDecodeError) as err:
                log.debug("LRCLIB search error: %s", type(err).__name__)
                self._cooldown["lrclib"] = time.monotonic() + 20
                break

        if not all_items:
            return None

        norm_needle = _norm(cleaned)
        needle_compact = re.sub(r"\s+", "", norm_needle)
        needle_grams = {needle_compact[i:i + 3] for i in range(max(0, len(needle_compact) - 2))} if is_cjk else set()
        needle_words = [w for w in norm_needle.split() if len(w) >= 2]
        needle_set = set(needle_words)

        best = None
        best_score = 0.0
        for item in all_items[:18]:
            plain = str(item.get("plainLyrics") or item.get("syncedLyrics") or "")
            if not plain:
                continue
            norm_plain = _norm(plain)
            if is_cjk and needle_grams:
                hay_compact = re.sub(r"\s+", "", norm_plain)
                if len(hay_compact) < 6:
                    continue
                hay_grams = {hay_compact[i:i + 3] for i in range(max(0, len(hay_compact) - 2))}
                overlap = len(needle_grams & hay_grams) / max(1, len(needle_grams))
                phrase_bonus = 0.0
                if len(needle_compact) >= 5:
                    for i in range(0, len(needle_compact) - 4):
                        if needle_compact[i:i + 5] in hay_compact:
                            phrase_bonus = 0.22
                            break
                score = min(1.0, overlap + phrase_bonus)
            else:
                hay_words = set(norm_plain.split())
                if not hay_words or not needle_set:
                    continue
                overlap = len(needle_set & hay_words) / max(1, len(needle_set))
                # Contiguous phrase bonus strongly rewards actual lyric lines over random shared words
                phrase_bonus = 0.0
                if len(needle_words) >= 4:
                    for i in range(0, len(needle_words) - 3):
                        sub = " ".join(needle_words[i:i + 4])
                        if sub in norm_plain:
                            phrase_bonus = 0.20
                            break
                elif len(needle_words) >= 3:
                    sub = " ".join(needle_words[:3])
                    if sub in norm_plain:
                        phrase_bonus = 0.14
                score = min(1.0, overlap + phrase_bonus)
            # Shared words alone are not a match: a run of the sung line must be in the lyrics.
            if phrase_bonus > 0.0 and score > best_score:
                best_score = score
                best = item

        if not best or best_score < 0.60:
            return None

        title = str(best.get("trackName") or "").strip()
        artist = str(best.get("artistName") or "").strip()
        if not title:
            return None
        dur = best.get("duration")
        return {
            "title": title[:300],
            "artist": artist[:300] or "Unknown artist",
            "album": str(best.get("albumName") or "").strip()[:300],
            "duration": int(dur) if isinstance(dur, (int, float)) and dur > 0 else None,
            "cover": "",
            "source": "Lyrics (LRCLIB)",
            "confidence_score": round(min(0.92, best_score), 2),
        }

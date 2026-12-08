"""Hybrid online + local cover, instrumental, remix, and deep melody recognition engine.

Combines:
1. Local exact fingerprints (strict)
2. Cloud cover & humming engines (ACRCloud Humming/Cover, AudD Humming/Offset)
3. Free Shazam multi-pass cover/instrumental/pitch-shift/EQ rescue + cover-version annotation
4. Vocal cover lyrics matching (Whisper vocal-enhanced + multi-phrase LRCLIB / AudD findLyrics)
5. Local multi-feature HPSS + CENS + Melodic-Salience chroma alignment
6. FREE Online Studio-Preview Melody Matching (fetches 30s Deezer/iTunes previews for hint/context candidates,
   decodes natively via Windows Media Foundation / ffmpeg / PyAV, and verifies the actual melody & harmony
   across all 12 semitone transpositions and 9 tempo scales!)
"""

from __future__ import annotations

import asyncio
from collections import Counter, OrderedDict
from itertools import zip_longest
import re
import time
import unicodedata

import aiohttp
import numpy as np

from audio_analysis import wav_sample
from audio_rescue import (
    analyze_audio_condition,
    apply_rescue_variant,
    select_best_music_window,
)
from enrichment import is_safe_preview_url, parse_cover_relation
from local_catalog import decode_audio_file_bytes
from logging_setup import get_logger
from melody_matcher import (
    base_title,
    dequantize_chroma,
    extract_chroma_sequence,
    is_strong_match,
    match_melody_candidates,
    quantize_chroma,
    song_key,
)
from recognition import SHAZAM_SKIPPED, SHAZAM_UNAVAILABLE

log = get_logger("online_melody")

MAX_PREVIEW_BYTES = 2 * 1024 * 1024
MAX_PREVIEW_CACHE = 300

# In-process LRU cache of studio preview chroma sequences keyed by preview_url (survives within session)
_preview_chroma_cache: OrderedDict[str, tuple[dict, np.ndarray]] = OrderedDict()

_NOISE_TITLE_WORDS = re.compile(
    r"(?i)(?:\b(?:official\s+video|official\s+audio|music\s+video|lyrics?|lyric\s+video|"
    r"piano\s+cover|guitar\s+cover|acoustic\s+cover|violin\s+cover|cello\s+cover|vocal\s+cover|"
    r"orchestral\s+cover|orchestral?|music\s+box|lo[\s-]?fi|8[\s-]?bit|chiptune|backing\s+track|no\s+vocals?|"
    r"fingerstyle|instrumental|karaoke|off[\s-]?vocal|tutorial|synthesia|sheet\s+music|bgm|ost|"
    r"slowed|reverb|sped\s+up|nightcore|8d\s+audio|bass\s+boosted|remix|cover(?:ed)?|live|unplugged|mv|pv|"
    r"youtube|soundcloud|spotify|twitch|tiktok|shorts|hq|hd|4k|1080p|full\s+version|ver\.?)\b|"
    r"(?:кавер|на\s+пианино|на\s+гитаре|акустика|инструментал|оркестр|шкатулка|без\s+вокала|минус(?:овка)?|караоке|перевод|на\s+русском)|"
    r"(?:歌ってみた|弾いてみた|(?:女性|男性)?が歌う|カバー|ピアノ|ギター|アコースティック|カラオケ|オフボーカル|オルゴール|吹奏楽|伴奏|インスト)|"
    r"(?:피아노|기타|커버|반주|인스트|오르골))"
)
_CJK_BRACKETS = re.compile(r"[【『「《][^】』」》]*[】』」》]")
# Japanese and Chinese titles put the song name in these quotes; 【】 holds tags and sometimes the name.
_QUOTED_TITLE = re.compile(r"[「『《]([^」』》]{1,60})[」』》]")
_TAG_BRACKETS = re.compile(r"【([^】]{1,60})】")
_SITE_SUFFIX = re.compile(
    r"\s*[-–—|]\s*(?:YouTube(?:\s+Music)?|SoundCloud|VK(?:\s+Музыка)?|Twitch|TikTok|Mozilla Firefox|Google Chrome|Microsoft Edge).*$",
    re.I,
)
# Who sang the cover only spoils a catalogue search.
_COVER_CREDIT = re.compile(
    r"(?i)(?:(?:\b(?:piano|guitar|acoustic|violin|cello|vocal|orchestral)\s+)?\bcover(?:ed)?(?:\s+by\b.*|\s*$)|歌ってみた.*|\bver\..*)"
)
_TITLE_SEPARATORS = re.compile(r"\s*(?:[/／|｜┃┊]|—|–|\s-\s)\s*")


def clean_context_query(raw_text: str) -> str:
    """Turn a noisy browser tab title like '【歌ってみた】Numb (Piano Cover) - YouTube' into a clean studio query."""
    if not raw_text:
        return ""
    text = _SITE_SUFFIX.sub("", raw_text)
    text = re.sub(r"^\(\d+\)\s*", "", text)
    text = _CJK_BRACKETS.sub(" ", text)
    text = re.sub(r"[\(\[\{][^)\]}]*[\)\]\}]", " ", text)
    text = _NOISE_TITLE_WORDS.sub(" ", text)
    text = re.sub(r"[^\w\s'&\-]", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" -–—")
    if len(text) < 2:
        return ""
    if len(text.split()) > 10:
        return text[:80].strip()
    return text[:90]


def expand_search_queries(raw_text: str) -> list[str]:
    """Catalogue queries from a video or tab title: the song named in it first, then its other parts."""
    if not raw_text:
        return []
    text = re.sub(r"^\(\d+\)\s*", "", _SITE_SUFFIX.sub("", raw_text))
    quoted = [clean_context_query(found) for found in _QUOTED_TITLE.findall(text)]
    tags = [clean_context_query(found) for found in _TAG_BRACKETS.findall(text)]
    rest = _TAG_BRACKETS.sub(" ", _QUOTED_TITLE.sub(" / ", text))
    rest = re.sub(r"[\(\[\{（][^)\]}）]*[\)\]\}）]", " ", rest)
    parts = [clean_context_query(_COVER_CREDIT.sub(" ", part)) for part in _TITLE_SEPARATORS.split(rest)]
    parts = [part for part in parts if part]

    ordered: list[str] = []
    quoted = [name for name in quoted if name]
    if quoted:
        ordered += [f"{quoted[0]} {parts[0]}"] if parts else []
        ordered += quoted + parts
    else:
        ordered += [f"{parts[0]} {parts[1]}"] if len(parts) >= 2 else []
        ordered += parts[:1] + [tag for tag in tags if tag] + parts[1:]
        if not parts[1:]:
            ordered += tags
    out: list[str] = []
    for query in ordered:
        if query and query.casefold() not in {x.casefold() for x in out}:
            out.append(query[:90])
    return out[:3]


_CJK_RUN = "぀-ヿ㐀-鿿가-힯"
# (?=\\w): the "・" between Japanese words is punctuation, here as in song_key.
_TITLE_WORDS = re.compile(f"(?:(?=\\w)[{_CJK_RUN}])+|[^\\W{_CJK_RUN}]+")


def _title_words(text: str) -> list[str]:
    return _TITLE_WORDS.findall(unicodedata.normalize("NFKC", str(text)).casefold())


def titles_named_in(hints: list[str], titles) -> frozenset[str]:
    """Which of these song titles the tab or player titles already mention, as whole words."""
    heard = [_title_words(_NOISE_TITLE_WORDS.sub(" ", str(hint))) for hint in hints]
    spaced = [f" {' '.join(words)} " for words in heard]
    joined = ["".join(words) for words in heard]
    named = set()
    for title in titles:
        words = _title_words(base_title(str(title)))
        key = "".join(words)
        if re.search(f"[{_CJK_RUN}]", key):  # Japanese and Chinese have no spaces between words
            found = len(key) >= 2 and any(key in text for text in joined)
        else:
            # A short single word such as "The" says nothing about which song this is.
            found = (len(words) > 1 or len(key) >= 4) and any(f" {' '.join(words)} " in text for text in spaced)
        if found:
            named.add(key)
    # "Out" inside a title that names "IRIS OUT" is not a second song.
    return frozenset(key for key in named if not any(key != other and key in other for other in named))


async def _catalog_search(enricher, query: str) -> list[dict]:
    """The live cover check asks for the same titles every few seconds: remember the answers."""
    cache = getattr(enricher, "_preview_search_cache", None)
    if not isinstance(cache, OrderedDict):
        cache = OrderedDict()
        enricher._preview_search_cache = cache
    key = query.casefold()
    if key not in cache:
        found = await enricher.search_catalog_previews(query, limit=10)
        if not found:
            return found
        cache[key] = found
        while len(cache) > 32:
            cache.popitem(last=False)
    return cache[key]


async def named_candidates(hints: list[str], enricher, *, limit: int = 3) -> list[dict]:
    """Catalogue entries for the songs the titles mention, one per song, the best artist first."""
    queries: list[str] = []
    for hint in hints:
        queries += [q for q in expand_search_queries(str(hint)) if q not in queries]
    items: list[dict] = []
    for query in queries[:3]:
        items += await _catalog_search(enricher, query)
    named = titles_named_in(hints, [item["title"] for item in items])
    artists = titles_named_in(hints, [item["artist"] for item in items])

    # The original artist usually shows up with other songs too; a one-off cover channel does not.
    appearances = Counter(item["artist"].casefold() for item in items)

    def rank(item: dict) -> tuple:
        return (
            song_key(item["artist"]) not in artists,
            base_title(item["title"]) != item["title"].strip(),
            bool(parse_cover_relation(item["title"], item["artist"])["is_cover_version"]),
            -appearances[item["artist"].casefold()],
        )

    chosen: dict[str, dict] = {}
    for item in sorted(items, key=rank):
        key = song_key(item["title"])
        if key in named:
            chosen.setdefault(key, item)
    # A long title is a better sign than a short word that happens to be inside it.
    return [chosen[key] for key in sorted(chosen, key=len, reverse=True)][:limit]


async def match_online_previews(
    query_chroma: np.ndarray,
    queries: list[str],
    enricher,
    session: aiohttp.ClientSession,
    *,
    max_previews: int = 14,
    hints: list[str] | None = None,
) -> tuple[dict, int]:
    """Search Deezer/iTunes 30s studio previews for candidate queries and acoustically verify the melody."""
    empty = {"match_kind": "none", "best": None, "candidates": []}
    if enricher is None or session is None or len(query_chroma) < 10 or not queries:
        return empty, 0

    preview_items: list[dict] = []
    seen_urls: set[str] = set()
    found_lists = [await _catalog_search(enricher, q) for q in queries[:3]]
    # Take turns between the queries, so the first one cannot fill every slot.
    for turn in zip_longest(*found_lists):
        for item in turn:
            u = (item or {}).get("preview_url", "")
            if u and u not in seen_urls:
                seen_urls.add(u)
                preview_items.append(item)
    preview_items = preview_items[:max_previews]
    if not preview_items:
        return empty, 0

    sem = asyncio.Semaphore(4)
    tasks = [_download_and_extract_preview_chroma(session, item, sem) for item in preview_items]
    decoded = await asyncio.gather(*tasks)
    online_entries = [pair for pair in decoded if pair is not None]
    if not online_entries:
        return empty, 0

    expected = titles_named_in(hints or [], [meta["title"] for meta, _ in online_entries])
    online_res = await asyncio.to_thread(
        match_melody_candidates, query_chroma, online_entries, top_k=3, expected=expected,
    )
    for c in online_res.get("candidates") or []:
        c["source"] = f"Мелодия · превью ({c.get('provider') or 'Deezer/iTunes'})"
    if online_res.get("best"):
        online_res["best"]["source"] = f"Мелодия · превью ({online_res['best'].get('provider') or 'Deezer/iTunes'})"
    return online_res, len(online_entries)


async def _download_and_extract_preview_chroma(
    session: aiohttp.ClientSession,
    item: dict,
    sem: asyncio.Semaphore,
) -> tuple[dict, np.ndarray] | None:
    url = str(item.get("preview_url") or "")
    if not is_safe_preview_url(url):
        return None
    cached = _preview_chroma_cache.get(url)
    if cached is not None:
        _preview_chroma_cache.move_to_end(url)
        return cached

    async with sem:
        try:
            async with session.get(
                url,
                allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=5.0, connect=2.0, sock_read=3.5),
            ) as resp:
                if resp.status != 200:
                    return None
                buf = bytearray()
                async for chunk in resp.content.iter_chunked(32768):
                    buf.extend(chunk)
                    if len(buf) > MAX_PREVIEW_BYTES:
                        return None
                raw_bytes = bytes(buf)
        except (aiohttp.ClientError, TimeoutError, OSError):
            return None

    if len(raw_bytes) < 2048:
        return None

    ext = str(item.get("preview_ext") or (".m4a" if ".m4a" in url.lower() else ".mp3"))

    def _decode_and_chroma():
        samples, rate = decode_audio_file_bytes(raw_bytes, filename=f"preview{ext}")
        chroma = extract_chroma_sequence(samples, rate, max_frames=260)
        return chroma

    try:
        chroma = await asyncio.to_thread(_decode_and_chroma)
    except Exception:
        return None
    if len(chroma) < 12:
        return None

    meta = {
        "title": item["title"],
        "artist": item["artist"],
        "album": item.get("album", ""),
        "cover": item.get("cover", ""),
        "duration": item.get("duration"),
        "genre": item.get("genre", ""),
        "catalog_verified": True,
        "provider": item.get("provider", "Online"),
    }
    _preview_chroma_cache[url] = (meta, chroma)
    _preview_chroma_cache.move_to_end(url)
    while len(_preview_chroma_cache) > MAX_PREVIEW_CACHE:
        _preview_chroma_cache.popitem(last=False)
    return meta, chroma


def _annotate_cover_info(entry: dict) -> dict:
    """Attach canonical composition metadata when a recognized track is a cover/instrumental version."""
    rel = parse_cover_relation(entry.get("title", ""), entry.get("artist", ""))
    out = dict(entry)
    if rel["is_cover_version"]:
        out["cover_version"] = rel["version_tag"]
        out["original_title"] = rel["base_title"]
    return out


async def recognize_hybrid_melody(
    samples: np.ndarray,
    rate: int,
    *,
    start_sec: float = 0.0,
    end_sec: float | None = None,
    hint: str = "",
    context_hints: list[str] | tuple[str, ...] = (),
    catalog=None,
    recognizer=None,
    offline: bool = False,
    privacy_mode: bool = False,
    privacy_speech_present: bool = False,
) -> dict:
    """Run maximum-power hybrid online + local cover/instrumental/melody recognition."""
    started = time.perf_counter()
    stages: list[dict] = []

    if len(samples) == 0 or rate <= 0:
        return {
            "match_kind": "none",
            "best": None,
            "candidates": [],
            "stages": [{"id": "slice", "label": "Нет аудиоданных", "status": "skip"}],
            "tip": "Запустите звук или загрузите аудиофайл длительностью от 3 секунд.",
        }

    # 1. Select time slice (user-chosen range OR automatic highest-salience chorus/hook window)
    s0 = max(0, int(round(max(0.0, float(start_sec)) * rate)))
    s1 = int(round(float(end_sec) * rate)) if (end_sec is not None and end_sec > start_sec) else len(samples)
    sliced = samples[s0:min(len(samples), s1)]
    if len(sliced) < int(rate * 2.5):
        return {
            "match_kind": "none",
            "best": None,
            "candidates": [],
            "stages": [{"id": "slice", "label": "Слишком короткий фрагмент (< 2.5 с)", "status": "skip"}],
            "tip": "Выберите фрагмент не короче 3–4 секунд с чёткой мелодией.",
        }

    # Pick salient ~11s clip for cloud acoustic/humming engines, keep up to 24s for chroma alignment
    if len(sliced) > int(rate * 12.5):
        wins = await asyncio.to_thread(select_best_music_window, sliced, rate, target_seconds=11.0, max_candidates=1)
        w0, w1 = wins[0] if wins else (0, min(len(sliced), int(rate * 11.0)))
        cloud_clip = sliced[w0:w1]
    else:
        cloud_clip = sliced
    chroma_clip = sliced[:int(rate * 26.0)]

    # 2. Stage 1: Instant local exact recording fingerprint (strict=True)
    if catalog is not None and getattr(catalog, "index", None):
        exact = await asyncio.to_thread(catalog.recognize, cloud_clip, rate, strict=True)
        if exact is not None:
            exact = _annotate_cover_info({**exact, "match_kind": "recording"})
            stages.append({"id": "local_exact", "label": "Локальный точный отпечаток", "status": "hit"})
            return {
                "match_kind": "recording",
                "best": exact,
                "candidates": [exact],
                "stages": stages,
                "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 1),
            }
        stages.append({"id": "local_exact", "label": "Локальный точный отпечаток", "status": "miss"})

    # Check if external cloud audio upload is allowed (respects offline_mode & Privacy speech gate!)
    async def _clip_cloud_safe(clip_samples: np.ndarray) -> tuple[bool, dict | None]:
        if offline or recognizer is None:
            return False, None
        if not privacy_mode:
            return True, None
        clip_pcm = np.clip(clip_samples, -32767, 32767).astype("<i2").tobytes()
        blocked, clip_cond = await recognizer._check_privacy_speech_gate(
            clip_pcm, rate, 1, privacy_speech_present=privacy_speech_present,
        )
        return (not blocked), clip_cond

    def _tightened() -> bool:
        # Local-only or privacy mode switched on after this search started.
        return getattr(recognizer, "offline", False) is True or (
            not privacy_mode and getattr(recognizer, "privacy_mode", False) is True)

    cloud_allowed = not offline and recognizer is not None
    raw_mono = np.clip(cloud_clip, -32767, 32767).astype("<i2").tobytes()
    cond = None
    if cloud_allowed and privacy_mode:
        primary_safe, cond = await _clip_cloud_safe(cloud_clip)
        if not primary_safe:
            cloud_allowed = False
            stages.append({"id": "privacy", "label": "Режим приватности: обнаружена речь (облако отключено)", "status": "blocked"})

    wav_16k = await asyncio.to_thread(wav_sample, cloud_clip, rate, 16000) if cloud_allowed else b""
    cloud_candidates: list[dict] = []

    # 3. Stage 2: Dedicated Cloud Cover / Humming Engines (ACRCloud Cover/Humming & AudD Humming/Offset)
    if cloud_allowed:
        if (getattr(recognizer, "acr_host", "") and getattr(recognizer, "acr_key", "")
                and getattr(recognizer, "acr_secret", "") and not _tightened()):
            try:
                acr = await asyncio.wait_for(recognizer.recognize_acrcloud(wav_16k, include_humming=True), timeout=9.0)
            except Exception as err:
                log.debug("Hybrid ACRCloud cover/humming error: %s", err)
                acr = None
            if acr is not None:
                mk = acr.get("match_kind") or "composition_unknown_version"
                acr = _annotate_cover_info(acr)
                if getattr(recognizer, "_enrich_track", None):
                    acr = await recognizer._enrich_track(acr)
                stages.append({"id": "acrcloud", "label": "ACRCloud (Каверы и мелодия)", "status": "hit"})
                cands = acr.get("candidates") or [acr]
                if mk == "ambiguous_candidates":
                    cloud_candidates.extend(cands)
                else:
                    return {
                        "match_kind": mk,
                        "best": acr,
                        "candidates": cands[:3],
                        "stages": stages,
                        "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 1),
                    }
            else:
                stages.append({"id": "acrcloud", "label": "ACRCloud (Каверы и мелодия)", "status": "miss"})

        if getattr(recognizer, "audd_token", "") and not _tightened():
            try:
                audd = await asyncio.wait_for(recognizer.recognize_audd_humming(wav_16k), timeout=9.0)
                if not audd and not _tightened():
                    audd = await asyncio.wait_for(recognizer.recognize_audd(wav_16k), timeout=8.0)
                    if audd:
                        audd["match_kind"] = "recording"
            except Exception as err:
                log.debug("Hybrid AudD cover/humming error: %s", err)
                audd = None
            if audd is not None:
                mk = audd.get("match_kind") or "composition_unknown_version"
                audd = _annotate_cover_info(audd)
                stages.append({"id": "audd", "label": "AudD (Мелодия / Кавер)", "status": "hit"})
                return {
                    "match_kind": mk,
                    "best": audd,
                    "candidates": (audd.get("candidates") or [audd])[:3],
                    "stages": stages,
                    "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 1),
                }
            stages.append({"id": "audd", "label": "AudD (Мелодия / Кавер)", "status": "miss"})

    # 4. Stage 3: Free Shazam Multi-Pass Cover / Instrumental / Backing-Track / Pitch-Shift / EQ Rescue
    if cloud_allowed and getattr(recognizer, "shazam", None) is not None and recognizer.shazam_retry_in() <= 0:
        if cond is None:
            cond = await asyncio.to_thread(analyze_audio_condition, raw_mono, rate, 1)
        shazam_passes: list[tuple[str, str, bytes]] = [("clean", "Shazam", wav_16k)]
        # On long clips (> 22s), also test a 2nd distinct chorus/hook window cleanly — with its own privacy gate!
        if len(sliced) > int(rate * 22.0):
            extra_wins = await asyncio.to_thread(select_best_music_window, sliced, rate, target_seconds=11.0, max_candidates=2)
            if len(extra_wins) >= 2:
                ew0, ew1 = extra_wins[1]
                alt_clip = sliced[ew0:ew1]
                alt_safe, _ = await _clip_cloud_safe(alt_clip)
                if alt_safe:
                    alt_wav = await asyncio.to_thread(wav_sample, alt_clip, rate, 16000)
                    shazam_passes.append(("chorus_2", "Shazam (фрагмент 2)", alt_wav))
                elif privacy_mode:
                    stages.append({"id": "privacy_chorus_2", "label": "Режим приватности: доп. фрагмент пропущен (речь)", "status": "blocked"})
        # Build targeted rescue passes for covers/instrumentals/remixes/pitch-shifted/slowed/noisy clips
        # Most useful first: only as many are built as will be sent.
        rescue_names = [
            "noise_shield",
            "eq_balanced",
            "harmonic_music",
            "slowed_115",
            "spedup_085",
            "vocal_isolate_eq",
            "pitch_up_1",
            "pitch_down_1",
        ]
        for vname in rescue_names[:9 - len(shazam_passes)]:
            try:
                r_samp, r_rate = await asyncio.to_thread(apply_rescue_variant, raw_mono, rate, 1, vname)
                shazam_passes.append((vname, f"Shazam · {vname}", await asyncio.to_thread(wav_sample, r_samp, r_rate, 16000)))
            except Exception:
                continue

        shazam_hit = None
        for idx, (vname, _, pass_wav) in enumerate(shazam_passes):
            if recognizer.shazam_retry_in() > 0 or _tightened():
                break
            res = await recognizer.lookup_shazam(pass_wav, bypass_min_interval=(idx == 0))
            if res is SHAZAM_SKIPPED or res is SHAZAM_UNAVAILABLE or res is None:
                continue
            shazam_hit = _annotate_cover_info(res)
            if vname not in ("clean", "chorus_2"):
                shazam_hit["source"] = f"{shazam_hit['source']} · {vname}"
                shazam_hit["rescue_variant"] = vname
            # If Shazam identified a published cover/instrumental recording, mark cleanly!
            shazam_hit["match_kind"] = "recording"
            if getattr(recognizer, "_enrich_track", None):
                shazam_hit = await recognizer._enrich_track(shazam_hit)
            stages.append({"id": "shazam_deep", "label": f"Shazam + DSP ({vname})", "status": "hit"})
            return {
                "match_kind": "recording",
                "best": shazam_hit,
                "candidates": [shazam_hit],
                "stages": stages,
                "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 1),
            }
        stages.append({"id": "shazam_deep", "label": "Shazam + DSP (EQ / минусовка / питч)", "status": "miss"})

    # 5. Stage 4: Vocal Cover Lyrics Recognition (Whisper + Multi-Phrase LRCLIB + AudD findLyrics)
    if (
        cloud_allowed
        and not _tightened()
        and bool(getattr(recognizer, "online_lyrics", True))
        and getattr(recognizer, "lyrics_enabled", False)
        and not getattr(recognizer, "_whisper_unavailable", True)
    ):
        try:
            lyr = await asyncio.wait_for(recognizer.recognize_lyrics(cloud_clip, rate), timeout=18.0)
        except Exception:
            lyr = None
        if lyr is not None:
            lyr = _annotate_cover_info({**lyr, "match_kind": "composition_unknown_version"})
            if getattr(recognizer, "_enrich_track", None):
                lyr = await recognizer._enrich_track(lyr)
            stages.append({"id": "lyrics", "label": "Вокал и текст (Whisper + LRCLIB)", "status": "hit"})
            return {
                "match_kind": "composition_unknown_version",
                "best": lyr,
                "candidates": [lyr],
                "stages": stages,
                "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 1),
            }
        stages.append({"id": "lyrics", "label": "Вокал и текст (Whisper + LRCLIB)", "status": "miss"})

    # 6. Extract Query Multi-Feature Chroma ONCE for Stage 5 (Local) & Stage 6 (Free Online Previews)!
    #    For long instrumental/cover clips (>15s), also check the highest-salience chorus/hook sub-window
    #    so slow quiet intros never dilute harmonic alignment!
    query_chroma = await asyncio.to_thread(extract_chroma_sequence, chroma_clip, rate, max_frames=260)
    hook_chroma = None
    if len(sliced) > int(rate * 15.0) and len(cloud_clip) >= int(rate * 6.0):
        hook_chroma = await asyncio.to_thread(extract_chroma_sequence, cloud_clip, rate, max_frames=160)

    local_entries: list[tuple[dict, np.ndarray]] = []
    if catalog is not None and len(query_chroma) >= 10:
        with catalog._lock:
            for tid, meta in enumerate(catalog.tracks):
                if meta.get("removed"):
                    continue
                ref = catalog._melody_chroma.get(tid)
                if ref is not None and len(ref) >= 10:
                    local_entries.append((meta, ref))

    local_res = (
        await asyncio.to_thread(match_melody_candidates, query_chroma, local_entries, top_k=3)
        if local_entries and len(query_chroma) >= 10
        else {"match_kind": "none", "best": None, "candidates": []}
    )
    if (
        local_res["match_kind"] != "composition_unknown_version"
        and local_entries
        and hook_chroma is not None
        and len(hook_chroma) >= 10
    ):
        hook_local = await asyncio.to_thread(match_melody_candidates, hook_chroma, local_entries, top_k=3)
        if hook_local["match_kind"] == "composition_unknown_version" or (
            hook_local.get("candidates") and (
                not local_res.get("candidates")
                or float(hook_local["candidates"][0].get("score") or 0.0) > float(local_res["candidates"][0].get("score") or 0.0)
            )
        ):
            local_res = hook_local
    local_hit = local_res["match_kind"] == "composition_unknown_version" and local_res["best"] is not None
    stages.append({
        "id": "local_chroma",
        "label": f"Локальная библиотека мелодий ({len(local_entries)} тр.)",
        "status": "hit" if local_hit else ("candidate" if local_res.get("candidates") else "miss"),
    })
    # A weaker local hit still has to beat what the online previews find.
    if local_hit and is_strong_match(local_res["best"]):
        return {
            **local_res,
            "stages": stages,
            "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 1),
        }

    # 7. Stage 6: FREE ONLINE STUDIO-PREVIEW MELODY MATCHING (Deezer + iTunes 30s Previews -> Chroma Alignment!)
    online_res: dict = {"match_kind": "none", "best": None, "candidates": []}
    enricher = getattr(recognizer, "enricher", None) if recognizer is not None else None
    session = getattr(recognizer, "session", None) if recognizer is not None else None
    if (
        not offline
        and not _tightened()
        and bool(getattr(recognizer, "online_previews", True))
        and enricher is not None
        and session is not None
        and len(query_chroma) >= 10
    ):
        search_queries: list[str] = []
        clean_user_hint = (hint or "").strip()
        if clean_user_hint:
            for q in expand_search_queries(clean_user_hint) or [clean_user_hint]:
                if q.casefold() not in {x.casefold() for x in search_queries}:
                    search_queries.append(q)
        if not privacy_mode:
            for ctx_raw in context_hints:
                for cleaned in expand_search_queries(ctx_raw):
                    if cleaned and cleaned.casefold() not in {x.casefold() for x in search_queries}:
                        search_queries.append(cleaned)

        if search_queries:
            online_res, decoded_count = await match_online_previews(
                query_chroma, search_queries[:3], enricher, session, max_previews=16,
                hints=([clean_user_hint] if clean_user_hint else []) + ([] if privacy_mode else list(context_hints)),
            )
            if decoded_count > 0:
                stages.append({
                    "id": "online_preview_chroma",
                    "label": f"Онлайн-проверка мелодии по превью ({decoded_count} тр.)",
                    "status": "hit" if online_res.get("best") else ("candidate" if online_res.get("candidates") else "miss"),
                })
            else:
                stages.append({"id": "online_preview_chroma", "label": "Онлайн-превью (подходящих превью не найдено)", "status": "miss"})
        else:
            stages.append({
                "id": "online_preview_chroma",
                "label": "Онлайн-проверка превью (введите подсказку: артист / игра / жанр)",
                "status": "hint_needed",
            })

    # Combine best candidates from ACRCloud ambiguous + Local chroma + Online preview chroma
    hits = [
        found for found in (online_res, local_res)
        if found.get("match_kind") == "composition_unknown_version" and found.get("best") is not None
    ]
    if hits:
        return {
            **max(hits, key=lambda found: float(found["best"].get("score") or 0.0)),
            "stages": stages,
            "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 1),
        }

    merged_cands: list[dict] = []
    seen_cands: set[tuple[str, str]] = set()
    for src_list in (cloud_candidates, online_res.get("candidates") or [], local_res.get("candidates") or []):
        for c in src_list:
            k = (str(c.get("artist", "")).casefold(), str(c.get("title", "")).casefold())
            if k not in seen_cands:
                seen_cands.add(k)
                merged_cands.append(c)
    merged_cands.sort(key=lambda x: float(x.get("score") or x.get("confidence_score") or 0.0), reverse=True)
    if merged_cands:
        return {
            "match_kind": "ambiguous_candidates",
            "best": None,
            "candidates": merged_cands[:3],
            "stages": stages,
            "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 1),
        }

    has_acr = bool(recognizer and getattr(recognizer, "acr_host", "") and getattr(recognizer, "acr_key", ""))
    if offline:
        tip = "Включён локальный режим. Добавьте оригинальные треки в локальную библиотеку или выключите «Только локально»."
    elif not hint and not has_acr:
        tip = (
            "Для бесплатного онлайн-поиска кавера/инструментала укажите подсказку (артиста, аниме, игру или жанр) — "
            "HearShape сверит мелодию по 30-секундным студийным превью Deezer/iTunes. Для поиска каверов по всей базе без подсказок "
            "подключите бесплатный тариф ACRCloud (Cover/Humming) в Настройках → Резервные движки."
        )
    else:
        tip = "Совпадений не найдено. Попробуйте выделить припев подлиннее, от 20 секунд, или уточнить подсказку."

    return {
        "match_kind": "none",
        "best": None,
        "candidates": [],
        "stages": stages,
        "tip": tip,
        "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 1),
    }

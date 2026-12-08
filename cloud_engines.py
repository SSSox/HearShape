"""Cloud audio recognition engine clients (AudD, ACRCloud, AcoustID/Chromaprint, AudioTag)."""

from __future__ import annotations

import asyncio
import base64
import hmac
import json
import subprocess
import time

import aiohttp

from track_models import song


def parse_audd_track(track: dict, source_label: str = "AudD") -> dict | None:
    """Normalize an AudD track payload into a canonical HearShape song dict."""
    if not isinstance(track, dict) or not track.get("title"):
        return None
    cover = ""
    spotify_imgs = ((track.get("spotify") or {}).get("album") or {}).get("images") or []
    if spotify_imgs and isinstance(spotify_imgs[0], dict):
        cover = str(spotify_imgs[0].get("url") or "")
    apple_art = ((track.get("apple_music") or {}).get("artwork") or {}).get("url") or ""
    if not cover and apple_art:
        cover = str(apple_art).replace("{w}", "600").replace("{h}", "600")
    dur_ms = (track.get("spotify") or {}).get("duration_ms") or (track.get("apple_music") or {}).get("durationInMillis")
    duration = dur_ms / 1000.0 if isinstance(dur_ms, (int, float)) and dur_ms > 0 else None
    return song(
        track.get("title"),
        track.get("artist"),
        source_label,
        cover=cover,
        album=track.get("album") or "",
        duration=duration,
    )


async def audd_recognize(post_audio, token: str, wav: bytes) -> dict | None:
    result = await post_audio(
        "https://api.audd.io/",
        {"api_token": token, "return": "apple_music,spotify"},
        "file",
        wav,
    )
    if result.get("status") != "success":
        raise ValueError("AudD rejected the request")
    track = result.get("result")
    return parse_audd_track(track, "AudD") if track else None


async def audd_recognize_humming(post_audio, token: str, wav: bytes) -> dict | None:
    """AudD recognizeWithOffset endpoint: supports humming, live, covers & offset-tolerant neural matching."""
    if not token:
        return None
    result = await post_audio(
        "https://api.audd.io/recognizeWithOffset/",
        {"api_token": token, "return": "apple_music,spotify"},
        "file",
        wav,
    )
    if result.get("status") != "success":
        return None
    raw_res = result.get("result")
    if isinstance(raw_res, dict) and raw_res.get("title"):
        matched = parse_audd_track(raw_res, "AudD (Мелодия / Кавер)")
        if matched:
            matched["match_kind"] = "composition_unknown_version"
        return matched
    if isinstance(raw_res, dict) and isinstance(raw_res.get("list"), list) and raw_res["list"]:
        cands = []
        for item in raw_res["list"][:5]:
            parsed = parse_audd_track(item, "AudD (Мелодия / Кавер)")
            if parsed:
                sc = item.get("score")
                if isinstance(sc, (int, float)):
                    parsed["score"] = round(float(sc) / 100.0 if sc > 1.0 else float(sc), 3)
                cands.append(parsed)
        if cands:
            top = dict(cands[0])
            top["match_kind"] = "composition_unknown_version"
            top["candidates"] = cands[:3]
            return top
    return None


async def audd_recognize_lyrics(session, read_json, token: str, lyrics_text: str, source_errors) -> dict | None:
    """AudD findLyrics endpoint as a backup for vocal covers when AudD token is configured."""
    if not token or session is None or not lyrics_text or len(lyrics_text.split()) < 4:
        return None
    try:
        async with session.get(
            "https://api.audd.io/findLyrics/",
            params={"api_token": token, "q": lyrics_text[:160]},
            allow_redirects=False,
            timeout=aiohttp.ClientTimeout(total=5, connect=2, sock_read=4),
        ) as resp:
            if resp.status != 200:
                return None
            data = await read_json(resp)
    except source_errors:
        return None
    if data.get("status") != "success":
        return None
    items = data.get("result") or []
    if not isinstance(items, list) or not items:
        return None
    first = items[0]
    if not isinstance(first, dict) or not first.get("title"):
        return None
    res = song(
        first.get("title"),
        first.get("artist"),
        "AudD (Текст вокала)",
        confidence="medium",
        confidence_score=0.78,
    )
    if res:
        res["match_kind"] = "composition_unknown_version"
    return res


async def acrcloud_recognize(
    post_audio,
    host: str,
    access_key: str,
    access_secret: str,
    wav: bytes,
    *,
    include_humming: bool = True,
) -> dict | None:
    path = "/v1/identify"
    timestamp = str(int(time.time()))
    message = "\n".join(("POST", path, access_key, "audio", "1", timestamp))
    signature = hmac.digest(access_secret.encode(), message.encode(), "sha1")
    result = await post_audio(
        f"https://{host}{path}",
        {
            "access_key": access_key,
            "data_type": "audio",
            "signature_version": "1",
            "timestamp": timestamp,
            "signature": base64.b64encode(signature).decode("ascii"),
            "sample_bytes": str(len(wav)),
        },
        "sample",
        wav,
    )
    code = result.get("status", {}).get("code")
    if code == 1001:
        return None
    if code != 0:
        raise ValueError(f"ACRCloud error code {code}")
    metadata = result.get("metadata") or {}
    tracks = metadata.get("music") or []
    if tracks:
        track = tracks[0]
        artists = ", ".join(item["name"] for item in track.get("artists") or [] if item.get("name"))
        album = (track.get("album") or {}).get("name") or ""
        dur_ms = track.get("duration_ms")
        offset_ms = track.get("play_offset_ms")
        matched = song(
            track.get("title"),
            artists,
            "ACRCloud",
            album=album,
            duration=(dur_ms / 1000.0) if isinstance(dur_ms, (int, float)) and dur_ms > 0 else None,
            offset=(offset_ms / 1000.0) if isinstance(offset_ms, (int, float)) and offset_ms >= 0 else None,
        )
        if matched is not None:
            matched["match_kind"] = "recording"
        return matched

    humming = metadata.get("humming") or []
    if include_humming and humming:
        parsed_cands: list[dict] = []
        for item in humming[:5]:
            artists = ", ".join(a["name"] for a in item.get("artists") or [] if a.get("name"))
            album = (item.get("album") or {}).get("name") or ""
            try:
                raw_score = float(item.get("score") or 0.0)
                norm_score = raw_score / 100.0 if raw_score > 1.5 else raw_score
            except (TypeError, ValueError):
                norm_score = 0.65
            dur_ms = item.get("duration_ms")
            try:
                dur_s = float(dur_ms) / 1000.0 if dur_ms else None
            except (TypeError, ValueError):
                dur_s = None
            entry = song(
                item.get("title"),
                artists,
                "ACRCloud (Мелодия / Кавер)",
                album=album,
                duration=dur_s,
                confidence="high" if norm_score >= 0.72 else "medium",
                confidence_score=max(0.45, min(0.96, norm_score)),
            )
            if entry is not None:
                entry["score"] = round(norm_score, 3)
                entry["match_kind"] = "composition_unknown_version"
                parsed_cands.append(entry)
        if parsed_cands:
            top = dict(parsed_cands[0])
            top["candidates"] = parsed_cands[:3]
            if len(parsed_cands) > 1 and (
                top.get("score", 0.0) < 0.65 or (top.get("score", 0.0) - parsed_cands[1].get("score", 0.0)) < 0.06
            ):
                top["match_kind"] = "ambiguous_candidates"
            return top
    return None


async def acoustid_recognize(session, read_json, fpcalc_path: str | None, api_key: str, wav: bytes) -> dict | None:
    """Free Chromaprint + AcoustID (MusicBrainz) recognition when fpcalc & key are configured."""
    if not fpcalc_path or not api_key or session is None:
        return None

    def run_fpcalc() -> tuple[int, str] | None:
        proc = subprocess.run(
            [fpcalc_path, "-json", "-length", "12", "-"],
            input=wav,
            capture_output=True,
            timeout=5,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout:
            return None
        parsed = json.loads(proc.stdout.decode("utf-8", errors="replace"))
        fp = parsed.get("fingerprint")
        dur = int(round(float(parsed.get("duration", 0))))
        return (dur, fp) if fp and dur > 0 else None

    fp_res = await asyncio.to_thread(run_fpcalc)
    if not fp_res:
        return None
    duration, fingerprint = fp_res
    async with session.post(
        "https://api.acoustid.org/v2/lookup",
        data={
            "client": api_key,
            "duration": str(duration),
            "fingerprint": fingerprint,
            "meta": "recordings+releasegroups",
        },
        allow_redirects=False,
    ) as resp:
        if resp.status != 200:
            raise ValueError(f"AcoustID HTTP {resp.status}")
        data = await read_json(resp)
    if data.get("status") != "ok":
        raise ValueError("AcoustID returned error status")
    for item in data.get("results") or []:
        if float(item.get("score", 0.0)) < 0.55:
            continue
        for rec in item.get("recordings") or []:
            title = rec.get("title")
            artists = ", ".join(a.get("name", "") for a in rec.get("artists") or [] if a.get("name"))
            if title:
                return song(title, artists, "AcoustID", duration=rec.get("duration"))
    return None


async def audiotag_recognize(session, post_audio, read_json, api_key: str, wav: bytes) -> dict | None:
    """Optional AudioTag.info REST API fallback."""
    if not api_key or session is None:
        return None
    res = await post_audio(
        "https://audiotag.info/api",
        {"action": "identify", "apikey": api_key},
        "file",
        wav,
    )
    if not res.get("success") or not res.get("token"):
        raise ValueError("AudioTag identify rejected")
    token = str(res["token"])
    for _ in range(4):
        await asyncio.sleep(1.2)
        async with session.post(
            "https://audiotag.info/api",
            data={"action": "get_result", "apikey": api_key, "token": token},
            allow_redirects=False,
        ) as resp:
            if resp.status != 200:
                raise ValueError(f"AudioTag HTTP {resp.status}")
            poll = await read_json(resp)
        state = poll.get("result")
        if state == "wait":
            continue
        if state == "found":
            data_list = poll.get("data") or []
            if data_list and data_list[0].get("tracks"):
                first_track = data_list[0]["tracks"][0]
                if isinstance(first_track, list) and len(first_track) >= 2:
                    return song(
                        first_track[0],
                        first_track[1],
                        "AudioTag",
                        album=first_track[2] if len(first_track) > 2 else "",
                    )
        return None
    return None

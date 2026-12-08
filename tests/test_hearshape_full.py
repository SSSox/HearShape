"""Comprehensive test suite for HearShape: DSP, cache, SMTC, enrichment, multi-engine failover,
5-song playlist resilience, debug logging, and FastAPI endpoints."""

import asyncio
from datetime import datetime, timedelta
import io
import json
import logging
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
import wave

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np

from app import (
    BROWSER_HEADERS,
    HOST,
    PORT,
    RollingAudioBuffer,
    _record_history,
    app as fastapi_app,
    attach_layer,
    is_extension_or_same_origin,
    is_same_origin,
    process_windows,
)
from audio_classifier import AudioSceneClassifier, ClassificationFrame, SoundDetection
from audio_ontology import map_audioset_label, map_shazam_ambient_to_group
from audio_origin import (
    AudioOriginWatcher,
    infer_domain_from_title,
    is_ignored_process,
    parse_origin_record,
    sanitize_browser_url,
    split_primary_and_independent,
)
from capture import compute_viz_frame
from effect_detector import analyze_audio_effects
from scene_graph import AudioSceneGraph, SoundMemory, resolve_visual_style
from audio_analysis import (
    AcousticChangeDetector,
    compute_audio_features,
    decode_audio,
    resample_audio,
    wav_sample,
)
from audio_rescue import (
    analyze_audio_condition,
    apply_rescue_variant,
    build_rescue_plan,
    denoise_stationary,
    isolate_music_harmonics,
    voice_cancel_stereo,
)
from enrichment import MetadataEnricher, is_safe_cover_url
from local_catalog import LocalCatalog, decode_audio_file_bytes
from logging_setup import get_logger, get_recent_logs, set_log_privacy_mode, setup_logging
from media_session import WindowsMediaWatcher, clean_media_metadata
from recognition import (
    Recognition,
    SHAZAM_SKIPPED,
    SHAZAM_UNAVAILABLE,
    ShazamHTTPClient,
    ShazamRateLimited,
    classify_track_kind,
    song,
)


def make_musical_pcm(freqs: list[float], seconds: float, rate: int = 16000, amp: float = 9000.0, seed: int = 0) -> bytes:
    """Synthesize a rich multi-harmonic time-varying musical signal (int16 mono PCM bytes)."""
    rng = np.random.default_rng(seed)
    n = int(rate * seconds)
    t = np.arange(n, dtype=np.float32) / rate
    sig = np.zeros(n, dtype=np.float32)
    # Time-varying chord progression / melody modulation so spectral landmarks are dense & unique.
    for idx, base in enumerate(freqs):
        mod = 1.0 + 0.08 * np.sin(2 * np.pi * (0.6 + 0.3 * idx) * t + idx)
        phase = np.cumsum(2 * np.pi * base * mod / rate).astype(np.float32)
        env = 0.55 + 0.45 * np.sin(2 * np.pi * (1.2 + 0.5 * idx) * t + idx * 1.1)
        sig += (amp / len(freqs)) * env * (np.sin(phase) + 0.45 * np.sin(2 * phase) + 0.2 * np.sin(3 * phase))
    # Subtle rhythmic percussive ticks
    beat = (np.sin(2 * np.pi * 2.0 * t) > 0.85).astype(np.float32)
    sig += beat * rng.normal(0, amp * 0.06, size=n).astype(np.float32)
    return np.clip(sig, -30000, 30000).astype("<i2").tobytes()


def pcm_to_wav_bytes(pcm: bytes, rate: int = 16000, channels: int = 1) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setparams((channels, 2, rate, 0, "NONE", ""))
        w.writeframes(pcm)
    return buf.getvalue()


class AudioAnalysisTests(unittest.TestCase):
    def test_decode_stereo_anti_phase_fallback(self):
        t = np.linspace(0, 1.0, 16000, endpoint=False, dtype=np.float32)
        left = (10000 * np.sin(2 * np.pi * 440 * t)).astype("<i2")
        right = (-left).astype("<i2")
        interleaved = np.column_stack([left, right]).tobytes()
        mono = decode_audio(interleaved, 2)
        self.assertGreater(float(np.sqrt(np.mean(mono ** 2))), 5000.0)

    def test_resample_48k_to_16k_preserves_frequency(self):
        rate = 48000
        t = np.linspace(0, 1.0, rate, endpoint=False, dtype=np.float32)
        samples = (12000 * np.sin(2 * np.pi * 1000 * t)).astype(np.float32)
        down, out_rate = resample_audio(samples, rate, 16000)
        self.assertEqual(out_rate, 16000)
        self.assertEqual(len(down), 16000)
        spectrum = np.abs(np.fft.rfft(down))
        peak_hz = np.fft.rfftfreq(len(down), 1.0 / out_rate)[int(np.argmax(spectrum))]
        self.assertAlmostEqual(peak_hz, 1000.0, delta=5.0)

    def test_wav_sample_target_rate_and_normalization(self):
        quiet = np.full(48000, 500.0, dtype=np.float32)
        wav = wav_sample(quiet, 48000, target_rate=16000)
        with wave.open(io.BytesIO(wav), "rb") as w:
            self.assertEqual(w.getnchannels(), 1)
            self.assertEqual(w.getframerate(), 16000)
            self.assertEqual(w.getnframes(), 16000)
            arr = np.frombuffer(w.readframes(16000), dtype="<i2")
            self.assertGreater(int(np.max(np.abs(arr))), 3000)

    def test_acoustic_change_detector_distinguishes_same_vs_new_song(self):
        detector = AcousticChangeDetector()
        song_a_1 = decode_audio(make_musical_pcm([130, 196, 261], 4.0, seed=1), 1)
        song_a_2 = decode_audio(make_musical_pcm([130, 196, 261], 4.0, amp=11500.0, seed=2), 1)
        song_b = decode_audio(make_musical_pcm([987, 1318, 1760, 2349], 4.0, seed=9), 1)

        f_a1 = compute_audio_features(song_a_1, 16000)
        f_a2 = compute_audio_features(song_a_2, 16000)
        f_b = compute_audio_features(song_b, 16000)

        detector.seed(f_a1)
        changed_same, score_same = detector.observe(f_a2)
        self.assertFalse(changed_same, f"False positive on same song (score={score_same:.3f})")

        changed_diff, score_diff = detector.observe(f_b)
        self.assertTrue(changed_diff, f"Failed to detect abrupt song change (score={score_diff:.3f})")
        self.assertGreater(score_diff, score_same)


class LocalCatalogAndCacheTests(unittest.TestCase):
    def test_library_wav_indexing_and_4s_recognition(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp) / "library"
            lib.mkdir()
            pcm = make_musical_pcm([220, 330, 554, 880], 10.0, rate=16000, seed=42)
            (lib / "Daft Punk - Instant Crush.wav").write_bytes(pcm_to_wav_bytes(pcm, rate=16000))

            stop = threading.Event()
            catalog = LocalCatalog(lib, stop, cache_path=None)
            self.assertEqual(catalog.library_count, 1)

            # Match a 4-second excerpt from the middle of the track
            full = decode_audio(pcm, 1)
            excerpt = full[16000 * 3 : 16000 * 7]
            match = catalog.recognize(excerpt, 16000)
            self.assertIsNotNone(match)
            self.assertEqual(match["artist"], "Daft Punk")
            self.assertEqual(match["title"], "Instant Crush")

            # Unrelated noise must NOT false-match
            rng = np.random.default_rng(123)
            noise = rng.normal(0, 6000, size=16000 * 4).astype(np.float32)
            self.assertIsNone(catalog.recognize(noise, 16000))

    def test_auto_learning_and_persistent_disk_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_file = Path(tmp) / "cache" / "learned.json.gz"
            catalog = LocalCatalog(None, threading.Event(), cache_path=cache_file)

            pcm = make_musical_pcm([185, 277, 415, 740], 6.0, rate=16000, seed=7)
            samples = decode_audio(pcm, 1)
            track = {
                "title": "Midnight City",
                "artist": "M83",
                "album": "Hurry Up, We're Dreaming",
                "cover": "https://is1-ssl.mzstatic.com/image/thumb/x/600x600bb.jpg",
                "duration": 243,
            }
            self.assertTrue(catalog.learn(track, samples, 16000))
            catalog.save_cache()
            self.assertTrue(cache_file.exists())

            # Fresh catalog instance reloads from disk and recognizes offline immediately!
            reloaded = LocalCatalog(None, threading.Event(), cache_path=cache_file)
            self.assertEqual(reloaded.learned_count, 1)
            match = reloaded.recognize(samples[:16000 * 5], 16000)
            self.assertIsNotNone(match)
            self.assertEqual(match["title"], "Midnight City")
            self.assertEqual(match["artist"], "M83")
            self.assertEqual(match["source"], "Local cache")
            self.assertEqual(match["duration"], 243)

    def test_decode_audio_file_bytes_wav_and_invalid(self):
        pcm = make_musical_pcm([261, 392], 2.0, rate=16000)
        wav = pcm_to_wav_bytes(pcm, rate=16000)
        samples, rate = decode_audio_file_bytes(wav, "clip.wav")
        self.assertEqual(rate, 16000)
        self.assertEqual(len(samples), 32000)

        with self.assertRaises(ValueError):
            decode_audio_file_bytes(b"not-audio", "notes.txt")


class MediaSessionTests(unittest.TestCase):
    def test_clean_dedicated_player(self):
        info = clean_media_metadata("Blinding Lights", "The Weeknd", "Spotify.exe", album="After Hours", duration=200)
        self.assertIsNotNone(info)
        self.assertTrue(info.is_dedicated_player)
        self.assertTrue(info.is_clean_track)
        self.assertFalse(info.needs_verification)
        self.assertEqual(info.title, "Blinding Lights")
        self.assertEqual(info.artist, "The Weeknd")

    def test_clean_youtube_browser_song_title(self):
        info = clean_media_metadata(
            "Daft Punk - Get Lucky (Official Audio) [4K] - YouTube",
            "Daft Punk - Topic",
            "chrome.exe",
            duration=248,
        )
        self.assertIsNotNone(info)
        self.assertTrue(info.is_clean_track)
        self.assertEqual(info.artist, "Daft Punk")
        self.assertEqual(info.title, "Get Lucky")

    def test_rejects_mixes_compilations_and_long_videos(self):
        for bad_title, dur in [
            ("1 Hour Chill Lofi Hip Hop Mix 2026", 3600),
            ("Лучшие песни 2026 сборник 1 час", 3600),
            ("Podcast Episode 42 - AI Talk", 2400),
            ("Some Long Live Stream", 1800),
        ]:
            info = clean_media_metadata(bad_title, "Channel", "msedge.exe", duration=dur)
            self.assertIsNotNone(info)
            self.assertFalse(info.is_clean_track, f"Should reject non-track: {bad_title}")

    def test_watcher_emits_track_change_on_new_song_and_seek_restart(self):
        changes = []
        watcher = WindowsMediaWatcher(threading.Event(), enabled=False, on_track_change=changes.append)
        song1 = clean_media_metadata("Track 1", "Artist 1", "Spotify.exe", position=5.0)
        song1_later = clean_media_metadata("Track 1", "Artist 1", "Spotify.exe", position=30.0)
        song1_restarted = clean_media_metadata("Track 1", "Artist 1", "Spotify.exe", position=1.0)
        song2 = clean_media_metadata("Track 2", "Artist 2", "Spotify.exe", position=0.5)

        watcher._update(song1)
        self.assertFalse(watcher.consume_track_change())
        watcher._update(song1_later)
        self.assertFalse(watcher.consume_track_change())
        watcher._update(song1_restarted)
        self.assertTrue(watcher.consume_track_change())
        watcher._update(song2)
        self.assertTrue(watcher.consume_track_change())
        self.assertEqual(len(changes), 2)


class EnrichmentTests(unittest.IsolatedAsyncioTestCase):
    def test_cover_url_allowlist(self):
        self.assertTrue(is_safe_cover_url("https://is1-ssl.mzstatic.com/image/thumb/a/600x600bb.jpg"))
        self.assertTrue(is_safe_cover_url("https://images.shazam.com/coverart/t1.jpg"))
        self.assertTrue(is_safe_cover_url("https://e-cdns-images.dzcdn.net/images/cover/abc/500x500.jpg"))
        self.assertTrue(is_safe_cover_url("https://coverartarchive.org/release/123/front"))
        self.assertFalse(is_safe_cover_url("http://images.shazam.com/cover.jpg"))
        self.assertFalse(is_safe_cover_url("https://evil.example.com/a.jpg"))
        self.assertFalse(is_safe_cover_url("javascript:alert(1)"))

    async def test_enricher_uses_itunes_and_caches_and_falls_back_to_deezer(self):
        class FakeContent:
            def __init__(self, payload: bytes):
                self._payload = payload

            async def readexactly(self, n: int):
                raise asyncio.IncompleteReadError(self._payload, n)

        class FakeResp:
            def __init__(self, status: int, data: dict):
                self.status = status
                self.content = FakeContent(json.dumps(data).encode("utf-8"))

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        calls = []

        class FakeSession:
            def get(self, url, **kwargs):
                calls.append(url)
                if "itunes.apple.com" in url:
                    if kwargs["params"]["term"].startswith("Fallback"):
                        return FakeResp(429, {})
                    return FakeResp(200, {
                        "results": [{
                            "trackName": "Starboy",
                            "artistName": "The Weeknd",
                            "collectionName": "Starboy",
                            "artworkUrl100": "https://is1-ssl.mzstatic.com/image/thumb/x/100x100bb.jpg",
                            "trackTimeMillis": 230450,
                        }]
                    })
                return FakeResp(200, {
                    "data": [{
                        "title": "Fallback Song",
                        "artist": {"name": "Fallback Artist"},
                        "album": {"title": "FB Album", "cover_big": "https://e-cdns-images.dzcdn.net/x/500.jpg"},
                        "duration": 195,
                    }]
                })

        enricher = MetadataEnricher(FakeSession())
        res1 = await enricher.enrich("Starboy", "The Weeknd")
        self.assertEqual(res1["provider"], "iTunes")
        self.assertEqual(res1["duration"], 230)
        self.assertIn("600x600bb", res1["cover"])

        # Second call hits cache -> no extra HTTP request!
        res1_cached = await enricher.enrich("Starboy", "The Weeknd")
        self.assertEqual(res1_cached, res1)
        self.assertEqual(len(calls), 1)

        # When iTunes returns 429, Deezer handles it!
        res2 = await enricher.enrich("Fallback Song", "Fallback Artist")
        self.assertEqual(res2["provider"], "Deezer")
        self.assertEqual(res2["duration"], 195)


class MultiEngineAndPlaylistTests(unittest.IsolatedAsyncioTestCase):
    async def test_shazam_429_pauses_both_hosts_without_a_second_request(self):
        class FakeResp:
            def __init__(self, status, body=None, headers=None):
                self.status = status
                self._body = body or {}
                self.headers = headers or {}

            def raise_for_status(self):
                if self.status >= 400:
                    raise ValueError(f"HTTP {self.status}")

            async def json(self):
                return self._body

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        visited_urls = []

        class FakeSession:
            def request(self, method, url, **kwargs):
                visited_urls.append(url)
                if "amp.shazam.com" in url:
                    return FakeResp(429, headers={"Retry-After": "60"})
                return FakeResp(200, {"matches": [{"offset": 12.0}], "track": {"title": "OK", "subtitle": "CDN"}})

        client = ShazamHTTPClient(FakeSession())
        with self.assertRaises(ShazamRateLimited):
            await client.request("POST", "https://amp.shazam.com/discovery/v5/en-US/GB/iphone/-/tag/1/2")
        self.assertEqual(len(visited_urls), 1)
        self.assertEqual(client.available_tokens(), 0)
        with self.assertRaises(ShazamRateLimited):
            await client.request("POST", "https://amp.shazam.com/discovery/v5/en-US/GB/iphone/-/tag/3/4")
        self.assertEqual(len(visited_urls), 1)

    async def test_shazam_skew_filter_rejects_garbage_match(self):
        fake_shazam = SimpleNamespace(
            recognize=AsyncMock(return_value={
                "matches": [{"timeskew": 0.25, "frequencyskew": 0.0, "offset": 5.0}],
                "track": {"title": "Wrong Song", "subtitle": "Wrong Artist"},
            })
        )
        rec = Recognition(fake_shazam, None, None)
        self.assertIsNone(await rec.recognize_shazam(b"wav"))

    async def test_track_lock_prevents_shazam_spam_during_single_song(self):
        """A 60-second song emitting 20 windows should only trigger 1 Shazam call while locked."""
        with patch.dict(os.environ, {"HEARSHAPE_MODE": "audio_only"}, clear=True), \
             patch("recognition.SHAZAM_MIN_INTERVAL", 0.0):
            catalog = LocalCatalog(None, threading.Event(), cache_path=None)
            rec = Recognition(None, None, catalog)
            pcm = make_musical_pcm([220, 330, 440, 660], 4.0, rate=16000, seed=11)
            track_a = song("Song One", "Artist One", "Shazam", duration=200, offset=10)
            rec.recognize_shazam = AsyncMock(return_value=track_a)

            first = await rec.recognize_window(pcm, 16000, 1, meta={"segment_id": 1, "boundary": True})
            self.assertEqual(first.action, "match")
            self.assertEqual(first.song["title"], "Song One")

            # Simulate 15 subsequent 3-second windows of the SAME song
            for i in range(15):
                outcome = await rec.recognize_window(pcm, 16000, 1, meta={"segment_id": 1, "boundary": False})
                self.assertIn(outcome.action, ("match", "locked_keep"))
                self.assertEqual(outcome.song["title"], "Song One")

            # Shazam was called ONLY ONCE (NOT 16 times!)
            self.assertEqual(rec.recognize_shazam.await_count, 1)

    async def test_five_song_playlist_audio_only_then_offline_replay_from_cache(self):
        """Full 5-song playlist simulation reproducing the user's exact test scenario!"""
        playlist = [
            ("Song 1", "Band A", [130, 196, 261, 392]),
            ("Song 2", "Band B", [440, 554, 659, 880]),
            ("Song 3", "Band C", [174, 261, 349, 523]),
            ("Song 4", "Band D", [622, 784, 932, 1244]),
            ("Song 5", "Band E", [146, 220, 293, 440]),
        ]
        pcms = [make_musical_pcm(freqs, 5.0, rate=16000, seed=i + 1) for i, (_, _, freqs) in enumerate(playlist)]

        with tempfile.TemporaryDirectory() as tmp, \
             patch.dict(os.environ, {"HEARSHAPE_MODE": "audio_only"}, clear=True), \
             patch("recognition.SHAZAM_MIN_INTERVAL", 0.0):
            cache_file = Path(tmp) / "learned.json.gz"
            catalog = LocalCatalog(None, threading.Event(), cache_path=cache_file)
            rec = Recognition(None, None, catalog)

            active_idx = [0]

            async def fake_shazam(_wav):
                title, artist, _ = playlist[active_idx[0]]
                return song(title, artist, "Shazam", duration=180, offset=5)

            rec.recognize_shazam = AsyncMock(side_effect=fake_shazam)

            state = SimpleNamespace(
                revision=1,
                current=None,
                history=[],
                clients=set(),
                status="Listening",
                playback_state="identifying",
                notice="",
            )
            windows = asyncio.Queue()
            now_dt = datetime(2026, 12, 4, 22, 0, 0)

            task = asyncio.create_task(process_windows(state, windows, rec))
            try:
                # Pass 1: Play all 5 songs back-to-back (5 windows per song = 25 windows total).
                # Songs 1->2, 2->3, 4->5 transition via inter-track dip (boundary=True, new segment_id).
                # Song 3->4 transitions GAPLESSLY (same segment_id, boundary=False -> caught by AcousticChangeDetector!).
                seg = 1
                t_cursor = now_dt
                for idx in range(5):
                    active_idx[0] = idx
                    gapless = (idx == 3)
                    if idx > 0 and not gapless:
                        seg += 1
                    for w in range(5):
                        t_cursor += timedelta(seconds=3)
                        meta = {"segment_id": seg, "boundary": (w == 0 and not gapless)}
                        await windows.put((1, t_cursor, time.monotonic(), pcms[idx], 16000, 1, meta, False))
                        # Let the worker process each window in order
                        await asyncio.sleep(0.03)
                        # Verify UI NEVER falsely says "waiting" / no music playing!
                        self.assertNotEqual(state.playback_state, "waiting")

                # Wait for all 5 songs to be recorded in history
                deadline = time.monotonic() + 3.0
                while len(state.history) < 5 and time.monotonic() < deadline:
                    await asyncio.sleep(0.05)

                recognized_titles = [h["title"] for h in reversed(state.history)]
                self.assertEqual(recognized_titles, ["Song 1", "Song 2", "Song 3", "Song 4", "Song 5"])
                self.assertEqual(state.current["title"], "Song 5")
                self.assertEqual(state.playback_state, "playing")
                # Across 25 windows & 5 songs, Shazam was called ONLY ~5 times (1 per song!)
                self.assertLessEqual(rec.recognize_shazam.await_count, 6)

                # Give background learner tasks a moment to finish indexing all 5 songs
                await asyncio.sleep(0.2)
                self.assertEqual(catalog.learned_count, 5)

                # Pass 2: Simulate Shazam completely rate-limited (429) on the 2nd playthrough!
                rec.shazam_pause_until = time.monotonic() + 300.0
                calls_before_replay = rec.recognize_shazam.await_count
                state.history.clear()
                rec.unlock("replay")

                for idx in range(5):
                    seg += 1
                    t_cursor += timedelta(seconds=4)
                    meta = {"segment_id": seg, "boundary": True}
                    await windows.put((1, t_cursor, time.monotonic(), pcms[idx], 16000, 1, meta, False))
                    await asyncio.sleep(0.05)

                deadline = time.monotonic() + 3.0
                while len(state.history) < 5 and time.monotonic() < deadline:
                    await asyncio.sleep(0.05)

                replayed_titles = [h["title"] for h in reversed(state.history)]
                self.assertEqual(replayed_titles, ["Song 1", "Song 2", "Song 3", "Song 4", "Song 5"])
                self.assertTrue(all(h["source"] == "Local cache" for h in state.history))
                # ZERO Shazam calls needed on replay!
                self.assertEqual(rec.recognize_shazam.await_count, calls_before_replay)
            finally:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task

    async def test_shazam_429_never_shows_no_music_playing_while_audio_active(self):
        with patch.dict(os.environ, {"HEARSHAPE_MODE": "audio_only"}, clear=True):
            rec = Recognition(None, None, LocalCatalog(None, threading.Event(), cache_path=None))
            rec.recognize_shazam = AsyncMock(side_effect=ShazamRateLimited(45))
            pcm = make_musical_pcm([300, 450, 600], 4.0, rate=16000)

            state = SimpleNamespace(
                revision=1, current=None, history=[], clients=set(),
                status="Listening", playback_state="identifying", notice="",
            )
            windows = asyncio.Queue()
            task = asyncio.create_task(process_windows(state, windows, rec))
            try:
                await windows.put((1, datetime.now(), time.monotonic(), pcm, 16000, 1, {"segment_id": 1, "boundary": True}, False))
                await asyncio.sleep(0.1)
                self.assertEqual(state.playback_state, "identifying")
                self.assertIn("просит подождать", state.notice)
            finally:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task

    async def test_recognize_file_finds_track_after_silent_intro(self):
        with patch.dict(os.environ, {}, clear=True), patch("recognition.SHAZAM_MIN_INTERVAL", 0.0):
            rec = Recognition(None, None, LocalCatalog(None, threading.Event(), cache_path=None))
            silence = np.zeros(16000 * 6, dtype=np.float32)
            music = decode_audio(make_musical_pcm([261, 329, 392], 16.0, rate=16000), 1)
            full_track = np.concatenate([silence, music])
            expected = song("Silent Intro Song", "Artist", "Shazam")

            async def fake_shazam(wav):
                # Succeed when clip contains actual non-silent energy
                with wave.open(io.BytesIO(wav), "rb") as w:
                    arr = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32)
                return expected if float(np.sqrt(np.mean(arr ** 2))) > 500 else None

            rec.recognize_shazam = AsyncMock(side_effect=fake_shazam)
            res = await rec.recognize_file(full_track, 16000)
            self.assertIsNotNone(res)
            self.assertEqual(res["title"], "Silent Intro Song")

    async def test_shazam_429_routes_immediately_to_audd_and_acrcloud(self):
        with patch.dict(
            os.environ,
            {
                "HEARSHAPE_MODE": "audio_only",
                "HEARSHAPE_AUDD_TOKEN": "tok",
                "HEARSHAPE_ACRCLOUD_HOST": "identify-eu-west-1.acrcloud.com",
                "HEARSHAPE_ACRCLOUD_KEY": "k",
                "HEARSHAPE_ACRCLOUD_SECRET": "s",
            },
            clear=True,
        ):
            rec = Recognition(None, None, LocalCatalog(None, threading.Event(), cache_path=None))
            rec.recognize_shazam = AsyncMock(side_effect=ShazamRateLimited(90))
            rec.recognize_audd = AsyncMock(return_value=None)
            rec.recognize_acrcloud = AsyncMock(
                return_value=song("ACR Rescue", "Artist ACR", "ACRCloud", duration=210)
            )
            pcm = make_musical_pcm([250, 500, 750], 4.0, rate=16000)
            outcome = await rec.recognize_window(pcm, 16000, 1, meta={"segment_id": 1, "boundary": True})
            self.assertEqual(outcome.action, "match")
            self.assertEqual(outcome.song["title"], "ACR Rescue")
            self.assertEqual(outcome.song["source"], "ACRCloud")

    async def test_audd_and_acrcloud_and_acoustid_and_audiotag_parsers(self):
        with patch.dict(
            os.environ,
            {
                "HEARSHAPE_AUDD_TOKEN": "tok",
                "HEARSHAPE_ACRCLOUD_HOST": "identify-eu-west-1.acrcloud.com",
                "HEARSHAPE_ACRCLOUD_KEY": "key",
                "HEARSHAPE_ACRCLOUD_SECRET": "sec",
                "HEARSHAPE_ACOUSTID_KEY": "aid",
                "HEARSHAPE_AUDIOTAG_KEY": "atag",
            },
            clear=True,
        ):
            rec = Recognition(None, None, None)

            # AudD parser with Apple Music artwork + duration
            rec.post_audio = AsyncMock(return_value={
                "status": "success",
                "result": {
                    "title": "AudD Song",
                    "artist": "AudD Artist",
                    "album": "AudD Album",
                    "apple_music": {
                        "durationInMillis": 185000,
                        "artwork": {"url": "https://is1-ssl.mzstatic.com/image/thumb/a/{w}x{h}bb.jpg"},
                    },
                },
            })
            res_audd = await rec.recognize_audd(b"wav")
            self.assertEqual(res_audd["title"], "AudD Song")
            self.assertEqual(res_audd["duration"], 185)
            self.assertIn("600x600bb", res_audd["cover"])

            # ACRCloud parser with duration_ms and play_offset_ms
            rec.post_audio = AsyncMock(return_value={
                "status": {"code": 0},
                "metadata": {
                    "music": [{
                        "title": "ACR Hit",
                        "artists": [{"name": "A1"}, {"name": "A2"}],
                        "album": {"name": "ACR LP"},
                        "duration_ms": 240000,
                        "play_offset_ms": 32500,
                    }]
                },
            })
            res_acr = await rec.recognize_acrcloud(b"wav")
            self.assertEqual(res_acr["title"], "ACR Hit")
            self.assertEqual(res_acr["artist"], "A1, A2")
            self.assertEqual(res_acr["duration"], 240)
            self.assertEqual(res_acr["offset"], 32.5)

    async def test_lrclib_lyrics_search_matches_and_rejects_unrelated(self):
        class FakeContent:
            def __init__(self, payload: bytes):
                self._payload = payload

            async def readexactly(self, n: int):
                raise asyncio.IncompleteReadError(self._payload, n)

        class FakeResp:
            def __init__(self, status, data):
                self.status = status
                self.content = FakeContent(json.dumps(data).encode("utf-8"))

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        class FakeSession:
            def get(self, url, **kwargs):
                return FakeResp(200, [{
                    "trackName": "Bohemian Rhapsody",
                    "artistName": "Queen",
                    "albumName": "A Night at the Opera",
                    "duration": 354,
                    "plainLyrics": "Is this the real life is this just fantasy caught in a landslide no escape from reality",
                }])

        enricher = MetadataEnricher(FakeSession())
        hit = await enricher.search_lyrics("Is this the real life is this just fantasy caught in a landslide")
        self.assertIsNotNone(hit)
        self.assertEqual(hit["title"], "Bohemian Rhapsody")
        self.assertEqual(hit["source"], "Lyrics (LRCLIB)")

        miss = await enricher.search_lyrics("completely unrelated words about bananas and rockets in space")
        self.assertIsNone(miss)

    async def test_smtc_instant_match_and_no_stale_cache_poisoning(self):
        watcher = WindowsMediaWatcher(threading.Event(), enabled=False)
        watcher._update(clean_media_metadata("Song One", "Artist One", "Spotify.exe", duration=200))
        watcher.consume_track_change()

        with patch.dict(os.environ, {"HEARSHAPE_MODE": "auto"}, clear=True):
            catalog = LocalCatalog(None, threading.Event(), cache_path=None)
            rec = Recognition(None, None, catalog, media_watcher=watcher)
            rec.recognize_shazam = AsyncMock(return_value=None)

            pcm1 = make_musical_pcm([150, 225, 300], 5.0, rate=16000, seed=1)
            pcm2 = make_musical_pcm([600, 900, 1200], 5.0, rate=16000, seed=2)

            # SMTC switches to Song Two while pcm1 is still arriving on boundary -> must NOT learn pcm1 as Song Two!
            watcher._update(clean_media_metadata("Song Two", "Artist Two", "Spotify.exe", duration=190))
            out1 = await rec.recognize_window(pcm1, 16000, 1, meta={"segment_id": 2, "boundary": True})
            self.assertEqual(out1.action, "match")
            self.assertEqual(out1.song["title"], "Song Two")
            await asyncio.sleep(0.05)
            self.assertEqual(catalog.learned_count, 0)
            self.assertEqual(rec.recognize_shazam.await_count, 0)

            # An unchecked Windows title teaches the cache nothing.
            out2 = await rec.recognize_window(pcm2, 16000, 1, meta={"segment_id": 2, "boundary": False})
            self.assertEqual(out2.song["title"], "Song Two")
            await asyncio.sleep(0.05)
            self.assertEqual(catalog.learned_count, 0)

            # Once the audio agrees with the title, the clip is learned.
            rec._locked_since -= 10.0
            rec.recognize_shazam = AsyncMock(return_value=song("Song Two", "Artist Two", "Shazam"))
            out3 = await rec.recognize_window(pcm2, 16000, 1, meta={"segment_id": 2, "boundary": False})
            self.assertEqual(out3.song["title"], "Song Two")
            await asyncio.sleep(0.08)
            self.assertEqual(catalog.learned_count, 1)
            self.assertIsNotNone(catalog.recognize(decode_audio(pcm2, 1), 16000))
            self.assertIsNone(catalog.recognize(decode_audio(pcm1, 1), 16000))

    async def test_shazam_proxy_rotation_and_backoff_recovery(self):
        seen_proxies = []

        class FakeResp:
            def __init__(self, status):
                self.status = status
                self.headers = {}

            def raise_for_status(self):
                if self.status >= 400:
                    raise ValueError(f"HTTP {self.status}")

            async def json(self):
                return {"matches": [], "track": None}

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        class FakeSession:
            def request(self, method, url, **kwargs):
                seen_proxies.append(kwargs.get("proxy"))
                return FakeResp(200)

        client = ShazamHTTPClient(FakeSession(), proxies=["http://p1:8080", "http://p2:8080"])
        await client.request("POST", "https://amp.shazam.com/discovery/v5/en-US/GB/iphone/-/tag/1/2")
        await client.request("POST", "https://amp.shazam.com/discovery/v5/en-US/GB/iphone/-/tag/3/4")
        self.assertEqual(seen_proxies, ["http://p1:8080", "http://p2:8080"])

        # Verify Shazam rate-limit streak resets cleanly upon recovery
        with patch.dict(os.environ, {}, clear=True), patch("recognition.SHAZAM_MIN_INTERVAL", 0.0):
            rec = Recognition(None, None, None)
            rec.recognize_shazam = AsyncMock(side_effect=[ShazamRateLimited(0.01), song("Recovered", "Art", "Shazam")])
            self.assertIs(await rec.lookup_shazam(b"w1"), SHAZAM_UNAVAILABLE)
            self.assertEqual(rec.shazam_rate_limits, 1)
            rec.shazam_pause_until = 0.0
            rec.shazam_next_request = 0.0
            ok = await rec.lookup_shazam(b"w2")
            self.assertEqual(ok["title"], "Recovered")
            self.assertEqual(rec.shazam_rate_limits, 0)

    async def test_unrecognizable_speech_triggers_adaptive_search_backoff_and_resets_on_boundary(self):
        with patch.dict(os.environ, {"HEARSHAPE_MODE": "audio_only"}, clear=True), \
             patch("recognition.SHAZAM_MIN_INTERVAL", 0.0):
            rec = Recognition(None, None, LocalCatalog(None, threading.Event(), cache_path=None))
            rec.recognize_shazam = AsyncMock(return_value=None)
            pcm = make_musical_pcm([200, 400], 4.0, rate=16000)

            for i in range(6):
                await rec.recognize_window(pcm, 16000, 1, meta={"segment_id": 1, "boundary": (i == 0)})
            # Deduplication & backoff stop identical failing audio from spamming Shazam!
            self.assertLessEqual(rec.recognize_shazam.await_count, 4)

            # New track boundary with fresh audio immediately resumes searching!
            pcm2 = make_musical_pcm([330, 495, 660], 4.0, rate=16000, seed=99)
            before_boundary = rec.recognize_shazam.await_count
            await rec.recognize_window(pcm2, 16000, 1, meta={"segment_id": 2, "boundary": True})
            self.assertEqual(rec.recognize_shazam.await_count, before_boundary + 1)

    async def test_manual_identify_bypasses_stale_local_cache_and_uses_fresh_tail(self):
        """Reproduces exact log bug: clicking Identify Now after switching songs must NOT re-lock onto old song!"""
        with patch.dict(os.environ, {"HEARSHAPE_MODE": "audio_only"}, clear=True), \
             patch("recognition.SHAZAM_MIN_INTERVAL", 0.0):
            catalog = LocalCatalog(None, threading.Event(), cache_path=None)
            old_pcm = make_musical_pcm([180, 270, 360, 540], 7.0, rate=16000, seed=10)
            new_pcm = make_musical_pcm([520, 780, 1040, 1560], 5.0, rate=16000, seed=20)
            old_song = song("Space Song", "Beach House", "Shazam", duration=320)
            new_song = song("Cry", "Cigarettes After Sex", "Shazam", duration=257)
            catalog.learn(old_song, decode_audio(old_pcm, 1), 16000)

            rec = Recognition(None, None, catalog)
            rec._lock_track(old_song, segment_id=1)

            seen_wav_durations = []

            async def fake_shazam(wav):
                with wave.open(io.BytesIO(wav), "rb") as w:
                    seen_wav_durations.append(w.getnframes() / w.getframerate())
                return new_song

            rec.recognize_shazam = AsyncMock(side_effect=fake_shazam)

            # 12s buffer: first 7s is OLD song, last 5s is NEW song -> user clicks Identify Now (force=True)
            mixed = old_pcm + new_pcm
            out = await rec.recognize_window(mixed, 16000, 1, meta={"segment_id": 1, "boundary": True}, force=True)
            self.assertEqual(out.action, "match")
            self.assertEqual(out.song["title"], "Cry")
            self.assertEqual(rec.recognize_shazam.await_count, 1)
            # Sent only the fresh ~5.5s tail (NOT the full 12s contaminated buffer!)
            self.assertLessEqual(seen_wav_durations[0], 5.6)

    async def test_background_enrichment_does_not_block_shazam_display(self):
        enriched_updates = []

        class SlowEnricher:
            async def enrich(self, title, artist, **kwargs):
                await asyncio.sleep(0.25)
                return {"title": title, "artist": artist, "album": "Slow Album", "duration": 240, "cover": ""}

        with patch.dict(os.environ, {"HEARSHAPE_MODE": "audio_only"}, clear=True), \
             patch("recognition.SHAZAM_MIN_INTERVAL", 0.0):
            rec = Recognition(
                None, None, LocalCatalog(None, threading.Event(), cache_path=None),
                enricher=SlowEnricher(),
                on_enriched=enriched_updates.append,
            )
            rec.recognize_shazam = AsyncMock(
                return_value=song("Fast Song", "Fast Artist", "Shazam", cover="https://images.shazam.com/c.jpg")
            )
            pcm = make_musical_pcm([220, 440, 660], 4.0, rate=16000)

            t0 = time.monotonic()
            out = await rec.recognize_window(pcm, 16000, 1, meta={"segment_id": 1, "boundary": True})
            elapsed = time.monotonic() - t0
            self.assertEqual(out.action, "match")
            self.assertEqual(out.song["title"], "Fast Song")
            # Returned IMMEDIATELY without waiting 0.25s for iTunes!
            self.assertLess(elapsed, 0.15)
            # Background enrichment still completes and notifies UI
            await asyncio.sleep(0.32)
            self.assertEqual(len(enriched_updates), 1)
            self.assertEqual(enriched_updates[0]["album"], "Slow Album")

    async def test_shazam_retryms_is_capped_and_heartbeat_is_responsive(self):
        fake_shazam = SimpleNamespace(
            recognize=AsyncMock(return_value={"matches": [], "retryms": 9000})
        )
        rec = Recognition(fake_shazam, None, None)
        before = time.monotonic()
        self.assertIsNone(await rec.recognize_shazam(b"wav"))
        wait = rec.shazam_next_request - before
        self.assertLessEqual(wait, 3.2)

        # Verify locked heartbeat schedules ~45s so playing songs never flicker/re-trigger every 20-30s
        rec._lock_track(song("Long Track", "Artist", "Shazam", duration=320, offset=10), segment_id=1)
        recheck_in = rec.next_locked_recheck - time.monotonic()
        self.assertLessEqual(recheck_in, 46.0)
        self.assertGreaterEqual(recheck_in, 44.0)

        # Verify re-confirming the exact same locked song on heartbeat returns locked_keep (no text jump!)
        same_song = song("Long Track", "Artist", "Shazam", duration=320, offset=55)
        rec.recognize_shazam = AsyncMock(return_value=same_song)
        rec.shazam_next_request = 0.0
        rec.next_locked_recheck = time.monotonic() - 1.0
        pcm = make_musical_pcm([220, 330, 440], 4.0, rate=16000, seed=7)
        with patch.dict(os.environ, {"HEARSHAPE_MODE": "audio_only"}, clear=True), \
             patch("recognition.SHAZAM_MIN_INTERVAL", 0.0):
            hb_res = await rec.recognize_window(pcm, 16000, 1, meta={"segment_id": 1, "boundary": False})
        self.assertEqual(hb_res.action, "locked_keep")
        self.assertEqual(hb_res.reason, "heartbeat_confirmed")

    async def test_locked_keep_never_poisons_local_cache_with_new_song_audio(self):
        """Regression for screenshot bug: locked_keep MUST NOT learn unverified audio under old song label."""
        with patch.dict(os.environ, {"HEARSHAPE_MODE": "audio_only"}, clear=True), \
             patch("recognition.SHAZAM_MIN_INTERVAL", 0.0):
            catalog = LocalCatalog(None, threading.Event(), cache_path=None)
            rec = Recognition(None, None, catalog)
            pcm_old = make_musical_pcm([180, 270, 360, 540], 5.0, rate=16000, seed=31)
            pcm_new = make_musical_pcm([185, 275, 370, 550], 5.0, rate=16000, seed=32)  # similar timbre
            old_song = song("My Love Mine All Mine", "Mitski", "Shazam", duration=138)
            rec.recognize_shazam = AsyncMock(return_value=old_song)

            out1 = await rec.recognize_window(pcm_old, 16000, 1, meta={"segment_id": 1, "boundary": True})
            self.assertEqual(out1.action, "match")
            await asyncio.sleep(0.08)
            self.assertEqual(catalog.learned_count, 1)

            # While locked, feed new audio that stays in locked_keep -> MUST NOT be learned under Mitski!
            pcm_new = make_musical_pcm([195, 293, 392, 587], 5.0, rate=16000, seed=32)
            out2 = await rec.recognize_window(pcm_new, 16000, 1, meta={"segment_id": 1, "boundary": False})
            self.assertIn(out2.action, ("locked_keep", "match"))
            await asyncio.sleep(0.08)
            self.assertEqual(catalog._learned_segments[0], 1)
            self.assertIsNone(catalog.recognize(decode_audio(pcm_new, 1), 16000))

    async def test_serialized_worker_prevents_concurrent_local_cache_vs_shazam_race(self):
        """Regression for 22:34:41 bug: periodic window arriving mid-Shazam must NOT overwrite new song with old cache."""
        with patch.dict(os.environ, {"HEARSHAPE_MODE": "audio_only"}, clear=True), \
             patch("recognition.SHAZAM_MIN_INTERVAL", 0.0):
            catalog = LocalCatalog(None, threading.Event(), cache_path=None)
            pcm_old = make_musical_pcm([160, 240, 320, 480], 5.0, rate=16000, seed=41)
            pcm_new = make_musical_pcm([520, 780, 1040, 1560], 5.0, rate=16000, seed=42)
            old_song = song("My Love Mine All Mine", "Mitski", "Shazam")
            new_song = song("golden hour", "JVKE", "Shazam")
            catalog.learn(old_song, decode_audio(pcm_old, 1), 16000)

            rec = Recognition(None, None, catalog)
            rec._lock_track(old_song, segment_id=2)

            async def slow_shazam(_wav):
                await asyncio.sleep(0.12)
                return new_song

            rec.recognize_shazam = AsyncMock(side_effect=slow_shazam)

            state = SimpleNamespace(
                revision=1, current=old_song, history=[{**old_song, "time": "22:33:58"}],
                clients=set(), status="Listening", playback_state="playing", notice="",
            )
            windows = asyncio.Queue()
            now_dt = datetime(2026, 12, 4, 22, 34, 41)
            task = asyncio.create_task(process_windows(state, windows, rec))
            try:
                # Queue manual scan (force=True) followed immediately by periodic window with mixed audio
                await windows.put((1, now_dt, time.monotonic(), pcm_old + pcm_new, 16000, 1, {"segment_id": 2, "boundary": True}, True))
                await windows.put((1, now_dt, time.monotonic(), pcm_old + pcm_new, 16000, 1, {"segment_id": 2, "boundary": False}, False))
                await asyncio.sleep(0.30)

                # Current song MUST be 'golden hour' and history MUST NOT have a stale duplicate 'My Love Mine All Mine' on top!
                self.assertEqual(state.current["title"], "golden hour")
                self.assertEqual(state.history[0]["title"], "golden hour")
                self.assertEqual(len(state.history), 2)
            finally:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task

    async def test_shazam_round_robin_alternates_amp_and_cdn_hosts(self):
        class FakeResp:
            status = 200
            headers = {}

            def raise_for_status(self):
                pass

            async def json(self):
                return {"matches": [], "track": None}

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        hosts_hit = []

        class FakeSession:
            def request(self, method, url, **kwargs):
                hosts_hit.append("amp" if "amp.shazam.com" in url else "cdn")
                return FakeResp()

        client = ShazamHTTPClient(FakeSession())
        for i in range(4):
            await client.request("POST", f"https://amp.shazam.com/discovery/v5/en-US/GB/iphone/-/tag/{i}/{i}")
        # Alternating amp / cdn halves burst load on each host!
        self.assertEqual(hosts_hit, ["amp", "cdn", "amp", "cdn"])

    def test_publish_deduplicates_identical_snapshots_to_prevent_ui_flicker(self):
        from app import publish
        ev = asyncio.Event()
        state = SimpleNamespace(
            clients={ev},
            current=song("blue", "yung kai", "Shazam"),
            history=[],
            status="Listening",
            playback_state="playing",
            notice="",
            mode="auto",
            device="default",
            recognizer=None,
        )
        publish(state)
        self.assertTrue(ev.is_set())
        ev.clear()
        # Second identical publish MUST NOT wake WebSocket clients!
        publish(state)
        self.assertFalse(ev.is_set())
        # Actual change DOES wake clients!
        state.notice = "Updated"
        publish(state)
        self.assertTrue(ev.is_set())


class AudioRescueAndGovernorTests(unittest.IsolatedAsyncioTestCase):
    def test_slowed_and_reverb_rescue_restores_original_pitch(self):
        rate = 16000
        t = np.arange(rate * 5, dtype=np.float32) / rate
        # Simulate a 440 Hz track slowed down to 0.87x (~382.6 Hz) + synthetic exponential reverb
        slowed_hz = 440.0 / 1.15
        sig = 10000.0 * np.sin(2 * np.pi * slowed_hz * t)
        # Convolve with simple 300ms decaying reverb impulse
        ir = np.exp(-np.arange(int(rate * 0.3), dtype=np.float32) / (rate * 0.08))
        ir /= np.sum(ir)
        reverbed = np.convolve(sig, ir, mode="same")
        raw = np.clip(reverbed, -30000, 30000).astype("<i2").tobytes()

        rescued, out_rate = apply_rescue_variant(raw, rate, 1, "slowed_115")
        self.assertEqual(out_rate, 16000)
        spec = np.abs(np.fft.rfft(rescued))
        peak_hz = float(np.fft.rfftfreq(len(rescued), 1.0 / out_rate)[int(np.argmax(spec))])
        self.assertAlmostEqual(peak_hz, 440.0, delta=6.0)

    def test_speedup_and_nightcore_rescue_restores_pitch_and_caps_shazam_length(self):
        rate = 16000
        # 10s clip sped up to 1.37x nightcore (440 Hz -> ~602.8 Hz)
        t = np.arange(rate * 10, dtype=np.float32) / rate
        nightcore_hz = 440.0 / 0.73
        raw = (10000.0 * np.sin(2 * np.pi * nightcore_hz * t)).astype("<i2").tobytes()

        rescued, out_rate = apply_rescue_variant(raw, rate, 1, "spedup_073")
        self.assertEqual(out_rate, 16000)
        # Slowing 10s by 0.73x would be 13.7s, MUST stay strictly <= 11.5s so Shazam never rejects >=15s!
        self.assertLessEqual(len(rescued) / out_rate, 11.55)
        spec = np.abs(np.fft.rfft(rescued))
        peak_hz = float(np.fft.rfftfreq(len(rescued), 1.0 / out_rate)[int(np.argmax(spec))])
        self.assertAlmostEqual(peak_hz, 440.0, delta=6.0)

        # Auto rescue planner detects bright high-centroid nightcore audio and prioritizes sped-up variants!
        bright_raw = (10000.0 * np.sin(2 * np.pi * 2600.0 * t[:rate * 4])).astype("<i2").tobytes()
        cond = analyze_audio_condition(bright_raw, rate, 1)
        plan = build_rescue_plan(cond, rescue_mode="auto")
        top_names = [v.name for v in plan[:4]]
        self.assertIn("spedup_085", top_names)
        self.assertIn("spedup_079", top_names)

    def test_rain_denoiser_lifts_musical_snr(self):
        rate = 16000
        rng = np.random.default_rng(7)
        t = np.arange(rate * 4, dtype=np.float32) / rate
        # Intermittent musical notes (active half the time) under continuous rain noise
        gate = (np.sin(2 * np.pi * 0.8 * t) > 0.0).astype(np.float32)
        music = gate * 6000.0 * np.sin(2 * np.pi * 880.0 * t)
        rain = rng.normal(0, 3500.0, size=len(t)).astype(np.float32)
        noisy = music + rain

        cleaned = denoise_stationary(noisy, rate)

        def tone_to_floor_ratio(arr):
            s = np.abs(np.fft.rfft(arr)) ** 2
            f = np.fft.rfftfreq(len(arr), 1.0 / rate)
            tone_pow = float(np.max(s[(f >= 860) & (f <= 900)]))
            noise_pow = float(np.median(s[(f >= 1500) & (f <= 5000)]))
            return tone_pow / max(noise_pow, 1e-12)

        self.assertGreater(tone_to_floor_ratio(cleaned), tone_to_floor_ratio(noisy) * 4.0)

    def test_voice_cancel_stereo_removes_centered_voice_and_keeps_stereo_music(self):
        rate = 16000
        t = np.arange(rate * 3, dtype=np.float32) / rate
        center_voice = 15000.0 * np.sin(2 * np.pi * 250.0 * t)
        music_l = 5000.0 * np.sin(2 * np.pi * 660.0 * t)
        music_r = -5000.0 * np.sin(2 * np.pi * 660.0 * t)  # wide stereo content
        cleaned = voice_cancel_stereo(center_voice + music_l, center_voice + music_r, rate)

        spec = np.abs(np.fft.rfft(cleaned))
        freqs = np.fft.rfftfreq(len(cleaned), 1.0 / rate)
        voice_mag = float(np.max(spec[(freqs >= 230) & (freqs <= 270)]))
        music_mag = float(np.max(spec[(freqs >= 640) & (freqs <= 680)]))
        # Center voice should be crushed far below the stereo music
        self.assertGreater(music_mag / max(voice_mag, 1.0), 20.0)

    def test_harmonic_isolator_suppresses_broadband_transients(self):
        rate = 16000
        t = np.arange(rate * 3, dtype=np.float32) / rate
        harmonic = 6000.0 * np.sin(2 * np.pi * 523.25 * t)
        impulses = np.zeros_like(harmonic)
        impulses[::1600] = 24000.0  # sharp raindrop / gunshot clicks
        cleaned = isolate_music_harmonics(harmonic + impulses, rate)
        # Peak click amplitude drops sharply while tonal RMS stays healthy
        self.assertLess(float(np.max(np.abs(cleaned))), 15000.0)
        self.assertGreater(float(np.sqrt(np.mean(cleaned ** 2))), 2500.0)

    def test_non_music_flat_static_is_filtered_out_saving_shazam_quota(self):
        rate = 16000
        rng = np.random.default_rng(42)
        pure_static = np.clip(rng.normal(0, 3000.0, size=rate * 4), -30000, 30000).astype("<i2").tobytes()
        cond_static = analyze_audio_condition(pure_static, rate, 1)
        self.assertFalse(cond_static.has_music_content)

        # Music + rain still registers as musical content!
        music_pcm = make_musical_pcm([261, 392, 523], 4.0, rate=rate)
        cond_music = analyze_audio_condition(music_pcm, rate, 1)
        self.assertTrue(cond_music.has_music_content)

        # Planner prioritizes slowed variants in 'slowed' mode and sticky hint first
        plan = build_rescue_plan(cond_music, rescue_mode="slowed", sticky_hint="noise_shield")
        self.assertEqual(plan[0].name, "noise_shield")
        self.assertEqual(plan[1].name, "slowed_115")

    async def test_shazam_sliding_window_token_budget_and_heartbeat_deferral(self):
        class FakeResp:
            status = 200
            headers = {}

            def raise_for_status(self):
                pass

            async def json(self):
                return {"matches": [], "track": None}

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        class FakeSession:
            def request(self, method, url, **kwargs):
                return FakeResp()

        client = ShazamHTTPClient(FakeSession())
        self.assertEqual(client.available_tokens(), 5)
        # Consume 4 of the shared tokens -> only 1 token left
        for i in range(4):
            await client.request("POST", f"https://amp.shazam.com/discovery/v5/en-US/GB/iphone/-/tag/{i}/{i}")
        self.assertEqual(client.available_tokens(), 1)

        # Low-priority locked heartbeat MUST defer when < 2 tokens remain (saving quota for real switches!)
        fake_shazam = SimpleNamespace(http_client=client)
        rec = Recognition(fake_shazam, None, LocalCatalog(None, threading.Event(), cache_path=None))
        rec.mode = "audio_only"
        rec._lock_track(song("Current", "Artist", "Shazam"), segment_id=1)
        rec.next_locked_recheck = 0.0  # heartbeat due now
        rec.recognize_shazam = AsyncMock(return_value=None)

        pcm = make_musical_pcm([220, 330, 440], 5.0, rate=16000)
        out = await rec.recognize_window(pcm, 16000, 1, meta={"segment_id": 1, "boundary": False})
        self.assertEqual(out.action, "locked_keep")
        self.assertEqual(out.reason, "budget_defer")
        self.assertEqual(rec.recognize_shazam.await_count, 0)

    async def test_automatic_slowed_reverb_rescue_pipeline_and_sticky_hint(self):
        with patch.dict(os.environ, {"HEARSHAPE_MODE": "audio_only", "HEARSHAPE_RESCUE": "auto"}, clear=True), \
             patch("recognition.SHAZAM_MIN_INTERVAL", 0.0):
            rec = Recognition(None, None, LocalCatalog(None, threading.Event(), cache_path=None))
            # Window 0 (standard pass) misses; Window 1 (DSP rescue pass) matches!
            rec.recognize_shazam = AsyncMock(side_effect=[None, song("Space Song", "Beach House", "Shazam")])

            pcm1 = make_musical_pcm([200, 300, 400], 5.0, rate=16000, seed=1)
            pcm2 = make_musical_pcm([205, 305, 405], 5.0, rate=16000, seed=2)

            out0 = await rec.recognize_window(pcm1, 16000, 1, meta={"segment_id": 1, "boundary": True})
            self.assertEqual(out0.action, "searching")
            out1 = await rec.recognize_window(pcm2, 16000, 1, meta={"segment_id": 1, "boundary": False})
            self.assertEqual(out1.action, "match")
            self.assertEqual(out1.song["title"], "Space Song")
            self.assertIn("Shazam ·", out1.song["source"])
            self.assertIsNotNone(rec._sticky_rescue)

    async def test_non_music_static_never_calls_shazam_and_file_rescue_works(self):
        with patch.dict(os.environ, {"HEARSHAPE_MODE": "audio_only", "HEARSHAPE_RESCUE": "slowed"}, clear=True), \
             patch("recognition.SHAZAM_MIN_INTERVAL", 0.0):
            rec = Recognition(None, None, LocalCatalog(None, threading.Event(), cache_path=None))
            rec.recognize_shazam = AsyncMock(return_value=None)

            rng = np.random.default_rng(77)
            pure_static = np.clip(rng.normal(0, 3000.0, size=16000 * 4), -30000, 30000).astype("<i2").tobytes()
            out = await rec.recognize_window(pure_static, 16000, 1, meta={"segment_id": 1, "boundary": True})
            self.assertEqual(out.reason, "non_music")
            self.assertEqual(rec.recognize_shazam.await_count, 0)

            # File upload rescue: raw offset misses, first DSP rescue variant succeeds!
            music = decode_audio(make_musical_pcm([220, 330, 440], 6.0, rate=16000), 1)
            rec.recognize_shazam = AsyncMock(side_effect=[None, song("Slowed Hit", "Artist", "Shazam")])
            matched = await rec.recognize_file(music, 16000)
            self.assertIsNotNone(matched)
            self.assertEqual(matched["title"], "Slowed Hit")
            self.assertIn("Slowed", matched["source"])


class AccompanimentPackAndOriginTests(unittest.IsolatedAsyncioTestCase):
    def test_ambient_classifier_and_local_cache_refuses_ambient(self):
        self.assertEqual(classify_track_kind("in the sea", "kensuke ushio", "CHAINSAW MAN THE MOVIE: REZE ARC"), "music")
        self.assertEqual(classify_track_kind("Relaxing Rainfall Sounds on a Wooden Patio, Pt. 10", "Steve Brassel"), "ambient")
        self.assertEqual(classify_track_kind("Summer Rain", "Sleepy Sound"), "ambient")
        self.assertEqual(classify_track_kind("Звуки дождя в лесу", "Звуки природы"), "ambient")

        catalog = LocalCatalog(None, threading.Event(), cache_path=None)
        rain_song = song("Summer Rain", "Sleepy Sound", "Shazam")
        self.assertEqual(rain_song["kind"], "ambient")
        pcm = decode_audio(make_musical_pcm([220, 440], 4.0, rate=16000), 1)
        self.assertFalse(catalog.learn(rain_song, pcm, 16000))
        self.assertEqual(catalog.learned_count, 0)

    def test_accompaniment_pack_groups_rain_without_overwriting_or_spamming(self):
        state = SimpleNamespace(
            current=None,
            history=[],
            origin={"app": "Google Chrome", "process": "chrome", "is_browser": True, "domain": "youtube.com", "url": "https://www.youtube.com/watch?v=1", "window_title": "", "device": "USB Audio"},
        )
        main = {**song("in the sea", "kensuke ushio", "Shazam · Slowed ×0.87 + DeReverb"), "time": "23:07:05"}
        rain1 = {**song("Relaxing Rainfall Sounds on a Wooden Patio, Pt. 10", "Steve Brassel", "Shazam"), "time": "23:07:09"}
        rain2 = {**song("Summer Rain", "Sleepy Sound", "Shazam"), "time": "23:07:23"}

        state.current = dict(main)
        self.assertTrue(_record_history(state, main))
        self.assertTrue(_record_history(state, rain1))
        self.assertTrue(_record_history(state, rain2))
        # Repeated rain1 must be deduplicated cleanly (no spam!)
        self.assertFalse(_record_history(state, rain1))

        self.assertEqual(len(state.history), 1)
        self.assertEqual(state.history[0]["title"], "in the sea")
        self.assertEqual([l["title"] for l in state.history[0]["layers"]], [
            "Relaxing Rainfall Sounds on a Wooden Patio, Pt. 10",
            "Summer Rain",
        ])
        self.assertEqual(state.history[0]["origin"]["domain"], "youtube.com")

        # Promotion: if ambient arrived FIRST and primary music arrives second -> music promotes & folds ambient!
        state2 = SimpleNamespace(current=None, history=[], origin=None)
        rain2_fresh = {**song("Summer Rain", "Sleepy Sound", "Shazam"), "time": "23:07:23"}
        main_fresh = {**song("in the sea", "kensuke ushio", "Shazam · Slowed ×0.87 + DeReverb"), "time": "23:07:28"}
        _record_history(state2, rain2_fresh)
        self.assertEqual(state2.history[0]["title"], "Summer Rain")
        _record_history(state2, main_fresh)
        self.assertEqual(len(state2.history), 1)
        self.assertEqual(state2.history[0]["title"], "in the sea")
        self.assertEqual([l["title"] for l in state2.history[0]["layers"]], ["Summer Rain"])

    async def test_primary_song_never_overwritten_by_ambient_in_live_pipeline(self):
        with patch.dict(os.environ, {"HEARSHAPE_MODE": "audio_only"}, clear=True), \
             patch("recognition.SHAZAM_MIN_INTERVAL", 0.0):
            rec = Recognition(None, None, LocalCatalog(None, threading.Event(), cache_path=None))
            primary = song("in the sea", "kensuke ushio", "Shazam")
            rain = song("Summer Rain", "Sleepy Sound", "Shazam")
            rec.recognize_shazam = AsyncMock(side_effect=[primary, rain])

            pcm1 = make_musical_pcm([220, 330, 440], 5.0, rate=16000, seed=1)
            pcm2 = make_musical_pcm([520, 780, 1040], 5.0, rate=16000, seed=2)

            out1 = await rec.recognize_window(pcm1, 16000, 1, meta={"segment_id": 1, "boundary": True})
            self.assertEqual(out1.action, "match")
            self.assertEqual(out1.song["title"], "in the sea")

            # Next recognition returns rain ambient -> MUST return action="layer" keeping 'in the sea' as primary!
            out2 = await rec.recognize_window(pcm2, 16000, 1, meta={"segment_id": 1, "boundary": True})
            self.assertEqual(out2.action, "layer")
            self.assertEqual(out2.song["title"], "in the sea")
            self.assertEqual(out2.layer["title"], "Summer Rain")
            self.assertTrue(attach_layer(out1.song, out2.layer))
            self.assertFalse(attach_layer(out1.song, out2.layer))  # dedup

    def test_audio_origin_browser_url_and_title_parsing(self):
        dom, url = sanitize_browser_url("www.youtube.com/watch?v=dQw4w9WgXcQ")
        self.assertEqual(dom, "youtube.com")
        self.assertEqual(url, "https://www.youtube.com/watch?v=dQw4w9WgXcQ")

        dom2, url2 = sanitize_browser_url("https://user:secret@music.yandex.ru/album/123")
        self.assertEqual(dom2, "music.yandex.ru")
        self.assertNotIn("secret", url2)

        self.assertEqual(infer_domain_from_title("in the sea (slowed + rain) - YouTube"), "youtube.com")
        self.assertEqual(infer_domain_from_title("Моя волна — Яндекс Музыка"), "music.yandex.ru")

        orig_browser = parse_origin_record("chrome.exe", "in the sea - YouTube - Google Chrome", "", device="USB Audio")
        self.assertEqual(orig_browser.app, "Google Chrome")
        self.assertTrue(orig_browser.is_browser)
        self.assertEqual(orig_browser.domain, "youtube.com")
        self.assertEqual(orig_browser.device, "USB Audio")

        orig_app = parse_origin_record("Spotify.exe", "kensuke ushio - in the sea", "", device="USB Audio")
        self.assertEqual(orig_app.app, "Spotify")
        self.assertFalse(orig_app.is_browser)
        self.assertEqual(orig_app.domain, "")


class LoggingAndWebApiTests(unittest.TestCase):
    def test_debug_logging_creates_file_and_ring_buffer(self):
        with tempfile.TemporaryDirectory() as tmp:
            import logging_setup
            # Reset configured flag temporarily to verify fresh rotating file creation in temp dir
            logger = logging.getLogger("hearshape")
            orig_handlers = list(logger.handlers)
            orig_configured = logging_setup._CONFIGURED
            orig_path = logging_setup._LOG_FILE_PATH
            try:
                logger.handlers.clear()
                logging_setup._CONFIGURED = False
                logging_setup._LOG_FILE_PATH = None

                setup_logging(log_dir=Path(tmp), debug=True, enable_file=True)
                test_log = get_logger("test_unit")
                test_log.debug("diagnostic debug probe 12345")

                log_file = Path(tmp) / "hearshape.log"
                self.assertTrue(log_file.exists())
                content = log_file.read_text(encoding="utf-8")
                self.assertIn("SESSION START", content)
                self.assertIn("diagnostic debug probe 12345", content)

                # Verify dedicated per-session log file exists in logs/sessions/
                sessions_dir = Path(tmp) / "sessions"
                session_files = list(sessions_dir.glob("hearshape_*.log"))
                self.assertEqual(len(session_files), 1)
                self.assertIn("diagnostic debug probe 12345", session_files[0].read_text(encoding="utf-8"))

                logging_setup.close_session_log()
                self.assertIn("SESSION END", log_file.read_text(encoding="utf-8"))

                recent = get_recent_logs(limit=20)
                self.assertTrue(any("diagnostic debug probe 12345" in r["message"] for r in recent))
            finally:
                for h in list(logger.handlers):
                    if h not in orig_handlers:
                        try:
                            h.close()
                        except Exception:
                            pass
                logger.handlers[:] = orig_handlers
                logging_setup._CONFIGURED = orig_configured
                logging_setup._LOG_FILE_PATH = orig_path

    def test_csp_headers_and_same_origin_check(self):
        csp = BROWSER_HEADERS["Content-Security-Policy"]
        self.assertIn("https://*.mzstatic.com", csp)
        self.assertIn("https://*.dzcdn.net", csp)
        self.assertIn("https://images.shazam.com", csp)
        self.assertIn("sha256-", csp)

        class FakeHeaders:
            def __init__(self, host, origin):
                self._h = host
                self._o = origin

            def getlist(self, key):
                return self._h if key == "host" else self._o

        good = SimpleNamespace(headers=FakeHeaders([f"{HOST}:{PORT}"], [f"http://{HOST}:{PORT}"]))
        bad = SimpleNamespace(headers=FakeHeaders([f"{HOST}:{PORT}"], ["https://evil.test"]))
        self.assertTrue(is_same_origin(good))
        self.assertFalse(is_same_origin(bad))

    def test_api_endpoints_via_direct_asgi(self):
        async def asgi_request(method: str, path: str, body: bytes = b"", headers: dict | None = None):
            hdrs = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in (headers or {}).items()]
            scope = {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": method,
                "scheme": "http",
                "path": path.split("?", 1)[0],
                "query_string": (path.split("?", 1)[1] if "?" in path else "").encode("latin-1"),
                "headers": hdrs,
                "server": (HOST, PORT),
                "client": ("127.0.0.1", 54321),
            }
            sent_body = False
            status_code = 0
            resp_headers = {}
            chunks = []

            async def receive():
                nonlocal sent_body
                if not sent_body:
                    sent_body = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return {"type": "http.disconnect"}

            async def send(message):
                nonlocal status_code
                if message["type"] == "http.response.start":
                    status_code = message["status"]
                    for k, v in message.get("headers", []):
                        resp_headers[k.decode("latin-1").lower()] = v.decode("latin-1")
                elif message["type"] == "http.response.body":
                    chunks.append(message.get("body", b""))

            await fastapi_app(scope, receive, send)
            return status_code, resp_headers, b"".join(chunks)

        async def run_checks():
            base_hdr = {"Host": f"{HOST}:{PORT}"}
            same_origin = {"Host": f"{HOST}:{PORT}", "Origin": f"http://{HOST}:{PORT}"}
            fastapi_app.state.current = None
            fastapi_app.state.history = []
            fastapi_app.state.clients = set()
            fastapi_app.state.status = "Listening"
            fastapi_app.state.playback_state = "identifying"
            fastapi_app.state.notice = ""
            fastapi_app.state.mode = "auto"
            fastapi_app.state.device = "default"
            fastapi_app.state.device_changed = threading.Event()
            fastapi_app.state.request_immediate_scan = lambda: True
            fake_rec = Recognition(None, None, LocalCatalog(None, threading.Event(), cache_path=None))
            fake_rec.recognize_file = AsyncMock(return_value=song("Uploaded Hit", "DJ Test", "Shazam"))
            fastapi_app.state.recognizer = fake_rec

            # GET /
            st, hdrs, raw = await asgi_request("GET", "/", headers=base_hdr)
            self.assertEqual(st, 200)
            self.assertIn("content-security-policy", hdrs)
            html = raw.decode("utf-8")
            self.assertIn('id="identifyBtn"', html)
            self.assertIn("Распознать", html)

            # GET /api/debug/logs
            st, _, raw = await asgi_request("GET", "/api/debug/logs?limit=20", headers=base_hdr)
            self.assertEqual(st, 200)
            self.assertIn("logs", json.loads(raw))

            # POST /api/config forbidden without Origin
            st, _, _ = await asgi_request(
                "POST", "/api/config",
                body=json.dumps({"mode": "audio_only"}).encode(),
                headers={**base_hdr, "Content-Type": "application/json"},
            )
            self.assertEqual(st, 403)

            # POST /api/config allowed with same Origin
            st, _, raw = await asgi_request(
                "POST", "/api/config",
                body=json.dumps({"mode": "audio_only", "device": "default"}).encode(),
                headers={**same_origin, "Content-Type": "application/json"},
            )
            self.assertEqual(st, 200)
            self.assertEqual(json.loads(raw)["mode"], "audio_only")
            self.assertEqual(fake_rec.mode, "audio_only")

            # POST /api/identify-now
            st, _, raw = await asgi_request("POST", "/api/identify-now", headers=same_origin)
            self.assertEqual(st, 200)
            self.assertTrue(json.loads(raw)["queued"])

            # POST /api/recognize-file with valid WAV
            wav = pcm_to_wav_bytes(make_musical_pcm([220, 440], 2.0, rate=16000), rate=16000)
            st, _, raw = await asgi_request(
                "POST", "/api/recognize-file",
                body=wav,
                headers={**same_origin, "X-Filename": "sample.wav"},
            )
            self.assertEqual(st, 200)
            self.assertEqual(json.loads(raw)["match"]["title"], "Uploaded Hit")
            self.assertEqual(len(fastapi_app.state.history), 1)

            # POST /api/recognize-file rejects invalid format cleanly
            st, _, _ = await asgi_request(
                "POST", "/api/recognize-file",
                body=b"not-a-wav",
                headers={**same_origin, "X-Filename": "bad.txt"},
            )
            self.assertEqual(st, 400)

            # POST /api/history/clear
            st, _, _ = await asgi_request("POST", "/api/history/clear", headers=same_origin)
            self.assertEqual(st, 200)
            self.assertEqual(len(fastapi_app.state.history), 0)

        asyncio.run(run_checks())


class RealTimeAudioSceneTests(unittest.IsolatedAsyncioTestCase):
    def test_audio_origin_ignores_python_and_splits_independent_sources(self):
        # Regression for screenshot bug: HearShape's own python.exe MUST never be reported as active audio origin!
        self.assertTrue(is_ignored_process("python.exe"))
        self.assertTrue(is_ignored_process("pythonw"))
        self.assertTrue(is_ignored_process("python3.14.exe"))
        self.assertTrue(is_ignored_process("firefox.exe", pid=4242, ignore_pids={4242}))
        self.assertIsNone(parse_origin_record("python.exe", "HearShape"))
        self.assertIsNone(parse_origin_record("audiodg.exe"))

        ff = parse_origin_record(
            "firefox.exe",
            "in the sea (slowed + rain) - YouTube — Mozilla Firefox",
            "https://www.youtube.com/watch?v=FAGdJMU8RPU",
            device="Speakers",
            peak=0.35,
        )
        dc = parse_origin_record("Discord.exe", "#general - Discord", "", device="Speakers", peak=0.18)
        win = parse_origin_record("ShellExperienceHost.exe", "", "", device="Speakers", peak=0.08)

        primary, indep = split_primary_and_independent([dc, ff, win])
        self.assertEqual(primary.app, "Mozilla Firefox")
        self.assertEqual(primary.domain, "youtube.com")
        self.assertEqual(primary.url, "https://www.youtube.com/watch?v=FAGdJMU8RPU")
        self.assertEqual([i.app for i in indep], ["Discord", "Windows"])
        self.assertEqual(indep[0].role, "comm")
        self.assertEqual(indep[0].role_hint, "Голосовой канал")

    def test_browser_companion_merges_exact_url_into_firefox(self):
        watcher = AudioOriginWatcher(threading.Event(), enabled=False, get_device_name=lambda: "Speakers")
        # Simulate WASAPI seeing Firefox with missing UIAutomation URL
        ff_no_url = parse_origin_record("firefox.exe", "in the sea - YouTube", "", device="Speakers", peak=0.4)
        watcher._all_sessions = [ff_no_url]
        watcher._current = ff_no_url

        updated = watcher.update_browser_tab({
            "browser": "firefox",
            "url": "https://www.youtube.com/watch?v=FAGdJMU8RPU",
            "title": "in the sea — kensuke ushio (slowed + rain) - YouTube",
            "audible": True,
        })
        self.assertIsNotNone(updated)
        self.assertEqual(updated.app, "Mozilla Firefox")
        self.assertEqual(updated.domain, "youtube.com")
        self.assertEqual(updated.url, "https://www.youtube.com/watch?v=FAGdJMU8RPU")
        self.assertTrue(updated.via_companion)
        # Privacy mode strips URL/domain cleanly
        redacted = watcher.current_origin(privacy_mode=True)
        self.assertEqual(redacted["app"], "Mozilla Firefox")
        self.assertEqual(redacted["url"], "")
        self.assertEqual(redacted["domain"], "")

    async def test_steady_lock_blocks_local_cache_hijack_and_skips_noisy_rescue_learning(self):
        """Regression for 23:21:47 log bug: old Local cache entry 'Cry' MUST NOT hijack locked 'in the sea'."""
        with patch.dict(os.environ, {"HEARSHAPE_MODE": "audio_only", "HEARSHAPE_RESCUE": "auto"}, clear=True), \
             patch("recognition.SHAZAM_MIN_INTERVAL", 0.0):
            catalog = LocalCatalog(None, threading.Event(), cache_path=None)
            rec = Recognition(None, None, catalog)

            pcm_sea = make_musical_pcm([220, 330, 440, 660], 4.0, rate=16000, seed=50)
            in_the_sea = song("in the sea", "kensuke ushio", "Shazam", duration=210, offset=15)
            old_cry = song("Cry", "Cigarettes After Sex", "Local cache")

            # Lock cleanly onto 'in the sea'
            rec.recognize_shazam = AsyncMock(return_value=in_the_sea)
            out1 = await rec.recognize_window(pcm_sea, 16000, 1, meta={"segment_id": 1, "boundary": True})
            self.assertEqual(out1.action, "match")
            self.assertEqual(out1.song["title"], "in the sea")

            # Even if Local cache falsely returns 'Cry' on steady playback (drift ~ 0.0), lock MUST hold 'in the sea'!
            catalog.index[(0, 1, 2)] = [(0, 0)]
            catalog.recognize = lambda samples, rate, strict=False: old_cry
            out2 = await rec.recognize_window(pcm_sea, 16000, 1, meta={"segment_id": 1, "boundary": False})
            self.assertEqual(out2.action, "locked_keep")
            self.assertEqual(out2.song["title"], "in the sea")

            # Verify rescued (noisy/slowed) cloud matches do NOT auto-learn raw noisy clips into LocalCatalog!
            rec2 = Recognition(None, None, LocalCatalog(None, threading.Event(), cache_path=None))
            rec2.segment_misses = 3
            rec2.recognize_shazam = AsyncMock(return_value=song("Rescued Track", "Artist", "Shazam"))
            learn_spy = []
            rec2._schedule_learn = lambda *a, **kw: learn_spy.append(a)
            out_r = await rec2.recognize_window(pcm_sea, 16000, 1, meta={"segment_id": 2, "boundary": False})
            self.assertEqual(out_r.action, "match")
            self.assertTrue(out_r.rescue_variant)
            self.assertEqual(len(learn_spy), 0)

    def test_local_catalog_remove_and_clear_learned(self):
        catalog = LocalCatalog(None, threading.Event(), cache_path=None)
        pcm = make_musical_pcm([261.6, 329.6, 392.0, 523.2], 4.5, rate=16000, seed=71)
        samples = decode_audio(pcm, 1)
        self.assertTrue(catalog.learn({"title": "Bad Cache", "artist": "Oops"}, samples, 16000))
        self.assertIsNotNone(catalog.recognize(samples, 16000))
        self.assertTrue(catalog.remove_track("Bad Cache", "Oops"))
        self.assertIsNone(catalog.recognize(samples, 16000))
        self.assertEqual(catalog.learned_count, 0)

        self.assertTrue(catalog.learn({"title": "Temp Song", "artist": "Band"}, samples, 16000))
        self.assertEqual(catalog.clear_learned(), 1)
        self.assertIsNone(catalog.recognize(samples, 16000))

    def test_ontology_mapping_and_hybrid_classifier_with_mocked_yamnet(self):
        self.assertEqual(map_audioset_label("Rain on surface").id, "rain")
        self.assertEqual(map_audioset_label("Raindrop").id, "rain")
        self.assertEqual(map_audioset_label("Thunderstorm").id, "thunder")
        self.assertEqual(map_audioset_label("Male speech, man speaking").id, "speech")
        self.assertEqual(map_shazam_ambient_to_group("Relaxing Rainfall Sounds on a Wooden Patio, Pt. 10", "Steve Brassel").id, "rain")
        self.assertEqual(map_shazam_ambient_to_group("Summer Rain", "Sleepy Sound").id, "rain")

        # Test hybrid YAMNet + DSP fusion with mocked ONNX backend
        clf = AudioSceneClassifier(enable_yamnet=False)
        fake_yamnet = SimpleNamespace(
            available=True,
            infer_top=lambda wav: [("Rain", 0.86), ("Raindrop", 0.55), ("Music", 0.78), ("Speech", 0.42)],
            close=lambda: None,
        )
        clf._yamnet = fake_yamnet
        pcm = make_musical_pcm([261.6, 329.6, 392.0], 3.5, rate=16000, seed=5)
        frame = clf.classify(pcm, 16000, 1)
        self.assertEqual(frame.backend, "YAMNet ONNX + DSP")
        by_id = {d.group_id: d for d in frame.detections}
        self.assertIn("rain", by_id)
        self.assertIn("music", by_id)
        self.assertIn("speech", by_id)
        self.assertGreater(by_id["rain"].confidence, 0.80)

    def test_effect_detector_speed_pitch_reverb_bass_lofi_8d_distortion(self):
        rate = 16000
        t = np.arange(int(rate * 4.0), dtype=np.float32) / rate
        base = 5000.0 * np.sin(2.0 * np.pi * 220.0 * t) + 3500.0 * np.sin(2.0 * np.pi * 440.0 * t)
        # Slowed + Reverb
        rev = base.copy()
        for ms, g in ((45, 0.6), (95, 0.45), (150, 0.35)):
            sh = int(rate * ms / 1000)
            rev[sh:] += base[:-sh] * g
        eff_slow = analyze_audio_effects(np.clip(rev * 0.6, -32767, 32767).astype("<i2").tobytes(), rate, 1, rescue_variant="slowed_115")
        self.assertEqual(eff_slow.speed_ratio, 0.87)
        self.assertEqual(eff_slow.pitch_semitones, -2.4)
        self.assertIn(eff_slow.reverb_level, ("room", "hall"))
        self.assertIn("Slowed 0.87×", [c["label"] for c in eff_slow.chips])
        self.assertIn("Reverb", [c["label"] for c in eff_slow.chips])

        # 8D Audio + Distortion
        pan = 0.5 + 0.5 * np.sin(2.0 * np.pi * 0.5 * t)
        left = np.clip(base * 10.0 * (1.0 - pan * 0.9), -32767, 32767)
        right = np.clip(base * 10.0 * (0.1 + pan * 0.9), -32767, 32767)
        inter = np.empty(len(left) * 2, dtype="<i2")
        inter[0::2] = left.astype("<i2")
        inter[1::2] = right.astype("<i2")
        eff_8d = analyze_audio_effects(inter.tobytes(), rate, 2)
        self.assertTrue(eff_8d.is_8d)
        self.assertTrue(eff_8d.is_distorted)

    def test_scene_graph_hysteresis_semantic_dedup_memory_and_hierarchy(self):
        with tempfile.TemporaryDirectory() as tmp:
            mem = SoundMemory(Path(tmp) / "sound_memory.json")
            graph = AudioSceneGraph(memory=mem)
            rain_det = SoundDetection("rain", "Дождь", "Rain", "nature", "rain", 0.75, "dsp")
            amb_det = SoundDetection("ambient", "Ambient", "Ambient", "ambient", "ambient", 0.68, "dsp")
            frame_both = ClassificationFrame([rain_det, amb_det], "Acoustic DSP", 8.0, 2000.0, [0.3] * 16, {})
            frame_empty = ClassificationFrame([], "Acoustic DSP", 5.0, 1200.0, [0.1] * 16, {})

            graph.observe_audio(frame_both, None, now=10.0)
            graph.observe_audio(frame_both, None, now=12.0)
            # Fold two different Shazam rain titles -> MUST collapse into ONE 'Дождь' row!
            graph.observe_shazam_ambient({"title": "Summer Rain", "artist": "Sleepy Sound"}, now=14.0)
            graph.observe_shazam_ambient({"title": "Relaxing Rainfall Sounds on a Wooden Patio, Pt. 10", "artist": "Steve Brassel"}, now=15.0)
            # Brief 2s drop -> hysteresis keeps rain & ambient alive without flickering!
            graph.observe_audio(frame_empty, None, now=18.0)

            sources = {
                "primary": {"app": "Mozilla Firefox", "process": "firefox", "is_browser": True, "domain": "youtube.com", "url": "https://www.youtube.com/watch?v=FAGdJMU8RPU"},
                "independent": [{"app": "Discord", "process": "discord", "role": "comm", "role_hint": "Голосовой канал", "peak": 0.25}],
            }
            snap = graph.snapshot(
                current_song={"title": "in the sea", "artist": "kensuke ushio", "kind": "music", "source": "Shazam"},
                playback_state="playing",
                origin_sources=sources,
                now=18.5,
            )
            self.assertEqual(snap["dominant"]["title"], "in the sea")
            self.assertEqual(snap["dominant"]["origin"]["app"], "Mozilla Firefox")
            rain_items = [a for a in snap["accompanying"] if a["id"] == "rain"]
            self.assertEqual(len(rain_items), 1)
            self.assertEqual(rain_items[0]["subtitle"], "Постоянный фон")
            self.assertTrue(any(a["id"] == "ambient" for a in snap["accompanying"]))
            self.assertEqual(len(snap["independent"]), 1)
            self.assertEqual(snap["independent"][0]["label"], "Человеческая речь")
            self.assertIn("Discord", snap["independent"][0]["source"])

            # SoundMemory mute + persistence
            mem.mute_group("ambient", True)
            snap2 = graph.snapshot(current_song=None, playback_state="identifying", origin_sources=sources, now=19.0)
            self.assertFalse(any(a["id"] == "ambient" for a in snap2["accompanying"]))
            mem_reloaded = SoundMemory(Path(tmp) / "sound_memory.json")
            self.assertTrue(mem_reloaded.is_muted("ambient"))

    async def test_new_scene_companion_retroactive_correction_and_privacy_endpoints(self):
        async def asgi_request(method: str, path: str, body: bytes = b"", headers: dict | None = None):
            hdrs = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in (headers or {}).items()]
            scope = {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": method,
                "scheme": "http",
                "path": path.split("?", 1)[0],
                "query_string": (path.split("?", 1)[1] if "?" in path else "").encode("latin-1"),
                "headers": hdrs,
                "server": (HOST, PORT),
                "client": ("127.0.0.1", 54322),
            }
            sent = False
            status_code = 0
            chunks = []

            async def receive():
                nonlocal sent
                if not sent:
                    sent = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return {"type": "http.disconnect"}

            async def send(msg):
                nonlocal status_code
                if msg["type"] == "http.response.start":
                    status_code = msg["status"]
                elif msg["type"] == "http.response.body":
                    chunks.append(msg.get("body", b""))

            await fastapi_app(scope, receive, send)
            return status_code, b"".join(chunks)

        base_hdr = {"Host": f"{HOST}:{PORT}"}
        same_origin = {"Host": f"{HOST}:{PORT}", "Origin": f"http://{HOST}:{PORT}"}
        ext_origin = {"Host": f"{HOST}:{PORT}", "Origin": "moz-extension://hearshape-test-id"}
        evil_origin = {"Host": f"{HOST}:{PORT}", "Origin": "https://evil.example"}

        watcher = AudioOriginWatcher(threading.Event(), enabled=False)
        graph = AudioSceneGraph()
        clf = AudioSceneClassifier(enable_yamnet=False)
        ring = RollingAudioBuffer()
        ring.push(make_musical_pcm([220, 330, 440], 4.0, rate=16000), 16000, 1, step_seconds=4.0)
        catalog = LocalCatalog(None, threading.Event(), cache_path=None)
        fake_rec = Recognition(None, None, catalog)
        fake_rec.recognize_file = AsyncMock(return_value=song("Retro Hit", "Past Band", "Shazam"))

        fastapi_app.state.current = None
        fastapi_app.state.history = []
        fastapi_app.state.clients = set()
        fastapi_app.state.status = "Listening"
        fastapi_app.state.playback_state = "identifying"
        fastapi_app.state.notice = ""
        fastapi_app.state.mode = "auto"
        fastapi_app.state.rescue_mode = "auto"
        fastapi_app.state.privacy_mode = False
        fastapi_app.state.device = "default"
        fastapi_app.state.origin = None
        fastapi_app.state.origin_watcher = watcher
        fastapi_app.state.scene_graph = graph
        fastapi_app.state.classifier = clf
        fastapi_app.state.ring_buffer = ring
        fastapi_app.state.catalog = catalog
        fastapi_app.state.recognizer = fake_rec

        # 1. Browser Companion rejects evil web origins and other extensions, accepts its own origin
        self.assertTrue(is_extension_or_same_origin(SimpleNamespace(headers=SimpleNamespace(getlist=lambda k: [f"{HOST}:{PORT}"] if k == "host" else ["chrome-extension://bnbjjihfnofoggoacfidlgplehlabjaj"]))))
        st_evil, _ = await asgi_request("POST", "/api/browser-tab", json.dumps({"browser": "firefox", "url": "https://youtube.com/watch?v=1"}).encode(), {**evil_origin, "Content-Type": "application/json"})
        self.assertEqual(st_evil, 403)

        st_ext, raw_ext = await asgi_request(
            "POST", "/api/browser-tab",
            json.dumps({"browser": "firefox", "url": "https://www.youtube.com/watch?v=FAGdJMU8RPU", "title": "in the sea", "audible": True}).encode(),
            {**ext_origin, "Content-Type": "application/json"},
        )
        self.assertEqual(st_ext, 200)
        self.assertEqual(json.loads(raw_ext)["origin"]["url"], "https://www.youtube.com/watch?v=FAGdJMU8RPU")

        # 2. GET /api/scene & /api/models
        st_sc, raw_sc = await asgi_request("GET", "/api/scene", headers=base_hdr)
        self.assertEqual(st_sc, 200)
        self.assertIn("scene", json.loads(raw_sc))
        st_mod, raw_mod = await asgi_request("GET", "/api/models", headers=base_hdr)
        self.assertEqual(st_mod, 200)
        self.assertIn("backend", json.loads(raw_mod))

        # 3. POST /api/retroactive scans rolling ring buffer
        st_ret, raw_ret = await asgi_request("POST", "/api/retroactive", json.dumps({"seconds": 15}).encode(), {**same_origin, "Content-Type": "application/json"})
        self.assertEqual(st_ret, 200)
        self.assertEqual(json.loads(raw_ret)["match"]["title"], "Retro Hit")
        for bad in (b'{"seconds": 1e999}', b'{"seconds": NaN}', b'{"seconds": 1' + b"0" * 400 + b"}"):
            st_bad, _ = await asgi_request("POST", "/api/retroactive", bad, {**same_origin, "Content-Type": "application/json"})
            self.assertEqual(st_bad, 200, bad[:32])

        # 4. POST /api/scene/correct (mute_group, unmute_all, forget_track)
        st_m, raw_m = await asgi_request("POST", "/api/scene/correct", json.dumps({"action": "mute_group", "group_id": "vinyl", "muted": True}).encode(), {**same_origin, "Content-Type": "application/json"})
        self.assertEqual(st_m, 200)
        self.assertIn("vinyl", json.loads(raw_m)["memory"]["muted_groups"])

        st_u, raw_u = await asgi_request("POST", "/api/scene/correct", json.dumps({"action": "unmute_all"}).encode(), {**same_origin, "Content-Type": "application/json"})
        self.assertEqual(st_u, 200)
        self.assertEqual(json.loads(raw_u)["memory"]["muted_groups"], [])

        # 5. Privacy Mode via /api/config redacts URLs in /api/scene
        st_cfg, raw_cfg = await asgi_request("POST", "/api/config", json.dumps({"privacy_mode": True, "sensitivity": 0.8}).encode(), {**same_origin, "Content-Type": "application/json"})
        self.assertEqual(st_cfg, 200)
        self.assertTrue(json.loads(raw_cfg)["privacy_mode"])
        self.assertAlmostEqual(json.loads(raw_cfg)["scene_settings"]["sensitivity"], 0.8)
        st_sc2, raw_sc2 = await asgi_request("GET", "/api/scene", headers=base_hdr)
        self.assertEqual(st_sc2, 200)
        dom_orig = (json.loads(raw_sc2)["scene"].get("dominant") or {}).get("origin") or {}
        self.assertEqual(dom_orig.get("url", ""), "")
        # Restore log privacy mode after endpoint test
        set_log_privacy_mode(False)

    def test_audio_origin_pins_music_tab_when_switching_to_github_or_hearshape(self):
        watcher = AudioOriginWatcher(threading.Event(), enabled=False, get_device_name=lambda: "Speakers")
        # 1. Firefox is on YouTube playing music -> gets pinned!
        yt = parse_origin_record("firefox.exe", "In The Pool - In The Sea - YouTube — Mozilla Firefox", "", device="Speakers", peak=0.45)
        merged1 = watcher._merge_companion_into_sessions([yt], "Speakers")
        self.assertEqual(merged1[0].domain, "youtube.com")
        self.assertIn("In The Sea", merged1[0].window_title)

        # 2. User switches foreground Firefox tab to GitHub or HearShape while YouTube audio continues!
        gh = parse_origin_record("firefox.exe", "EL4CTEO/fast-anything: Don't rewrite it in Rust — Mozilla Firefox", "https://github.com/EL4CTEO/fast-anything", device="Speakers", peak=0.42)
        merged2 = watcher._merge_companion_into_sessions([gh], "Speakers")
        self.assertEqual(merged2[0].domain, "youtube.com")
        self.assertIn("In The Sea", merged2[0].window_title)

        ss = parse_origin_record("firefox.exe", "HearShape — Live Audio Scene — Mozilla Firefox", "", device="Speakers", peak=0.40)
        self.assertEqual(ss.window_title, "")  # HearShape title is always stripped
        merged3 = watcher._merge_companion_into_sessions([ss], "Speakers")
        self.assertEqual(merged3[0].domain, "youtube.com")

        # 3. Silence releases pin; SMTC background-tab attribution works even on fresh start
        watcher.on_silence()
        watcher.update_smtc_media("firefox.exe", "in the sea (slowed + rain) - YouTube", "kensuke ushio", "Playing")
        merged4 = watcher._merge_companion_into_sessions([gh], "Speakers")
        self.assertEqual(merged4[0].domain, "youtube.com")
        self.assertIn("in the sea", merged4[0].window_title)

    def test_spectral_centroid_rolloff_consistency_and_three_way_effect_split(self):
        rate = 16000
        t = np.arange(int(rate * 4.0), dtype=np.float32) / rate
        base = 4500.0 * np.sin(2.0 * np.pi * 220.0 * t) + 3200.0 * np.sin(2.0 * np.pi * 440.0 * t) + 2200.0 * np.sin(2.0 * np.pi * 1100.0 * t)
        rev = base.copy()
        for ms, g in ((45, 0.58), (95, 0.45), (155, 0.35)):
            sh = int(rate * ms / 1000)
            rev[sh:] += base[:-sh] * g
        raw = np.clip(rev * 0.65, -32767, 32767).astype("<i2").tobytes()

        # Unmodified atmospheric track (like Cigarettes After Sex):
        # 1) Rolloff (85% magnitude) MUST be >= Centroid (same magnitude spectrum!)
        # 2) Reverb / Atmospheric belong in track_characteristics, NOT external_modifications!
        eff_orig = analyze_audio_effects(raw, rate, 1)
        self.assertGreaterEqual(eff_orig.rolloff_hz, eff_orig.centroid_hz)
        char_labels = [c["label"] for c in eff_orig.track_characteristics]
        self.assertIn("Reverb", char_labels)
        self.assertFalse(any(m["id"] == "reverb" for m in eff_orig.external_modifications))

        # Confirmed speed-rescued track (Slowed 0.87x): Slowed + Reverb land in external_modifications (confirmed=True)
        eff_slow = analyze_audio_effects(raw, rate, 1, rescue_variant="slowed_115")
        self.assertTrue(any(m["label"] == "Slowed 0.87×" and m["confirmed"] for m in eff_slow.external_modifications))

    async def test_rescue_cursor_not_skipped_on_throttle_and_skewed_rescue_rejected(self):
        with patch.dict(os.environ, {"HEARSHAPE_MODE": "audio_only", "HEARSHAPE_RESCUE": "slowed"}, clear=True):
            rec = Recognition(None, None, LocalCatalog(None, threading.Event(), cache_path=None))
            pcm = make_musical_pcm([220, 330, 440, 660], 4.0, rate=16000, seed=91)

            # When Shazam skips due to min-interval throttle, _rescue_cursor MUST NOT advance!
            rec.lookup_shazam = AsyncMock(return_value=SHAZAM_SKIPPED)
            await rec.recognize_window(pcm, 16000, 1, meta={"segment_id": 1, "boundary": True})
            self.assertEqual(rec._rescue_cursor, 0)

            # Reject borderline-skewed false hit (> 4.5% skew) on a rescued clip
            bad_bootleg = song("Ykwim Sped Up", "danny fenton", "Shazam")
            bad_bootleg["skew"] = 0.065
            rec.lookup_shazam = AsyncMock(return_value=bad_bootleg)
            out = await rec.recognize_window(pcm, 16000, 1, meta={"segment_id": 1, "boundary": False})
            self.assertEqual(out.action, "searching")
            self.assertEqual(rec._rescue_cursor, 1)

    async def test_full_privacy_mode_blocks_mixed_speech_and_scrubs_logs(self):
        with patch.dict(os.environ, {"HEARSHAPE_MODE": "audio_only", "HEARSHAPE_PRIVACY": "1"}, clear=True):
            rec = Recognition(None, None, LocalCatalog(None, threading.Event(), cache_path=None))
            rec.lookup_shazam = AsyncMock(return_value=song("Should Not Send", "Artist", "Shazam"))
            pcm = make_musical_pcm([220, 330, 440, 660], 4.0, rate=16000, seed=92)
            out = await rec.recognize_window(pcm, 16000, 1, meta={"segment_id": 1, "boundary": True}, privacy_speech_present=True)
            self.assertEqual(out.reason, "privacy_speech_skip")
            self.assertEqual(rec.lookup_shazam.await_count, 0)

        # Log scrubber strips external URLs and domain/title values when Privacy Mode is ON
        from logging_setup import _scrub_sensitive_text
        scrubbed = _scrub_sensitive_text("Active origin domain=youtube.com url=https://www.youtube.com/watch?v=SECRET title=PrivateCall")
        self.assertNotIn("SECRET", scrubbed)
        self.assertNotIn("youtube.com", scrubbed)
        self.assertNotIn("PrivateCall", scrubbed)
        # Local server URL remains visible
        self.assertIn("http://127.0.0.1:8000", _scrub_sensitive_text("HearShape starting at http://127.0.0.1:8000"))

    def test_per_sound_diagnostics_and_history_detail_snapshot(self):
        graph = AudioSceneGraph()
        det = SoundDetection("ambient", "Ambient", "Ambient", "ambient", "ambient", 0.91, "hybrid", raw_labels=("Ambient music",), band_loudness=0.28)
        frame = ClassificationFrame([det], "YAMNet ONNX + DSP", 21.0, 2200.0, [0.4] * 16, {})
        graph.observe_audio(frame, None, now=50.0)
        snap = graph.snapshot(
            current_song={"title": "in the sea", "artist": "kensuke ushio", "kind": "music", "source": "Shazam"},
            playback_state="playing",
            origin_sources={"primary": {"app": "Mozilla Firefox", "process": "firefox", "domain": "youtube.com"}, "independent": []},
            now=52.0,
        )
        amb = snap["accompanying"][0]
        diag = amb["diagnostics"]
        self.assertEqual(diag["confidence_pct"], 91)
        self.assertIn("relative_loudness_pct", diag)
        self.assertIn("scene_salience_pct", diag)
        self.assertIn("stability_pct", diag)
        self.assertEqual(diag["engine"], "YAMNet + DSP")
        self.assertEqual(diag["origin_source"], "Mozilla Firefox")

        # Verify _record_history attaches rich details for clickable history expansion
        state = SimpleNamespace(history=[], current=None, origin=None, scene_graph=graph, origin_watcher=None)
        entry = {"title": "in the sea", "artist": "kensuke ushio", "kind": "music", "genre": "Soundtrack", "source": "Shazam", "time": "00:05:00"}
        _record_history(state, entry)
        self.assertIn("details", state.history[0])
        self.assertEqual(state.history[0]["details"]["accompanying"][0]["label"], "Ambient")
        self.assertEqual(state.history[0]["details"]["genre"], "Soundtrack")

    def test_compute_viz_frame_fft_bands_kick_and_silence(self):
        rate = 48000
        n = int(rate * 0.04)  # 40ms (~25 FPS)
        t = np.arange(n, dtype=np.float32) / rate

        # Pure silence -> zeros
        silent_raw = np.zeros(n, dtype="<i2").tobytes()
        f_sil, ema0 = compute_viz_frame(silent_raw, rate, 1)
        self.assertEqual(len(f_sil["bins"]), 48)
        self.assertEqual(f_sil["rms"], 0.0)
        self.assertEqual(f_sil["kick"], 0.0)
        self.assertEqual(ema0, 0.0)

        # Heavy 80 Hz sub-bass hit after silence -> strong bass + positive kick onset
        bass_raw = np.clip(18000.0 * np.sin(2.0 * np.pi * 80.0 * t), -32767, 32767).astype("<i2").tobytes()
        f_bass, ema1 = compute_viz_frame(bass_raw, rate, 1, prev_bass_ema=0.05)
        self.assertEqual(len(f_bass["bins"]), 48)
        self.assertTrue(all(0.0 <= b <= 1.0 for b in f_bass["bins"]))
        self.assertGreater(f_bass["bass"], f_bass["high"] + 0.15)
        self.assertGreater(f_bass["kick"], 0.1)
        self.assertGreater(ema1, 0.05)

        # Bright 6 kHz tone -> high > bass
        hi_raw = np.clip(16000.0 * np.sin(2.0 * np.pi * 6000.0 * t), -32767, 32767).astype("<i2").tobytes()
        f_hi, _ = compute_viz_frame(hi_raw, rate, 1, prev_bass_ema=0.05)
        self.assertGreater(f_hi["high"], f_hi["bass"])

    def test_resolve_visual_style_adapts_to_genre_effects_and_idle(self):
        self.assertEqual(
            resolve_visual_style(playback_state="waiting", current_song=None, effects=None, accompanying_ids=set(), has_speech=False)["id"],
            "idle",
        )
        self.assertEqual(
            resolve_visual_style(playback_state="playing", current_song=None, effects=None, accompanying_ids=set(), has_speech=True)["id"],
            "voice_live",
        )

        ost = song("in the sea", "kensuke ushio", "Shazam", genre="Soundtrack")
        self.assertEqual(
            resolve_visual_style(playback_state="playing", current_song=ost, effects=None, accompanying_ids=set(), has_speech=False)["id"],
            "soundtrack",
        )

        edm = song("Fade", "Alan Walker", "Shazam", genre="Electronic")
        self.assertEqual(
            resolve_visual_style(playback_state="playing", current_song=edm, effects=None, accompanying_ids=set(), has_speech=False)["id"],
            "electronic_ncs",
        )

        hip = song("HUMBLE.", "Kendrick Lamar", "Shazam", genre="Hip-Hop/Rap")
        self.assertEqual(
            resolve_visual_style(playback_state="playing", current_song=hip, effects=None, accompanying_ids=set(), has_speech=False)["id"],
            "hiphop_bass",
        )

        # Nightcore / fast speed override
        eff_nc = SimpleNamespace(speed_ratio=1.24, reverb_score=0.2, is_lofi=False, is_bass_boosted=False)
        self.assertEqual(
            resolve_visual_style(playback_state="playing", current_song=edm, effects=eff_nc, accompanying_ids=set(), has_speech=False)["id"],
            "nightcore_edm",
        )

        # Rain + slowed -> rain_lofi
        eff_slow = SimpleNamespace(speed_ratio=0.87, reverb_score=0.78, is_lofi=False, is_bass_boosted=False)
        self.assertEqual(
            resolve_visual_style(playback_state="playing", current_song=ost, effects=eff_slow, accompanying_ids={"rain"}, has_speech=False)["id"],
            "rain_lofi",
        )

        # Atmospheric Alternative track -> dream_pop
        alt = song("Cry", "Cigarettes After Sex", "Shazam", genre="Alternative")
        eff_rev = SimpleNamespace(speed_ratio=1.0, reverb_score=0.78, is_lofi=False, is_bass_boosted=False)
        self.assertEqual(
            resolve_visual_style(playback_state="playing", current_song=alt, effects=eff_rev, accompanying_ids=set(), has_speech=False)["id"],
            "dream_pop",
        )

    async def test_visualizer_js_endpoint_and_shazam_genre_extraction(self):
        # 1. Shazam primary genre extraction flows into song() and visual_style
        fake_shazam = SimpleNamespace(
            recognize=AsyncMock(return_value={
                "matches": [{"timeskew": 0.0, "frequencyskew": 0.0, "offset": 4.0}],
                "track": {
                    "title": "Fade",
                    "subtitle": "Alan Walker",
                    "genres": {"primary": "Electronic"},
                    "images": {"coverart": "https://images.shazam.com/coverart/test.jpg"},
                },
            })
        )
        rec = Recognition(fake_shazam, None, None)
        matched = await rec.recognize_shazam(b"wav")
        self.assertIsNotNone(matched)
        self.assertEqual(matched["genre"], "Electronic")

        graph = AudioSceneGraph()
        snap = graph.snapshot(current_song=matched, playback_state="playing", origin_sources=None)
        self.assertEqual(snap["visual_style"]["id"], "electronic_ncs")
        self.assertEqual(snap["dominant"]["genre"], "Electronic")

        # 2. CSP allows 'self' for /static/visualizer.js alongside inline script sha256
        csp = BROWSER_HEADERS["Content-Security-Policy"]
        self.assertIn("script-src 'self' 'sha256-", csp)

        # 3. Direct ASGI check for GET /static/visualizer.js
        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": "GET", "scheme": "http", "path": "/static/visualizer.js", "query_string": b"",
            "headers": [(b"host", f"{HOST}:{PORT}".encode("latin-1"))],
            "server": (HOST, PORT), "client": ("127.0.0.1", 54322),
        }
        status_code = 0
        resp_headers = {}
        chunks = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                for k, v in message.get("headers", []):
                    resp_headers[k.decode("latin-1").lower()] = v.decode("latin-1")
            elif message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))

        await fastapi_app(scope, receive, send)
        self.assertEqual(status_code, 200)
        self.assertIn("application/javascript", resp_headers.get("content-type", ""))
        js_body = b"".join(chunks).decode("utf-8")
        self.assertIn("HearShapeVisualizer", js_body)
        self.assertIn("HearShapeOrbGL", js_body)
        self.assertIn("HearShapeVisualMotion", js_body)

    def test_callback_stream_is_gapless_under_jittery_40ms_chunks_and_emits_silence_on_pause(self):
        """Regression: 40ms callback chunks MUST NEVER trigger premature silence splicing into live PCM."""
        from capture import _CallbackAudioStream

        rate = 48000
        channels = 2
        block = rate // 10  # 100ms = 4800 frames = 19200 bytes
        chunk_frames = 1920  # 40ms chunks (non-divisor of 100ms, the exact trigger of the bug!)
        chunk_bytes = chunk_frames * channels * 2
        # Build 0.6s of non-zero recognizable ramp samples (15 x 40ms = 6 x 100ms)
        total_chunks = 15
        src_samples = np.arange(1, total_chunks * chunk_frames * channels + 1, dtype=np.int32) % 20000 + 500
        src_bytes = src_samples.astype("<i2").tobytes()

        captured_cb = {}

        class FakePyAudioStream:
            def start_stream(self):
                pass

            def is_active(self):
                return False

            def stop_stream(self):
                pass

            def close(self):
                pass

        class FakePyAudio:
            def open(self, **kwargs):
                captured_cb["fn"] = kwargs["stream_callback"]
                return FakePyAudioStream()

        viz_frames = []
        stream = _CallbackAudioStream(
            FakePyAudio(),
            device_index=0,
            channels=channels,
            rate=rate,
            block=block,
            on_viz=viz_frames.append,
        )
        try:
            def producer():
                cb = captured_cb["fn"]
                for i in range(total_chunks):
                    time.sleep(0.042)  # slightly jittered 42ms -> 3 chunks = 126ms (> old broken 115ms timeout!)
                    cb(src_bytes[i * chunk_bytes : (i + 1) * chunk_bytes], chunk_frames, None, 0)

            t = threading.Thread(target=producer, daemon=True)
            t.start()
            got = bytearray()
            for _ in range(6):
                got.extend(stream.read(block))
            t.join(timeout=2.0)

            # Every single PCM byte MUST be 100% bit-exact with ZERO injected zero-blocks!
            self.assertEqual(bytes(got), src_bytes)
            self.assertGreater(len(viz_frames), 0)

            # After producer stops (WASAPI pause), read() MUST transition to synthetic silence within ~0.5s
            t0 = time.monotonic()
            silent_pkt = stream.read(block)
            self.assertEqual(silent_pkt, bytes(block * channels * 2))
            self.assertLess(time.monotonic() - t0, 0.8)
        finally:
            stream.close()


class AuditFixesRegressionTests(unittest.IsolatedAsyncioTestCase):
    async def _asgi_request(self, method: str, path: str, body: bytes = b"", headers: dict | None = None):
        hdrs = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in (headers or {}).items()]
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": path.split("?", 1)[0],
            "query_string": (path.split("?", 1)[1] if "?" in path else "").encode("latin-1"),
            "headers": hdrs,
            "server": (HOST, PORT),
            "client": ("127.0.0.1", 54399),
        }
        sent = False
        status_code = 0
        chunks = []

        async def receive():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return {"type": "http.disconnect"}

        async def send(msg):
            nonlocal status_code
            if msg["type"] == "http.response.start":
                status_code = msg["status"]
            elif msg["type"] == "http.response.body":
                chunks.append(msg.get("body", b""))

        await fastapi_app(scope, receive, send)
        return status_code, b"".join(chunks)

    @staticmethod
    def _make_speech_modulated_pcm(seconds: float = 4.5, rate: int = 16000) -> bytes:
        # 4.5 Hz syllabic amplitude modulation in 300-2200 Hz vocal band triggers speech_mod_ratio >= 0.30
        n = int(rate * seconds)
        t = np.arange(n, dtype=np.float32) / rate
        carrier = (
            0.5 * np.sin(2.0 * np.pi * 480.0 * t)
            + 0.35 * np.sin(2.0 * np.pi * 1050.0 * t)
            + 0.25 * np.sin(2.0 * np.pi * 1750.0 * t)
        )
        envelope = 0.5 + 0.5 * np.sin(2.0 * np.pi * 4.5 * t)
        sig = np.clip(carrier * envelope * 20000.0, -32767, 32767).astype("<i2")
        return sig.tobytes()

    async def test_privacy_mode_blocks_manual_force_and_retroactive_file_cloud_calls(self):
        speech_pcm = self._make_speech_modulated_pcm(5.0, rate=16000)
        speech_samples = np.frombuffer(speech_pcm, dtype="<i2").astype(np.float32)

        with patch.dict(os.environ, {"HEARSHAPE_MODE": "audio_only", "HEARSHAPE_PRIVACY": "1"}, clear=True):
            rec = Recognition(None, None, LocalCatalog(None, threading.Event(), cache_path=None))
            rec.lookup_shazam = AsyncMock(return_value=song("Leaked", "Artist", "Shazam"))
            rec._run_fallbacks = AsyncMock(return_value=song("Leaked Fallback", "Artist", "AudD"))

            # 1. Forced manual Identify Now (force=True) MUST still respect Privacy Mode on speech!
            out_manual = await rec.recognize_window(
                speech_pcm, 16000, 1, meta={"segment_id": 1, "boundary": True}, force=True
            )
            self.assertEqual(out_manual.reason, "privacy_speech_skip")
            self.assertEqual(rec.lookup_shazam.await_count, 0)
            self.assertEqual(rec._run_fallbacks.await_count, 0)

            # 2. Forced manual with external speech flag MUST block even on musical PCM!
            music_pcm = make_musical_pcm([220, 330, 440], 4.0, rate=16000, seed=41)
            out_flag = await rec.recognize_window(
                music_pcm, 16000, 1, meta={"segment_id": 2, "boundary": True}, force=True, privacy_speech_present=True
            )
            self.assertEqual(out_flag.reason, "privacy_speech_skip")
            self.assertEqual(rec.lookup_shazam.await_count, 0)

            # 3. recognize_file (used by 'Последние 15с' and file uploads) MUST block cloud on speech!
            res_file = await rec.recognize_file(speech_samples, 16000)
            self.assertIsNone(res_file)
            self.assertEqual(rec.last_file_block_reason, "privacy_speech_skip")
            self.assertEqual(rec.lookup_shazam.await_count, 0)
            self.assertEqual(rec._run_fallbacks.await_count, 0)

    def test_continuous_pcm_ring_buffer_has_zero_window_boundary_duplication(self):
        from capture import read_windows

        rate = 8000
        channels = 1
        block = rate // 10  # 100 ms blocks (800 samples)
        total_blocks = 65   # 6.5 seconds -> spans multiple 2s window steps!
        # Unique monotonic sample ramp so ANY repeated 0.5s segment would immediately fail exact equality!
        ramp = ((np.arange(total_blocks * block, dtype=np.int32) % 24000) + 4000).astype("<i2")
        expected_bytes = ramp.tobytes()

        class RampStream:
            def __init__(self):
                self.pos = 0

            def read(self, n):
                end = self.pos + n
                if end > len(ramp):
                    stop.set()
                    return bytes(n * 2)
                chunk = ramp[self.pos:end].tobytes()
                self.pos = end
                return chunk

        stop = threading.Event()
        ring = RollingAudioBuffer(max_seconds=15.0)
        windows_seen = []
        read_windows(
            RampStream(),
            stop,
            lambda _s: None,
            lambda *args: windows_seen.append(args),
            block,
            rate,
            channels,
            on_pcm=ring.append_pcm,
        )
        self.assertGreaterEqual(len(windows_seen), 2)
        recent = ring.get_recent(10.0)
        self.assertIsNotNone(recent)
        raw_out, out_rate, out_ch = recent
        self.assertEqual((out_rate, out_ch), (rate, channels))
        self.assertEqual(raw_out, expected_bytes)

    async def test_retroactive_and_file_lookup_do_not_overwrite_current_live_track(self):
        same_origin = {"Host": f"{HOST}:{PORT}", "Origin": f"http://{HOST}:{PORT}"}
        live_track = song("Currently Playing", "Live Artist", "Shazam")
        live_track["time"] = "12:00:00"

        ring = RollingAudioBuffer()
        ring.append_pcm(make_musical_pcm([220, 330, 440], 4.0, rate=16000), 16000, 1)
        catalog = LocalCatalog(None, threading.Event(), cache_path=None)
        fake_rec = Recognition(None, None, catalog)
        fake_rec.recognize_file = AsyncMock(return_value=song("Past Song", "Past Artist", "Shazam"))

        fastapi_app.state.current = dict(live_track)
        fastapi_app.state.last_lookup = None
        fastapi_app.state.history = [dict(live_track)]
        fastapi_app.state.clients = set()
        fastapi_app.state.status = "Listening"
        fastapi_app.state.playback_state = "playing"
        fastapi_app.state.notice = ""
        fastapi_app.state.privacy_mode = False
        fastapi_app.state.ring_buffer = ring
        fastapi_app.state.recognizer = fake_rec
        fastapi_app.state.scene_graph = AudioSceneGraph()
        fastapi_app.state.classifier = None
        fastapi_app.state.origin_watcher = None

        # Retroactive lookup returns match in lookup card & history without touching state.current!
        st, raw = await self._asgi_request("POST", "/api/retroactive", json.dumps({"seconds": 15}).encode(), {**same_origin, "Content-Type": "application/json"})
        self.assertEqual(st, 200)
        body = json.loads(raw)
        self.assertEqual(body["match"]["title"], "Past Song")
        self.assertEqual(fastapi_app.state.current["title"], "Currently Playing")
        self.assertEqual(fastapi_app.state.last_lookup["title"], "Past Song")
        self.assertEqual(fastapi_app.state.history[0]["title"], "Past Song")

        # File upload also preserves state.current!
        fake_rec.recognize_file = AsyncMock(return_value=song("File Song", "File Artist", "Shazam"))
        wav = pcm_to_wav_bytes(make_musical_pcm([260, 390], 2.5, rate=16000), rate=16000)
        st_f, raw_f = await self._asgi_request("POST", "/api/recognize-file", wav, {**same_origin, "X-Filename": "clip.wav"})
        self.assertEqual(st_f, 200)
        self.assertEqual(json.loads(raw_f)["match"]["title"], "File Song")
        self.assertEqual(fastapi_app.state.current["title"], "Currently Playing")
        self.assertEqual(fastapi_app.state.last_lookup["title"], "File Song")
        self.assertEqual(fastapi_app.state.history[0]["title"], "File Song")

    async def test_corrupted_wav_returns_400_and_upload_formats_match_runtime(self):
        same_origin = {"Host": f"{HOST}:{PORT}", "Origin": f"http://{HOST}:{PORT}"}
        base_hdr = {"Host": f"{HOST}:{PORT}"}
        catalog = LocalCatalog(None, threading.Event(), cache_path=None)
        fastapi_app.state.recognizer = Recognition(None, None, catalog)
        fastapi_app.state.privacy_mode = False

        # Corrupted WAV MUST return HTTP 400 (not HTTP 500)
        corrupted_wav = b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00BROKEN"
        st, raw = await self._asgi_request("POST", "/api/recognize-file", corrupted_wav, {**same_origin, "X-Filename": "broken.wav"})
        self.assertEqual(st, 400)
        self.assertIn("WAV", json.loads(raw)["message"])

        # MP3 without ffmpeg/PyAV/MediaFoundation returns 400 with clear decoder message
        with patch("local_catalog.shutil.which", return_value=None), \
             patch("local_catalog.importlib.util.find_spec", return_value=None), \
             patch("local_catalog.is_media_foundation_available", return_value=False):
            st_mp3, raw_mp3 = await self._asgi_request("POST", "/api/recognize-file", b"ID3fake-mp3-data", {**same_origin, "X-Filename": "track.mp3"})
            self.assertEqual(st_mp3, 400)
            self.assertIn("ffmpeg", json.loads(raw_mp3)["message"])

            st_fmt, raw_fmt = await self._asgi_request("GET", "/api/upload-formats", headers=base_hdr)
            self.assertEqual(st_fmt, 200)
            fmt = json.loads(raw_fmt)
            self.assertEqual(fmt["extensions"], [".wav"])
            self.assertFalse(fmt["extra_decoders"])

        # On Windows with built-in Media Foundation, MP3/M4A/FLAC are available natively and corrupt MP3 still returns 400
        if os.name == "nt":
            st_mf, raw_mf = await self._asgi_request("GET", "/api/upload-formats", headers=base_hdr)
            self.assertEqual(st_mf, 200)
            mf_fmt = json.loads(raw_mf)
            self.assertTrue(mf_fmt["extra_decoders"])
            self.assertIn(".mp3", mf_fmt["extensions"])
            self.assertIn("media_foundation", mf_fmt["decoders"])
            st_bad_mp3, _ = await self._asgi_request("POST", "/api/recognize-file", b"ID3fake-mp3-data", {**same_origin, "X-Filename": "track.mp3"})
            self.assertEqual(st_bad_mp3, 400)

    async def test_ui_localization_task_settings_a11y_and_identify_feedback(self):
        base_hdr = {"Host": f"{HOST}:{PORT}"}
        same_origin = {"Host": f"{HOST}:{PORT}", "Origin": f"http://{HOST}:{PORT}"}
        fastapi_app.state.request_immediate_scan = lambda: False
        fastapi_app.state.recognizer = Recognition(None, None, LocalCatalog(None, threading.Event(), cache_path=None))

        st_id, raw_id = await self._asgi_request("POST", "/api/identify-now", headers=same_origin)
        self.assertEqual(st_id, 200)
        self.assertEqual(json.loads(raw_id), {"queued": False, "reason": "no_audio"})

        st, raw = await self._asgi_request("GET", "/", headers=base_hdr)
        self.assertEqual(st, 200)
        html = raw.decode("utf-8")
        # Unified Russian interface labels
        self.assertNotIn(">Identify Now<", html)
        self.assertNotIn(">Live Audio Scene<", html)
        self.assertIn(">Распознать<", html)
        self.assertIn(">Копировать<", html)
        self.assertIn(">Звуковая сцена<", html)
        # Task-separated navigation & settings
        self.assertIn('id="tabOverlay"', html)
        self.assertIn('id="settingsTabAudio"', html)
        self.assertIn('id="settingsTabDiag"', html)
        self.assertIn('id="orbVisualControls"', html)
        self.assertIn('id="overlayControls"', html)
        self.assertIn('id="lookupResultCard"', html)
        self.assertIn('id="actionFeedback"', html)
        # Accessible disclosure buttons, reduced motion, and per-effect badges
        self.assertIn("sound-toggle", html)
        self.assertIn("prefers-reduced-motion: reduce", html)
        self.assertIn("Подтверждено", html)
        self.assertIn("Нужно сравнение", html)

    async def test_ux_audit_round2_credentials_manual_scan_and_ui_contracts(self):
        base_hdr = {"Host": f"{HOST}:{PORT}"}
        same_origin = {"Host": f"{HOST}:{PORT}", "Origin": f"http://{HOST}:{PORT}"}
        rec = Recognition(None, None, LocalCatalog(None, threading.Event(), cache_path=None))
        fastapi_app.state.recognizer = rec
        fastapi_app.state.mode = "auto"
        fastapi_app.state.device = "default"
        fastapi_app.state.clients = set()
        fastapi_app.state.request_immediate_scan = lambda: 7
        fastapi_app.state.manual_scan = {"id": 7, "status": "confirmed_same", "track": "Song — Artist"}

        # 1. /api/identify-now returns scan_id when queued
        st_id, raw_id = await self._asgi_request("POST", "/api/identify-now", headers=same_origin)
        self.assertEqual(st_id, 200)
        self.assertEqual(json.loads(raw_id), {"queued": True, "reason": "queued", "scan_id": 7})

        # 2. Backup credentials status: set, verify configured without leaking secrets, then clear with ""
        class FakeProxyClient:
            def __init__(self):
                self.proxies = []

            def set_proxies(self, raw):
                self.proxies = [p.strip() for p in str(raw or "").split(",") if p.strip()]

        rec.shazam = SimpleNamespace(http_client=FakeProxyClient())
        self.assertEqual(
            rec.credentials_status(),
            {
                "audd": False,
                "acoustid": False,
                "acrcloud": False,
                "acr_host": "",
                "audiotag": False,
                "proxies": False,
                "proxy_count": 0,
            },
        )
        st_set, raw_set = await self._asgi_request(
            "POST",
            "/api/config",
            body=json.dumps({
                "credentials": {
                    "audd_token": "secret-token-123",
                    "shazam_proxies": "http://127.0.0.1:8888,http://127.0.0.1:8889",
                }
            }).encode("utf-8"),
            headers={**same_origin, "Content-Type": "application/json"},
        )
        self.assertEqual(st_set, 200)
        cfg_set = json.loads(raw_set)
        self.assertNotIn("secret-token-123", raw_set.decode("utf-8"))
        self.assertTrue(cfg_set["credentials_status"]["audd"])
        self.assertTrue(cfg_set["credentials_status"]["proxies"])
        self.assertEqual(cfg_set["credentials_status"]["proxy_count"], 2)
        self.assertFalse(cfg_set["credentials_status"]["acrcloud"])
        self.assertIn("active_device", cfg_set)

        st_clr, raw_clr = await self._asgi_request(
            "POST",
            "/api/config",
            body=json.dumps({"credentials": {"audd_token": "", "shazam_proxies": ""}}).encode("utf-8"),
            headers={**same_origin, "Content-Type": "application/json"},
        )
        self.assertEqual(st_clr, 200)
        cfg_clr = json.loads(raw_clr)
        self.assertFalse(cfg_clr["credentials_status"]["audd"])
        self.assertFalse(cfg_clr["credentials_status"]["proxies"])
        self.assertEqual(cfg_clr["credentials_status"]["proxy_count"], 0)

        # 3. UI HTML & static module contracts (hidden override, numeric inputs, search, backup cards, editor bar)
        st_html, raw_html = await self._asgi_request("GET", "/", headers=base_hdr)
        self.assertEqual(st_html, 200)
        html = raw_html.decode("utf-8")
        self.assertIn("[hidden] { display: none !important; }", html)
        for dom_id in (
            'id="sensitivityNum"',
            'id="historySearch"',
            'id="backupEnginesList"',
            'id="activeDeviceNote"',
            'id="orbStyleBadge"',
            'id="healthToggleBtn"',
        ):
            self.assertIn(dom_id, html)

        overlay_html = (ROOT / "static" / "overlay.html").read_text(encoding="utf-8")
        # Widget "Уменьшить" button removed; compact collapsible draggable editor + text layout controls present
        self.assertNotIn('id="widget-compact"', overlay_html)
        self.assertNotIn('data-cmd="toggle_compact"', overlay_html)
        for ed_attr in (
            'data-editor-collapse',
            'data-editor-drag',
            'data-editor-tab="text"',
            'data-editor-num="x"',
            'data-editor-num="y"',
            'data-editor-num="w"',
            'data-editor-num="h"',
            'data-editor-num="scale"',
            'data-editor-num="safe"',
            'data-editor-num="textScale"',
            'data-editor-num="titleScale"',
            'data-editor-align="center"',
            'data-editor-valign="end"',
            'data-editor-text-select="textWrap"',
            'data-editor-text-select="trackLayout"',
        ):
            self.assertIn(ed_attr, overlay_html)

        overlay_layout_js = (ROOT / "static" / "overlay-layout.js").read_text(encoding="utf-8")
        self.assertIn("HearShapeObsModes", overlay_layout_js)
        self.assertIn("HearShapeObsQuickModes", overlay_layout_js)
        self.assertIn("item-resize-handle", overlay_layout_js)

        visual_controls_js = (ROOT / "static" / "visual-controls.js").read_text(encoding="utf-8")
        self.assertIn("hearshape-edit", visual_controls_js)
        self.assertIn("Второй стиль", visual_controls_js)
        self.assertIn("HearShapeObsModes", visual_controls_js)
        self.assertIn("LIVE_REASON_TEXT", visual_controls_js)
        self.assertIn("Отменить удаление", visual_controls_js)

    async def test_obs_draft_clipboard_fallback_unified_typography_and_scaled_preview(self):
        base_hdr = {"Host": f"{HOST}:{PORT}"}
        st_html, raw_html = await self._asgi_request("GET", "/", headers=base_hdr)
        self.assertEqual(st_html, 200)
        html = raw_html.decode("utf-8")
        # Shared honest clipboard helper with selectable fallback (no blind "Скопировано!")
        self.assertIn("async function copyTextWithFeedback", html)
        self.assertIn('id="copyFallbackBar"', html)
        self.assertIn('id="copyFallbackInput"', html)
        self.assertNotIn("navigator.clipboard?.writeText(", html)
        self.assertIn(".obs-draft-bar", html)
        self.assertIn(".motion-summary-badge", html)
        self.assertIn(".visual-preview.zoom-100", html)

        root = ROOT / "static"
        vc = (root / "visual-controls.js").read_text(encoding="utf-8")
        for needle in (
            "stageObsDraft",
            "applyObsDraft",
            "discardObsDraft",
            "Применить в OBS",
            "Отменить",
            "hearshape-preview-theme",
            "hearshape-preview-scale",
            "togglePreviewZoom",
            "Масштаб: Вписать",
            "renderMotionSummary",
            "['nowrap', 'Обрезать']",
            "['wrap', 'Переносить']",
            "['marquee', 'Прокручивать']",
        ):
            self.assertIn(needle, vc)
        # Ensure duplicate broken marquee checkbox and destructive mode/appearance overwrites are gone
        self.assertNotIn("['marquee', 'Прокрутка длинного названия']", vc)
        self.assertNotIn("if (value === 'album') this.config.overlay.showCover = true;", vc)
        self.assertNotIn("this.config.overlay.style = 'inherit';", vc)

        ov_js = (root / "overlay.js").read_text(encoding="utf-8")
        self.assertIn("hearshape-preview-theme", ov_js)
        self.assertIn("hearshape-preview-scale", ov_js)

        ov_css = (root / "overlay.css").read_text(encoding="utf-8")
        self.assertIn('body[data-preview="true"] #editor-bar button[data-editor-tab="text"]', ov_css)
        self.assertIn("--editor-ui-scale", ov_css)

    async def test_listening_pause_local_only_mode_and_history_export_persistence(self):
        base_hdr = {"Host": f"{HOST}:{PORT}"}
        same_origin = {"Host": f"{HOST}:{PORT}", "Origin": f"http://{HOST}:{PORT}"}
        catalog = LocalCatalog(None, threading.Event(), cache_path=None)
        rec = Recognition(None, None, catalog)
        rec.lookup_shazam = AsyncMock(return_value=song("Cloud Track", "Cloud Artist", "Shazam"))
        rec._run_fallbacks = AsyncMock(return_value=song("Fallback Track", "Artist", "AudD"))

        with tempfile.TemporaryDirectory() as tmp:
            fastapi_app.state.recognizer = rec
            fastapi_app.state.catalog = catalog
            fastapi_app.state.clients = set()
            fastapi_app.state.scene_graph = AudioSceneGraph()
            fastapi_app.state.origin_watcher = None
            fastapi_app.state.privacy_mode = False
            fastapi_app.state.offline_mode = False
            fastapi_app.state.listening_paused = False
            fastapi_app.state.set_listening_paused = None
            fastapi_app.state.persist_history = False
            fastapi_app.state.history_prefs_path = Path(tmp) / "history_prefs.json"
            fastapi_app.state.history_archive_path = Path(tmp) / "history_archive.json"
            fastapi_app.state.history = [
                {
                    "time": "12:34:56",
                    "artist": "M83",
                    "title": "Midnight City",
                    "album": "Hurry Up",
                    "source": "Shazam",
                    "origin": {"app": "Firefox", "domain": "youtube.com"},
                },
            ]

            # 1. Pause & resume listening via /api/listening
            st_p, raw_p = await self._asgi_request(
                "POST", "/api/listening",
                json.dumps({"paused": True}).encode(),
                {**same_origin, "Content-Type": "application/json"},
            )
            self.assertEqual(st_p, 200)
            self.assertTrue(json.loads(raw_p)["listening_paused"])
            self.assertEqual(fastapi_app.state.status, "Paused")

            st_r, raw_r = await self._asgi_request(
                "POST", "/api/listening",
                json.dumps({"paused": False}).encode(),
                {**same_origin, "Content-Type": "application/json"},
            )
            self.assertEqual(st_r, 200)
            self.assertFalse(json.loads(raw_r)["listening_paused"])

            st_bad, _ = await self._asgi_request(
                "POST", "/api/listening",
                json.dumps({}).encode(),
                {**same_origin, "Content-Type": "application/json"},
            )
            self.assertEqual(st_bad, 400)

            # 2. Local-only mode (offline_mode) via /api/config blocks cloud lookups separately from Privacy Mode
            st_off, raw_off = await self._asgi_request(
                "POST", "/api/config",
                json.dumps({"offline_mode": True, "persist_history": True}).encode(),
                {**same_origin, "Content-Type": "application/json"},
            )
            self.assertEqual(st_off, 200)
            cfg_off = json.loads(raw_off)
            self.assertTrue(cfg_off["offline_mode"])
            self.assertTrue(cfg_off["persist_history"])
            self.assertTrue(rec.offline)
            self.assertFalse(fastapi_app.state.privacy_mode)

            music_pcm = make_musical_pcm([220, 330, 440, 550], 4.0, rate=16000, seed=19)
            out_off = await rec.recognize_window(music_pcm, 16000, 1, meta={"segment_id": 1, "boundary": True})
            self.assertEqual(out_off.action, "searching")
            self.assertEqual(rec.lookup_shazam.await_count, 0)
            self.assertEqual(rec._run_fallbacks.await_count, 0)

            # 3. History archive persisted when persist_history=True
            self.assertTrue(fastapi_app.state.history_prefs_path.exists())
            self.assertTrue(fastapi_app.state.history_archive_path.exists())
            saved_rows = json.loads(fastapi_app.state.history_archive_path.read_text(encoding="utf-8"))
            self.assertEqual(len(saved_rows), 1)
            self.assertEqual(saved_rows[0]["title"], "Midnight City")

            # 4. CSV export includes UTF-8 BOM + Russian columns + respects Privacy Mode redaction
            st_csv, raw_csv = await self._asgi_request("GET", "/api/history/export.csv", headers=base_hdr)
            self.assertEqual(st_csv, 200)
            csv_text = raw_csv.decode("utf-8-sig")
            self.assertTrue(raw_csv.startswith(b"\xef\xbb\xbf"))
            self.assertIn("Время,Исполнитель,Название", csv_text)
            self.assertIn("Midnight City", csv_text)
            self.assertIn("youtube.com", csv_text)

            fastapi_app.state.privacy_mode = True
            st_csv2, raw_csv2 = await self._asgi_request("GET", "/api/history/export.csv", headers=base_hdr)
            self.assertEqual(st_csv2, 200)
            self.assertNotIn("youtube.com", raw_csv2.decode("utf-8-sig"))
            fastapi_app.state.privacy_mode = False

            # Clearing the session leaves the saved archive alone
            st_clr, _ = await self._asgi_request("POST", "/api/history/clear", headers=same_origin)
            self.assertEqual(st_clr, 200)
            self.assertEqual(fastapi_app.state.history, [])
            kept = json.loads(fastapi_app.state.history_archive_path.read_text(encoding="utf-8"))
            self.assertEqual([row["title"] for row in kept], ["Midnight City"])

    async def test_split_sound_memory_list_vs_visual_and_session_vs_always(self):
        same_origin = {"Host": f"{HOST}:{PORT}", "Origin": f"http://{HOST}:{PORT}"}
        with tempfile.TemporaryDirectory() as tmp:
            mem_path = Path(tmp) / "sound_memory.json"
            mem = SoundMemory(mem_path)
            graph = AudioSceneGraph(memory=mem)
            rain_det = SoundDetection("rain", "Дождь", "Rain", "nature", "rain", 0.85, "dsp")
            amb_det = SoundDetection("ambient", "Ambient", "Ambient", "ambient", "ambient", 0.78, "dsp")
            frame = ClassificationFrame([rain_det, amb_det], "Acoustic DSP", 8.0, 2000.0, [0.3] * 16, {})
            for i in range(3):
                graph.observe_audio(frame, None, now=10.0 + i * 0.5)

            fastapi_app.state.scene_graph = graph
            fastapi_app.state.clients = set()

            # Hide rain from list ONLY (always) -> removed from Scene UI list, but Sphere water cue stays active!
            st1, raw1 = await self._asgi_request(
                "POST", "/api/scene/correct",
                json.dumps({"action": "mute_group", "group_id": "rain", "muted": True, "scope": "list", "duration": "always"}).encode(),
                {**same_origin, "Content-Type": "application/json"},
            )
            self.assertEqual(st1, 200)
            mem_info = json.loads(raw1)["memory"]
            self.assertIn("rain", mem_info["hidden_always"])
            self.assertNotIn("rain", mem_info["visual_muted_always"])
            rain_layer = next(item for item in mem_info["layers"] if item["id"] == "rain")
            self.assertEqual(rain_layer["list_hidden"], "always")
            self.assertIsNone(rain_layer["visual_muted"])
            snap1 = graph.snapshot(current_song=None, playback_state="playing", origin_sources=None, now=12.0)
            self.assertFalse(any(a["id"] == "rain" for a in snap1["accompanying"]))
            self.assertGreater(graph.visual_cues(12.0)["water"], 0.4)

            # Mute ambient in Sphere ONLY (session) -> still visible in Scene UI list with visual_muted=True, not persisted to disk!
            st2, raw2 = await self._asgi_request(
                "POST", "/api/scene/correct",
                json.dumps({"action": "mute_group", "group_id": "ambient", "muted": True, "scope": "visual", "duration": "session"}).encode(),
                {**same_origin, "Content-Type": "application/json"},
            )
            self.assertEqual(st2, 200)
            snap2 = graph.snapshot(current_song=None, playback_state="playing", origin_sources=None, now=12.5)
            amb_rows = [a for a in snap2["accompanying"] if a["id"] == "ambient"]
            self.assertEqual(len(amb_rows), 1)
            self.assertTrue(amb_rows[0]["visual_muted"])
            self.assertTrue(mem.is_visual_muted("ambient"))

            # Disk persistence: always-scoped rain survives reload; session-scoped ambient does not!
            reloaded = SoundMemory(mem_path)
            self.assertTrue(reloaded.is_hidden_in_list("rain"))
            self.assertFalse(reloaded.is_visual_muted("rain"))
            self.assertFalse(reloaded.is_visual_muted("ambient"))

            # Per-layer restore_group brings back rain without restoring ambient
            st3, raw3 = await self._asgi_request(
                "POST", "/api/scene/correct",
                json.dumps({"action": "restore_group", "group_id": "rain", "scope": "both"}).encode(),
                {**same_origin, "Content-Type": "application/json"},
            )
            self.assertEqual(st3, 200)
            self.assertFalse(mem.is_hidden_in_list("rain"))
            self.assertTrue(mem.is_visual_muted("ambient"))

    async def test_recognize_melody_endpoint_and_new_ui_studio_effect_lab_contracts(self):
        from test_melody_matcher import _synth_melody, SONG_A

        base_hdr = {"Host": f"{HOST}:{PORT}"}
        same_origin = {"Host": f"{HOST}:{PORT}", "Origin": f"http://{HOST}:{PORT}"}

        # Index a synthesized melody into LocalCatalog and query with a transposed piano cover WAV
        catalog = LocalCatalog(None, threading.Event(), cache_path=None)
        orig = _synth_melody(SONG_A, rate=16000, timbre="synth")
        catalog.learn({"title": "Starlight Theme", "artist": "Synth Composer"}, orig, 16000)

        cover = _synth_melody(SONG_A, rate=16000, transpose=4, tempo_mult=1.06, timbre="piano")
        cover_wav = pcm_to_wav_bytes(np.clip(cover, -32767, 32767).astype("<i2").tobytes(), rate=16000)

        fastapi_app.state.catalog = catalog
        fastapi_app.state.recognizer = Recognition(None, None, catalog)
        fastapi_app.state.current = {"title": "Live Track", "artist": "Live Band", "source": "Shazam"}
        fastapi_app.state.last_lookup = None
        fastapi_app.state.history = []
        fastapi_app.state.clients = set()
        fastapi_app.state.scene_graph = AudioSceneGraph()
        fastapi_app.state.origin_watcher = None
        fastapi_app.state.persist_history = False

        st_mel, raw_mel = await self._asgi_request(
            "POST", "/api/recognize-melody",
            body=cover_wav,
            headers={**same_origin, "X-Filename": "piano_cover.wav", "Content-Type": "audio/wav"},
        )
        self.assertEqual(st_mel, 200)
        mel_data = json.loads(raw_mel)
        self.assertEqual(mel_data["match_kind"], "composition_unknown_version")
        self.assertEqual(mel_data["match_label"], "Вероятно, эта композиция")
        self.assertEqual(mel_data["match"]["title"], "Starlight Theme")
        # Live current track is NOT overwritten; lookup card gets the melody match
        self.assertEqual(fastapi_app.state.current["title"], "Live Track")
        self.assertEqual(fastapi_app.state.last_lookup["match_kind"], "composition_unknown_version")

        # Buffer slice melody search via JSON body
        ring = RollingAudioBuffer()
        ring.push(np.clip(cover, -32767, 32767).astype("<i2").tobytes(), 16000, 1, step_seconds=len(cover) / 16000)
        fastapi_app.state.ring_buffer = ring
        st_buf, raw_buf = await self._asgi_request(
            "POST", "/api/recognize-melody",
            body=json.dumps({"start_sec": 0, "end_sec": 8}).encode(),
            headers={**same_origin, "Content-Type": "application/json"},
        )
        self.assertEqual(st_buf, 200)
        self.assertEqual(json.loads(raw_buf)["match_kind"], "composition_unknown_version")

        # Verify UI HTML & JS contracts for Pause, Local-only, Effect Lab, Studio, Suppressed layers, History export
        st_html, raw_html = await self._asgi_request("GET", "/", headers=base_hdr)
        self.assertEqual(st_html, 200)
        html = raw_html.decode("utf-8")
        for needle in (
            'id="pauseListeningBtn"',
            'id="offlineModeCheck"',
            'id="persistHistoryCheck"',
            'id="melodySearchBtn"',
            'id="melodyDrawer"',
            'id="suppressedLayersBar"',
            'id="copyHistoryBtn"',
            'id="exportHistoryCsvBtn"',
            '/static/visual-effect-lab.js',
            '.obs-studio-workspace',
            '.effect-lab-card',
            '.settings-search-box',
        ):
            self.assertIn(needle, html)

        root = ROOT / "static"
        lab_js = (root / "visual-effect-lab.js").read_text(encoding="utf-8")
        for needle in (
            "Бочка", "Бас", "Гитара", "Глитч", "Дроп", "Плотный микс",
            "До / После", "Соло слоя", "Перемешать", "Звук теста", "вспышки",
        ):
            self.assertIn(needle, lab_js)

        vc_js = (root / "visual-controls.js").read_text(encoding="utf-8")
        for needle in (
            "async applyObsDraft",
            "Повторить",
            "Скопировать ссылку этой темы",
            "allowMelodyInObs",
            "OBS · черновик",
            "OBS · активная",
            "studio=1",
            "hearshape-studio-cmd",
            "hearshape-studio-state",
        ):
            self.assertIn(needle, vc_js)

        ov_html = (root / "overlay.html").read_text(encoding="utf-8")
        for needle in (
            'data-editor-action="undo"',
            'data-editor-action="redo"',
            'data-editor-action="toggle-lock"',
            'data-editor-align-item="left"',
        ):
            self.assertIn(needle, ov_html)

        ov_js = (root / "overlay.js").read_text(encoding="utf-8")
        self.assertIn("themeParam", ov_js)
        self.assertIn("hearshape-studio-cmd", ov_js)

    async def test_every_static_asset_referenced_in_index_and_overlay_returns_200(self):
        """Regression for 404 on visual-effect-lab.js: EVERY /static/... script & stylesheet MUST serve HTTP 200!"""
        import re as _re

        base_hdr = {"Host": f"{HOST}:{PORT}"}
        st_idx, raw_idx = await self._asgi_request("GET", "/", headers=base_hdr)
        self.assertEqual(st_idx, 200)
        st_ov, raw_ov = await self._asgi_request("GET", "/overlay?preview=1", headers=base_hdr)
        self.assertEqual(st_ov, 200)

        refs = set(_re.findall(r'(?:src|href)="(/static/[^"?#]+)"', raw_idx.decode("utf-8") + raw_ov.decode("utf-8")))
        self.assertIn("/static/visual-effect-lab.js", refs)
        self.assertIn("/static/visual-controls.js", refs)
        self.assertIn("/static/orb-particles.js", refs)
        for asset_url in sorted(refs):
            st_a, raw_a = await self._asgi_request("GET", asset_url, headers=base_hdr)
            self.assertEqual(st_a, 200, f"Static asset {asset_url} returned HTTP {st_a} instead of 200!")
            self.assertGreater(len(raw_a), 100, f"Static asset {asset_url} was unexpectedly empty")

    async def test_hybrid_online_cover_recognition_acrcloud_humming_preview_chroma_and_dsp_rescue(self):
        from audio_rescue import normalize_eq_spectrum, pitch_shift_semitones, select_best_music_window
        from enrichment import MetadataEnricher, parse_cover_relation
        from online_melody import clean_context_query, recognize_hybrid_melody
        from test_melody_matcher import SONG_A, SONG_B, _synth_melody

        # 1. Cover title parsing & noisy YouTube tab cleanup
        rel = parse_cover_relation("Numb (Piano Cover)", "PianistX")
        self.assertTrue(rel["is_cover_version"])
        self.assertEqual(rel["base_title"], "Numb")
        self.assertEqual(rel["version_tag"], "Piano Cover")
        self.assertEqual(clean_context_query("Linkin Park - Numb (Piano Cover) - YouTube — Mozilla Firefox"), "Linkin Park - Numb")

        # 2. Pure-NumPy pitch shift (preserves duration!), EQ balancing, and salient chorus window selection
        rate = 16000
        t = np.arange(int(rate * 3.0), dtype=np.float32) / rate
        tone = (14000.0 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
        shifted = pitch_shift_semitones(tone, rate, 2.0)
        self.assertAlmostEqual(len(shifted), len(tone), delta=512)
        spec_sh = np.abs(np.fft.rfft(shifted[rate // 2 : rate // 2 + 4096] * np.hanning(4096)))
        peak_hz = float(np.fft.rfftfreq(4096, 1.0 / rate)[int(np.argmax(spec_sh))])
        expected_hz = 440.0 * (2.0 ** (2.0 / 12.0))
        self.assertAlmostEqual(peak_hz, expected_hz, delta=18.0)

        eqed = normalize_eq_spectrum(tone, rate)
        self.assertEqual(len(eqed), len(tone))
        self.assertGreater(float(np.max(np.abs(eqed))), 100.0)

        # Silent 6s intro followed by loud 6s chorus -> salient window picks the chorus, NOT silence!
        silent_intro = np.zeros(int(rate * 6.0), dtype=np.float32)
        chorus = _synth_melody(SONG_A[:10], rate=rate, timbre="synth")
        clip_with_intro = np.concatenate([silent_intro, chorus])
        best_wins = select_best_music_window(clip_with_intro, rate, target_seconds=5.0, max_candidates=1)
        self.assertTrue(best_wins)
        self.assertGreaterEqual(best_wins[0][0], int(rate * 4.5))

        # 3. ACRCloud Cover / Humming response parsing (metadata.humming)
        rec = Recognition(None, None, LocalCatalog(None, threading.Event(), cache_path=None))
        rec.acr_host = "identify-eu-west-1.acrcloud.com"
        rec.acr_key = "k"
        rec.acr_secret = "s"
        rec.post_audio = AsyncMock(return_value={
            "status": {"code": 0, "msg": "Success"},
            "metadata": {
                "humming": [
                    {"title": "Bohemian Rhapsody", "artists": [{"name": "Queen"}], "album": {"name": "A Night at the Opera"}, "score": "0.89"},
                    {"title": "Another Song", "artists": [{"name": "Other"}], "score": "0.52"},
                ],
            },
        })
        acr_match = await rec.recognize_acrcloud(b"wav", include_humming=True)
        self.assertIsNotNone(acr_match)
        self.assertEqual(acr_match["title"], "Bohemian Rhapsody")
        self.assertEqual(acr_match["artist"], "Queen")
        self.assertEqual(acr_match["match_kind"], "composition_unknown_version")
        self.assertEqual(len(acr_match["candidates"]), 2)

        # 4. AudD recognizeWithOffset (humming/cover) parsing
        rec.audd_token = "tok"
        rec.post_audio = AsyncMock(return_value={
            "status": "success",
            "result": {"title": "Viva La Vida", "artist": "Coldplay", "album": "Viva La Vida"},
        })
        audd_hum = await rec.recognize_audd_humming(b"wav")
        self.assertIsNotNone(audd_hum)
        self.assertEqual(audd_hum["title"], "Viva La Vida")
        self.assertEqual(audd_hum["match_kind"], "composition_unknown_version")

        # 5. FREE Online Studio-Preview Melody Matching (downloads mocked studio previews & matches transposed piano cover!)
        studio_a = _synth_melody(SONG_A, rate=16000, timbre="synth")
        studio_b = _synth_melody(SONG_B, rate=16000, timbre="synth")
        wav_a = pcm_to_wav_bytes(np.clip(studio_a, -32767, 32767).astype("<i2").tobytes(), rate=16000)
        wav_b = pcm_to_wav_bytes(np.clip(studio_b, -32767, 32767).astype("<i2").tobytes(), rate=16000)
        cover_a = _synth_melody(SONG_A, rate=16000, transpose=5, tempo_mult=1.08, timbre="piano")

        preview_bytes_by_url = {
            "https://cdns-preview-a.dzcdn.net/stream/track_a.wav": wav_a,
            "https://cdns-preview-b.dzcdn.net/stream/track_b.wav": wav_b,
        }

        class FakeStreamResp:
            def __init__(self, payload: bytes):
                self.status = 200
                self._payload = payload
                self.content = self

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def iter_chunked(self, n):
                yield self._payload

        fake_session = SimpleNamespace(get=lambda url, **kw: FakeStreamResp(preview_bytes_by_url[url]))
        fake_enricher = MetadataEnricher(fake_session)
        fake_enricher.search_catalog_previews = AsyncMock(return_value=[
            {
                "title": "Aurora Sky", "artist": "Artist Alpha", "album": "Dawn", "cover": "", "duration": 210,
                "preview_url": "https://cdns-preview-a.dzcdn.net/stream/track_a.wav", "preview_ext": ".wav", "provider": "Deezer",
            },
            {
                "title": "Midnight Glass", "artist": "Artist Beta", "album": "Night", "cover": "", "duration": 195,
                "preview_url": "https://cdns-preview-b.dzcdn.net/stream/track_b.wav", "preview_ext": ".wav", "provider": "Deezer",
            },
        ])

        empty_catalog = LocalCatalog(None, threading.Event(), cache_path=None)
        rec_online = Recognition(None, fake_session, empty_catalog, enricher=fake_enricher)
        hybrid_res = await recognize_hybrid_melody(
            cover_a, 16000,
            hint="Artist Alpha",
            catalog=empty_catalog,
            recognizer=rec_online,
            offline=False,
            privacy_mode=False,
        )
        self.assertEqual(hybrid_res["match_kind"], "composition_unknown_version")
        self.assertEqual(hybrid_res["best"]["title"], "Aurora Sky")
        self.assertEqual(hybrid_res["best"]["artist"], "Artist Alpha")
        self.assertIn("Deezer", hybrid_res["best"]["source"])
        self.assertTrue(any(s["id"] == "online_preview_chroma" and s["status"] == "hit" for s in hybrid_res["stages"]))

    async def test_verify_before_drop_keeps_song_on_micro_dip_boundary_and_429_but_switches_fast_on_new_song(self):
        """Regression for mid-song track resets: dips, short pauses, and 429 cooldown must NEVER wipe a playing song!"""
        with patch.dict(os.environ, {"HEARSHAPE_MODE": "audio_only", "HEARSHAPE_RESCUE": "off"}, clear=True), \
             patch("recognition.SHAZAM_MIN_INTERVAL", 0.0), patch("recognition.REVERIFY_ASK_GAPS", (0.0, 0.0)):
            catalog = LocalCatalog(None, threading.Event(), cache_path=None)
            rec = Recognition(None, None, catalog)
            pcm_a = make_musical_pcm([220, 330, 440, 660], 5.0, rate=16000, seed=101)
            pcm_a2 = make_musical_pcm([220, 330, 440, 660], 5.0, rate=16000, seed=102)
            pcm_b = make_musical_pcm([698, 932, 1396, 1864], 5.0, rate=16000, seed=202)
            track_a = song("Twinkle Night", "nyankobrq & Yaca", "Shazam", duration=220)
            track_b = song("New Song B", "Artist B", "Shazam", duration=190)

            rec.recognize_shazam = AsyncMock(return_value=track_a)
            first = await rec.recognize_window(pcm_a, 16000, 1, meta={"segment_id": 1, "boundary": True})
            self.assertEqual(first.action, "match")
            self.assertEqual(first.song["title"], "Twinkle Night")

            # 1. Mid-song micro-dip with Shazam returning None on the SAME song -> MUST STAY LOCKED!
            rec.recognize_shazam = AsyncMock(return_value=None)
            after_dip = await rec.recognize_window(pcm_a2, 16000, 1, meta={"segment_id": 1, "soft_boundary": True})
            self.assertEqual(after_dip.action, "locked_keep")
            self.assertEqual(after_dip.song["title"], "Twinkle Night")
            self.assertFalse(after_dip.track_changed)
            self.assertIsNotNone(rec.locked_song)

            # 2. Short inter-track boundary during Shazam 429 cooldown -> MUST KEEP CURRENT SONG VISIBLE!
            rec.shazam_pause_until = time.monotonic() + 30.0
            during_429 = await rec.recognize_window(pcm_a2, 16000, 1, meta={"segment_id": 2, "boundary": True})
            self.assertEqual(during_429.action, "locked_keep")
            self.assertEqual(during_429.song["title"], "Twinkle Night")
            self.assertFalse(during_429.track_changed)

            # 3. Genuine new song starts once Shazam is ready -> switches INSTANTLY!
            rec.shazam_pause_until = 0.0
            rec.recognize_shazam = AsyncMock(return_value=track_b)
            switched = await rec.recognize_window(pcm_b, 16000, 1, meta={"segment_id": 3, "boundary": True})
            self.assertEqual(switched.action, "match")
            self.assertEqual(switched.song["title"], "New Song B")
            self.assertTrue(switched.track_changed)

            # 4. Completely different unrecognized audio: quick misses prove nothing yet, long unheard unlocks.
            rec.recognize_shazam = AsyncMock(return_value=None)
            pcm_c1 = make_musical_pcm([110, 146, 174], 5.0, rate=16000, seed=301)
            pcm_c2 = make_musical_pcm([112, 148, 176], 5.0, rate=16000, seed=302)
            out_m1 = await rec.recognize_window(pcm_c1, 16000, 1, meta={"segment_id": 4, "boundary": True})
            self.assertEqual(out_m1.action, "locked_keep")  # Still holding on 1st miss!
            out_m2 = await rec.recognize_window(pcm_c2, 16000, 1, meta={"segment_id": 4, "boundary": False})
            self.assertEqual(out_m2.action, "locked_keep")
            rec._reverify_started -= 60.0
            pcm_c3 = make_musical_pcm([114, 150, 178], 5.0, rate=16000, seed=303)
            out_m3 = await rec.recognize_window(pcm_c3, 16000, 1, meta={"segment_id": 4, "boundary": False})
            self.assertEqual(out_m3.action, "searching")
            self.assertTrue(out_m3.track_changed)

    async def test_bright_vocal_rescue_backing_extract_cjk_lyrics_and_query_expansion(self):
        from audio_rescue import AudioCondition, apply_rescue_variant, build_rescue_plan
        from enrichment import MetadataEnricher, clean_whisper_lyrics
        from online_melody import expand_search_queries

        # 1. Bright female vocal / J-pop (centroid=2080 Hz) MUST prioritize eq_balanced & backing_extract before Nightcore!
        bright_vocal_cond = AudioCondition(
            has_music_content=True,
            stereo_side_ratio=0.38,
            noise_floor_ratio=0.14,
            reverb_ratio=0.42,
            centroid_hz=2080.0,
            speech_mod_ratio=0.25,
        )
        plan_names = [v.name for v in build_rescue_plan(bright_vocal_cond, rescue_mode="auto")]
        self.assertLess(plan_names.index("eq_balanced"), plan_names.index("spedup_085"))
        self.assertLess(plan_names.index("backing_extract"), plan_names.index("spedup_085"))

        # 2. backing_extract strips centered cover vocals and preserves stereo backing track
        rate = 16000
        t = np.arange(rate * 3, dtype=np.float32) / rate
        cover_vocal = 14000.0 * np.sin(2.0 * np.pi * 320.0 * t)
        backing_l = 6000.0 * np.sin(2.0 * np.pi * 880.0 * t)
        backing_r = -6000.0 * np.sin(2.0 * np.pi * 880.0 * t)
        stereo = np.stack([cover_vocal + backing_l, cover_vocal + backing_r], axis=1)
        raw_stereo = np.clip(stereo, -32767, 32767).astype("<i2").tobytes()
        extracted, out_rate = apply_rescue_variant(raw_stereo, rate, 2, "backing_extract")
        spec = np.abs(np.fft.rfft(extracted))
        freqs = np.fft.rfftfreq(len(extracted), 1.0 / out_rate)
        voc_mag = float(np.max(spec[(freqs >= 300) & (freqs <= 340)]))
        back_mag = float(np.max(spec[(freqs >= 860) & (freqs <= 900)]))
        self.assertGreater(back_mag / max(voc_mag, 1.0), 10.0)

        # 3. Whisper hallucination cleaner + CJK (Japanese) LRCLIB matching!
        self.assertEqual(clean_whisper_lyrics("Thank you for watching. ご視聴ありがとうございました"), "")
        self.assertIn("夜は明けていく", clean_whisper_lyrics("夜は明けていく (Subtitles by Amara.org)"))

        class FakeLrcResp:
            status = 200

            def __init__(self, payload: bytes):
                self._payload = payload
                self.content = self

            async def readexactly(self, _n):
                raise asyncio.IncompleteReadError(self._payload, _n)

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

        jp_items = json.dumps([{
            "trackName": "IRIS OUT",
            "artistName": "Kenshi Yonezu",
            "albumName": "Single",
            "duration": 212,
            "plainLyrics": "夜を越えて君の手を離さないようにずっと叫んでいる光の中で",
        }]).encode("utf-8")
        enricher = MetadataEnricher(SimpleNamespace(get=lambda *a, **k: FakeLrcResp(jp_items)))
        jp_hit = await enricher.search_lyrics("夜を越えて君の手を離さないようにずっと叫んでいる")
        self.assertIsNotNone(jp_hit)
        self.assertEqual(jp_hit["title"], "IRIS OUT")
        jp_miss = await enricher.search_lyrics("全く関係ない言葉だけのテスト文字列です")
        self.assertIsNone(jp_miss)

        # 4. Smart YouTube cover title expansion generates BOTH full and core title queries!
        qs = expand_search_queries("【歌ってみた】IRIS OUT / 音ノ乃のの (Piano Cover) - YouTube — Mozilla Firefox")
        self.assertIn("IRIS OUT", qs)
        self.assertGreaterEqual(len(qs), 2)

    async def test_automatic_live_cover_fallback_local_and_online_preview_in_recognize_window(self):
        from enrichment import MetadataEnricher
        from test_melody_matcher import SONG_A, SONG_B, _synth_melody

        studio_a = _synth_melody(SONG_A, rate=16000, timbre="synth")
        studio_b = _synth_melody(SONG_B, rate=16000, timbre="synth")
        cover_a = _synth_melody(SONG_A, rate=16000, transpose=3, tempo_mult=0.92, timbre="piano")
        raw_cover = np.clip(cover_a, -32767, 32767).astype("<i2").tobytes()

        # Case 1: Live automatic Local Melody Cover match after 2 Shazam misses!
        with patch.dict(os.environ, {"HEARSHAPE_MODE": "audio_only", "HEARSHAPE_RESCUE": "off"}, clear=True), \
             patch("recognition.SHAZAM_MIN_INTERVAL", 0.0):
            catalog = LocalCatalog(None, threading.Event(), cache_path=None)
            catalog.learn(song("Aurora Sky", "Artist Alpha", "Shazam"), studio_a, 16000)
            rec = Recognition(None, None, catalog)
            rec.recognize_shazam = AsyncMock(return_value=None)
            rec.segment_misses = 2
            out_local = await rec.recognize_window(raw_cover, 16000, 1, meta={"segment_id": 1, "boundary": False})
            self.assertEqual(out_local.action, "match")
            self.assertEqual(out_local.song["title"], "Aurora Sky")
            self.assertEqual(out_local.song.get("match_kind"), "composition_unknown_version")
            self.assertIn("Кавер", out_local.song["source"])

        # Case 2: Live automatic Free Online Studio-Preview Cover match when local catalog is empty!
        wav_a = pcm_to_wav_bytes(np.clip(studio_a, -32767, 32767).astype("<i2").tobytes(), rate=16000)
        wav_b = pcm_to_wav_bytes(np.clip(studio_b, -32767, 32767).astype("<i2").tobytes(), rate=16000)
        preview_map = {
            "https://cdns-preview-x.dzcdn.net/stream/live_a.wav": wav_a,
            "https://cdns-preview-y.dzcdn.net/stream/live_b.wav": wav_b,
        }

        class FakeStreamResp:
            def __init__(self, payload: bytes):
                self.status = 200
                self._payload = payload
                self.content = self

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def iter_chunked(self, _n):
                yield self._payload

        fake_session = SimpleNamespace(get=lambda url, **kw: FakeStreamResp(preview_map[url]))
        fake_enricher = MetadataEnricher(fake_session)
        fake_enricher.search_catalog_previews = AsyncMock(return_value=[
            {
                "title": "Aurora Sky", "artist": "Artist Alpha", "album": "Dawn", "cover": "", "duration": 210,
                "preview_url": "https://cdns-preview-x.dzcdn.net/stream/live_a.wav", "preview_ext": ".wav", "provider": "Deezer",
            },
            {
                "title": "Midnight Glass", "artist": "Artist Beta", "album": "Night", "cover": "", "duration": 195,
                "preview_url": "https://cdns-preview-y.dzcdn.net/stream/live_b.wav", "preview_ext": ".wav", "provider": "Deezer",
            },
        ])
        with patch.dict(os.environ, {"HEARSHAPE_MODE": "audio_only", "HEARSHAPE_RESCUE": "off"}, clear=True), \
             patch("recognition.SHAZAM_MIN_INTERVAL", 0.0):
            empty_cat = LocalCatalog(None, threading.Event(), cache_path=None)
            rec2 = Recognition(None, fake_session, empty_cat, enricher=fake_enricher)
            rec2.context_hints_provider = lambda: ["【Piano Cover】Aurora Sky / CoverPlayer - YouTube"]
            rec2.recognize_shazam = AsyncMock(return_value=None)
            rec2.segment_misses = 2
            # Previews are compared beside the window pipeline: the next window brings the answer.
            await rec2.recognize_window(raw_cover, 16000, 1, meta={"segment_id": 9, "boundary": False})
            await rec2._cover_task
            out_online = await rec2.recognize_window(raw_cover, 16000, 1, meta={"segment_id": 9, "boundary": False})
            self.assertEqual(out_online.action, "match")
            self.assertEqual(out_online.song["title"], "Aurora Sky")
            self.assertIn("Deezer", out_online.song["source"])

    async def test_release_review_fallbacks_honest_pause_melody_400_and_ui_contracts(self):
        """Regression suite for all release-review findings (P1 fallbacks, honest WASAPI pause, melody 400, UX contracts)."""
        # 1. P1: Shazam miss, TimeoutError, and HTTP 429 ALL cleanly route to _run_fallbacks(raw=..., channels=...)!
        pcm = make_musical_pcm([220, 330, 440, 660], 5.0, rate=16000, seed=55)
        for case_name, side_effect in (
            ("miss", None),
            ("timeout", TimeoutError()),
            ("rate_limit_429", ShazamRateLimited(45, host="all")),
        ):
            with patch.dict(os.environ, {"HEARSHAPE_MODE": "audio_only", "HEARSHAPE_RESCUE": "off", "HEARSHAPE_AUDD_TOKEN": "tok"}, clear=True), \
                 patch("recognition.SHAZAM_MIN_INTERVAL", 0.0):
                rec = Recognition(None, None, LocalCatalog(None, threading.Event(), cache_path=None))
                rec.recognize_shazam = AsyncMock(side_effect=side_effect) if isinstance(side_effect, Exception) else AsyncMock(return_value=None)
                rec.recognize_audd = AsyncMock(return_value=song(f"Recovered ({case_name})", "Backup Artist", "AudD"))
                out = await rec.recognize_window(pcm, 16000, 1, meta={"segment_id": 1, "boundary": True})
                self.assertEqual(out.action, "match", f"Failed fallback routing on {case_name}: {out}")
                self.assertEqual(out.song["title"], f"Recovered ({case_name})")

        # 2. P1: Honest listening pause CLOSES the WASAPI capture stream and REOPENS it on resume!
        import capture as cap_mod
        stream_events = []

        class FakeStream:
            def __init__(self, *a, **kw):
                stream_events.append("open")
                self._closed = False

            def read(self, _block):
                time.sleep(0.02)
                return bytes(320)

            def close(self):
                if not self._closed:
                    self._closed = True
                    stream_events.append("close")

        class FakePyAudio:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def get_default_wasapi_loopback(self):
                return {"index": 0, "name": "Test Loopback", "maxInputChannels": 1, "defaultSampleRate": 16000, "isLoopbackDevice": True}

            def get_host_api_info_by_type(self, _):
                return {"index": 0}

            def get_device_count(self):
                return 0

        stop_ev = threading.Event()
        dev_ev = threading.Event()
        pause_ev = threading.Event()
        with patch.object(cap_mod.pyaudio, "PyAudio", FakePyAudio), \
             patch.object(cap_mod, "_CallbackAudioStream", FakeStream):
            t = threading.Thread(
                target=cap_mod.capture_audio,
                args=(stop_ev, lambda _: None, lambda *a: None),
                kwargs={"device_changed": dev_ev, "paused_event": pause_ev},
                daemon=True,
            )
            t.start()
            try:
                deadline = time.monotonic() + 2.0
                while stream_events.count("open") < 1 and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertEqual(stream_events, ["open"])

                # Pause -> MUST genuinely close the active WASAPI stream!
                pause_ev.set()
                dev_ev.set()
                deadline = time.monotonic() + 2.0
                while stream_events.count("close") < 1 and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertEqual(stream_events, ["open", "close"])

                # Stay paused briefly -> MUST NOT reopen stream while paused!
                time.sleep(0.18)
                self.assertEqual(stream_events, ["open", "close"])

                # Resume -> MUST reopen the capture stream!
                pause_ev.clear()
                dev_ev.set()
                deadline = time.monotonic() + 2.0
                while stream_events.count("open") < 2 and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertEqual(stream_events[:3], ["open", "close", "open"])
            finally:
                stop_ev.set()
                t.join(timeout=2.0)

        # 3. UX: /api/recognize-melody strictly returns HTTP 400 (never 500!) on bad or inverted ranges
        same_origin = {"Host": f"{HOST}:{PORT}", "Origin": f"http://{HOST}:{PORT}", "Content-Type": "application/json"}
        from app import RollingAudioBuffer
        rb = RollingAudioBuffer(max_seconds=32.0)
        rb.append_pcm(make_musical_pcm([261, 329, 392], 12.0, rate=16000), 16000, 1)
        fastapi_app.state.ring_buffer = rb
        fastapi_app.state.catalog = LocalCatalog(None, threading.Event(), cache_path=None)
        fastapi_app.state.recognizer = Recognition(None, None, fastapi_app.state.catalog)
        fastapi_app.state.offline_mode = True
        fastapi_app.state.privacy_mode = False

        for bad_body in (
            {"start_sec": 10, "end_sec": 5},       # Inverted range (10..5) MUST NOT scan to end!
            {"start_sec": "abc", "end_sec": 10},   # Non-numeric MUST return 400 (never 500)!
            {"start_sec": -2},                     # Negative start -> 400
            {"start_sec": 0, "end_sec": 1.2},      # Too short (< 2.5s) -> 400
            {"start_sec": 11.0, "end_sec": None},  # Beyond available duration -> 400
        ):
            st, raw_b = await self._asgi_request("POST", "/api/recognize-melody", body=json.dumps(bad_body).encode(), headers=same_origin)
            self.assertEqual(st, 400, f"Expected 400 for {bad_body}, got {st}: {raw_b}")

        st_ok, _ = await self._asgi_request("POST", "/api/recognize-melody", body=json.dumps({"start_sec": 0, "end_sec": None}).encode(), headers=same_origin)
        self.assertEqual(st_ok, 200)

        # 4. UI & README contracts (wide studio, buffer/file scales, silent test stop on tab switch, device race fix, README OBS path)
        st_idx, raw_idx = await self._asgi_request("GET", "/", headers={"Host": f"{HOST}:{PORT}"})
        self.assertEqual(st_idx, 200)
        html = raw_idx.decode("utf-8")
        for marker in (
            ".container.studio-wide",
            ".studio-canvas-col { order: -1; }",
            'id="melodyBufferInfo"',
            'id="melodyFileStartSec"',
            'id="melodyRangeError"',
            "Найти по выделению",
            "Выбрать весь буфер",
            "effectLab?.stopTest()",
            "confirmedConfig.device || prev",
        ):
            self.assertIn(marker, html)

        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("Overlay → OBS", readme)
        self.assertNotIn("Настройки → Streamer Mode / OBS", readme)

    async def test_audit5_privacy_persistence_per_clip_gate_history_themes_snap_waveform_and_reactivity(self):
        """Regression suite for privacy/offline persistence, per-clip speech gate, split history clear,
        named OBS theme deletion snapshots, widget --no-snap, waveform/preview endpoints, and honest build/color gating.
        """
        import benchmark
        from app import load_app_prefs, RollingAudioBuffer
        from online_melody import recognize_hybrid_melody
        from visual_settings import normalize_config, public_overlay
        from visual_state import VisualStateEngine
        import widget_host

        same_origin = {"Host": f"{HOST}:{PORT}", "Origin": f"http://{HOST}:{PORT}", "Content-Type": "application/json"}

        with tempfile.TemporaryDirectory(prefix="hearshape-audit5-") as tmp:
            tdir = Path(tmp)
            fastapi_app.state.app_prefs_path = tdir / "app_prefs.json"
            fastapi_app.state.history_prefs_path = tdir / "history_prefs.json"
            fastapi_app.state.history_archive_path = tdir / "history_archive.json"
            fastapi_app.state.visual_config_path = tdir / "visualizer.json"
            fastapi_app.state.visual_config = normalize_config({})
            fastapi_app.state.visual_config_lock = asyncio.Lock()
            fastapi_app.state.history = []
            fastapi_app.state.privacy_mode = False
            fastapi_app.state.offline_mode = False
            fastapi_app.state.persist_history = False

            # 1. Privacy & offline modes persist across restarts via app_prefs.json
            st_cfg, raw_cfg = await self._asgi_request(
                "POST", "/api/config",
                body=json.dumps({"privacy_mode": True, "offline_mode": True}).encode(),
                headers=same_origin,
            )
            self.assertEqual(st_cfg, 200)
            cfg_resp = json.loads(raw_cfg)
            self.assertTrue(cfg_resp["privacy_mode"])
            self.assertTrue(cfg_resp["offline_mode"])
            restored = load_app_prefs(tdir)
            self.assertTrue(restored["privacy_mode"])
            self.assertTrue(restored["offline_mode"])

            # 2. Per-clip privacy speech gate in online_melody (blocks speech-bearing chorus_2 separately!)
            gate_calls = []
            shazam_calls = []

            class _FakePerClipRec:
                shazam = object()
                acr_host = ""
                acr_key = ""
                acr_secret = ""
                audd_token = ""
                lyrics_enabled = False
                _whisper_unavailable = True

                def shazam_retry_in(self):
                    return 0.0

                async def _check_privacy_speech_gate(self, raw_pcm, rate, channels, *, privacy_speech_present=False):
                    call_idx = len(gate_calls)
                    gate_calls.append(len(raw_pcm))
                    # 1st clip (cloud_clip) is clean music; 2nd clip (chorus_2) has speech!
                    return (call_idx >= 1), {"speech_score": 0.8 if call_idx >= 1 else 0.05}

                async def lookup_shazam(self, wav_bytes, bypass_min_interval=False):
                    shazam_calls.append(len(wav_bytes))
                    return None

            long_music = np.frombuffer(make_musical_pcm([261, 329, 392, 523], 25.0, rate=16000), dtype="<i2").astype(np.float32)
            res_mel = await recognize_hybrid_melody(
                long_music, 16000,
                catalog=None, recognizer=_FakePerClipRec(),
                offline=False, privacy_mode=True, privacy_speech_present=False,
            )
            self.assertGreaterEqual(len(gate_calls), 2, "Expected separate privacy gate check for chorus_2")
            self.assertTrue(any(s.get("id") == "privacy_chorus_2" and s.get("status") == "blocked" for s in res_mel.get("stages", [])))

            # 3. Split history clear: deleting archive works even when persist_history=False!
            await self._asgi_request(
                "POST", "/api/config",
                body=json.dumps({"persist_history": True}).encode(),
                headers=same_origin,
            )
            fastapi_app.state.history.append({"title": "Secret Track", "artist": "Artist", "origin": {"url": "https://example.com/private"}})
            from app import _persist_history_archive
            _persist_history_archive(fastapi_app.state)
            self.assertTrue(fastapi_app.state.history_archive_path.exists())

            # Turn persist_history OFF, clear session -> archive still exists until explicitly deleted
            await self._asgi_request(
                "POST", "/api/config",
                body=json.dumps({"persist_history": False}).encode(),
                headers=same_origin,
            )
            st_s, raw_s = await self._asgi_request(
                "POST", "/api/history/clear",
                body=json.dumps({"scope": "session"}).encode(),
                headers=same_origin,
            )
            self.assertEqual(st_s, 200)
            self.assertTrue(json.loads(raw_s)["has_saved_archive"])
            self.assertTrue(fastapi_app.state.history_archive_path.exists())

            # Delete archive while persist_history=False -> file unlinked from disk!
            st_a, raw_a = await self._asgi_request(
                "POST", "/api/history/clear",
                body=json.dumps({"scope": "archive"}).encode(),
                headers=same_origin,
            )
            self.assertEqual(st_a, 200)
            res_a = json.loads(raw_a)
            self.assertTrue(res_a["archive_deleted"])
            self.assertFalse(res_a["has_saved_archive"])
            self.assertFalse(fastapi_app.state.history_archive_path.exists())

            # 4. Named OBS theme deletion preserves frozen published snapshot & missing theme returns explicit missing state
            theme_body = {
                "overlay": {"enabled": True},
                "themes": {"StreamA": {"x": 35, "placements": {"orb": {"x": 35, "y": 0}}}},
            }
            st_t1, _ = await self._asgi_request("POST", "/api/visual", body=json.dumps(theme_body).encode(), headers=same_origin)
            self.assertEqual(st_t1, 200)
            ov_pub = public_overlay(fastapi_app.state.visual_config, None, False, True, theme_name="StreamA")
            self.assertEqual(ov_pub["themeStatus"], "published")
            self.assertEqual(ov_pub["theme"]["placements"]["orb"]["x"], 35)

            # Delete StreamA -> connected source keeps frozen X=35 instead of snapping to default X=0!
            st_t2, _ = await self._asgi_request("POST", "/api/visual", body=json.dumps({"themes": {}}).encode(), headers=same_origin)
            self.assertEqual(st_t2, 200)
            ov_del = public_overlay(fastapi_app.state.visual_config, None, False, True, theme_name="StreamA")
            self.assertEqual(ov_del["themeStatus"], "deleted")
            self.assertEqual(ov_del["liveReason"], "theme_deleted")
            self.assertEqual(ov_del["theme"]["placements"]["orb"]["x"], 35)

            # Completely unknown theme -> explicit missing state (never silent default fallback)
            ov_miss = public_overlay(fastapi_app.state.visual_config, None, False, True, theme_name="NoSuchTheme")
            self.assertEqual(ov_miss["themeStatus"], "missing")
            self.assertEqual(ov_miss["liveReason"], "theme_missing")
            self.assertFalse(ov_miss["live"])

            # 5. Widget host --snap / --no-snap CLI parsing
            parser = widget_host.build_arg_parser()
            self.assertTrue(parser.parse_args(["--url", "http://127.0.0.1:8000/overlay"]).snap)
            self.assertFalse(parser.parse_args(["--url", "http://127.0.0.1:8000/overlay", "--no-snap"]).snap)

            # 6. Waveform & slice preview WAV endpoints + recording task mode (authorized UI session)
            rb = RollingAudioBuffer(max_seconds=32.0)
            rb.append_pcm(make_musical_pcm([261, 329, 392], 8.0, rate=16000), 16000, 1)
            fastapi_app.state.ring_buffer = rb
            fastapi_app.state.catalog = LocalCatalog(None, threading.Event(), cache_path=None)
            fastapi_app.state.recognizer = Recognition(None, None, fastapi_app.state.catalog)
            from session_store import UI_SESSION_COOKIE, issue_ui_session
            ui_sid, ui_tok = issue_ui_session(fastapi_app.state)
            ui_headers = {
                "Host": f"{HOST}:{PORT}",
                "Cookie": f"{UI_SESSION_COOKIE}={ui_sid}",
                "X-HearShape-Token": ui_tok,
            }
            # Unauthenticated waveform & preview WAV MUST return HTTP 403
            st_wf_denied, _ = await self._asgi_request("GET", "/api/melody/waveform", headers={"Host": f"{HOST}:{PORT}"})
            self.assertEqual(st_wf_denied, 403)
            st_wf, raw_wf = await self._asgi_request("GET", "/api/melody/waveform", headers=ui_headers)
            self.assertEqual(st_wf, 200)
            wf = json.loads(raw_wf)
            self.assertTrue(wf["available"])
            self.assertGreaterEqual(len(wf["peaks"]), 50)
            self.assertTrue(wf.get("snapshot_id"))
            self.assertNotIn("preview_token", wf)
            st_pv_denied, _ = await self._asgi_request("GET", f"/api/melody/preview.wav?snapshot_id={wf['snapshot_id']}&start=0&end=3", headers={"Host": f"{HOST}:{PORT}"})
            self.assertEqual(st_pv_denied, 403)
            st_pv, raw_pv = await self._asgi_request(
                "GET",
                f"/api/melody/preview.wav?snapshot_id={wf['snapshot_id']}&start=0&end=3",
                headers=ui_headers,
            )
            self.assertEqual(st_pv, 200)
            self.assertTrue(raw_pv.startswith(b"RIFF"))
            st_rec, _ = await self._asgi_request(
                "POST", "/api/recognize-melody",
                body=json.dumps({
                    "start_sec": 0, "end_sec": 5, "task": "recording", "mode": "local_only",
                    "snapshot_id": wf["snapshot_id"],
                }).encode(),
                headers={**same_origin, "Cookie": f"{UI_SESSION_COOKIE}={ui_sid}", "X-HearShape-Token": ui_tok},
            )
            self.assertEqual(st_rec, 200)

            # 7. Honest build vs synth + configurable colorAccentInterval & colorAccentStrength
            vse = VisualStateEngine({"colorAccentStrength": 0.9, "colorAccentInterval": 1.5})
            snap_build = vse.observe_audio("s1", {"silent": False, "build": 0.72, "rms": 0.45, "scene": {"synth": 0.05}}, now=5.0)
            self.assertEqual(snap_build["leadEffect"], "build")
            snap_synth = vse.observe_audio("s1", {"silent": False, "build": 0.45, "rms": 0.45, "scene": {"synth": 0.65}}, now=5.2)
            self.assertEqual(snap_synth["leadEffect"], "synth")
            b1 = vse.observe_audio("s2", {"silent": False, "beat": 0.85, "beatPhase": 0.05, "kick": 0.8, "rms": 0.6}, now=10.0)
            self.assertEqual(b1["fastAccentKind"], "beat")
            seq_after_b1 = b1["seq"]
            # Rapid hit 0.4s later (< 1.5s interval) MUST NOT shift color accent again!
            b2 = vse.observe_audio("s2", {"silent": False, "beat": 0.85, "beatPhase": 0.05, "kick": 0.8, "rms": 0.6}, now=10.4)
            self.assertEqual(b2["seq"], seq_after_b1)
            # Hit after 1.6s (>= 1.5s interval) triggers cleanly
            b3 = vse.observe_audio("s2", {"silent": False, "beat": 0.85, "beatPhase": 0.05, "kick": 0.8, "rms": 0.6}, now=11.6)
            self.assertGreater(b3["seq"], seq_after_b1)

            # 8. Labeled cover/melody and visualizer reactivity benchmarks pass cleanly
            self.assertTrue(benchmark.run_cover_melody_benchmark()["passed"])
            self.assertTrue(benchmark.run_visualizer_reactivity_benchmark()["passed"])

            # 9. UI HTML contracts: header badges, split history buttons, waveform/cancel/pre-hint, 320px wrap & cover fallback
            st_idx, raw_idx = await self._asgi_request("GET", "/", headers={"Host": f"{HOST}:{PORT}"})
            self.assertEqual(st_idx, 200)
            html = raw_idx.decode("utf-8")
            for marker in (
                'id="headerPrivacyBadge"',
                'id="headerOfflineBadge"',
                'id="deleteArchiveBtn"',
                "Очистить текущий сеанс",
                "Удалить сохранённую историю",
                'id="melodyTaskRecording"',
                'id="melodyTaskComposition"',
                'id="melodyPreHint"',
                'id="melodyWaveCanvas"',
                'id="melodyPlaySliceBtn"',
                'id="melodyCancelBtn"',
                "overflow-wrap: anywhere",
                "byId('coverImg')?.addEventListener('error'",
                "byId('lookupCoverImg')?.addEventListener('error'",
                ".studio-mobile-bar",
                ".sync-diag-line",
            ):
                self.assertIn(marker, html)

            # Clean up shared state flags
            fastapi_app.state.privacy_mode = False
            fastapi_app.state.offline_mode = False
            fastapi_app.state.persist_history = False

    async def test_deep_slowed_065x_tape_and_pitch_preserved_rescue_and_anti_false_positive_melody(self):
        from audio_rescue import AudioCondition, _phase_vocoder_stretch, apply_rescue_variant, build_rescue_plan, change_speed
        from effect_detector import analyze_audio_effects
        from test_melody_matcher import SONG_A, SONG_B, _synth_melody
        from whisper_worker import _WHISPER_WORKER_SCRIPT

        rate = 16000
        # 1. Tape-slowed 0.65x (speed + pitch slowed to 0.65x) -> slowed_154 restores exact 440 Hz & local landmarks!
        t = np.arange(rate * 6, dtype=np.float32) / rate
        raw_tape = np.clip(10000.0 * np.sin(2.0 * np.pi * (440.0 * 0.65) * t), -30000, 30000).astype("<i2").tobytes()
        restored_tape, out_rate = apply_rescue_variant(raw_tape, rate, 1, "slowed_154")
        spec_tape = np.abs(np.fft.rfft(restored_tape))
        peak_tape = float(np.fft.rfftfreq(len(restored_tape), 1.0 / out_rate)[int(np.argmax(spec_tape))])
        self.assertAlmostEqual(peak_tape, 440.0, delta=6.0)

        # 2. Pitch-preserved 0.65x (YouTube / browser speed 0.65x) -> tempo_154 restores 1.0x duration & keeps 440 Hz!
        raw_pv = np.clip(10000.0 * np.sin(2.0 * np.pi * 440.0 * t), -30000, 30000).astype("<i2").tobytes()
        restored_pv, out_rate_pv = apply_rescue_variant(raw_pv, rate, 1, "tempo_154")
        self.assertAlmostEqual(len(restored_pv) / len(t), 0.65, delta=0.04)
        spec_pv = np.abs(np.fft.rfft(restored_pv))
        peak_pv = float(np.fft.rfftfreq(len(restored_pv), 1.0 / out_rate_pv)[int(np.argmax(spec_pv))])
        self.assertAlmostEqual(peak_pv, 440.0, delta=6.0)

        eff_pv = analyze_audio_effects(raw_pv, rate, 1, rescue_variant="tempo_154")
        self.assertEqual(eff_pv.speed_ratio, 0.65)
        self.assertEqual(eff_pv.pitch_semitones, 0.0)

        # 3. Auto & Slowed rescue plans both prioritize 0.65x tape & pitch-preserved variants before pitch shifts!
        bright_cond = AudioCondition(True, 0.35, 0.20, 0.45, 2080.0, 0.45)
        auto_names = [v.name for v in build_rescue_plan(bright_cond, rescue_mode="auto")]
        slow_names = [v.name for v in build_rescue_plan(bright_cond, rescue_mode="slowed")]
        self.assertIn("slowed_154", auto_names[:8])
        self.assertIn("tempo_154", auto_names[:8])
        self.assertIn("slowed_154", slow_names[:4])
        self.assertIn("tempo_154", slow_names[:4])

        # 4. Zero-network local rescue recognizes tape-slowed 0.65x song from LocalCatalog via slowed_154!
        orig_killa = _synth_melody(SONG_A, rate=rate, timbre="synth")
        slow_killa_tape = change_speed(orig_killa, rate, 0.65)
        raw_slow_killa = np.clip(slow_killa_tape, -32767, 32767).astype("<i2").tobytes()
        with patch.dict(os.environ, {"HEARSHAPE_MODE": "audio_only", "HEARSHAPE_RESCUE": "slowed"}, clear=True), \
             patch("recognition.SHAZAM_MIN_INTERVAL", 0.0):
            cat = LocalCatalog(None, threading.Event(), cache_path=None)
            cat.learn(song("KILLA", "YOASOBI", "Shazam"), orig_killa, rate)
            rec = Recognition(None, None, cat)
            rec.recognize_shazam = AsyncMock(return_value=None)
            rec._sticky_rescue = "slowed_154"
            out_local_rescue = await rec.recognize_window(raw_slow_killa, rate, 1, meta={"segment_id": 1, "boundary": True})
            self.assertEqual(out_local_rescue.action, "match")
            self.assertEqual(out_local_rescue.song["title"], "KILLA")
            self.assertEqual(rec.recognize_shazam.await_count, 0)

        # 5. Anti-false-positive gate: unrelated song (SONG_B) MUST NOT false-match cached SONG_A ("IRIS OUT") in live mode!
        #    AND genuine cover match MUST NOT poison _sticky_rescue with the failed DSP variant!
        studio_a = _synth_melody(SONG_A, rate=rate, timbre="synth")
        unrelated_b = _synth_melody(SONG_B, rate=rate, tempo_mult=0.65, timbre="synth")
        raw_unrelated = np.clip(unrelated_b, -32767, 32767).astype("<i2").tobytes()
        with patch.dict(os.environ, {"HEARSHAPE_MODE": "audio_only", "HEARSHAPE_RESCUE": "auto"}, clear=True), \
             patch("recognition.SHAZAM_MIN_INTERVAL", 0.0):
            cat_fp = LocalCatalog(None, threading.Event(), cache_path=None)
            cat_fp.learn(song("IRIS OUT", "音ノ乃のの", "Shazam"), studio_a, rate)
            rec_fp = Recognition(None, None, cat_fp)
            rec_fp.recognize_shazam = AsyncMock(return_value=None)
            rec_fp.segment_misses = 3
            out_fp = await rec_fp.recognize_window(raw_unrelated, rate, 1, meta={"segment_id": 2, "boundary": False})
            self.assertEqual(out_fp.action, "searching", f"Unrelated track must NOT false-match IRIS OUT: {out_fp}")
            self.assertIsNone(rec_fp._sticky_rescue)

            # Genuine cover match during rescue pass must NOT stamp rescue variant or set _sticky_rescue!
            genuine_cover = _synth_melody(SONG_A, rate=rate, transpose=3, tempo_mult=0.92, timbre="piano")
            raw_cover = np.clip(genuine_cover, -32767, 32767).astype("<i2").tobytes()
            rec_cov = Recognition(None, None, cat_fp)
            rec_cov.recognize_shazam = AsyncMock(return_value=None)
            rec_cov.segment_misses = 2
            out_cov = await rec_cov.recognize_window(raw_cover, rate, 1, meta={"segment_id": 3, "boundary": False})
            self.assertEqual(out_cov.action, "match")
            self.assertEqual(out_cov.song["title"], "IRIS OUT")
            self.assertIsNone(rec_cov._sticky_rescue)
            self.assertEqual(out_cov.rescue_variant, "")

        # 6. Whisper worker decodes WAV directly via stdlib wave + numpy (never hits PyAV metadata_errors crash)
        self.assertIn("wave.open", _WHISPER_WORKER_SCRIPT)
        self.assertIn("np.frombuffer", _WHISPER_WORKER_SCRIPT)

    async def test_noise_shield_dsp_and_mid_song_anti_flicker_continuity(self):
        from audio_rescue import analyze_audio_condition, apply_rescue_variant, build_rescue_plan
        from app import process_windows

        rate = 16000
        rng = np.random.default_rng(123)
        t = np.arange(rate * 5, dtype=np.float32) / rate
        # Stereo musical harmony + centered speech interference + rain hiss + sharp click/SFX impulses!
        music_l = 4500.0 * np.sin(2.0 * np.pi * 523.25 * t) + 3200.0 * np.sin(2.0 * np.pi * 659.25 * t)
        music_r = -4500.0 * np.sin(2.0 * np.pi * 523.25 * t) + 3200.0 * np.sin(2.0 * np.pi * 783.99 * t)
        speech_env = 0.5 + 0.5 * np.sin(2.0 * np.pi * 4.5 * t)
        center_speech = speech_env * 8500.0 * np.sin(2.0 * np.pi * 310.0 * t)
        hiss = rng.normal(0, 2200.0, size=len(t)).astype(np.float32)
        clicks = np.zeros_like(t)
        clicks[::1200] = 24000.0
        stereo = np.stack([music_l + center_speech + hiss + clicks, music_r + center_speech + hiss + clicks], axis=1)
        raw_noisy = np.clip(stereo, -32767, 32767).astype("<i2").tobytes()

        cond = analyze_audio_condition(raw_noisy, rate, 2)
        self.assertTrue(cond.has_music_content)
        self.assertGreater(cond.transient_noise_ratio, 0.25)
        noisy_plan = [v.name for v in build_rescue_plan(cond, rescue_mode="noisy")]
        auto_plan = [v.name for v in build_rescue_plan(cond, rescue_mode="auto")]
        self.assertIn("noise_shield", noisy_plan[:2])
        self.assertIn("noise_shield", auto_plan[:3])

        shielded, out_rate = apply_rescue_variant(raw_noisy, rate, 2, "noise_shield")
        self.assertEqual(out_rate, 16000)
        # Click spikes crushed & tonal musical peak stands cleanly above broadband floor
        self.assertLess(float(np.max(np.abs(shielded))), 18000.0)
        spec = np.abs(np.fft.rfft(shielded)) ** 2
        freqs = np.fft.rfftfreq(len(shielded), 1.0 / out_rate)
        tone_pow = float(np.max(spec[(freqs >= 505) & (freqs <= 800)]))
        floor_pow = float(np.median(spec[(freqs >= 1500) & (freqs <= 4500)]))
        self.assertGreater(tone_pow / max(floor_pow, 1e-12), 25.0)

        # Mid-song anti-flicker: inter_track_boundary (brief 0.8s pause) followed by same song with low acoustic drift
        # MUST cancel re-verification and keep locked_song visible instead of wiping the title!
        pcm_same = make_musical_pcm([220, 330, 440, 660], 5.0, rate=16000, seed=5)
        with patch.dict(os.environ, {"HEARSHAPE_MODE": "audio_only", "HEARSHAPE_RESCUE": "off"}, clear=True), \
             patch("recognition.SHAZAM_MIN_INTERVAL", 0.0):
            rec = Recognition(None, None, LocalCatalog(None, threading.Event(), cache_path=None))
            track_a = song("KILLA", "YOASOBI", "Shazam")
            rec.recognize_shazam = AsyncMock(side_effect=[track_a, None, None, None])
            out0 = await rec.recognize_window(pcm_same, 16000, 1, meta={"segment_id": 1, "boundary": True})
            self.assertEqual(out0.action, "match")
            # Brief mid-song pause triggers segment_id=2 + boundary=True, Shazam misses due to noise,
            # but audio timbre/chroma still matches -> MUST keep 'KILLA' locked with ZERO vanish!
            out1 = await rec.recognize_window(pcm_same, 16000, 1, meta={"segment_id": 2, "boundary": True})
            self.assertEqual(out1.action, "locked_keep")
            self.assertEqual(out1.reason, "acoustic_continuity_keep")
            self.assertEqual(rec.locked_song["title"], "KILLA")
            self.assertFalse(rec._reverify_pending)

        # Stale pre-silence lookup in process_windows MUST be dropped BEFORE calling recognizer!
        q = asyncio.Queue()
        fake_rec = SimpleNamespace(recognize_window=AsyncMock())
        state = SimpleNamespace(
            revision=2, current=None, history=[], clients=set(), status="Waiting for audio…",
            playback_state="waiting", notice="", scene_graph=None, classifier=None, origin_watcher=None,
            privacy_mode=False,
        )
        # Put a stale revision=1 trailing clip when state.revision is already 2
        await q.put((1, datetime.now(), time.monotonic(), pcm_same, 16000, 1, {"trailing": True}, False))
        task = asyncio.create_task(process_windows(state, q, fake_rec))
        await asyncio.sleep(0.08)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        self.assertEqual(fake_rec.recognize_window.await_count, 0)


if __name__ == "__main__":
    unittest.main()

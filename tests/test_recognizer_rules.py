"""Rules of live recognition: speed, re-checks, quality gates, media-session titles, quotas, doubted titles, load."""

import asyncio
import contextlib
from datetime import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
import wave

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import aiohttp

import app
from app import process_windows
from audio_rescue import RESCUE_VARIANTS, AudioCondition, analyze_audio_condition, build_rescue_plan
import benchmark
import capture
from enrichment import MetadataEnricher
from local_catalog import LocalCatalog, decode_audio_file_with_meta
import media_session
import model_manager
from media_session import WindowsMediaWatcher, clean_media_metadata
from recognition import Recognition, SHAZAM_SKIPPED, SHAZAM_UNAVAILABLE, ShazamBudgetSpent, ShazamRateLimited
import session_store
from session_store import COMPANION_CHROME_ID, is_companion_origin, preliminary_hint, snapshot_search_state
from shazam_client import ShazamHTTPClient
from track_models import RecognitionOutcome, same_song, song
import visual_settings
import whisper_worker

RATE = 16000


def pcm(seconds: float, freqs=(220, 330, 440), seed: int = 1) -> bytes:
    t = np.arange(int(RATE * seconds)) / RATE
    wave = sum(np.sin(2 * np.pi * f * t) for f in freqs) / len(freqs)
    noise = np.random.default_rng(seed).normal(0, 0.01, len(t))
    envelope = 0.4 + 0.6 * np.exp(-((t % 0.5) * 6.0))
    return (np.clip((wave * envelope + noise) * 12000, -32767, 32767)).astype("<i2").tobytes()


def match(title="Track", artist="Band", skew=0.0) -> dict:
    return {**song(title, artist, "Shazam"), "skew": skew}


class RecognizerCase(unittest.IsolatedAsyncioTestCase):
    env = {"HEARSHAPE_MODE": "audio_only"}

    def setUp(self):
        for patcher in (patch.dict(os.environ, self.env, clear=True),
                        patch("recognition.SHAZAM_MIN_INTERVAL", 0.0)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.catalog = LocalCatalog(None, threading.Event(), cache_path=None)
        self.rec = Recognition(None, None, self.catalog)
        self.rec.lyrics_enabled = False

    async def window(self, seconds=6.0, seed=1, segment=1, freqs=(220, 330, 440), **meta):
        return await self.rec.recognize_window(
            pcm(seconds, freqs, seed), RATE, 1, meta={"segment_id": segment, **meta}
        )


class SpeedTests(RecognizerCase):
    async def test_long_clean_window_is_tried_before_dsp_variants(self):
        self.rec.recognize_shazam = AsyncMock(return_value=None)
        await self.window(2.6, seed=1, boundary=True)
        second = await self.window(6.0, seed=2)
        self.assertEqual(self.rec._rescue_cursor, 0, "the second attempt must be clean audio")
        self.assertEqual(second.action, "searching")
        await self.window(6.0, seed=3)
        self.assertEqual(self.rec._rescue_cursor, 1)

    async def test_lyrics_search_does_not_hold_the_window_pipeline(self):
        release = asyncio.Event()

        async def slow_lyrics(*args, **kwargs):
            await release.wait()
            return {**song("Sung", "Singer", "Lyrics"), "match_kind": "composition_unknown_version"}

        self.rec.lyrics_enabled = True
        self.rec._whisper_unavailable = False
        self.rec.recognize_lyrics = slow_lyrics
        self.rec.recognize_shazam = AsyncMock(return_value=None)
        self.rec.segment_misses = 2

        first = await asyncio.wait_for(self.window(seed=1), timeout=5)
        self.assertEqual(first.action, "searching")
        release.set()
        await asyncio.sleep(0.05)
        second = await self.window(seed=2)
        self.assertEqual((second.action, second.song["title"]), ("match", "Sung"))

    async def test_lyrics_search_skips_speech_without_music(self):
        self.rec.lyrics_enabled = True
        self.rec._whisper_unavailable = False
        self.rec.recognize_lyrics = AsyncMock(return_value=None)
        self.rec.recognize_shazam = AsyncMock(return_value=None)
        self.rec.segment_misses = 2
        await self.window(speech_only=True)
        await asyncio.sleep(0.02)
        self.rec.recognize_lyrics.assert_not_awaited()

    async def test_track_head_is_learned_from_the_second_window(self):
        self.rec.recognize_shazam = AsyncMock(return_value=match())
        await self.window(2.6, boundary=True)
        await asyncio.sleep(0.05)
        self.assertEqual(self.catalog.learned_count, 0)
        await self.window(4.4)
        await asyncio.sleep(0.1)
        self.assertEqual(self.catalog.learned_count, 1)

    def test_backlog_is_answered_with_the_freshest_window(self):
        queue = asyncio.Queue()
        old = (1, "t0", 0.0, b"old", RATE, 1, {"soft_boundary": True}, False)
        for raw in (b"mid", b"new"):
            queue.put_nowait((1, "t", 0.0, raw, RATE, 1, {}, False))
        picked = app.freshest_window(old, queue)
        self.assertEqual(picked[3], b"new")
        self.assertTrue(picked[6]["soft_boundary"])
        self.assertTrue(queue.empty())

    def test_backlog_never_drops_a_manual_scan(self):
        queue = asyncio.Queue()
        manual = (1, "t", 0.0, b"manual", RATE, 1, {}, True)
        queue.put_nowait(manual)
        queue.put_nowait((1, "t", 0.0, b"later", RATE, 1, {}, False))
        picked = app.freshest_window((1, "t", 0.0, b"old", RATE, 1, {}, False), queue)
        self.assertEqual(picked[3], b"manual")
        self.assertEqual(queue.get_nowait()[3], b"later")


class RecheckGapTests(RecognizerCase):
    async def test_no_dsp_variant_is_built_for_a_request_the_throttle_would_skip(self):
        self.rec.recognize_shazam = AsyncMock(return_value=None)
        await self.window(2.6, seed=1, boundary=True)
        await self.window(6.0, seed=2)
        self.rec.shazam_next_request = time.monotonic() + 60
        await self.window(6.0, seed=3)
        self.assertEqual(self.rec._rescue_cursor, 0)
        self.rec.shazam_next_request = 0.0
        await self.window(6.0, seed=4)
        self.assertEqual(self.rec._rescue_cursor, 1)

    async def test_scattered_words_without_a_phrase_do_not_name_a_song(self):
        line = "silver rivers carry broken lanterns toward morning harbour"

        def enricher(lyrics):
            session = MagicMock()
            session.get.return_value.__aenter__ = AsyncMock(return_value=SimpleNamespace(status=200))
            session.get.return_value.__aexit__ = AsyncMock(return_value=False)
            items = [{"trackName": "Song", "artistName": "Band", "plainLyrics": lyrics}]
            reader = patch("enrichment._read_json_bounded", AsyncMock(return_value=items))
            reader.start()
            self.addCleanup(reader.stop)
            return MetadataEnricher(session)

        self.assertEqual((await enricher(line).search_lyrics(line))["title"], "Song")
        scattered = " and ".join(reversed(line.split()))
        self.assertIsNone(await enricher(scattered).search_lyrics(line))
        # "Take on me" misheard: a hook of two words is in too many songs to name one.
        hook = "make me make me"
        self.assertIsNone(await enricher("you make me make me want to dance all night").search_lyrics(hook))
        three, four = "я тебя люблю тебя люблю", "я тебя очень сильно люблю"
        self.assertIsNone(await enricher(three).search_lyrics(three))
        self.assertEqual((await enricher(four).search_lyrics(four))["title"], "Song")

    def test_default_device_is_reopened_after_ten_seconds_of_silence(self):
        reads = []

        class Silent:
            def read(self, block):
                reads.append(1)
                if len(reads) > 400:
                    raise AssertionError("the default device was never re-read")
                return bytes(block * 2)

        again = capture.read_windows(Silent(), threading.Event(), lambda status: None, lambda *a: None,
                                     1600, 16000, 1)
        self.assertTrue(again)
        self.assertEqual(len(reads), 100)  # 100 blocks of 0.1 s


class QualityTests(RecognizerCase):
    async def test_skewed_match_needs_a_second_window(self):
        self.rec.recognize_shazam = AsyncMock(return_value=match(skew=0.05))
        first = await self.window(seed=1)
        self.assertEqual((first.action, first.reason), ("searching", "confirming"))
        second = await self.window(seed=2)
        self.assertEqual(second.action, "match")

    async def test_clean_match_is_accepted_at_once(self):
        self.rec.recognize_shazam = AsyncMock(return_value=match(skew=0.001))
        self.assertEqual((await self.window()).action, "match")

    def test_same_song_ignores_spelling_but_keeps_versions(self):
        base = {"title": "Don't Stop", "artist": "Band"}
        for title, artist in (("Don’t Stop (feat. Guest)", "Band"), ("Dont Stop", "Band & Guest"),
                              ("Don't Stop", "Band, Guest")):
            self.assertTrue(same_song(base, {"title": title, "artist": artist}), (title, artist))
        self.assertFalse(same_song(base, {"title": "Don't Stop (Remix)", "artist": "Band"}))
        self.assertFalse(same_song(base, {"title": "Don't Stop", "artist": "Other"}))
        self.assertFalse(same_song({"title": "?", "artist": "A"}, {"title": "!", "artist": "A"}))


class SmtcTests(RecognizerCase):
    env = {"HEARSHAPE_MODE": "auto"}

    def setUp(self):
        super().setUp()
        watcher = WindowsMediaWatcher(threading.Event(), enabled=False)
        watcher._update(clean_media_metadata("Claimed", "Windows", "Spotify.exe", duration=200))
        watcher.consume_track_change()
        self.rec.media_watcher = watcher

    async def test_title_contradicted_by_audio_is_dropped_and_never_learned(self):
        self.rec.recognize_shazam = AsyncMock(return_value=match("Actually Playing", "Someone"))
        self.assertEqual((await self.window(seed=1)).song["title"], "Claimed")
        self.rec._locked_since -= 10
        checked = await self.window(seed=2)
        self.assertEqual(checked.song["title"], "Actually Playing")
        self.assertEqual((await self.window(seed=3)).song["title"], "Actually Playing")
        self.assertIsNone(await self.rec.recognize_smtc_instant())

    async def test_another_edition_of_the_title_counts_as_agreement(self):
        watcher = self.rec.media_watcher
        watcher._update(clean_media_metadata("Claimed - Remastered 2011", "Windows", "Spotify.exe", duration=200))
        watcher.consume_track_change()
        self.rec.recognize_shazam = AsyncMock(return_value=match("Claimed", "Windows"))
        first = await self.window(seed=1)
        self.rec._locked_since -= 10
        checked = await self.window(seed=2)
        self.assertEqual((checked.action, checked.reason), ("locked_keep", "smtc_confirmed"))
        self.assertEqual(checked.song["title"], first.song["title"])
        self.assertIsNotNone(await self.rec.recognize_smtc_instant())

    async def test_one_skewed_hit_does_not_replace_the_windows_title(self):
        self.rec.recognize_shazam = AsyncMock(return_value=match("Wrong", "Guess", skew=0.05))
        await self.window(seed=1)
        self.rec._locked_since -= 10
        once = await self.window(seed=2)
        self.assertEqual((once.reason, once.song["title"]), ("confirming", "Claimed"))
        self.assertIsNotNone(await self.rec.recognize_smtc_instant())
        self.rec._locked_since -= 10
        self.assertEqual((await self.window(seed=3)).song["title"], "Wrong")

    async def test_unrecognized_audio_keeps_the_windows_title_without_learning(self):
        self.rec.recognize_shazam = AsyncMock(return_value=None)
        for seed in range(5):
            self.rec._locked_since -= 10
            outcome = await self.window(seed=seed)
            self.assertEqual(outcome.song["title"], "Claimed")
        await asyncio.sleep(0.05)
        self.assertEqual(self.catalog.learned_count, 0)
        self.assertEqual(self.rec.recognize_shazam.await_count, 2)


class StabilityTests(RecognizerCase):
    async def test_network_failure_keeps_the_track_and_counts_no_miss(self):
        self.rec._lock_track(match(), 1)
        self.rec.mark_reverify("inter_track_boundary")
        self.rec.recognize_shazam = AsyncMock(side_effect=aiohttp.ClientConnectionError)
        for seed in range(6):
            outcome = await self.window(seed=seed)
            self.assertEqual((outcome.action, outcome.reason), ("locked_keep", "network"))
        self.assertEqual(self.rec.locked_song["title"], "Track")
        self.assertEqual(self.rec.segment_misses, 0)

    async def test_pause_after_429_is_not_a_miss(self):
        self.rec.recognize_shazam = AsyncMock(side_effect=ShazamRateLimited(60))
        await self.window(seed=1)
        self.assertIs(await self.rec.lookup_shazam(b"x"), SHAZAM_UNAVAILABLE)
        self.assertEqual(self.rec.segment_misses, 0)

    async def test_slow_answer_does_not_overwrite_a_newer_lock(self):
        async def slow(_wav):
            self.rec._lock_track(match("Newer", "Event"), 1)
            return match("Older", "Audio")

        self.rec.recognize_shazam = slow
        outcome = await self.window()
        self.assertEqual((outcome.reason, outcome.song["title"]), ("superseded", "Newer"))

    async def test_restart_restores_the_locked_track(self):
        self.rec._lock_track(match(), 7)
        self.rec.current_segment_id = 7
        self.rec._rescue_cursor = 2
        fresh = Recognition(None, None, self.catalog)
        fresh.restore_session(self.rec.export_session())
        self.assertEqual((fresh.locked_song["title"], fresh.current_segment_id, fresh._rescue_cursor),
                         ("Track", 7, 2))

    async def test_weak_micro_dip_costs_no_request(self):
        self.rec.recognize_shazam = AsyncMock(return_value=match())
        await self.window(seed=1)
        await self.window(seed=1)
        self.rec.recognize_shazam.reset_mock()
        outcome = await self.window(seed=1, soft_boundary=True)
        self.assertEqual(outcome.reason, "weak_trigger")
        self.rec.recognize_shazam.assert_not_awaited()

    async def test_confirmed_track_is_checked_less_often(self):
        self.rec._lock_track(match(), 1)
        first = self.rec._locked_heartbeat_interval()
        self.rec.recognize_shazam = AsyncMock(return_value=match())
        self.rec.next_locked_recheck = 0.0
        await self.window()
        self.assertGreater(self.rec._locked_heartbeat_interval(), first)

    def test_silent_whisper_worker_is_killed(self):
        stop = threading.Event()
        proc = SimpleNamespace(
            stdout=SimpleNamespace(readline=lambda: (stop.wait(5), "")[1]),
            kill=stop.set,
        )
        started = time.monotonic()
        self.assertEqual(whisper_worker._readline_with_timeout(proc, 0.2), "")
        self.assertTrue(stop.is_set())
        self.assertLess(time.monotonic() - started, 3)

    def test_unexpected_capture_error_reopens_the_stream(self):
        stop = threading.Event()
        statuses = []
        calls = []

        class Boom:
            def __init__(self):
                calls.append(1)
                if len(calls) > 1:
                    stop.set()
                raise RuntimeError("driver bug")

        with patch.object(capture.pyaudio, "PyAudio", Boom):
            capture.capture_audio(stop, statuses.append, lambda *a: None)
        self.assertEqual(len(calls), 2)


class WhisperExitTests(unittest.TestCase):
    def test_exit_does_not_wait_for_a_transcription_in_progress(self):
        worker = whisper_worker._WhisperWorker("python")
        proc = MagicMock()
        proc.poll.return_value = None
        worker._proc = proc
        busy, release = threading.Event(), threading.Event()
        proc.kill.side_effect = release.set  # killing the child is what ends the transcription

        def transcribe():
            with worker._lock:
                busy.set()
                release.wait(10.0)

        holder = threading.Thread(target=transcribe, daemon=True)
        holder.start()
        busy.wait(2.0)
        started = time.monotonic()
        worker.close()
        self.assertLess(time.monotonic() - started, 3.0)


class SharedLimitTests(unittest.IsolatedAsyncioTestCase):
    async def test_own_request_budget_is_not_treated_as_a_429(self):
        with patch.dict(os.environ, {}, clear=True):
            rec = Recognition(None, None, None)
        rec.recognize_shazam = AsyncMock(side_effect=ShazamBudgetSpent(20.0))
        self.assertIs(await rec.lookup_shazam(b"x"), SHAZAM_SKIPPED)
        self.assertEqual((rec.shazam_rate_limits, rec.shazam_retry_in()), (0, 0.0))
        self.assertFalse(rec.shazam_ready())

    async def test_country_rotates_through_the_whole_list(self):
        client = ShazamHTTPClient(None)
        url = "https://amp.shazam.com/discovery/v5/en-US/GB/iphone/-/tag/1/2"
        seen = {client._candidate_urls(url)[0][1].split("/en-US/")[1][:2] for _ in range(16)}
        self.assertEqual(len(seen), 8)


class UiStateTests(unittest.TestCase):
    def test_search_state_explains_why_there_is_no_title(self):
        state = SimpleNamespace(search_state="", unmatched_attempts=0)
        for _ in range(3):
            app.update_search_state(state, RecognitionOutcome(action="searching", reason="no_match"))
        self.assertEqual(state.search_state, "searching")
        app.update_search_state(state, RecognitionOutcome(action="searching", reason="no_match"))
        self.assertEqual(state.search_state, "not_found")
        app.update_search_state(state, RecognitionOutcome(action="searching", reason="network"))
        self.assertEqual(state.search_state, "network")
        app.update_search_state(state, RecognitionOutcome(action="match"))
        self.assertEqual((state.search_state, state.unmatched_attempts), ("", 0))
        app.update_search_state(state, RecognitionOutcome(action="locked_keep", reason="network"))
        state.playback_state = "playing"
        self.assertEqual(snapshot_search_state(state), "network")

    def test_windows_title_is_offered_only_while_identifying(self):
        watcher = WindowsMediaWatcher(threading.Event(), enabled=False)
        watcher._update(clean_media_metadata("Song", "Artist", "Spotify.exe"))
        state = SimpleNamespace(current=None, playback_state="identifying", privacy_mode=False,
                                visual_media=watcher, origin=None)
        self.assertEqual(preliminary_hint(state)["title"], "Song")
        state.privacy_mode = True
        self.assertIsNone(preliminary_hint(state))
        state.privacy_mode, state.current = False, match()
        self.assertIsNone(preliminary_hint(state))


class LocalServerTests(unittest.TestCase):
    def test_only_the_companion_extension_is_accepted(self):
        self.assertTrue(is_companion_origin(f"chrome-extension://{COMPANION_CHROME_ID}"))
        self.assertFalse(is_companion_origin("chrome-extension://" + "a" * 32))
        with patch.dict(session_store._firefox_companion, {"origin": "", "seen": float("-inf")}):
            self.assertTrue(is_companion_origin("moz-extension://first"))
            self.assertFalse(is_companion_origin("moz-extension://second"))
            # Firefox restarted and gave the companion a new id.
            session_store._firefox_companion["seen"] -= 61
            self.assertTrue(is_companion_origin("moz-extension://second"))

    def test_busy_port_is_reported_instead_of_crashing(self):
        with socket.socket() as other:
            other.bind(("127.0.0.1", 0))
            other.listen()
            port = other.getsockname()[1]
            with patch.object(app, "hearshape_answers", return_value=False), patch("sys.stderr"):
                self.assertEqual(app.check_port("127.0.0.1", port), 1)
            with patch.object(app, "hearshape_answers", return_value=True), \
                 patch.object(app.webbrowser, "open") as opened:
                self.assertEqual(app.check_port("127.0.0.1", port), 0)
                opened.assert_called_once()
        self.assertIsNone(app.check_port("127.0.0.1", port))


class PrivateOriginTests(unittest.IsolatedAsyncioTestCase):
    async def test_the_source_window_is_kept_out_of_state_while_private(self):
        watcher = MagicMock()
        origin = {"process": "browser.exe", "window_title": "Secret call", "url": "https://example.com/private",
                  "domain": "example.com"}
        host = SimpleNamespace(state=SimpleNamespace())
        with patch.object(app, "AudioOriginWatcher", watcher),                 patch.object(app, "WindowsMediaWatcher"),                 patch.object(app, "capture_audio"),                 patch.object(app, "supervise_recognition", AsyncMock()),                 patch.object(app, "schedule_yamnet_download"),                 patch.object(app, "setup_logging"),                 patch.object(app, "close_session_log"):
            async with app.lifespan(host):
                report = watcher.call_args.kwargs["on_change"]
                host.state.privacy_mode = False
                report(dict(origin))
                await asyncio.sleep(0.05)
                self.assertEqual(host.state.origin["url"], origin["url"])
                host.state.privacy_mode = True
                report(dict(origin))
                await asyncio.sleep(0.05)
                self.assertNotIn("Secret call", json.dumps(host.state.origin))
                self.assertNotIn("example.com/private", json.dumps(host.state.origin))


class ModelFallbackTests(unittest.TestCase):
    def test_model_files_placed_by_hand_are_used_without_any_download(self):
        with tempfile.TemporaryDirectory() as folder:
            onnx, csv = model_manager.yamnet_paths(Path(folder))
            onnx.write_bytes(b"m" * 1_100_000)
            csv.write_bytes(b"c" * 3_000)
            hashes = {"HEARSHAPE_YAMNET_ONNX_SHA256": hashlib.sha256(onnx.read_bytes()).hexdigest(),
                      "HEARSHAPE_YAMNET_CLASS_MAP_SHA256": hashlib.sha256(csv.read_bytes()).hexdigest()}
            with patch.dict(os.environ, hashes),                     patch.object(model_manager, "_download_file", side_effect=AssertionError("network used")):
                self.assertTrue(model_manager.has_valid_yamnet(Path(folder)))
                self.assertTrue(model_manager.download_yamnet_model(Path(folder)))


class QuotaTests(RecognizerCase):
    """Shazam allows only a handful of requests per few minutes: the next song must not wait for them."""

    async def _show_song(self):
        self.rec.recognize_shazam = AsyncMock(return_value=match())
        self.assertEqual((await self.window(seed=1)).action, "match")

    def _next_check_in(self) -> float:
        return round(self.rec.next_locked_recheck - time.monotonic(), 6)  # drop float noise

    async def test_unheard_recheck_of_the_same_sound_is_not_repeated_within_seconds(self):
        await self._show_song()
        self.rec.recognize_shazam = AsyncMock(return_value=None)
        self.rec.next_locked_recheck = 0.0
        outcome = await self.window(seed=2)
        self.assertEqual(outcome.reason, "acoustic_continuity_keep")
        self.assertGreater(self._next_check_in(), 40.0)

    async def test_shown_song_is_rarely_rechecked_after_a_rate_limit(self):
        await self._show_song()
        self.rec.recognize_shazam = AsyncMock(side_effect=ShazamRateLimited(60))
        self.rec.next_locked_recheck = 0.0
        await self.window(seed=2)
        self.assertGreater(self._next_check_in(), 140.0)

        # The pause is over and Shazam answers again: still sparing for a while.
        self.rec.shazam_pause_until = 0.0
        self.rec.recognize_shazam = AsyncMock(return_value=match())
        self.rec.next_locked_recheck = 0.0
        await self.window(seed=3)
        self.assertGreater(self._next_check_in(), 140.0)

        self.rec.rate_limited_at -= 700.0
        self.assertLess(self.rec._locked_heartbeat_interval(), 100.0)

    async def test_rate_limit_does_not_delay_the_search_for_a_song_under_rain(self):
        self.rec._lock_track({**match("Rain", "Nature"), "kind": "ambient"}, 1)
        self.rec.next_locked_recheck = time.monotonic() + 5.0
        self.rec.recognize_shazam = AsyncMock(side_effect=ShazamRateLimited(60))
        await self.rec.lookup_shazam(b"clip")
        self.assertLess(self._next_check_in(), 10.0)

    async def test_unheard_song_after_a_pause_is_asked_about_again_soon(self):
        await self._show_song()
        self.rec.rate_limited_at = time.monotonic()
        self.rec.next_locked_recheck = time.monotonic() + 150.0
        self.rec.recognize_shazam = AsyncMock(return_value=None)
        outcome = await self.window(seed=2, segment=2, boundary=True)
        self.assertEqual(outcome.reason, "acoustic_continuity_keep")
        self.assertLessEqual(self._next_check_in(), 45.0)

    def test_usual_slowed_speeds_are_among_the_first_filters(self):
        for side in (0.28, 0.01):  # stereo and mono
            noisy = AudioCondition(True, side, 0.26, 0.87, 1547.0, 0.38)
            first = [variant.name for variant in build_rescue_plan(noisy)[:4]]
            self.assertIn("slowed_115", first)
            self.assertIn("slowed_125", first)
        bright = AudioCondition(True, 0.28, 0.26, 0.87, 2600.0, 0.38)
        names = [variant.name for variant in build_rescue_plan(bright)]
        self.assertLess(names.index("spedup_085"), names.index("slowed_115"))


class UnheardRecheckTests(RecognizerCase):
    """Shazam naming nothing is weak proof that the song on screen stopped."""

    def setUp(self):
        super().setUp()
        patcher = patch("recognition.REVERIFY_ASK_GAPS", (0.0, 0.0))  # the spacing is DoubtedTitleTests' matter
        patcher.start()
        self.addCleanup(patcher.stop)

    async def test_player_reporting_another_track_is_believed_at_once(self):
        self.rec.recognize_shazam = AsyncMock(return_value=match())
        await self.window(seed=1)
        self.rec.mark_reverify("smtc_change")
        self.rec.recognize_shazam = AsyncMock(return_value=None)
        for seed in (2, 3, 4):  # a pause and a change of sound do not take the player's word back
            await self.window(seed=seed, segment=2, freqs=(1100, 1700, 2600), boundary=seed == 2)
        self.assertIsNone(self.rec.locked_song)

    async def _go_unheard(self):
        """A song on screen, then a pause and a few checks that name nothing."""
        self.rec.recognize_shazam = AsyncMock(return_value=match())
        await self.window(seed=1)
        self.rec.recognize_shazam = AsyncMock(return_value=None)
        for seed in (2, 3, 4):
            await self.window(seed=seed, segment=2, freqs=(1100, 1700, 2600), boundary=seed == 2)
        self.assertEqual((self.rec.locked_song or {}).get("title"), "Track")

    async def test_unheard_title_goes_even_while_shazam_is_paused(self):
        await self._go_unheard()
        self.rec.shazam_pause_until = time.monotonic() + 120.0
        self.rec._reverify_started -= 60.0
        await self.window(seed=5, segment=2, freqs=(1100, 1700, 2600))
        self.assertIsNone(self.rec.locked_song)

    async def test_another_song_named_by_its_words_replaces_the_unheard_one(self):
        await self._go_unheard()
        self.rec._lyrics_result = (2, self.rec._lock_generation, match("Other", "Singer"))
        outcome = await self.window(seed=5, segment=2, freqs=(1100, 1700, 2600))
        self.assertEqual((outcome.reason, self.rec.locked_song["title"]), ("lyrics", "Other"))

    async def test_words_of_the_shown_song_confirm_it(self):
        await self._go_unheard()
        self.rec._lyrics_result = (2, self.rec._lock_generation, match())
        await self.window(seed=5, segment=2, freqs=(1100, 1700, 2600))
        self.assertEqual(self.rec.locked_song["title"], "Track")
        self.assertFalse(self.rec._reverify_pending)

    async def test_playing_song_survives_a_few_quick_unheard_checks(self):
        self.rec.recognize_shazam = AsyncMock(return_value=match())
        await self.window(seed=1)
        self.rec.recognize_shazam = AsyncMock(return_value=None)
        louder = (1100, 1700, 2600)  # a pause, then a section of the same song that sounds quite different
        await self.window(seed=2, segment=2, freqs=louder, boundary=True)
        for seed in (3, 4, 5):
            await self.window(seed=seed, segment=2, freqs=louder)
        self.assertGreaterEqual(self.rec.recognize_shazam.await_count, 3)
        self.assertEqual((self.rec.locked_song or {}).get("title"), "Track")

        # Still unheard well later: now the title goes.
        self.rec._reverify_started -= 60.0
        await self.window(seed=6, segment=2, freqs=louder)
        self.assertIsNone(self.rec.locked_song)


class DoubtedTitleTests(RecognizerCase):
    """A title in doubt: what it costs in requests, and what the length of the song tells."""

    LOUDER = (1100, 1700, 2600)

    def setUp(self):
        super().setUp()
        self.clock = 1000.0
        patcher = patch("recognition.time", SimpleNamespace(monotonic=lambda: self.clock, perf_counter=time.perf_counter))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.rec._segment_started = self.clock  # the constructor read the real clock
        self.asked = []  # seconds of sound in each request
        self.answer = None

        async def shazam(clip):
            with wave.open(io.BytesIO(clip)) as audio:
                self.asked.append(audio.getnframes() / audio.getframerate())
            return self.answer and dict(self.answer)

        self.rec.recognize_shazam = shazam

    async def _show(self, offset=30.0):
        self.answer = {**match(), "duration": 220, "offset": offset}
        await self.window(seed=1)
        self.answer, self.asked = None, []

    async def _after_a_pause(self, seconds, segment=2):
        """Windows as capture sends them after a pause: every 1.8 s, growing to 12 s, every third only 6 s."""
        heard, n = 0.0, 0
        while heard < seconds:
            length = min(6.0 if n % 3 == 2 else 12.0, 2.6 + heard)
            await self.window(length, seed=int(self.clock * 10), segment=segment,
                              freqs=self.LOUDER, boundary=heard == 0.0)
            self.clock += 1.8
            heard, n = heard + 1.8, n + 1

    async def test_a_change_without_a_pause_is_asked_about_with_the_new_sound_only(self):
        await self._show()
        await self.window(seed=2)  # still the same song: the drift detector settles
        self.clock += 20.0  # it plays on, so the window of the change reaches back into it
        self.asked = []
        for n in range(8):
            await self.window(12.0, seed=700 + n, freqs=self.LOUDER)
            self.clock += 1.8
        self.assertEqual(len(self.asked), 2, self.asked)
        self.assertLessEqual(max(self.asked), 10.0, self.asked)

    async def test_a_replayed_song_is_not_taken_for_a_finished_one(self):
        await self._show(offset=150.0)
        self.clock += 30.0
        outcome = await self.window(seed=7, segment=2, boundary=True)  # started over: it sounds the same
        self.assertEqual(outcome.reason, "acoustic_continuity_keep")
        self.clock += 60.0
        await self._after_a_pause(16.0, segment=3)
        self.assertEqual((self.rec.locked_song or {}).get("title"), "Track")

    async def test_pauses_every_few_seconds_do_not_keep_a_title_for_good(self):
        await self._show()
        spent = None  # requests made while the title was up
        for n in range(34):
            await self.window(2.6 if n % 2 == 0 else 4.4, seed=500 + n, segment=2 + n // 2,
                              freqs=self.LOUDER, boundary=n % 2 == 0)
            self.clock += 1.8
            if spent is None and self.rec.locked_song is None:
                spent = len(self.asked)
        self.assertIsNone(self.rec.locked_song)
        self.assertLessEqual(spent, 7)

    async def test_rain_heard_over_the_song_does_not_remove_it(self):
        await self._show()
        self.answer = {**match("Rain Sounds", "Nature"), "kind": "ambient"}
        await self._after_a_pause(70.0)
        self.assertEqual((self.rec.locked_song or {}).get("title"), "Track")

    async def test_a_long_unheard_stretch_costs_three_requests_with_growing_sound(self):
        await self._show()
        await self._after_a_pause(43.0)
        self.assertEqual(len(self.asked), 3, self.asked)
        self.assertGreaterEqual(self.asked[0], 5.0)
        self.assertGreaterEqual(self.asked[1], 7.0)
        self.assertGreaterEqual(self.asked[2], 10.0)
        self.assertEqual((self.rec.locked_song or {}).get("title"), "Track")

        await self._after_a_pause(8.0)
        self.assertIsNone(self.rec.locked_song)

    def _filters_sent(self, answer=lambda name: None):
        """What each request that reached Shazam was filtered with ("" = as it sounds)."""
        from audio_rescue import apply_rescue_variant

        applied, sent = [""], []
        recognize_window = self.rec.recognize_window

        def spy(raw, rate, channels, name):
            applied[0] = name
            return apply_rescue_variant(raw, rate, channels, name)

        async def window(*args, **kwargs):
            applied[0] = ""  # a filter computed for a held request is never sent
            return await recognize_window(*args, **kwargs)

        async def shazam(clip):
            sent.append(applied[0])
            return answer(applied[0])

        self.rec.recognize_window, self.rec.recognize_shazam = window, shazam
        patcher = patch("recognition.apply_rescue_variant", spy)
        patcher.start()
        self.addCleanup(patcher.stop)
        return sent

    async def test_after_a_pause_a_cleaning_filter_joins_the_second_request(self):
        await self._show()
        sent = self._filters_sent(lambda name: match("Other", "Singer") if name == "noise_shield" else None)
        await self._after_a_pause(14.0)
        self.assertEqual((self.rec.locked_song or {}).get("title"), "Other", sent)

    async def test_a_doubted_title_is_first_asked_about_at_its_own_speed(self):
        await self._show()
        sent = self._filters_sent()
        plan = [RESCUE_VARIANTS["slowed_115"], RESCUE_VARIANTS["noise_shield"]]
        with patch("recognition.build_rescue_plan", return_value=plan):
            await self._after_a_pause(14.0)
        self.assertEqual(sent, ["", ""])

    async def test_a_title_is_marked_once_a_check_has_not_heard_it(self):
        await self._show()
        self.assertFalse(self.rec.title_in_doubt)
        await self._after_a_pause(12.0)
        self.assertTrue(self.rec.title_in_doubt)
        self.answer = match()
        self.clock += 12.0
        await self._after_a_pause(8.0, segment=3)
        self.assertFalse(self.rec.title_in_doubt)

    async def test_a_title_is_marked_when_no_check_can_be_made_for_a_while(self):
        await self._show()
        self.rec.lookup_shazam = AsyncMock(return_value=SHAZAM_SKIPPED)
        await self._after_a_pause(6.0)
        self.assertFalse(self.rec.title_in_doubt)
        await self._after_a_pause(8.0)
        self.assertTrue(self.rec.title_in_doubt)

    async def test_a_doubtful_new_name_gets_its_second_hearing_at_once(self):
        await self._show()
        self.answer = match("Other", "Singer", skew=0.03)
        await self._after_a_pause(8.0)
        self.assertEqual((self.rec.locked_song or {}).get("title"), "Other")
        self.assertEqual(len(self.asked), 2)

    async def test_ever_changing_doubtful_names_do_not_keep_the_old_title_for_good(self):
        await self._show()
        names = iter("ABCDEFGH")
        self.rec.recognize_shazam = AsyncMock(side_effect=lambda clip: match(next(names), "Singer", skew=0.03))
        await self._after_a_pause(52.0)
        self.assertIsNone(self.rec.locked_song)

    async def test_a_title_goes_quickly_once_the_song_is_over_by_its_length(self):
        await self._show(offset=200.0)
        self.clock += 30.0  # the 220 s track has ended
        await self._after_a_pause(18.0)
        self.assertIsNone(self.rec.locked_song)


class SmallFixTests(unittest.TestCase):
    def test_cut_off_wav_is_not_reported_as_complete(self):
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(RATE)
            out.writeframes(pcm(3.0))
        data = buffer.getvalue()
        _, _, meta = decode_audio_file_with_meta(data[: len(data) // 2], "cut.wav")
        self.assertTrue(meta["truncated"])
        _, _, meta = decode_audio_file_with_meta(data, "whole.wav")
        self.assertFalse(meta["truncated"])

    def test_settings_file_with_huge_or_non_finite_numbers_still_loads(self):
        for value in (float("inf"), float("nan"), 10 ** 400):
            config = visual_settings.normalize_config(
                {"overlay": {"fontWeight": value}, "widget": {"x": value, "y": value}}
            )
            self.assertEqual(config["overlay"]["fontWeight"], 700)

    def test_mono_audio_is_never_labelled_voice_cancelled(self):
        condition = analyze_audio_condition(pcm(4.0), RATE, 1)
        names = [v.name for v in build_rescue_plan(condition, "auto", sticky_hint="voice_cancel")]
        self.assertNotIn("voice_cancel", names)


class LoadTests(unittest.IsolatedAsyncioTestCase):
    def test_spectrum_is_computed_only_while_a_window_is_open(self):
        stream_args = dict(device_index=0, channels=1, rate=16000, block=1600)
        frames, open_windows = [], []

        def on_viz(frame):
            frames.append(frame)

        on_viz.wanted = lambda: bool(open_windows)
        audio = MagicMock()
        stream = capture._CallbackAudioStream(audio, on_viz=on_viz, **stream_args)
        self.addCleanup(stream.close)
        feed = audio.open.call_args.kwargs["stream_callback"]
        feed(bytes(1066), 533, None, 0)
        time.sleep(0.4)
        self.assertEqual(frames, [])
        open_windows.append("window")
        feed(bytes(1066), 533, None, 0)
        deadline = time.monotonic() + 3.0
        while not frames and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(len(frames), 1)

    async def test_scene_is_classified_less_often_under_a_locked_track(self):
        calls = []

        class Classifier:
            def classify(self, raw, rate, channels):
                calls.append(raw)
                return SimpleNamespace(detections=[])

        recognizer = SimpleNamespace(
            locked_song=match(),
            recognize_window=AsyncMock(return_value=SimpleNamespace(
                action="locked_keep", song=None, layer=None, reason="", track_changed=False, rescue_variant="")),
        )
        state = SimpleNamespace(
            revision=1, current=None, history=[], clients=set(), status="", playback_state="playing", notice="",
            scene_graph=MagicMock(), classifier=Classifier(), origin_watcher=None, privacy_mode=False,
            last_scene_at=time.monotonic(),
        )

        async def run_window(meta):
            windows = asyncio.Queue()
            await windows.put((1, datetime.now(), time.monotonic(), bytes(3200), 16000, 1, meta, False))
            task = asyncio.create_task(process_windows(state, windows, recognizer))
            await asyncio.sleep(0.2)
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

        await run_window({})
        self.assertEqual(len(calls), 0)
        await run_window({"boundary": True})
        self.assertEqual(len(calls), 1)
        state.last_scene_at -= 10.0
        await run_window({})
        self.assertEqual(len(calls), 2)

    def test_windows_media_is_polled_every_700_ms(self):
        self.assertIn("Start-Sleep -Milliseconds 700", media_session._PS_SMTC_SCRIPT)


class DatasetMetricsTests(unittest.IsolatedAsyncioTestCase):
    async def test_hits_wrong_titles_and_false_positives_are_counted(self):
        answers = iter([match("Right", "Band"), match("Wrong", "Band"), match("Ghost", "Band")])

        class Fake:
            def __init__(self):
                self.song = next(answers)

            async def recognize_window(self, *args, **kwargs):
                return RecognitionOutcome(action="match", song=self.song)

            def close(self):
                pass

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("a.wav", "b.wav", "talk.wav"):
                with wave.open(str(root / name), "wb") as out:
                    out.setnchannels(1)
                    out.setsampwidth(2)
                    out.setframerate(RATE)
                    out.writeframes(pcm(3.0))
            (root / "manifest.json").write_text(json.dumps([
                {"file": "a.wav", "title": "Right", "artist": "Band"},
                {"file": "b.wav", "title": "Other", "artist": "Band"},
                {"file": "talk.wav", "title": None},
            ]), encoding="utf-8")
            with patch("builtins.print"):
                report = await benchmark.evaluate_dataset(root, Fake, pace=False)
        self.assertEqual((report["hits"], report["wrong"], report["false_positives"], report["hit_rate"]),
                         (1, 1, 1, 50.0))


if __name__ == "__main__":
    unittest.main()

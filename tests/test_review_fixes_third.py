"""Regressions for the third batch of the 2026-12 bug review."""

import asyncio
import json
import os
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent)]

import numpy as np

import app as app_module
from app import app as fastapi_app
import audio_origin
from audio_ontology import map_audioset_label
from audio_origin import AudioOriginWatcher
import capture
import enrichment
import legacy_names
from local_catalog import LocalCatalog
import model_manager
from recognition import Recognition
from session_store import (
    _persist_history_archive, _snapshot_payload, get_melody_snapshot_store, read_history_archive, set_persist_history,
)
import whisper_worker
from test_melody_matcher import SONG_A, _synth_melody
import test_review_fixes_release as second_batch


class ThirdBatchTests(unittest.IsolatedAsyncioTestCase):
    _asgi_request_full = second_batch.RouteFixTests._asgi_request_full
    _asgi_request = second_batch.RouteFixTests._asgi_request
    _same_origin_headers = second_batch.RouteFixTests._same_origin_headers
    _post = second_batch.RouteFixTests._post
    _record = second_batch.RouteFixTests._record
    _archived = second_batch.RouteFixTests._archived

    def setUp(self):
        second_batch.RouteFixTests.setUp(self)

    def test_remote_covers_are_hidden_until_setup_is_confirmed(self):
        st = fastapi_app.state
        st.setup_completed, st.offline_mode = False, False
        st.current = {"title": "T", "artist": "A", "cover": "https://is1-ssl.mzstatic.com/a.jpg"}
        payload = _snapshot_payload(st)
        self.assertFalse(payload["current"].get("cover"))
        self.assertFalse(payload["offline_mode"])  # the stored choice is still published

    def test_an_unreadable_archive_is_never_overwritten(self):
        st = fastapi_app.state
        old = [{"title": "Last Week", "artist": "A", "time": "10:00:00"}]
        st.history_archive_path.write_text(json.dumps(old), "utf-8")
        st.persist_history = False
        real = Path.read_text

        def locked(path, *args, **kwargs):
            if path == st.history_archive_path:
                raise PermissionError("locked")
            return real(path, *args, **kwargs)

        with mock.patch.object(Path, "read_text", locked):
            set_persist_history(st, True)
            self._record("Today")
            _persist_history_archive(st)
        self.assertEqual(self._archived(), ["Last Week"])
        _persist_history_archive(st)
        self.assertEqual(self._archived(), ["Today", "Last Week"])

    def test_an_archive_with_a_bom_is_read_not_set_aside(self):
        path = fastapi_app.state.history_archive_path
        path.write_text(json.dumps([{"title": "T"}]), "utf-8-sig")
        self.assertEqual(read_history_archive(path), [{"title": "T"}])

    async def test_tracks_learned_while_indexing_survive(self):
        steps = []

        class Old:
            def save_cache(self):
                steps.append("old saved")

        class New:
            library_count = 1

            def __init__(self, folder, stop, cache_path=None):
                self.loaded_after = None
                steps.append("indexed")

            def attach_cache(self, path):
                self.loaded_after = list(steps)

        fastapi_app.state.catalog = Old()
        (self.tmp / "music").mkdir()
        before = set(threading.enumerate())
        with mock.patch.object(app_module, "LocalCatalog", New):
            await self._post("/api/library/index", {"path": str(self.tmp / "music")})
            for thread in set(threading.enumerate()) - before:
                thread.join(5)
        # The old cache is written after indexing and before the new catalog reads it.
        self.assertEqual(fastapi_app.state.catalog.loaded_after, ["indexed", "old saved"])

    def test_bad_port_in_a_remote_url_is_rejected_quietly(self):
        for check in (enrichment.is_safe_cover_url, enrichment.is_safe_preview_url):
            self.assertFalse(check("https://is1-ssl.mzstatic.com:99999/a.jpg"))

    def test_one_unreadable_file_does_not_stop_the_rest_of_the_migration(self):
        old, new = self.tmp / "SongSnap", self.tmp / "HearShape"
        new.mkdir()
        for name in ("library", "models"):
            (old / name).mkdir(parents=True)
        (old / "library" / "bad.wav").write_bytes(b"bad")
        (old / "models" / "good.bin").write_bytes(b"good")
        real = legacy_names.shutil.copy2

        def copy(source, target, **kwargs):
            if Path(source).name == "bad.wav":
                raise PermissionError("locked")
            return real(source, target, **kwargs)

        with mock.patch.object(legacy_names.shutil, "copy2", copy):
            legacy_names.adopt_legacy_install(new)
        self.assertEqual((new / "models" / "good.bin").read_bytes(), b"good")
        self.assertFalse((new / ".legacy_adopted").exists())
        legacy_names.adopt_legacy_install(new)
        self.assertTrue((new / "library" / "bad.wav").exists())
        self.assertTrue((new / ".legacy_adopted").exists())

    async def test_a_25th_theme_is_refused_instead_of_dropped(self):
        st = fastapi_app.state
        themes = {f"T{i}": {"x": 1} for i in range(25)}
        bundle = {"schema": "hearshape-settings-bundle/v1", "sections": {"themes": themes}}
        before = dict(st.visual_config.get("themes") or {})
        reply = await self._asgi_request("POST", "/api/settings/import", headers=self._same_origin_headers(),
                                         body=json.dumps({"bundle": bundle}).encode())
        self.assertEqual(reply[0], 400)
        self.assertEqual(dict(st.visual_config.get("themes") or {}), before)

    async def test_collection_import_keeps_more_than_200_tracks(self):
        rows = [{"title": f"T{i}", "artist": "A"} for i in range(300)]
        bundle = {"schema": "hearshape-settings-bundle/v1", "sections": {"collections": {"Big": rows}}}
        await self._post("/api/settings/import", {"bundle": bundle})
        self.assertEqual(len(fastapi_app.state.collections["Big"]), 300)

    async def test_a_buffer_snapshot_cannot_be_searched_without_a_ui_session(self):
        store = get_melody_snapshot_store(fastapi_app.state)
        snap = store.create(samples=np.zeros(16000 * 5), rate=16000, peaks=[], duration_sec=5.0, owner_sid="owner")
        reply = await self._asgi_request("POST", "/api/recognize-melody", headers=self._same_origin_headers() | {"content-type": "application/json"},
                                         body=json.dumps({"snapshot_id": snap["id"], "mode": "local_only"}).encode())
        self.assertEqual(reply[0], 403)


class SmallFixTests(unittest.IsolatedAsyncioTestCase):
    def test_music_labels_are_not_sound_effects_or_typing(self):
        for label in ("Pop music", "Keyboard (musical)", "Wind instrument, woodwind instrument"):
            self.assertEqual(map_audioset_label(label).category, "music", label)
        self.assertEqual(map_audioset_label("Computer keyboard").category, "digital")

    async def test_exact_file_search_skips_melody_matching(self):
        class Local:
            index = {}

            def recognize_melody(self, *args):
                raise AssertionError("melody match is not an exact recording")

        rec = Recognition(None, None, Local())
        rec.rescue_mode = "off"
        rec.lookup_shazam = mock.AsyncMock(return_value=None)
        rec._run_fallbacks = mock.AsyncMock(return_value=None)
        self.assertIsNone(await rec.recognize_file(np.zeros(16000 * 6), 16000, allow_cover_fallbacks=False))

    async def test_concurrent_searches_do_not_share_the_block_reason(self):
        rec = Recognition(None, None, None)
        first_set = asyncio.Event()

        async def blocked():
            rec.last_file_block_reason = "privacy_speech_skip"
            first_set.set()
            await asyncio.sleep(0)
            return rec.last_file_block_reason

        async def clean():
            await first_set.wait()
            rec.last_file_block_reason = ""
            return rec.last_file_block_reason

        self.assertEqual(await asyncio.gather(blocked(), clean()), ["privacy_speech_skip", ""])

    def test_two_model_downloads_run_one_after_the_other(self):
        running, overlap = [], []

        def download(model_dir, *, offline):
            running.append(1)
            overlap.append(len(running))
            time.sleep(0.05)
            running.pop()
            return True

        with mock.patch.object(model_manager, "_download_yamnet_files", download):
            threads = [threading.Thread(target=model_manager.download_yamnet_model) for _ in range(3)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(5)
        self.assertEqual(overlap, [1, 1, 1])

    def test_a_dead_helper_is_started_again(self):
        watcher = AudioOriginWatcher(threading.Event())
        runs = []
        watcher._run_helper = lambda: runs.append(1) or len(runs) < 3
        watcher._stop.wait = lambda delay: False
        watcher._run()
        self.assertEqual(len(runs), 3)

    async def test_recognition_restarts_after_a_crash(self):
        runs = []

        async def flaky(*args):
            runs.append(1)
            if len(runs) < 2:
                raise RuntimeError("boom")

        with mock.patch.object(app_module, "recognize_windows", flaky),                 mock.patch.object(app_module.asyncio, "sleep", mock.AsyncMock()):
            await app_module.supervise_recognition(None, threading.Event(), None, None)
        self.assertEqual(len(runs), 2)

    def test_the_visualizer_thread_exits_when_the_device_cannot_open(self):
        audio = mock.Mock()
        audio.open.side_effect = OSError("no device")
        before = set(threading.enumerate())
        with self.assertRaises(OSError):
            capture._CallbackAudioStream(audio, device_index=0, channels=2, rate=48000, block=4800, on_viz=print)
        for thread in set(threading.enumerate()) - before:
            thread.join(2)
            self.assertFalse(thread.is_alive())

    def test_a_whisper_worker_that_fails_to_start_is_not_left_running(self):
        proc = mock.Mock()
        proc.stdout.readline.return_value = "not json"
        proc.poll.return_value = None
        with mock.patch.object(whisper_worker.subprocess, "Popen", return_value=proc):
            self.assertFalse(whisper_worker._WhisperWorker("python")._ensure_started())
        proc.terminate.assert_called_once()


class SevenMediumTests(unittest.IsolatedAsyncioTestCase):
    _asgi_request_full = second_batch.RouteFixTests._asgi_request_full
    _asgi_request = second_batch.RouteFixTests._asgi_request
    _same_origin_headers = second_batch.RouteFixTests._same_origin_headers

    def setUp(self):
        second_batch.RouteFixTests.setUp(self)

    async def test_import_that_no_longer_fits_changes_nothing(self):
        st = fastapi_app.state
        st.visual_config_lock = asyncio.Lock()
        before = json.dumps(st.visual_config, sort_keys=True)
        bundle = {"schema": "hearshape-settings-bundle/v1",
                  "sections": {"visual": {"style": "obsidian"}, "collections": {"Imported": [{"title": "T", "artist": "A"}]}}}
        await st.visual_config_lock.acquire()
        request = asyncio.create_task(self._asgi_request(
            "POST", "/api/settings/import", headers=self._same_origin_headers() | {"content-type": "application/json"},
            body=json.dumps({"bundle": bundle}).encode()))
        await asyncio.sleep(0.1)
        st.collections = {f"C{i}": [] for i in range(24)}  # another tab filled the limit meanwhile
        st.visual_config_lock.release()
        reply = await request
        self.assertEqual(reply[0], 400)
        self.assertEqual(json.dumps(st.visual_config, sort_keys=True), before)
        self.assertNotIn("Imported", st.collections)

    async def _run_recognition(self, state):
        with mock.patch.object(app_module, "process_windows", mock.AsyncMock()), \
                mock.patch.object(app_module, "Recognition", mock.MagicMock()), \
                mock.patch.object(app_module, "publish"):
            await app_module.recognize_windows(state, threading.Event(), asyncio.Queue(), None)

    async def test_a_restart_does_not_index_the_library_again(self):
        catalog = mock.Mock(library_count=3)
        with mock.patch.object(app_module, "LocalCatalog", side_effect=AssertionError("indexed again")):
            await self._run_recognition(SimpleNamespace(catalog=catalog))
        catalog.save_cache.assert_called_once()

    async def test_startup_does_not_freeze_while_a_rescan_saves_the_cache(self):
        held = threading.Event()

        def rescan():
            with app_module._library_swap_lock:
                held.set()
                time.sleep(0.5)

        ticks = []

        async def ticker():
            while True:
                ticks.append(1)
                await asyncio.sleep(0.02)

        thread = threading.Thread(target=rescan)
        thread.start()
        held.wait(2)
        task = asyncio.create_task(ticker())
        with mock.patch.object(app_module, "LocalCatalog", mock.Mock(return_value=mock.Mock(library_count=0))):
            await self._run_recognition(SimpleNamespace(catalog=None))
        task.cancel()
        thread.join(2)
        self.assertGreater(len(ticks), 8)

    def test_the_user_is_told_that_history_is_not_being_saved(self):
        st = fastapi_app.state
        st.history_archive_path.mkdir()  # there, but cannot be read
        st.persist_history = False
        set_persist_history(st, True)
        self.assertTrue(_snapshot_payload(st)["history_unsaved"])
        st.history_archive_path.rmdir()
        _persist_history_archive(st)
        self.assertFalse(_snapshot_payload(st)["history_unsaved"])

    def test_a_helper_that_can_never_start_is_given_up_on(self):
        watcher = AudioOriginWatcher(threading.Event())
        starts = []

        def blocked(*args, **kwargs):
            starts.append(1)
            if len(starts) >= 20:
                watcher._stop.set()
            return mock.Mock(stdout=iter(()))

        watcher._stop.wait = lambda delay: watcher._stop.is_set()
        with mock.patch.object(audio_origin.subprocess, "Popen", blocked):
            watcher._run()
        self.assertEqual(len(starts), 5)

    async def test_previews_switched_off_during_analysis_are_not_searched(self):
        samples = np.clip(_synth_melody(SONG_A, rate=16000, timbre="piano"), -32767, 32767).astype("<i2").tobytes()
        for switched_off, searches in ((False, 1), (True, 0)):
            with mock.patch.dict(os.environ, {"HEARSHAPE_MODE": "audio_only", "HEARSHAPE_RESCUE": "off"}, clear=True), \
                    mock.patch("recognition.SHAZAM_MIN_INTERVAL", 0.0):
                rec = Recognition(None, mock.Mock(), LocalCatalog(None, threading.Event(), cache_path=None),
                                  enricher=mock.Mock())

            def analyse(*args, **kwargs):
                if switched_off:
                    rec.online_previews = False
                return np.ones((20, 12), dtype=np.float32)

            rec.context_hints_provider = lambda: ["Aurora Sky - YouTube"]
            rec.recognize_shazam = mock.AsyncMock(return_value=None)
            rec.segment_misses = 2
            search = mock.AsyncMock(return_value=({}, 0))
            with mock.patch("recognition.SHAZAM_MIN_INTERVAL", 0.0), \
                    mock.patch("melody_matcher.extract_chroma_sequence", analyse), \
                    mock.patch("online_melody.match_online_previews", search):
                await rec.recognize_window(samples, 16000, 1, meta={"segment_id": 9, "boundary": False})
                await rec._cover_task  # the comparison runs beside the window
            self.assertEqual(search.await_count, searches, f"switched_off={switched_off}")


if __name__ == "__main__":
    unittest.main()

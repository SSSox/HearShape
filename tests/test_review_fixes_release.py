"""Regressions for the second batch of the 2026-12 bug review."""

import asyncio
from datetime import datetime
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent)]

import app as app_module
from app import app as fastapi_app, process_windows
from audio_origin import sanitize_browser_url
import legacy_names
import logging_setup
from recognition import Recognition, RecognitionOutcome, SHAZAM_SKIPPED
from session_store import _delete_history_archive, _record_history, mutate_collections, read_history_archive
import test_review_fixes as first_batch


class RouteFixTests(unittest.IsolatedAsyncioTestCase):
    """Reuses the isolated app state of the first batch."""

    _asgi_request_full = first_batch.AppStateFixTests._asgi_request_full
    _asgi_request = first_batch.AppStateFixTests._asgi_request
    _same_origin_headers = first_batch.AppStateFixTests._same_origin_headers
    _post = first_batch.AppStateFixTests._post
    _record = first_batch.AppStateFixTests._record
    _archived = first_batch.AppStateFixTests._archived

    def setUp(self):
        first_batch.AppStateFixTests.setUp(self)
        st = fastapi_app.state
        st.collections_path = self.tmp / "collections.json"
        st.collections = {"Избранное": []}
        st.visual_config_path = self.tmp / "visualizer.json"
        st.privacy_forced_by_env = False
        st.offline_forced_by_env = False
        st.recognizer = None

    async def test_wizard_save_order_stays_local_until_setup_is_confirmed(self):
        st = fastapi_app.state
        st.setup_completed = False
        st.offline_mode = True
        await self._post("/api/config", {"offline_mode": False})
        reply = await self._post("/api/providers/test", {"provider": "audd"})
        self.assertEqual(reply["status"], "offline")
        await self._post("/api/config", {"setup_completed": True})
        self.assertFalse(st.offline_mode)
        reply = await self._post("/api/providers/test", {"provider": "audd"})
        self.assertNotEqual(reply["status"], "offline")

    async def test_enabling_history_later_keeps_the_old_archive_without_doubles(self):
        st = fastapi_app.state
        st.history_archive_path.write_text(json.dumps([{"title": "Last Week", "artist": "A", "time": "10:00:00"}]), "utf-8")
        st.persist_history = False
        self._record("Today")
        await self._post("/api/config", {"persist_history": True})
        self.assertEqual(self._archived(), ["Today", "Last Week"])
        await self._post("/api/config", {"persist_history": False})
        await self._post("/api/config", {"persist_history": True})
        self.assertEqual(self._archived(), ["Today", "Last Week"])

    def test_corrupt_archive_is_set_aside_and_deleted_with_the_archive(self):
        path = fastapi_app.state.history_archive_path
        path.write_text('[{"title": "Half', "utf-8")
        self.assertEqual(read_history_archive(path), [])
        backups = list(self.tmp.glob("history_archive.corrupt-*.json"))
        self.assertEqual(len(backups), 1)
        self.assertIn("Half", backups[0].read_text("utf-8"))
        _delete_history_archive(fastapi_app.state)
        self.assertEqual(list(self.tmp.glob("history_archive.corrupt-*.json")), [])

    async def test_bundles_exported_before_the_rename_are_accepted(self):
        bundle = {"schema": "songsnap-settings-bundle/v1", "sections": {"app_prefs": {"app_lang": "en"}}}
        await self._post("/api/settings/import", {"bundle": bundle, "preview_only": True})
        theme = {"schema": "songsnap-theme-bundle/v1", "name": "Old", "theme": {"x": 12}}
        await self._post("/api/settings/import", {"bundle": theme, "preview_only": True})
        reply = await self._post("/api/visual/import-bundle", {"bundle": theme})
        self.assertTrue(reply["ok"])

    async def test_collection_import_keeps_changes_made_while_it_runs(self):
        st = fastapi_app.state
        real_write = app_module.write_config

        def write_while_another_tab_edits(path, config):
            mutate_collections(st, "create", name="Other tab")
            real_write(path, config)

        bundle = {
            "schema": "hearshape-settings-bundle/v1",
            "sections": {"visual": {"style": "obsidian"}, "collections": {"Imported": [{"title": "T", "artist": "A"}]}},
        }
        with mock.patch.object(app_module, "write_config", write_while_another_tab_edits):
            await self._post("/api/settings/import", {"bundle": bundle})
        self.assertLessEqual({"Избранное", "Other tab", "Imported"}, set(st.collections))

    async def test_the_newest_library_scan_wins(self):
        release = {"A": threading.Event(), "B": threading.Event()}

        class SlowCatalog:
            def __init__(self, folder, stop, cache_path=None):
                self.name = folder.name
                self.library_count = 1
                release[self.name].wait(5)

            def save_cache(self):
                pass

            def attach_cache(self, path):
                pass

        for name in release:
            (self.tmp / name).mkdir()
        fastapi_app.state.catalog = None
        before = set(threading.enumerate())
        with mock.patch.object(app_module, "LocalCatalog", SlowCatalog):
            await self._post("/api/library/index", {"path": str(self.tmp / "A")})
            first = [t for t in threading.enumerate() if t not in before and t.name == "hearshape-library-scan"]
            await self._post("/api/library/index", {"path": str(self.tmp / "B")})
            both = [t for t in threading.enumerate() if t not in before and t.name == "hearshape-library-scan"]
            release["B"].set()
            next(t for t in both if t not in first).join(5)
            release["A"].set()
            first[0].join(5)
        self.assertEqual(fastapi_app.state.catalog.name, "B")
        self.assertEqual(Path(fastapi_app.state.library_status["path"]).name, "B")


class StaleWindowTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_result_that_arrives_after_a_reset_is_dropped(self):
        started, release = asyncio.Event(), asyncio.Event()
        unlocked = []

        class Recognizer:
            async def recognize_window(self, *args, **kwargs):
                started.set()
                await release.wait()
                return RecognitionOutcome(action="match", song={"title": "Stale", "artist": "A", "source": "T"})

            def unlock(self, reason="manual"):
                unlocked.append(reason)

        state = SimpleNamespace(
            revision=1, current=None, history=[], clients=set(), status="Listening",
            playback_state="identifying", notice="",
        )
        windows = asyncio.Queue()
        task = asyncio.create_task(process_windows(state, windows, Recognizer()))
        try:
            await windows.put((1, datetime.now(), time.monotonic(), b"\0\0" * 100, 16000, 1))
            await asyncio.wait_for(started.wait(), 5)
            state.revision = 2
            release.set()
            for _ in range(50):
                await asyncio.sleep(0.01)
            self.assertEqual(state.history, [])
            self.assertIsNone(state.current)
            self.assertEqual(len(unlocked), 1)
        finally:
            task.cancel()


class OfflineAndPrivacyTests(unittest.IsolatedAsyncioTestCase):
    async def test_nothing_is_sent_once_local_only_is_switched_on(self):
        rec = Recognition(None, None, None)
        rec.recognize_shazam = mock.AsyncMock()
        engine = mock.AsyncMock()
        rec.set_offline(True)
        self.assertIs(await rec.lookup_shazam(b"wav", bypass_min_interval=True), SHAZAM_SKIPPED)
        self.assertIsNone(await rec.try_source("AudD", engine, b"wav"))
        rec.recognize_shazam.assert_not_awaited()
        engine.assert_not_awaited()

    def test_private_values_never_reach_the_log_in_privacy_mode(self):
        self.addCleanup(logging_setup.set_log_privacy_mode, False)
        logging_setup.set_log_privacy_mode(True)
        self.assertEqual(logging_setup.private("Secret tab title"), "<redacted>")
        logging_setup.set_log_privacy_mode(False)
        self.assertEqual(logging_setup.private("Song"), "Song")

    def test_url_with_an_impossible_port_does_not_raise(self):
        self.assertEqual(sanitize_browser_url("https://example.com:99999/x"), ("example.com", "https://example.com/x"))


class PreviousInstallTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.old = Path(tmp.name) / "SongSnap"
        self.new = Path(tmp.name) / "HearShape"
        for folder in (self.old / "library", self.old / "models", self.old / ".songsnap_cache", self.new):
            folder.mkdir(parents=True)
        (self.old / ".env").write_text("SONGSNAP_PRIVACY=1\n", "utf-8")
        (self.old / "library" / "mine.wav").write_bytes(b"wav")
        (self.old / "models" / "net.onnx").write_bytes(b"onnx")
        (self.old / ".songsnap_cache" / "app_prefs.json").write_text("{}", "utf-8")

    def test_settings_library_and_models_are_copied_once_and_never_overwritten(self):
        (self.new / "models").mkdir()
        (self.new / "models" / "net.onnx").write_bytes(b"newer")
        legacy_names.adopt_legacy_install(self.new)
        self.assertEqual((self.new / ".env").read_text("utf-8"), "SONGSNAP_PRIVACY=1\n")
        self.assertTrue((self.new / "library" / "mine.wav").is_file())
        self.assertEqual((self.new / "models" / "net.onnx").read_bytes(), b"newer")
        self.assertTrue((self.old / "library" / "mine.wav").is_file())
        (self.new / "library" / "mine.wav").unlink()
        legacy_names.adopt_legacy_install(self.new)
        self.assertFalse((self.new / "library" / "mine.wav").exists())

    def test_a_checkout_that_is_itself_named_songsnap_is_left_alone(self):
        legacy_names.adopt_legacy_install(self.old)
        self.assertEqual(sorted(p.name for p in self.old.iterdir()), [".env", ".songsnap_cache", "library", "models"])

    def test_an_interrupted_cache_copy_is_not_treated_as_complete(self):
        def half_copy(source, target, *args, **kwargs):
            Path(target).mkdir()
            raise OSError("disk full")

        with mock.patch.dict("os.environ", {}, clear=True):
            with mock.patch.object(legacy_names.shutil, "copytree", half_copy):
                self.assertEqual(legacy_names.default_cache_dir(self.new), self.old / ".songsnap_cache")
            cache = legacy_names.default_cache_dir(self.new)
        self.assertTrue((cache / "app_prefs.json").is_file())


if __name__ == "__main__":
    unittest.main()

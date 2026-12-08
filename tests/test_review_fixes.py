"""Regressions for the 2026-12 bug review: file lookup, privacy, legacy .env, import, history."""

import json
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import unittest
from unittest import mock

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent)]

import numpy as np

import test_alpha_hardening as alpha
from app import app as fastapi_app
from local_catalog import LocalCatalog
from recognition import Recognition
from session_store import (
    _delete_history_archive,
    _load_dotenv,
    _record_history,
    _snapshot_payload,
    load_app_prefs,
)

SONG = {"title": "From Lyrics", "artist": "Band", "source": "Lyrics"}


class FileLookupWithoutMatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        catalog = LocalCatalog(None, threading.Event(), cache_path=Path(tmp.name) / "learned.json.gz")
        rec = Recognition(None, None, catalog)
        rec.rescue_mode = "off"
        rec.lyrics_enabled = True
        rec._whisper_unavailable = False
        rec.lookup_shazam = mock.AsyncMock(return_value=None)
        rec._run_fallbacks = mock.AsyncMock(return_value=None)
        rec._enrich_track = mock.AsyncMock(side_effect=lambda track: track)
        rec._check_privacy_speech_gate = mock.AsyncMock(return_value=(False, None))
        rec.recognize_lyrics = mock.AsyncMock(return_value=None)
        self.rec = rec
        self.pcm = (np.random.default_rng(1).standard_normal(16000 * 8) * 3000).astype(np.int16)

    async def test_no_match_returns_none(self):
        self.assertIsNone(await self.rec.recognize_file(self.pcm, 16000))

    async def test_lyrics_fallback_is_reached(self):
        self.rec.recognize_lyrics.return_value = dict(SONG)
        match = await self.rec.recognize_file(self.pcm, 16000)
        self.assertEqual(match["title"], "From Lyrics")

    async def test_lyrics_fallback_is_skipped_in_privacy_mode_and_exact_search(self):
        self.rec.recognize_lyrics.return_value = dict(SONG)
        self.assertIsNone(await self.rec.recognize_file(self.pcm, 16000, allow_cover_fallbacks=False))
        self.rec.set_privacy_mode(True)
        self.assertIsNone(await self.rec.recognize_file(self.pcm, 16000))
        self.rec.recognize_lyrics.assert_not_awaited()


    async def test_exact_search_never_reaches_lyrics_through_the_cloud_fallbacks(self):
        del self.rec._run_fallbacks  # the real fallback chain; no cloud keys are configured
        self.rec.recognize_lyrics.return_value = dict(SONG)
        self.assertIsNone(await self.rec.recognize_file(self.pcm, 16000, allow_cover_fallbacks=False))
        self.rec.recognize_lyrics.assert_not_awaited()


class LegacyDotenvTests(unittest.TestCase):
    def _load(self, text: str, environ: dict | None = None) -> dict:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, environ or {}, clear=True):
            (Path(tmp) / ".env").write_text(text, encoding="utf-8")
            _load_dotenv(Path(tmp))
            prefs = load_app_prefs(Path(tmp))
            return dict(os.environ) | {"prefs": prefs}

    def test_old_privacy_and_offline_lines_still_apply(self):
        env = self._load("SONGSNAP_PRIVACY=1\nSONGSNAP_OFFLINE=1\n")
        self.assertTrue(env["prefs"]["privacy_forced_by_env"])
        self.assertTrue(env["prefs"]["offline_forced_by_env"])

    def test_new_name_wins_regardless_of_order_and_process_env_wins_over_both(self):
        env = self._load("SONGSNAP_RESCUE=off\nHEARSHAPE_RESCUE=auto\n")
        self.assertEqual(env["HEARSHAPE_RESCUE"], "auto")
        env = self._load("SONGSNAP_RESCUE=off\nHEARSHAPE_RESCUE=auto\n", {"HEARSHAPE_RESCUE": "noisy"})
        self.assertEqual(env["HEARSHAPE_RESCUE"], "noisy")


class AppStateFixTests(unittest.IsolatedAsyncioTestCase):
    _asgi_request_full = alpha.AlphaHardeningTests._asgi_request_full
    _asgi_request = alpha.AlphaHardeningTests._asgi_request
    _same_origin_headers = alpha.AlphaHardeningTests._same_origin_headers

    def setUp(self):
        state_copy = mock.patch.dict(fastapi_app.state._state)
        state_copy.start()
        self.addCleanup(state_copy.stop)
        alpha.AlphaHardeningTests.setUp(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        st = fastapi_app.state
        st.history = []
        st._archive_excluded_ids = set()
        st._archive_retained = []
        st.history_archive_path = self.tmp / "history_archive.json"
        st.app_prefs_path = self.tmp / "app_prefs.json"
        st.history_prefs_path = self.tmp / "history_prefs.json"

    async def _post(self, path: str, payload: dict) -> dict:
        status, body = await self._asgi_request(
            "POST", path, body=json.dumps(payload).encode(), headers=self._same_origin_headers(),
        )
        self.assertEqual(status, 200, body)
        return json.loads(body)

    def test_snapshot_has_every_field_the_setup_wizard_reads(self):
        source = (TESTS.parent / "static" / "wizard.js").read_text(encoding="utf-8")
        body = source[source.index("syncFromState(snap"):source.index("getAudioSignalState()")]
        fields = set(re.findall(r"\bsnap\??\.(\w+)", body))
        fastapi_app.state.privacy_mode = True
        snapshot = _snapshot_payload(fastapi_app.state)
        self.assertLessEqual(fields - {"active_device"}, set(snapshot))
        self.assertIs(snapshot["privacy_mode"], True)

    async def test_import_cannot_go_online_before_first_run_setup(self):
        st = fastapi_app.state
        st.setup_completed = False
        st.offline_mode = True
        st.offline_forced_by_env = False
        st.recognizer = mock.MagicMock()
        bundle = {"schema": "hearshape-settings-bundle/v1", "sections": {"app_prefs": {"offline_mode": False}}}
        await self._post("/api/settings/import", {"bundle": bundle})
        self.assertTrue(st.offline_mode)
        self.assertNotIn(mock.call(False), st.recognizer.set_offline.call_args_list)

        st.setup_completed = True
        await self._post("/api/settings/import", {"bundle": bundle})
        self.assertFalse(st.offline_mode)
        st.recognizer.set_offline.assert_called_with(False)

    def _record(self, title: str) -> None:
        _record_history(fastapi_app.state, {"title": title, "artist": "A", "source": "Test"}, attach_live_scene=False)

    def _archived(self) -> list[str]:
        path = fastapi_app.state.history_archive_path
        return [row["title"] for row in json.loads(path.read_text(encoding="utf-8"))]

    async def test_clearing_the_session_keeps_the_saved_archive(self):
        fastapi_app.state.persist_history = True
        self._record("Old Song")
        await self._post("/api/history/clear", {"scope": "session"})
        self.assertEqual(fastapi_app.state.history, [])
        self.assertEqual(self._archived(), ["Old Song"])
        self._record("New Song")
        self.assertEqual(self._archived(), ["New Song", "Old Song"])
        await self._post("/api/history/clear", {"scope": "session"})
        self._record("Third Song")
        self.assertEqual(self._archived(), ["Third Song", "New Song", "Old Song"])

    async def test_deleting_the_archive_after_a_session_clear_really_deletes_it(self):
        fastapi_app.state.persist_history = True
        self._record("Old Song")
        await self._post("/api/history/clear", {"scope": "session"})
        _delete_history_archive(fastapi_app.state)
        self._record("New Song")
        self.assertEqual(self._archived(), ["New Song"])
        await self._post("/api/history/clear", {"scope": "all"})
        self.assertFalse(fastapi_app.state.history_archive_path.exists())


if __name__ == "__main__":
    unittest.main()

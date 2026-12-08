"""Defects found by the fourth full review."""

import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent)]

import numpy as np

import app as app_module
from app import app as fastapi_app
import legacy_names
from local_catalog import LocalCatalog
import online_melody
from recognition import Recognition
from session_store import CollectionsUnreadable, load_collections, mutate_collections
import visual_settings
from test_melody_matcher import SONG_A, _synth_melody
import test_review_fixes_release as second_batch


def clip(seconds: float = 8.0) -> np.ndarray:
    tone = _synth_melody(SONG_A, rate=16000, timbre="piano")
    return np.resize(tone, int(16000 * seconds)).astype(np.float64)


def cloud_recognizer(**extra):
    base = dict(
        offline=False, privacy_mode=False, acr_host="", acr_key="", acr_secret="", audd_token="",
        shazam=None, lyrics_enabled=False, online_previews=False, enricher=None, session=None,
        shazam_retry_in=lambda: 0.0,
    )
    return SimpleNamespace(**(base | extra))


class PrivacyMidSearchTests(unittest.IsolatedAsyncioTestCase):
    async def test_words_are_not_sent_when_sending_is_forbidden_during_transcription(self):
        for flag, searches in ((None, 1), ("offline", 0), ("privacy_mode", 0)):
            with mock.patch.dict(os.environ, {}, clear=True):
                rec = Recognition(None, mock.Mock(), LocalCatalog(None, threading.Event(), cache_path=None),
                                  enricher=mock.Mock(search_lyrics=mock.AsyncMock(return_value=None)))

            def transcribe(*args, **kwargs):
                if flag:
                    setattr(rec, flag, True)
                return [SimpleNamespace(text="i told my doctor about the test results yesterday evening")], None

            rec._whisper_unavailable, rec._whisper_python = False, "inprocess"
            rec._whisper_model = SimpleNamespace(transcribe=transcribe)
            await rec.recognize_lyrics(clip(), 16000)
            self.assertEqual(rec.enricher.search_lyrics.await_count, searches, str(flag))

    async def test_find_composition_stops_calling_clouds_after_local_only_is_switched_on(self):
        rec = cloud_recognizer(acr_host="h", acr_key="k", acr_secret="s", audd_token="t")

        async def acr(*args, **kwargs):
            rec.offline = True

        rec.recognize_acrcloud = acr
        rec.recognize_audd_humming = mock.AsyncMock(return_value=None)
        rec.recognize_audd = mock.AsyncMock(return_value=None)
        await online_melody.recognize_hybrid_melody(clip(), 16000, recognizer=rec)
        rec.recognize_audd_humming.assert_not_awaited()
        rec.recognize_audd.assert_not_awaited()

    async def test_find_composition_still_tries_the_speed_variants(self):
        built = []

        def variant(raw, rate, channels, name):
            built.append(name)
            return np.zeros(rate), rate

        rec = cloud_recognizer(shazam=object(), lookup_shazam=mock.AsyncMock(return_value=None))
        with mock.patch.object(online_melody, "apply_rescue_variant", variant):
            await online_melody.recognize_hybrid_melody(clip(), 16000, recognizer=rec)
        self.assertLessEqual({"slowed_115", "spedup_085"}, set(built))
        self.assertEqual(rec.lookup_shazam.await_count, len(built) + 1)


class SavedSettingsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def test_collections_saved_with_a_bom_are_kept(self):
        path = self.tmp / "collections.json"
        path.write_text(json.dumps({"Mine": [{"title": "T", "artist": "A"}]}), "utf-8-sig")
        self.assertEqual([row["title"] for row in load_collections(path)["Mine"]], ["T"])

    def test_unreadable_collections_are_never_overwritten(self):
        path = self.tmp / "collections.json"
        original = json.dumps({"Mine": [{"title": "T", "artist": "A"}]})
        path.write_text(original, "utf-8")
        state = SimpleNamespace(collections=None, collections_path=path)
        with mock.patch.object(Path, "read_text", side_effect=PermissionError("locked")):
            with self.assertRaises(CollectionsUnreadable):
                mutate_collections(state, "create", name="New")
        self.assertEqual(path.read_text("utf-8"), original)
        mutate_collections(state, "create", name="New")
        self.assertEqual(set(load_collections(path)), {"Mine", "New"})

    def test_a_damaged_collections_file_is_set_aside_not_lost(self):
        path = self.tmp / "collections.json"
        path.write_text("{broken", "utf-8")
        load_collections(path)
        self.assertEqual([p.read_text("utf-8") for p in self.tmp.glob("collections.corrupt-*.json")], ["{broken"])

    def test_unread_visual_settings_are_kept_before_the_first_save(self):
        path = self.tmp / "visualizer.json"
        path.write_text("original", "utf-8")
        with mock.patch.object(Path, "read_text", side_effect=PermissionError("locked")):
            config = visual_settings.read_config(path)
        visual_settings.write_config(path, config)
        self.assertEqual([p.read_text("utf-8") for p in self.tmp.glob("visualizer.kept-*.json")], ["original"])

    def test_the_old_library_can_be_copied_after_startup(self):
        old, new = self.tmp / "SongSnap", self.tmp / "HearShape"
        (old / "library").mkdir(parents=True)
        new.mkdir()
        (old / "library" / "mine.wav").write_bytes(b"wav")
        (old / ".env").write_text("A=1\n", "utf-8")
        finish = legacy_names.adopt_legacy_install(new, defer_library=True)
        self.assertTrue((new / ".env").is_file())
        self.assertFalse((new / "library" / "mine.wav").exists())
        self.assertFalse((new / ".legacy_adopted").exists())
        finish()
        self.assertTrue((new / "library" / "mine.wav").is_file())
        self.assertTrue((new / ".legacy_adopted").is_file())


class RestartTests(unittest.IsolatedAsyncioTestCase):
    _asgi_request_full = second_batch.RouteFixTests._asgi_request_full
    _asgi_request = second_batch.RouteFixTests._asgi_request
    _same_origin_headers = second_batch.RouteFixTests._same_origin_headers
    _post = second_batch.RouteFixTests._post

    def setUp(self):
        second_batch.RouteFixTests.setUp(self)

    async def test_a_restarted_recognizer_keeps_the_choices_made_in_the_ui(self):
        st = fastapi_app.state
        st.ui_credentials = {}
        await self._post("/api/config", {"credentials": {"audd_token": "typed"}})  # while recognition is down
        state = SimpleNamespace(catalog=mock.Mock(library_count=0), mode="audio_only", rescue_mode="slowed",
                                ui_credentials=st.ui_credentials)
        recognition = mock.MagicMock()
        with mock.patch.object(app_module, "process_windows", mock.AsyncMock()), \
                mock.patch.object(app_module, "Recognition", recognition), \
                mock.patch.object(app_module, "publish"):
            await app_module.recognize_windows(state, threading.Event(), asyncio.Queue(), None)
        rec = recognition.return_value
        rec.set_mode.assert_called_with("audio_only")
        rec.set_rescue_mode.assert_called_with("slowed")
        rec.update_credentials.assert_called_with({"audd_token": "typed"})


if __name__ == "__main__":
    unittest.main()

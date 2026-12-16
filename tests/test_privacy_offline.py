"""Privacy and local-only mode: nothing is sent or logged once sending is forbidden."""

import json
import logging
import os
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
from unittest import mock
import unittest

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent)]

import numpy as np

from app_case import AppStateCase
from audio_origin import sanitize_browser_url
import enrichment
from local_catalog import LocalCatalog
import logging_setup
import online_melody
from recognition import Recognition, SHAZAM_SKIPPED
import recognition
from test_melody_matcher import SONG_A, _synth_melody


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

    def test_login_and_session_parameters_are_dropped_from_a_tab_address(self):
        _, url = sanitize_browser_url(
            "https://example.com/watch?v=abc&id_token=1&sessionid=2&token_id=3&access-token=4&X-Amz-Signature=5&t=42#frag"
        )
        self.assertEqual(url, "https://example.com/watch?v=abc&t=42")

    def test_url_with_an_impossible_port_does_not_raise(self):
        self.assertEqual(sanitize_browser_url("https://example.com:99999/x"), ("example.com", "https://example.com/x"))


class SwitchedMidSearchTests(unittest.IsolatedAsyncioTestCase):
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


class RemoteUrlTests(AppStateCase):
    def test_bad_port_in_a_remote_url_is_rejected_quietly(self):
        for check in (enrichment.is_safe_cover_url, enrichment.is_safe_preview_url):
            self.assertFalse(check("https://is1-ssl.mzstatic.com:99999/a.jpg"))


class PreviewsSwitchedOffTests(AppStateCase):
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


SECRET_ORIGIN = {
    "app": "Browser", "process": "msedge.exe", "is_browser": True,
    "domain": "bank.example", "url": "https://bank.example/account?token=SECRET", "window_title": "Bank - Private",
}
SECRETS = ("bank.example", "SECRET", "Bank - Private")


class PrivacySwitchedOnLaterTests(AppStateCase):
    """Switching privacy mode on must also hide what was gathered before the switch."""

    def setUp(self):
        super().setUp()
        self.addCleanup(logging_setup.set_log_privacy_mode, False)
        from app import app as fastapi_app

        self.st = fastapi_app.state
        self.st.privacy_mode = False
        self.st.persist_history = True
        self.st.origin_watcher = None
        self.st.current = None

    def _record(self, title: str) -> None:
        from session_store import _record_history

        _record_history(self.st, {"title": title, "artist": "A", "source": "Test"})

    def _archive_text(self) -> str:
        return self.st.history_archive_path.read_text(encoding="utf-8")

    async def test_archive_holds_no_page_address_after_privacy_is_switched_on(self):
        self.st.origin = dict(SECRET_ORIGIN)
        self._record("Before")
        self.assertIn("bank.example", self._archive_text())

        await self._post("/api/config", {"privacy_mode": True})
        for secret in SECRETS:
            self.assertNotIn(secret, json.dumps(self.st.origin))
            self.assertNotIn(secret, self._archive_text())

        self.st.origin = dict(SECRET_ORIGIN)  # the browser keeps playing the same tab
        self._record("After")
        archived = self._archive_text()
        self.assertIn("After", archived)
        for secret in SECRETS:
            self.assertNotIn(secret, archived)
            self.assertNotIn(secret, json.dumps(self.st.history[0]))

    async def test_debug_log_lines_from_before_the_switch_are_not_shown(self):
        logging_setup.setup_logging(enable_file=False)
        log = logging_setup.get_logger("privacy-test")
        log.warning("Tab https://bank.example/account?token=SECRET title=Bank-Private")
        self.assertTrue(any("bank.example" in row["message"] for row in logging_setup.get_recent_logs(400)))
        await self._post("/api/config", {"privacy_mode": True})
        shown = json.dumps(logging_setup.get_recent_logs(400))
        self.assertNotIn("bank.example", shown)
        self.assertNotIn("Bank-Private", shown)

    def test_log_file_written_before_the_switch_is_scrubbed(self):
        path = self.tmp / "hearshape.log"
        path.write_text("12:00 open https://bank.example/account?token=SECRET\n12:01 tick title=Bank-Private\n", "utf-8")
        handler = logging.FileHandler(path, encoding="utf-8")  # still held open, as in the running app
        self.addCleanup(handler.close)
        logging_setup._scrub_log_file(path)
        handler.emit(logging.makeLogRecord({"msg": "12:02 later"}))
        handler.flush()
        text = path.read_text("utf-8")
        self.assertNotIn("bank.example", text)
        self.assertNotIn("Bank-Private", text)
        self.assertIn("12:01 tick", text)
        self.assertTrue(text.rstrip().endswith("12:02 later"))


if __name__ == "__main__":
    unittest.main()

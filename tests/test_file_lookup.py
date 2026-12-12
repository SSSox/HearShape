"""Looking up a sound file: what is tried when nothing matches, and what exact search leaves out."""

import os
from pathlib import Path
import sys
import tempfile
import threading
from unittest import mock
import unittest

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent)]

import numpy as np

from local_catalog import LocalCatalog
from recognition import Recognition


SONG = {"title": "From Lyrics", "artist": "Band", "source": "Lyrics"}


class NoMatchFallbackTests(unittest.IsolatedAsyncioTestCase):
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


class ExactSearchTests(unittest.IsolatedAsyncioTestCase):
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


if __name__ == "__main__":
    unittest.main()

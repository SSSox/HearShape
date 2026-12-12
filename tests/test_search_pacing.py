"""How often the recognizer asks: pauses for unnamed sound, held answers, loading the words reader."""

import asyncio
import gzip
import json
import logging
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent)]

import numpy as np

from local_catalog import LocalCatalog
import local_catalog
import recognition
from test_recognizer_rules import RecognizerCase, match, pcm
from track_models import song


def sound(seed: int, freqs=(220, 330, 440)) -> np.ndarray:
    return recognition.decode_audio(pcm(8.0, freqs, seed), 1)


class UnnamedSoundTests(RecognizerCase):
    async def waits(self, count: int, first: int = 1, **meta) -> list[float]:
        self.rec.recognize_shazam = AsyncMock(return_value=None)
        found = []
        for seed in range(first, first + count):
            self.rec.next_search_after_misses = self.rec.shazam_next_request = 0.0
            await self.window(seed=seed, **meta)
            if self.rec.next_search_after_misses:
                found.append(round(self.rec.next_search_after_misses - time.monotonic(), 6))  # drop float noise
        return found

    async def test_sound_that_nothing_names_is_asked_about_ever_more_rarely(self):
        waits = await self.waits(18)
        self.assertEqual([round(w) for w in waits], sorted(round(w) for w in waits))
        self.assertGreater(waits[-1], 80.0, "the old ceiling of 30 s spent a request every half minute for good")
        self.assertLessEqual(waits[-1], recognition.SEARCH_BACKOFF_MAX_SECONDS)

    async def test_the_pause_never_shrinks_when_the_requests_left_change(self):
        # Few requests left at first: the pauses begin after 4 misses. With more left they begin after 7.
        self.rec._shazam_available_tokens = lambda: 0 if self.rec.segment_misses < 7 else 5
        waits = await self.waits(12)
        self.assertEqual([round(w) for w in waits], sorted(round(w) for w in waits))

    async def test_the_next_sound_starts_with_a_short_pause_again(self):
        self.rec._shazam_available_tokens = lambda: 0  # the pauses of the first sound begin after 4 misses
        await self.waits(5)
        self.rec.segment_misses = 0  # another song
        self.rec._shazam_available_tokens = lambda: 5  # and now they begin after 7
        waits = await self.waits(7, first=20)
        self.assertEqual([round(w) for w in waits], [12])

    def test_a_cache_with_something_else_in_place_of_the_lists_still_loads(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "learned.json.gz"
            with gzip.open(path, "wt", encoding="utf-8") as fh:
                json.dump({"version": local_catalog.CACHE_VERSION, "tracks": ["x"], "versions": {"a": 1}}, fh)
            self.assertEqual(LocalCatalog(None, threading.Event(), cache_path=path).learned_count, 0)

    async def test_talk_without_music_waits_longer_but_is_still_asked_about(self):
        waits = await self.waits(18, speech_only=True)
        self.assertGreater(waits[-1], recognition.SEARCH_BACKOFF_MAX_SECONDS)
        self.assertLessEqual(waits[-1], recognition.SEARCH_BACKOFF_SPEECH_SECONDS)

    async def test_another_title_starts_the_search_over(self):
        titles = ["A long talk - YouTube"]
        self.rec.context_hints_provider = lambda: titles
        await self.waits(8)
        self.assertGreater(self.rec.next_search_after_misses, time.monotonic())
        asked = self.rec.recognize_shazam.await_count
        self.rec.shazam_next_request = 0.0
        self.assertEqual((await self.window(seed=50)).reason, "search_backoff")
        titles[0] = "(3) A long talk - YouTube"  # an unread counter is not another sound
        self.rec.shazam_next_request = 0.0
        self.assertEqual((await self.window(seed=52)).reason, "search_backoff")
        titles[0] = "Some Song - YouTube"
        outcome = await self.window(seed=51)
        self.assertEqual(outcome.reason, "no_match")
        self.assertEqual(self.rec.recognize_shazam.await_count, asked + 1)
        self.assertEqual(self.rec.segment_misses, 1)


class HeldAnswerLogTests(RecognizerCase):
    async def test_an_answer_that_waits_for_a_second_window_is_named_in_the_log(self):
        self.rec.recognize_shazam = AsyncMock(return_value=match("Skewed", skew=0.03))
        with self.assertLogs(recognition.log, logging.INFO) as seen:
            outcome = await self.window()
        self.assertEqual(outcome.reason, "confirming")
        self.assertTrue(any("Skewed" in line and "second window" in line for line in seen.output), seen.output)


class WarmUpTests(RecognizerCase):
    async def miss(self, **state):
        worker = MagicMock()
        self.rec.lyrics_enabled, self.rec._whisper_unavailable, self.rec._whisper_python = True, False, "python"
        for name, value in state.items():
            setattr(self.rec, name, value)
        self.rec.recognize_lyrics = AsyncMock(return_value=None)
        self.rec.recognize_shazam = AsyncMock(return_value=None)
        with patch.object(self.rec, "_get_whisper_worker", return_value=worker), \
                patch.object(self.rec, "_whisper_gpu_dir", return_value=""):
            await self.window(seed=1)
            self.rec.shazam_next_request = 0.0
            await self.window(seed=2)
            await asyncio.sleep(0.05)
        return worker

    async def test_the_words_reader_is_loaded_at_the_first_miss_once(self):
        self.assertEqual((await self.miss()).start.call_count, 1)

    async def test_it_is_not_loaded_where_words_may_not_be_looked_up(self):
        self.assertEqual((await self.miss(privacy_mode=True)).start.call_count, 0)

    async def test_no_separate_process_when_the_words_are_read_in_this_one(self):
        self.assertEqual((await self.miss(_whisper_python="inprocess")).start.call_count, 0)


if __name__ == "__main__":
    unittest.main()

"""Behaviour changed after the 2026-12-09 release check: fewer wasted requests, covers found sooner and remembered."""

import asyncio
import gzip
import json
import logging
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from local_catalog import REMEMBERED_COVER_SOURCE, LocalCatalog
import local_catalog
import recognition
from recognition import Recognition
from test_recognition_review import RATE, RecognizerCase, match, pcm
from track_models import song


def cover(title="Aurora Sky", **extra) -> dict:
    return {**song(title, "Singer", "Кавер / Мелодия (Deezer)"), "match_kind": "composition_unknown_version", **extra}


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
                found.append(self.rec.next_search_after_misses - time.monotonic())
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


class CoverCheckTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        for patcher in (patch.dict(os.environ, {"HEARSHAPE_MODE": "audio_only", "HEARSHAPE_RESCUE": "off"}, clear=True),
                        patch("recognition.SHAZAM_MIN_INTERVAL", 0.0)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.catalog = LocalCatalog(None, threading.Event(), cache_path=None)
        self.rec = Recognition(None, MagicMock(), self.catalog, enricher=MagicMock())
        self.rec.lyrics_enabled = False
        self.rec.context_hints_provider = lambda: ["Aurora Sky cover - YouTube"]
        self.rec.recognize_shazam = AsyncMock(return_value=None)
        self.rec.segment_misses = 2

    async def window(self, seed=1):
        return await self.rec.recognize_window(pcm(6.0, seed=seed), RATE, 1, meta={"segment_id": 1})

    async def test_comparing_previews_does_not_hold_the_window_pipeline(self):
        release = asyncio.Event()

        async def slow(*args, **kwargs):
            await release.wait()
            return cover()

        self.rec._check_cover_by_previews = slow
        first = await asyncio.wait_for(self.window(1), timeout=5)
        self.assertEqual(first.action, "searching")
        release.set()
        await self.rec._cover_task
        second = await self.window(2)
        self.assertEqual((second.action, second.song["title"]), ("match", "Aurora Sky"))

    async def test_one_comparison_runs_at_a_time(self):
        release = asyncio.Event()
        calls = []

        async def slow(*args, **kwargs):
            calls.append(1)
            await release.wait()

        self.rec._check_cover_by_previews = slow
        for seed in (1, 2, 3):
            self.rec.shazam_next_request = 0.0
            await self.window(seed)
        release.set()
        await self.rec._cover_task
        self.assertEqual(len(calls), 1)

    async def test_the_free_checks_go_on_while_shazam_rests(self):
        self.rec._check_cover_by_previews = AsyncMock(return_value=cover())
        self.rec.segment_misses = 6
        self.rec.next_search_after_misses = time.monotonic() + 60.0
        self.rec._backoff_hints = self.rec._steady_hints()
        first = await self.window(1)
        self.assertEqual(first.reason, "search_backoff")
        self.rec.recognize_shazam.assert_not_awaited()
        await self.rec._cover_task
        second = await self.window(2)
        self.assertEqual((second.action, second.song["title"]), ("match", "Aurora Sky"))
        self.rec.recognize_shazam.assert_not_awaited()

    async def test_an_answer_for_a_song_that_has_gone_is_not_shown(self):
        self.rec._check_cover_by_previews = AsyncMock(return_value=cover())
        await self.window(1)
        await self.rec._cover_task
        self.rec.shazam_next_request = 0.0
        late = await self.rec.recognize_window(pcm(6.0, seed=2), RATE, 1, meta={"segment_id": 2, "boundary": True})
        self.assertNotEqual(late.action, "match")


class DigitTitleTests(RecognizerCase):
    def test_a_title_of_digits_alone_still_tells_one_page_from_another(self):
        self.rec.context_hints_provider = lambda: ["1984"]
        first = self.rec._steady_hints()
        self.rec.context_hints_provider = lambda: ["1999"]
        self.assertNotEqual(first, self.rec._steady_hints())
        self.rec.context_hints_provider = lambda: ["(3) A long talk"]
        counted = self.rec._steady_hints()
        self.rec.context_hints_provider = lambda: ["(4) A long talk"]
        self.assertEqual(counted, self.rec._steady_hints())


class RememberedCoverTests(RecognizerCase):
    async def lock(self, track: dict):
        self.rec._lyrics_result = (1, self.rec._lock_generation, track)
        self.rec.recognize_shazam = AsyncMock(return_value=None)
        outcome = await self.window(seed=3)
        self.assertEqual(outcome.action, "match")
        await asyncio.sleep(0.2)

    async def test_a_cover_named_by_title_and_sound_is_remembered_as_a_cover(self):
        await self.lock(cover(two_signs=True))
        self.assertEqual(self.catalog.learned_count, 1)
        again = self.catalog.recognize(recognition.decode_audio(pcm(6.0, seed=3), 1), RATE)
        self.assertEqual((again["title"], again["match_kind"]), ("Aurora Sky", "composition_unknown_version"))
        self.assertEqual(again["source"], REMEMBERED_COVER_SOURCE, "the card must say it is a cover")

    async def test_the_mark_of_two_signs_stays_out_of_what_the_screen_and_the_cache_get(self):
        self.rec._lyrics_result = (1, self.rec._lock_generation, cover(two_signs=True))
        self.rec.recognize_shazam = AsyncMock(return_value=None)
        outcome = await self.window(seed=3)
        await asyncio.sleep(0.2)
        self.assertNotIn("two_signs", outcome.song)
        self.assertNotIn("two_signs", self.rec.locked_song)
        self.assertFalse(any("two_signs" in track for track in self.catalog.tracks))

    async def test_the_beginning_of_a_remembered_cover_is_known_too(self):
        # 30 s of the cover have played, and the answer came on the last window of them.
        parts = [pcm(10.0, freqs, seed) for seed, freqs in ((11, (220, 440, 660)), (12, (330, 660, 880)), (3, (220, 330, 440)))]
        self.rec.recent_audio_provider = lambda seconds: (b"".join(parts)[-int(seconds * RATE) * 2:], RATE, 1)
        self.rec._segment_started = time.monotonic() - 30.0
        await self.lock(cover(two_signs=True))
        await asyncio.sleep(0.5)
        start = self.catalog.recognize(recognition.decode_audio(parts[0][:RATE * 2 * 6], 1), RATE)
        self.assertIsNotNone(start, "the next play starts at the beginning, not where the answer came")
        self.assertEqual(start["title"], "Aurora Sky")

    async def test_the_end_of_the_song_before_is_not_remembered_as_the_cover(self):
        # The change of songs was noticed late: the first 10 s of this track's sound are the song before.
        before = pcm(10.0, (1900, 3100, 4700), 21)
        parts = [before, pcm(10.0, (220, 330, 440), 22), pcm(10.0, (220, 330, 440), 3)]
        self.rec.recent_audio_provider = lambda seconds: (b"".join(parts)[-int(seconds * RATE) * 2:], RATE, 1)
        self.rec._segment_started = time.monotonic() - 30.0
        await self.lock(cover(two_signs=True))
        await asyncio.sleep(0.5)
        self.assertEqual(self.catalog.learned_count, 1)
        self.assertIsNone(self.catalog.recognize(recognition.decode_audio(before[:RATE * 2 * 6], 1), RATE))

    async def test_a_cover_with_one_sign_waits_for_a_second_naming(self):
        await self.lock(cover())
        self.assertEqual(self.catalog.learned_count, 0, "a wrong answer learned would come back every time")
        self.rec._lock_track(cover(), 1)
        await asyncio.sleep(0.2)
        self.assertEqual(self.catalog.learned_count, 1)

    async def test_another_song_drops_what_was_waiting_to_be_remembered(self):
        await self.lock(cover())
        self.rec._lock_track(match("Other"), 1)
        self.rec._lock_track(match("Other"), 1)
        await asyncio.sleep(0.2)
        self.assertEqual(self.catalog.learned_count, 0)


class ForeignStartTests(RecognizerCase):
    """What is cut from the beginning of the sound before a cover is remembered."""

    def heard(self, *parts: bytes) -> np.ndarray:
        return recognition.decode_audio(b"".join(parts), 1)

    def kept(self, sound: np.ndarray) -> float:
        return len(self.rec._without_foreign_start(sound, RATE)) / RATE

    def test_a_quieter_beginning_of_the_same_song_is_kept(self):
        loud = pcm(10.0, (220, 330, 440), 3)
        quiet = (np.frombuffer(pcm(10.0, (220, 330, 440), 4), "<i2") * 0.35).astype("<i2").tobytes()
        self.assertEqual(self.kept(self.heard(quiet, pcm(10.0, (220, 330, 440), 5), loud)), 30.0)

    def test_less_than_one_piece_of_sound_is_kept_whole(self):
        self.assertEqual(self.kept(self.heard(pcm(8.0, (1900, 3100, 4700), 4))), 8.0)

    def test_the_same_notes_played_another_way_are_the_same_song(self):
        one, two = pcm(10.0, (220, 440, 660), 4), pcm(10.0, (330, 660, 880), 5)  # A and E, as in the last piece
        self.assertEqual(self.kept(self.heard(one, two, pcm(10.0, (220, 330, 440), 3))), 30.0)

    def test_a_piece_in_other_notes_is_another_song(self):
        other = pcm(10.0, (247, 311, 370), 4)  # B major against A
        self.assertEqual(self.kept(self.heard(other, pcm(20.0, (220, 330, 440), 3))), 20.0)

    def test_the_silence_between_two_songs_goes_with_the_song_before(self):
        own = pcm(10.0, (220, 330, 440), 3)
        sound = self.heard(pcm(10.0, (1900, 3100, 4700), 4), bytes(RATE * 2 * 10), own)
        self.assertEqual(self.kept(sound), 10.0)

    def test_a_song_that_ends_in_silence_is_still_told_from_the_one_before(self):
        other, own = pcm(10.0, (247, 311, 370), 4), pcm(10.0, (220, 330, 440), 3)
        self.assertEqual(self.kept(self.heard(other, own, bytes(RATE * 2 * 10))), 20.0)

    def test_a_quiet_moment_inside_the_song_does_not_cut_what_came_before_it(self):
        own = pcm(10.0, (220, 330, 440), 3)
        self.assertEqual(self.kept(self.heard(pcm(10.0, (220, 330, 440), 6), bytes(RATE * 2 * 10), own)), 30.0)

    async def test_silence_alone_is_not_remembered_as_a_cover(self):
        silence = self.heard(bytes(RATE * 2 * 30))
        self.rec._schedule_learn(cover(), self.rec._without_foreign_start(silence, RATE), RATE, whole=True)
        await asyncio.sleep(0.3)
        self.assertEqual(self.catalog.learned_count, 0)


class VersionEntryTests(unittest.TestCase):
    meta = {"title": "Aurora Sky", "artist": "Singer"}

    def test_a_cover_is_kept_apart_from_the_recording_and_survives_a_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "learned.json.gz"
            catalog = LocalCatalog(None, threading.Event(), cache_path=path)
            original, sung = sound(1), sound(2, freqs=(262, 392, 523))
            self.assertTrue(catalog.learn(self.meta, original, RATE))
            self.assertTrue(catalog.learn({**self.meta, "learn_as": "cover"}, sung, RATE))
            self.assertEqual(catalog.learned_count, 2)
            catalog._maybe_save_cache(force=True)
            with gzip.open(path, "rt", encoding="utf-8") as fh:
                stored = json.load(fh)
            # A program from before covers reads "tracks" only: the cover there would replace the original.
            self.assertEqual([item["version"] for item in stored["tracks"]], [""])
            self.assertEqual([item["version"] for item in stored["versions"]], ["cover"])
            for store in (catalog, LocalCatalog(None, threading.Event(), cache_path=path)):
                self.assertEqual(store.recognize(original, RATE)["match_kind"], "recording")
                self.assertEqual(store.recognize(sung, RATE)["match_kind"], "composition_unknown_version")
            self.assertTrue(catalog.remove_track("Aurora Sky", "Singer"))
            self.assertIsNone(catalog.recognize(original, RATE))
            self.assertIsNone(catalog.recognize(sung, RATE), "a correction must not leave the cover behind")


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

"""Regressions from the 2026-12-08 live test: switching tracks and the Bass Boost chip."""

import asyncio
from datetime import datetime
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
from app import process_windows
from effect_detector import analyze_audio_effects
from enrichment import clean_whisper_lyrics, lyrics_verdict
from local_catalog import LocalCatalog
from recognition import Recognition
from test_hearshape_full import make_musical_pcm
from track_models import RecognitionOutcome, song


class OvertakenMatchTests(unittest.IsolatedAsyncioTestCase):
    async def test_the_title_reaches_the_screen_when_the_next_window_overtakes_the_match(self):
        track = song("IRIS OUT", "米津玄師", "Shazam")
        asked = []

        class Recognizer:
            locked_song = None

            async def recognize_window(self, *args, **kwargs):
                asked.append(1)
                action = "match" if self.locked_song is None else "locked_keep"
                self.locked_song = track
                return RecognitionOutcome(action=action, song=track)

        def slow_effects(*args, **kwargs):
            time.sleep(0.3)  # only the matching window analyses the scene, so it finishes last

        state = SimpleNamespace(
            revision=1, current=None, history=[], clients=set(), status="Listening",
            playback_state="identifying", notice="", search_state="", unmatched_attempts=0,
            classifier=SimpleNamespace(classify=lambda *a: SimpleNamespace(detections=[])),
            scene_graph=mock.Mock(spec=["observe_audio", "snapshot"], snapshot=mock.Mock(return_value={})),
        )
        windows = asyncio.Queue()
        window = (1, datetime.now(), time.monotonic(), b"\0\0" * 100, 16000, 1)
        with mock.patch.object(app_module, "analyze_audio_effects", slow_effects):
            task = asyncio.create_task(process_windows(state, windows, Recognizer()))
            try:
                await windows.put(window)
                while not asked:
                    await asyncio.sleep(0.01)
                await windows.put(window)
                for _ in range(80):
                    await asyncio.sleep(0.01)
                self.assertEqual((state.current or {}).get("title"), "IRIS OUT")
                self.assertEqual(state.playback_state, "playing")
                self.assertEqual([t["title"] for t in state.history], ["IRIS OUT"])
            finally:
                task.cancel()


class SwitchCase(unittest.IsolatedAsyncioTestCase):
    """A locked cover while Shazam is paused."""

    COVER = "米津玄師「IRIS OUT」covered by Rei - YouTube"

    async def asyncSetUp(self):
        patches = (
            mock.patch.dict(os.environ, {"HEARSHAPE_MODE": "audio_only", "HEARSHAPE_RESCUE": "off"}),
            mock.patch("recognition.SHAZAM_MIN_INTERVAL", 0.0),
        )
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.rec = Recognition(None, None, LocalCatalog(None, threading.Event(), cache_path=None))
        self.titles = [self.COVER]
        self.rec.context_hints_provider = lambda: list(self.titles)
        self.audio = make_musical_pcm([220, 330, 440, 660], 5.0, rate=16000, seed=101)

    async def _lock(self, title="IRIS OUT"):
        self.rec.recognize_shazam = mock.AsyncMock(return_value=song(title, "米津玄師", "Shazam", duration=220))
        first = await self.rec.recognize_window(self.audio, 16000, 1, meta={"segment_id": 1, "boundary": True})
        self.assertEqual(first.action, "match")
        self.rec.shazam_pause_until = time.monotonic() + 30.0  # Shazam cannot say anything now

    async def _window(self, segment, force=False, **meta):
        meta = {"segment_id": segment, "boundary": segment != 1, **meta}
        return await self.rec.recognize_window(self.audio, 16000, 1, meta=meta, force=force)

    def _player(self, title):
        info = SimpleNamespace(status="Playing", raw_artist="", raw_title=title)
        self.rec.media_watcher = SimpleNamespace(current_media=lambda: info, consume_track_change=lambda: False)

class SwitchedVideoTests(SwitchCase):
    """With no way to read the words, a changed title after a pause drops the song it had named."""

    async def test_another_video_after_a_break_drops_the_old_title(self):
        await self._lock()
        self.titles = ["Kanaria - KING - YouTube"]
        outcome = await self._window(2)
        self.assertEqual((outcome.action, outcome.song, outcome.track_changed), ("searching", None, True))
        self.assertIsNone(self.rec.locked_song)

    async def test_the_player_title_decides_over_the_tab_in_front(self):
        self._player("IRIS OUT")
        self.titles = [self.COVER, "IRIS OUT"]
        await self._lock()
        self.titles = ["YouTube", "IRIS OUT"]  # another tab came to the front, the player did not change
        self.assertEqual((await self._window(2)).action, "locked_keep")
        self._player("Kanaria - KING")
        self.titles = [self.COVER, "Kanaria - KING"]  # the player moved on, the tab title is still the old one
        self.assertEqual((await self._window(3)).action, "searching")

    async def test_the_same_video_or_another_cover_of_the_song_stays(self):
        await self._lock()
        self.assertEqual((await self._window(2)).action, "locked_keep")
        self.titles = ["IRIS OUT 歌ってみた - YouTube"]
        self.assertEqual((await self._window(3)).action, "locked_keep")

    async def test_a_tab_switch_without_a_pause_between_songs_stays(self):
        await self._lock()
        self.titles = ["YouTube"]
        self.assertEqual((await self._window(1)).action, "locked_keep")
        self.assertEqual((await self._window(1, soft_boundary=True)).action, "locked_keep")

    async def test_a_tab_switch_after_the_sound_proved_unchanged_stays(self):
        self.rec._schedule_learn = mock.Mock()  # the cache would answer before the sound is compared
        await self._lock()
        self.rec.shazam_pause_until = 0.0
        self.rec.recognize_shazam = mock.AsyncMock(return_value=None)
        self.assertEqual((await self._window(2)).reason, "acoustic_continuity_keep")
        self.titles = ["YouTube"]
        self.assertEqual((await self._window(2, boundary=False)).action, "locked_keep")

    async def test_a_tab_switch_long_after_a_pause_stays(self):
        await self._lock()
        self.assertEqual((await self._window(2)).action, "locked_keep")
        self.rec._title_check_until -= 60
        self.titles = ["YouTube"]
        self.assertEqual((await self._window(2, boundary=False)).action, "locked_keep")

    async def test_manual_identify_does_not_drop_the_song_by_its_title(self):
        await self._lock()
        self.titles = ["YouTube"]
        outcome = await self._window(2, force=True)
        self.assertNotEqual(outcome.reason, "title_changed")
        self.assertEqual(self.rec.locked_song["title"], "IRIS OUT")

    async def test_a_song_the_title_never_named_is_judged_by_sound_alone(self):
        self.titles = ["My playlist - YouTube"]
        await self._lock()
        self.titles = ["Another playlist - YouTube"]
        self.assertEqual((await self._window(2)).action, "locked_keep")


# Made-up lines, no real song.
OWN_WORDS = "paper lanterns drifting over the harbour tonight i keep a copper coin for every promise"
OTHER_WORDS = "seventeen engines roaring across a mountain pass nobody remembers when that winter began"


class WordsAfterAPauseTests(SwitchCase):
    """After a pause between songs the sung words decide whether the song on screen still plays."""

    async def _lock_with_words(self, heard, published=OWN_WORDS):
        # The same test audio plays in every window: the cache would recognize it as the old song.
        self.rec._schedule_learn = mock.Mock()
        await self._lock()
        self.rec.enricher = SimpleNamespace(fetch_lyrics=mock.AsyncMock(return_value=published))
        self.rec.recognize_lyrics = mock.AsyncMock(return_value=None)  # the separate cover search
        self.rec.lyrics_enabled, self.rec._whisper_python, self.rec._whisper_unavailable = True, "inprocess", False
        self.rec.recent_audio_provider = lambda seconds: (make_musical_pcm([220, 330], 12.0, rate=16000), 16000, 1)
        self.rec._transcribe = mock.Mock(return_value=heard)

    async def _whisper_free(self):
        """Let the cover search of an earlier window end: the words are not read while it still runs."""
        for name in ("_lyrics_task", "_cover_task"):
            task = getattr(self.rec, name, None)
            if task is not None:
                await asyncio.gather(task, return_exceptions=True)

    async def _reading(self):
        """Enough new sound has played: let one reading of the words happen and take effect."""
        await self._whisper_free()
        self.rec._segment_started -= 20
        if getattr(self.rec, "_doubt", None):
            self.rec._doubt.next_read = 0.0
        await self._window(self.rec.current_segment_id, boundary=False)
        if getattr(self.rec, "_words_task", None):
            await self.rec._words_task
        return await self._window(self.rec.current_segment_id, boundary=False)

    async def _unheard(self, segment, times=1, freqs=(1100, 1700, 2600)):
        """Windows that sound unlike the locked song and that Shazam cannot name."""
        self.rec.shazam_pause_until = 0.0
        self.rec.recognize_shazam = mock.AsyncMock(return_value=None)
        for n in range(times):
            self.audio = make_musical_pcm(list(freqs), 6.0, rate=16000, seed=int(freqs[0]) + n)
            await self._window(segment, boundary=segment != 1)

    async def test_words_judge_a_change_that_no_pause_announced(self):
        await self._lock_with_words(OTHER_WORDS)
        with mock.patch("recognition.REVERIFY_ASK_GAPS", (0.0, 0.0)):
            await self._unheard(1, times=2)
        await self._reading()
        self.assertEqual((await self._reading()).reason, "words_changed")

    async def test_a_song_its_words_confirmed_is_not_doubted_again_at_once(self):
        await self._lock_with_words(OWN_WORDS)
        with mock.patch("recognition.REVERIFY_ASK_GAPS", (0.0, 0.0)):
            await self._unheard(1, times=2)
            await self._reading()
            self.assertFalse(self.rec._reverify_pending)
            await self._unheard(1, times=3, freqs=(600, 900, 1300))  # another section of the same song
        self.assertEqual(self.rec.recognize_shazam.await_count, 0)

    async def test_its_own_words_end_the_doubt_that_shazam_raised(self):
        await self._lock_with_words(OWN_WORDS)
        await self._unheard(2)
        self.assertTrue(self.rec._reverify_pending)
        await self._reading()
        self.assertFalse(self.rec._reverify_pending)
        self.assertIsNotNone(self.rec.locked_song)

    async def test_another_songs_words_drop_it_while_every_title_stays_the_same(self):
        await self._lock_with_words(OTHER_WORDS)
        self.assertEqual((await self._window(2)).action, "locked_keep")
        await self._reading()
        self.assertIsNotNone(self.rec.locked_song, "one reading is not enough to drop a song")
        outcome = await self._reading()
        self.assertEqual((outcome.action, outcome.reason, outcome.track_changed), ("searching", "words_changed", True))
        self.assertIsNone(self.rec.locked_song)

    async def test_its_own_words_keep_it_and_end_the_listening(self):
        await self._lock_with_words(OWN_WORDS)
        await self._window(2)
        for _ in range(4):
            self.assertEqual((await self._reading()).action, "locked_keep")
        self.assertEqual(self.rec._transcribe.call_count, 1)

    async def test_a_changed_title_does_not_drop_a_song_whose_words_are_still_heard(self):
        await self._lock_with_words(OWN_WORDS)
        self.titles = ["Kanaria - KING - YouTube"]
        self.assertEqual((await self._window(2)).action, "locked_keep")
        self.assertEqual((await self._reading()).action, "locked_keep")
        after = await self._window(2, boundary=False)  # still within the seconds the title is watched
        self.assertEqual(after.action, "locked_keep")
        self.assertEqual(self.rec.locked_song["title"], "IRIS OUT")

    async def test_a_changed_title_needs_only_one_foreign_reading(self):
        await self._lock_with_words(OTHER_WORDS)
        self.titles = ["Kanaria - KING - YouTube"]
        self.assertEqual((await self._window(2)).action, "locked_keep")
        self.assertEqual((await self._reading()).action, "searching")

    async def test_hardly_any_words_are_not_held_against_the_song(self):
        await self._lock_with_words("yeah oh")
        await self._window(2)
        for _ in range(4):
            self.assertEqual((await self._reading()).action, "locked_keep")
        self.assertLessEqual(self.rec._transcribe.call_count, 4)

    async def test_without_a_published_text_only_a_changed_title_drops_it(self):
        await self._lock_with_words(OTHER_WORDS, published="")
        await self._window(2)
        self.assertEqual((await self._reading()).action, "locked_keep")
        self.titles = ["Kanaria - KING - YouTube"]
        await self._window(3)
        self.assertEqual((await self._reading()).action, "searching")
        self.rec._transcribe.assert_not_called()

    async def test_shazam_missing_on_similar_sound_does_not_end_the_listening(self):
        await self._lock_with_words(OTHER_WORDS)
        self.rec.shazam_pause_until = 0.0
        self.rec.recognize_shazam = mock.AsyncMock(return_value=None)
        self.assertEqual((await self._window(2)).reason, "acoustic_continuity_keep")
        await self._reading()
        await self._reading()
        self.assertIsNone(self.rec.locked_song)

    async def test_a_reading_from_before_a_new_pause_does_not_settle_it(self):
        await self._lock_with_words(OWN_WORDS)
        await self._window(2)
        self.rec._segment_started -= 20
        await self._whisper_free()
        await self._window(2, boundary=False)  # the reading starts
        await self.rec._words_task  # the old song's words, not picked up yet
        self.rec._transcribe.return_value = OTHER_WORDS
        await self._window(3)  # another pause: the next song
        await self._reading()
        await self._reading()
        self.assertIsNone(self.rec.locked_song)

    async def test_a_new_song_with_pauses_of_its_own_is_still_noticed(self):
        await self._lock_with_words(OTHER_WORDS)
        await self._window(2)
        await self._reading()
        await self._window(3)  # the new song pauses before a second reading
        self.assertEqual((await self._reading()).reason, "words_changed")

    async def test_a_tab_switch_after_the_sound_proved_unchanged_stays_with_nothing_heard(self):
        await self._lock_with_words("")
        self.rec.shazam_pause_until = 0.0
        self.rec.recognize_shazam = mock.AsyncMock(return_value=None)
        self.assertEqual((await self._window(2)).reason, "acoustic_continuity_keep")
        self.titles = ["YouTube"]
        self.assertEqual((await self._window(2, boundary=False)).action, "locked_keep")
        self.assertEqual((await self._reading()).action, "locked_keep")


class WordVerdictTests(unittest.TestCase):
    JAPANESE = "きょうもあのひとおなじばしょでまちつづけているよるのえきまえでかぜにふかれて"

    def test_an_english_chorus_does_not_make_a_romanised_text_english(self):
        romanised = "kyou mo ano hito onaji basho de machi tsuzukete iru " * 4 + "you and the night is my light"
        self.assertIsNone(lyrics_verdict(self.JAPANESE, romanised))

    def test_a_long_english_chorus_does_not_make_a_romanised_text_english(self):
        verse = "kyou mo ano hito wa\nonaji basho de matte iru\nyoru no ekimae de\nkaze ni fukarete ita\n"
        chorus = "you are the light of my night\nand i keep it with me\nwhen the morning is far\nthis is what we know\n"
        self.assertIsNone(lyrics_verdict(self.JAPANESE, verse * 2 + chorus * 3))

    def test_two_ways_of_writing_chinese_are_not_told_apart_by_words(self):
        heard = "今天的风很轻我们沿着河边慢慢走回家等灯一盏一盏亮起来看星星落在水面上轻轻摇晃"
        published = "昨夜聽見遠處傳來鐘聲讓我想起從前學過的詞語還有舊書裡寫滿願望的紙張與歲月" * 2
        self.assertIsNone(lyrics_verdict(heard, published))

    def test_ad_libs_are_not_another_songs_words(self):
        heard = "yeah yeah oh woah na na na na la la la la hey hey oh yeah come on yeah ooh ah ah"
        self.assertIsNone(lyrics_verdict(heard, OWN_WORDS))

    def test_subtitle_credits_invented_over_music_are_dropped(self):
        self.assertEqual(clean_whisper_lyrics("Редактор субтитров А.Семкин Корректор А.Егорова"), "")
    def test_a_romanised_text_is_no_evidence_against_japanese_singing(self):
        heard = "きょうもあのひとおなじばしょでまちつづけているよるのえきまえ"
        self.assertIsNone(lyrics_verdict(heard, "kyou mo ano hito onaji basho de machi tsuzukete iru yoru no ekimae"))
        self.assertFalse(lyrics_verdict(heard, OTHER_WORDS + " さくらのはなびらがかわもにゆれてなつのおわりをつげるかぜがふいたそらはあおくてとおくまですみわたる"))

    def test_japanese_singing_is_not_the_english_song_on_screen(self):
        heard = "きょうもあのひとおなじばしょでまちつづけているよるのえきまえでかぜにふかれて"
        english = "when you leave the light on i keep the door open and wait for your voice to find me with it"
        self.assertFalse(lyrics_verdict(heard, english))

    def test_the_songs_own_words_and_silence(self):
        self.assertTrue(lyrics_verdict(OWN_WORDS, OWN_WORDS))
        self.assertIsNone(lyrics_verdict("", OWN_WORDS))
        self.assertIsNone(lyrics_verdict(OWN_WORDS, ""))


class TwoNamesForOneSongTests(SwitchCase):
    """Shazam, the cache and the cover search spell one song differently: the screen keeps its name."""

    async def _lock_idol(self):
        self.rec._schedule_learn = mock.Mock()
        await self._lock("Idol")
        texts = {"Idol": OWN_WORDS + " さくらのはなびらがかわもにゆれる", "アイドル": OWN_WORDS, "群青": OTHER_WORDS}
        self.fetch = mock.AsyncMock(side_effect=lambda artist, title: texts.get(title, ""))
        self.rec.enricher = SimpleNamespace(fetch_lyrics=self.fetch)
        self.rec._schedule_enrich = mock.Mock()
        self.rec.shazam_pause_until = 0.0

    async def _heard(self, title, artist="米津玄師", **extra):
        self.rec.recognize_shazam = mock.AsyncMock(return_value={**song(title, artist, "Shazam"), **extra})
        outcome = await self._window(2)
        return outcome.action, outcome.song["title"], outcome.song["artist"]

    async def test_the_japanese_spelling_does_not_rename_the_song(self):
        await self._lock_idol()
        self.assertEqual(await self._heard("アイドル"), ("locked_keep", "Idol", "米津玄師"))

    async def test_a_cover_search_naming_another_singer_does_not_rename_it(self):
        await self._lock_idol()
        kept = await self._heard("アイドル", "Amelia", match_kind="composition_unknown_version")
        self.assertEqual(kept, ("locked_keep", "Idol", "米津玄師"))

    async def test_the_same_spelling_from_a_cover_search_needs_no_published_text(self):
        await self._lock_idol()
        self.rec.privacy_mode = False
        self.rec.online_lyrics = False
        kept = await self._heard("IDOL", "Amelia", match_kind="composition_unknown_version")
        self.assertEqual(kept, ("locked_keep", "Idol", "米津玄師"))
        self.fetch.assert_not_called()

    async def test_another_song_of_the_artist_replaces_it(self):
        await self._lock_idol()
        self.assertEqual(await self._heard("群青"), ("match", "群青", "米津玄師"))

    async def test_a_recognised_recording_by_someone_else_replaces_it(self):
        await self._lock_idol()
        self.assertEqual(await self._heard("アイドル", "Amelia"), ("match", "アイドル", "Amelia"))

    async def test_a_remix_is_its_own_track(self):
        await self._lock_idol()
        self.assertEqual((await self._heard("アイドル (Remix)"))[0], "match")

    async def test_with_online_lyrics_off_nothing_is_looked_up(self):
        await self._lock_idol()
        self.rec.online_lyrics = False
        self.assertEqual((await self._heard("アイドル"))[0], "match")
        self.fetch.assert_not_called()

    async def test_a_lyrics_service_that_does_not_answer_holds_a_new_title_only_briefly(self):
        await self._lock_idol()

        async def hang(artist, title):
            await asyncio.sleep(60)

        self.rec.enricher = SimpleNamespace(fetch_lyrics=hang)
        with mock.patch("recognition.TWO_NAMES_TIMEOUT", 0.05, create=True):
            outcome = await asyncio.wait_for(self._heard("群青"), 10)
        self.assertEqual(outcome[0], "match")

    async def test_the_cache_spelling_it_differently_does_not_rename_it(self):
        await self._lock_idol()
        cached = song("アイドル", "米津玄師", "Local cache")
        self.rec.local = SimpleNamespace(index={1: 1}, recognize=lambda *a, **k: cached)
        outcome = await self._window(2)
        self.assertEqual((outcome.action, outcome.song["title"]), ("locked_keep", "Idol"))


class BassBoostTests(unittest.TestCase):
    def _effects(self, bass_amplitude):
        t = np.arange(16000 * 4, dtype=np.float32) / 16000
        mix = bass_amplitude * np.sin(2 * np.pi * 80 * t) + 3000.0 * np.sin(2 * np.pi * 440 * t)
        return analyze_audio_effects(np.clip(mix, -32767, 32767).astype("<i2").tobytes(), 16000, 1)

    def test_an_ordinary_bass_heavy_mix_is_not_called_bass_boost(self):
        for amplitude in (3000.0, 10000.0):  # about +12 and +22 dB, the range of released songs
            effects = self._effects(amplitude)
            self.assertFalse(effects.is_bass_boosted, effects.bass_boost_db)
            self.assertNotIn("Bass Boost", [c["label"] for c in effects.chips])

    def test_extreme_bass_is_still_reported(self):
        t = np.arange(16000 * 4, dtype=np.float32) / 16000
        mix = 16000.0 * np.sin(2 * np.pi * 80 * t) + 300.0 * np.sin(2 * np.pi * 440 * t)
        effects = analyze_audio_effects(mix.astype("<i2").tobytes(), 16000, 1)
        self.assertIn("Bass Boost", [c["label"] for c in effects.chips])


if __name__ == "__main__":
    unittest.main()

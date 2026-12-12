"""Regressions from the 2026-12-08 live test on covers."""

import asyncio
from datetime import datetime
import json
from pathlib import Path
import sys
import time
from types import SimpleNamespace
import unittest
from unittest import mock

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent)]

import numpy as np

import app as app_module
from app import app as fastapi_app
from test_melody_matcher import SONG_A, _synth_melody
from enrichment import lyrics_confirm
import melody_matcher
import session_store
import visual_settings
from online_melody import expand_search_queries, titles_named_in
from recognition import Recognition
from track_models import RecognitionOutcome, song
import test_review_fixes_release as second_batch


def _gate(*scored):
    """Run the candidate gate on given (score, aligned, contrast) triples, one per reference."""
    chroma = np.ones((200, 12), dtype=np.float32)
    entries = [({"title": f"T{i}", "artist": "A"}, chroma) for i in range(len(scored))]
    results = iter(
        {"score": s, "aligned_sim": a, "contrast": c, "transposition": 0, "tempo_ratio": 1.0}
        for s, a, c in scored
    )
    with mock.patch.object(melody_matcher, "score_chroma_pair", lambda *_: next(results)):
        return melody_matcher.match_melody_candidates(chroma, entries)


class MelodyGateTests(unittest.TestCase):
    def test_unrelated_audio_is_not_offered_as_the_only_learned_track(self):
        # Measured against the user's one learned track: other songs reach 0.45-0.50.
        for triple in ((0.50, 0.82, 0.08), (0.49, 0.81, 0.08), (0.45, 0.69, 0.10), (0.50, 0.80, 0.09)):
            self.assertEqual(_gate(triple)["match_kind"], "none", triple)

    def test_a_single_reference_needs_a_clear_match(self):
        self.assertNotEqual(_gate((0.62, 0.80, 0.15))["match_kind"], "composition_unknown_version")
        self.assertEqual(_gate((0.80, 0.85, 0.30))["match_kind"], "composition_unknown_version")

    def test_the_margin_counts_references_below_the_candidate_floor(self):
        close = _gate((0.57, 0.70, 0.14), (0.55, 0.70, 0.09))
        self.assertEqual(close["match_kind"], "ambiguous_candidates")
        clear = _gate((0.66, 0.70, 0.18), (0.45, 0.70, 0.09))
        self.assertEqual(clear["match_kind"], "composition_unknown_version")


# Invented lines, standing in for published and transcribed lyrics.
SUNG = "きのうの空に青い鳥が飛んでいた窓をあけて大きく手を振った"
OTHER = "雨の駅で傘をなくした帰り道はいつもより少し長かった"


def _named(score, contrast, frames):
    chroma = np.ones((frames, 12), dtype=np.float32)
    result = {"score": score, "aligned_sim": 0.7, "contrast": contrast, "transposition": 0, "tempo_ratio": 1.0}
    with mock.patch.object(melody_matcher, "score_chroma_pair", lambda *_: dict(result)):
        return melody_matcher.match_melody_candidates(
            chroma, [({"title": "IRIS OUT (Karaoke)", "artist": "A"}, chroma)], expected=frozenset({"irisout"}),
        )["match_kind"]


class CoverTitleTests(unittest.TestCase):
    def test_the_song_name_survives_japanese_quotes_and_cover_credits(self):
        for title in (
            "米津玄師「IRIS OUT」covered by Rei - YouTube",
            "『IRIS OUT』を歌ってみた by そらる - YouTube",
            "【IRIS OUT】歌ってみた / ver. Sou - YouTube",
            "IRIS OUT - 米津玄師 (Cover) ｜ こはならむ - YouTube",
        ):
            queries = expand_search_queries(title)
            self.assertTrue(queries and queries[0].startswith("IRIS OUT"), (title, queries))
        self.assertEqual(expand_search_queries("Stand by Me - Ben E. King - YouTube")[1], "Stand by Me")

    def test_only_titles_mentioned_by_the_tab_count_as_named(self):
        named = titles_named_in(["米津玄師「IRIS OUT」covered by Rei"], ["IRIS OUT/米津玄師", "Out", "Cover", "Lemon"])
        self.assertEqual(named, frozenset({"irisout"}))
        self.assertEqual(titles_named_in(["The weather today"], ["The", "Eat", "Her"]), frozenset())
        self.assertEqual(titles_named_in(["IRIS OUTを歌ってみた"], ["IRIS OUT"]), frozenset({"irisout"}))

    def test_japanese_punctuation_and_wide_letters_give_one_key(self):
        for title in ("ロミオ・アンド・シンデレラ", "ＩＲＩＳ　ＯＵＴ"):
            self.assertEqual(
                titles_named_in([f"{title} 歌ってみた"], [title]),
                frozenset({melody_matcher.song_key(title)}),
                title,
            )

    def test_a_named_song_is_confirmed_only_on_enough_sound(self):
        self.assertEqual(_named(0.63, 0.15, 230), "composition_unknown_version")
        self.assertEqual(_named(0.63, 0.15, 90), "ambiguous_candidates")
        self.assertEqual(_named(0.60, 0.15, 230), "ambiguous_candidates")

    def test_sung_words_confirm_their_own_song_and_no_other(self):
        self.assertTrue(lyrics_confirm("昨日の空に青い鳥が飛んでいた まどをあけて", SUNG))
        self.assertFalse(lyrics_confirm("昨日の空に青い鳥が飛んでいた まどをあけて", OTHER))
        self.assertFalse(lyrics_confirm("あい", SUNG))


class LiveCoverTests(unittest.IsolatedAsyncioTestCase):
    def _recognizer(self, lyrics):
        enricher = mock.Mock(spec=["search_catalog_previews", "fetch_lyrics"])
        enricher.search_catalog_previews = mock.AsyncMock(return_value=[
            {"title": "IRIS OUT", "artist": "米津玄師", "preview_url": "https://example.invalid/a.mp3"},
        ])
        enricher.fetch_lyrics = mock.AsyncMock(return_value=lyrics)
        rec = Recognition(None, mock.Mock(), None, enricher=enricher)
        rec.set_offline(False)
        rec.set_privacy_mode(False)
        rec.context_hints_provider = lambda: ["米津玄師「IRIS OUT」covered by Rei - YouTube"]
        return rec

    async def test_a_named_song_with_matching_words_is_recognised(self):
        found = await self._recognizer(SUNG)._confirm_named_song(SUNG[:24], lambda: False)
        self.assertEqual((found["title"], found["artist"]), ("IRIS OUT", "米津玄師"))
        self.assertEqual(found["match_kind"], "composition_unknown_version")
        self.assertIsNone(await self._recognizer(OTHER)._confirm_named_song(SUNG[:24], lambda: False))

    async def test_a_weak_match_the_title_does_not_name_is_not_shown(self):
        rec = self._recognizer("")
        cases = (
            ("IRIS OUT", 0.63, 0.70, 0.15, True),
            ("IRIS OUT", 0.59, 0.70, 0.15, False),
            ("Dancing Queen", 0.65, 0.70, 0.18, False),
            ("Dancing Queen", 0.80, 0.85, 0.30, True),
        )
        chroma = np.ones((230, 12), dtype=np.float32)
        for title, score, aligned, contrast, shown in cases:
            best = {"title": title, "artist": "A", "score": score, "aligned_sim": aligned, "contrast": contrast}
            reply = {"match_kind": "composition_unknown_version", "best": best, "candidates": [best]}
            with mock.patch("online_melody.match_online_previews", mock.AsyncMock(return_value=(reply, 5))), \
                    mock.patch("melody_matcher.extract_chroma_sequence", lambda *a, **k: chroma):
                found = await rec._check_cover_by_previews(np.ones(8000 * 30), 8000, live=True)
            self.assertEqual(found is not None, shown, (title, score))

    async def test_nothing_is_looked_up_in_privacy_mode(self):
        rec = self._recognizer(SUNG)
        rec.set_privacy_mode(True)
        self.assertIsNone(await rec._confirm_named_song(SUNG, lambda: False))
        rec.enricher.search_catalog_previews.assert_not_awaited()

    async def test_the_live_melody_check_waits_for_enough_of_the_track(self):
        rec = self._recognizer("")
        seconds = {"value": 10}

        def recent(_):
            return np.zeros(8000 * seconds["value"], dtype="<i2").tobytes(), 8000, 1

        rec.recent_audio_provider = recent
        rec._segment_started -= 60
        search = mock.AsyncMock(return_value=({}, 0))
        window = np.ones(8000 * 6, dtype=np.float32)
        chroma = np.ones((230, 12), dtype=np.float32)
        with mock.patch("online_melody.match_online_previews", search),                 mock.patch("melody_matcher.extract_chroma_sequence", lambda *a, **k: chroma):
            await rec._check_cover_by_previews(window, 8000, live=True)
            search.assert_not_awaited()
            seconds["value"] = 30
            await rec._check_cover_by_previews(window, 8000, live=True)
        search.assert_awaited_once()
        self.assertTrue(search.await_args.kwargs["hints"])


class ShazamQuotaTests(unittest.IsolatedAsyncioTestCase):
    pcm = np.clip(_synth_melody(SONG_A, rate=16000, timbre="piano"), -32767, 32767).astype("<i2").tobytes()

    def _recognizer(self, **environment):
        with mock.patch.dict("os.environ", {"HEARSHAPE_MODE": "audio_only"} | environment, clear=True):
            return Recognition(None, None, None)

    async def _window(self, rec):
        rec.shazam_next_request = 0.0
        return await rec.recognize_window(self.pcm, 16000, 1, meta={"segment_id": 1, "boundary": False})

    async def test_the_wait_shazam_asks_for_is_honoured_after_the_second_miss(self):
        rec = self._recognizer()
        rec.shazam = SimpleNamespace(recognize=mock.AsyncMock(return_value={"matches": [], "retryms": 9000}))
        for misses, least, most in ((0, 0.0, 3.0), (1, 0.0, 3.0), (2, 8.0, 10.0)):
            rec.segment_misses, rec.shazam_next_request = misses, 0.0
            before = time.monotonic()
            await rec.recognize_shazam(b"wav")
            self.assertTrue(least <= rec.shazam_next_request - before <= most, misses)

    async def test_a_filtered_match_the_title_does_not_mention_needs_a_second_window(self):
        for title, first in (("IRIS OUT cover - YouTube", "searching"), ("Zebra - Last Night - YouTube", "match")):
            rec = self._recognizer(HEARSHAPE_RESCUE="slowed")
            rec.context_hints_provider = lambda title=title: [title]
            rec.recognize_shazam = mock.AsyncMock(return_value=song("Last Night", "Zebra", "Shazam"))
            self.assertEqual((await self._window(rec)).action, first, title)
            if first == "searching":
                self.assertEqual((await self._window(rec)).action, "match")

    async def test_a_filter_naming_different_songs_does_not_hold_the_search(self):
        rec = self._recognizer(HEARSHAPE_RESCUE="slowed")
        rec.context_hints_provider = lambda: ["IRIS OUT cover - YouTube"]
        answers = [song(f"Wrong {i}", "Nobody", "Shazam") for i in range(3)]
        rec.recognize_shazam = mock.AsyncMock(side_effect=answers)
        reasons = [(await self._window(rec)).reason for _ in answers]
        self.assertEqual(reasons[0], "confirming")
        self.assertNotIn("confirming", reasons[1:])

    async def test_cover_checks_go_on_while_shazam_requests_are_spaced_out(self):
        rec = self._recognizer(HEARSHAPE_RESCUE="off")
        rec.segment_misses = 2
        rec.current_segment_id = 1
        rec.any_fallback_ready = lambda **_: True
        rec._run_fallbacks = mock.AsyncMock(return_value=None)
        rec.shazam_next_request = time.monotonic() + 30
        await rec.recognize_window(self.pcm, 16000, 1, meta={"segment_id": 1, "boundary": False})
        rec._run_fallbacks.assert_awaited_once()
        self.assertTrue(rec._run_fallbacks.await_args.kwargs["free_only"])


class SteadyScreenTests(unittest.TestCase):
    def test_a_shazam_pause_does_not_swap_the_title(self):
        paused = RecognitionOutcome(action="searching", reason="shazam_cooldown", retry_in=30.0)
        for before, after in (("not_found", "not_found"), ("searching", "searching"), ("", "searching")):
            state = SimpleNamespace(search_state=before, unmatched_attempts=0)
            app_module.update_search_state(state, paused)
            self.assertEqual(state.search_state, after)

    def test_only_a_long_pause_is_announced_and_the_line_does_not_count_down(self):
        notice = app_module.shazam_pause_notice
        self.assertEqual(notice("", 6.0), "")
        shown = notice("", 54.0)
        self.assertTrue(shown)
        self.assertEqual(notice(shown, 3.0), shown)
        self.assertEqual(notice(shown, 0.0), "")


class PauseLineTests(unittest.IsolatedAsyncioTestCase):
    async def test_the_pause_line_stays_while_windows_report_other_reasons(self):
        state = SimpleNamespace(revision=1, current=None, history=[], clients=set(), status="Listening",
                                playback_state="identifying", notice="")
        fake = SimpleNamespace(
            locked_song=None,
            shazam_retry_in=lambda: 40.0,
            recognize_window=mock.AsyncMock(return_value=RecognitionOutcome(action="searching", reason="search_backoff")),
        )
        windows, seen = asyncio.Queue(), []
        with mock.patch.object(app_module, "publish", lambda s: seen.append(s.notice)):
            task = asyncio.create_task(app_module.process_windows(state, windows, fake))
            for _ in range(2):
                await windows.put((1, datetime.now(), time.monotonic(), bytes(16000), 8000, 1, {"segment_id": 1}, False))
                await asyncio.sleep(0.05)
            task.cancel()
        self.assertEqual(set(seen), {app_module.SHAZAM_PAUSE_NOTICE})


class DoubtMarkTests(unittest.IsolatedAsyncioTestCase):
    async def test_the_screen_hears_when_the_title_comes_into_doubt(self):
        title = song("KILLA", "YOASOBI", "Shazam")
        fake = SimpleNamespace(
            locked_song=title, title_in_doubt=False, shazam_retry_in=lambda: 0.0, engine_status=lambda: {},
            recognize_window=mock.AsyncMock(return_value=RecognitionOutcome(action="locked_keep", song=title)),
        )
        state = SimpleNamespace(revision=1, current=dict(title), history=[], clients=set(), status="Listening",
                                playback_state="playing", notice="", recognizer=fake)
        windows, seen = asyncio.Queue(), []

        def record(s):
            seen.append(session_store._snapshot_payload(s)["title_in_doubt"])

        with mock.patch.object(app_module, "publish", record):
            task = asyncio.create_task(app_module.process_windows(state, windows, fake))
            for doubted in (False, True):
                fake.title_in_doubt = doubted
                await windows.put((1, datetime.now(), time.monotonic(), bytes(16000), 8000, 1, {"segment_id": 1}, False))
                await asyncio.sleep(0.05)
            task.cancel()
        self.assertEqual(seen[-1:], [True], seen)
        state.current = None
        self.assertFalse(session_store._snapshot_payload(state)["title_in_doubt"])

    async def test_the_overlay_track_carries_the_doubt(self):
        config = visual_settings.normalize_config({"overlay": {"enabled": True}})
        entry = dict(song("KILLA", "YOASOBI", "Shazam"))
        for doubted in (False, True):
            track = visual_settings.public_overlay(config, entry, False, True, "", doubted=doubted)["track"]
            self.assertEqual(track.get("doubt", False), doubted)


class StaleLookupTests(unittest.IsolatedAsyncioTestCase):
    _asgi_request_full = second_batch.RouteFixTests._asgi_request_full
    _asgi_request = second_batch.RouteFixTests._asgi_request
    _same_origin_headers = second_batch.RouteFixTests._same_origin_headers

    def setUp(self):
        second_batch.RouteFixTests.setUp(self)

    async def test_a_failed_search_removes_the_previous_card(self):
        state = fastapi_app.state
        old = {"title": "KILLA", "artist": "YOASOBI"}
        state.last_lookup = dict(old)
        clip = (np.zeros(16000 * 6, dtype="<i2").tobytes(), 16000, 1)
        recognizer = mock.Mock()
        recognizer.recognize_file = mock.AsyncMock(return_value=None)
        recognizer.last_file_block_reason = ""
        with mock.patch.object(state, "recognizer", recognizer, create=True), \
                mock.patch.object(state, "ring_buffer", mock.Mock(get_recent=lambda _: clip), create=True), \
                mock.patch.object(state, "privacy_mode", False, create=True):
            status, body = await self._asgi_request(
                "POST", "/api/retroactive",
                headers=self._same_origin_headers() | {"content-type": "application/json"},
                body=json.dumps({"seconds": 10}).encode(),
            )
        self.assertEqual(status, 200, body)
        self.assertIsNone(state.last_lookup)

    async def test_the_label_names_the_stretch_that_was_really_analysed(self):
        state = fastapi_app.state
        asked = []
        clip = (np.zeros(16000 * 32, dtype="<i2").tobytes(), 16000, 1)  # a full buffer
        recognizer = mock.Mock()
        recognizer.recognize_file = mock.AsyncMock(return_value={"title": "KILLA", "artist": "YOASOBI"})
        recognizer.last_file_block_reason = ""
        ring = mock.Mock(get_recent=lambda seconds: asked.append(seconds) or clip)
        with mock.patch.object(state, "recognizer", recognizer, create=True), \
                mock.patch.object(state, "ring_buffer", ring, create=True), \
                mock.patch.object(state, "last_lookup", None, create=True), \
                mock.patch("melody_routes._record_history"), \
                mock.patch.object(state, "privacy_mode", False, create=True):
            status, body = await self._asgi_request(
                "POST", "/api/retroactive",
                headers=self._same_origin_headers() | {"content-type": "application/json"},
                body=json.dumps({"seconds": 60}).encode(),
            )
            label = (state.last_lookup or {}).get("lookup_label", "")
        self.assertEqual(status, 200, body)
        # The buffer holds 32 s: a request for 60 must not be reported as 60.
        self.assertEqual(asked, [32.0])
        self.assertIn("32", label)
        self.assertNotIn("60", label)


if __name__ == "__main__":
    unittest.main()

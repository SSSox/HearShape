import asyncio
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import os
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np

from app import process_windows
from audio_analysis import wav_sample
from capture import read_windows
from recognition import Recognition, SHAZAM_SKIPPED, SHAZAM_UNAVAILABLE, ShazamRateLimited, retry_after_seconds


class CaptureTests(unittest.TestCase):
    def test_overlapping_windows_inter_track_gap_and_short_clip_at_silence(self):
        stop = threading.Event()
        tone = np.full(100, 1000, dtype="<i2").tobytes()
        silence = bytes(len(tone))
        # 14.5s song 1, then 3.5s true silence (35 blocks) -> Waiting, then 4.5s song 2, then 3.5s silence
        blocks = iter([tone] * 145 + [silence] * 40 + [tone] * 45 + [silence] * 35)
        statuses = []
        lengths = []
        metas = []

        def read(_):
            block = next(blocks, None)
            if block is None:
                stop.set()
                return silence
            return block

        def on_window(_, raw, rate, channels, meta):
            lengths.append(len(raw) // (2 * channels * 100))
            metas.append(meta)

        read_windows(
            SimpleNamespace(read=read), stop, statuses.append, on_window,
            block=100, rate=1000, channels=1,
        )

        # Song 1 (14.5s = 145 blocks): 2.6s (26), 4.4s (44), 6.0s (60), 8.0s (80), 9.8s (98), 6.0s (60),
        # 12.0s (120), plus trailing 6.0s (60) before sustained silence; Song 2 (4.5s): 2.6s (26) + 4.4s (44)
        self.assertEqual(lengths, [26, 44, 60, 80, 98, 60, 120, 60, 26, 44])
        self.assertEqual(statuses, ["Waiting for audio…", "Listening", "Waiting for audio…"])
        self.assertTrue(metas[0]["boundary"])
        self.assertTrue(metas[-2]["boundary"])
        self.assertNotEqual(metas[0]["segment_id"], metas[-1]["segment_id"])

    def test_micro_dip_200ms_flags_soft_boundary_for_fast_switch(self):
        stop = threading.Event()
        loud = np.full(100, 4000, dtype="<i2").tobytes()
        micro_dip = np.full(100, 120, dtype="<i2").tobytes()  # > GAP_RMS (75) but < 14% of 4000!
        # 5s loud song 1, 0.2s micro-dip, 4.5s loud song 2
        blocks = iter([loud] * 50 + [micro_dip] * 2 + [loud] * 45)
        metas = []

        def read(_):
            block = next(blocks, None)
            if block is None:
                stop.set()
                return micro_dip
            return block

        read_windows(
            SimpleNamespace(read=read), stop, lambda _: None,
            lambda _, raw, r, ch, meta: metas.append(meta),
            block=100, rate=1000, channels=1,
        )
        self.assertTrue(any(m.get("soft_boundary") for m in metas), f"Expected soft_boundary in {metas}")

    def test_short_inter_track_dip_splits_segments_without_waiting_status(self):
        stop = threading.Event()
        tone = np.full(100, 1200, dtype="<i2").tobytes()
        dip = np.full(100, 20, dtype="<i2").tobytes()  # quiet dip < GAP_RMS, >= 0.4s, < 3.5s
        blocks = iter([tone] * 60 + [dip] * 6 + [tone] * 50)
        statuses = []
        events = []

        def read(_):
            block = next(blocks, None)
            if block is None:
                stop.set()
                return dip
            return block

        read_windows(
            SimpleNamespace(read=read), stop, statuses.append,
            lambda _, raw, r, ch, meta: events.append((len(raw) // 200, meta)),
            block=100, rate=1000, channels=1,
        )

        # Should NEVER drop into "Waiting for audio…" on a 0.6 s track pause!
        self.assertEqual(statuses, [])
        # Segment 1 has 4s window + trailing 6s clip; Segment 2 starts fresh with clean 4s window & boundary=True!
        seg2 = [m for _, m in events if m["segment_id"] == 2]
        self.assertTrue(seg2)
        self.assertTrue(seg2[0]["boundary"])

    def test_overflow_error_recovers_without_crashing(self):
        stop = threading.Event()
        tone = np.full(100, 1200, dtype="<i2").tobytes()
        calls = 0
        emitted = []

        def read(_):
            nonlocal calls
            calls += 1
            if calls == 15:
                err = OSError("Input overflowed")
                err.errno = -9981
                raise err
            if calls > 65:
                stop.set()
            return tone

        read_windows(
            SimpleNamespace(read=read), stop, lambda _: None,
            lambda _, raw, r, ch: emitted.append(len(raw)),
            block=100, rate=1000, channels=1,
        )
        self.assertGreaterEqual(len(emitted), 1)


class RecognitionTests(unittest.IsolatedAsyncioTestCase):
    async def test_one_timed_out_sample_does_not_disable_shazam(self):
        with patch.dict(os.environ, {}, clear=True), patch("recognition.SHAZAM_MIN_INTERVAL", 0):
            recognizer = Recognition(None, None, None)
            track = {"title": "Track A", "artist": "Artist A", "source": "Shazam", "cover": ""}
            recognizer.recognize_shazam = AsyncMock(side_effect=[TimeoutError, track])

            self.assertIs(await recognizer.lookup_shazam(b"first"), SHAZAM_UNAVAILABLE)
            self.assertEqual(await recognizer.lookup_shazam(b"next"), track)
            self.assertEqual(
                [call.args[0] for call in recognizer.recognize_shazam.await_args_list],
                [b"first", b"next"],
            )

    async def test_rate_limit_pauses_shazam_and_allows_fallback(self):
        with patch.dict(os.environ, {"HEARSHAPE_AUDD_TOKEN": "test"}, clear=True):
            recognizer = Recognition(None, None, None)
            recognizer.recognize_shazam = AsyncMock(side_effect=ShazamRateLimited(150))
            self.assertIs(await recognizer.lookup_shazam(b"first"), SHAZAM_UNAVAILABLE)
            self.assertIs(await recognizer.lookup_shazam(b"next"), SHAZAM_UNAVAILABLE)
            self.assertEqual(recognizer.recognize_shazam.await_count, 1)
            self.assertGreater(recognizer.shazam_pause_until - time.monotonic(), 149)
            self.assertTrue(recognizer.fallback_ready())

    async def test_slow_request_does_not_start_another_shazam_request(self):
        recognizer = Recognition(None, None, None)
        release = asyncio.Event()

        async def recognize(_):
            await release.wait()

        recognizer.recognize_shazam = AsyncMock(side_effect=recognize)
        first = asyncio.create_task(recognizer.lookup_shazam(b"first"))
        await asyncio.sleep(0)
        try:
            self.assertIs(await recognizer.lookup_shazam(b"concurrent"), SHAZAM_SKIPPED)
        finally:
            release.set()
            await first
        self.assertIs(await recognizer.lookup_shazam(b"too soon"), SHAZAM_SKIPPED)
        self.assertEqual(recognizer.recognize_shazam.await_count, 1)

    async def test_session_log_says_how_long_the_sent_clip_was(self):
        recognizer = Recognition(None, None, None)
        recognizer.recognize_shazam = AsyncMock(return_value=None)
        clip = wav_sample(np.zeros(int(2.6 * 16000), dtype=np.float32), 16000)
        with self.assertLogs("hearshape.recognition", level="DEBUG") as seen:
            await recognizer.lookup_shazam(clip)
        self.assertTrue(any("(clip 2.6 s)" in line for line in seen.output), seen.output)

    def test_retry_after_supports_seconds_and_http_dates(self):
        self.assertEqual(retry_after_seconds("90"), 90)
        deadline = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=120), usegmt=True)
        self.assertGreater(retry_after_seconds(deadline), 118)
        self.assertIsNone(retry_after_seconds("invalid"))

    async def test_history_keeps_capture_order_when_network_results_finish_out_of_order(self):
        state = SimpleNamespace(revision=1, current=None, history=[], clients=set())
        windows = asyncio.Queue()
        start = datetime(2026, 1, 1, 12)
        windows.put_nowait((1, start, time.monotonic(), b"first", 1, 1))
        windows.put_nowait((1, start + timedelta(seconds=3), time.monotonic(), b"second", 1, 1))
        second_done = asyncio.Event()
        release_first = asyncio.Event()
        both_recorded = asyncio.Event()

        class History(list):
            def insert(self, index, entry):
                super().insert(index, entry)
                if len(self) == 2:
                    both_recorded.set()

        state.history = History()

        async def recognize(raw, rate, channels):
            if raw == b"first":
                await release_first.wait()
            else:
                second_done.set()
            return {"title": raw.decode(), "artist": "Artist", "source": "Test"}

        task = asyncio.create_task(process_windows(state, windows, SimpleNamespace(recognize=recognize)))
        try:
            await asyncio.wait_for(second_done.wait(), timeout=2)
            self.assertEqual(state.current["title"], "second")
            self.assertEqual(state.history, [])
            release_first.set()
            await asyncio.wait_for(both_recorded.wait(), timeout=2)
            self.assertEqual([entry["time"] for entry in state.history], ["12:00:03", "12:00:00"])
            self.assertEqual(state.current["title"], "second")
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task


if __name__ == "__main__":
    unittest.main()

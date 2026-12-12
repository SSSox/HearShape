"""Recovering from crashes and restarts: helper processes, the recognizer, threads and device changes."""

import asyncio
from datetime import datetime
import json
import os
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
from unittest import mock
import unittest

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent)]

import numpy as np

from app import app as fastapi_app, process_windows
import app as app_module
from app_case import AppStateCase
from audio_origin import AudioOriginWatcher
import audio_origin
import capture
from local_catalog import LocalCatalog
import local_catalog
from recognition import Recognition, RecognitionOutcome
import recognition
import session_store
from test_melody_matcher import SONG_A, _synth_melody
from track_models import song
import whisper_worker


def clip(seconds: float = 8.0) -> np.ndarray:
    tone = _synth_melody(SONG_A, rate=16000, timbre="piano")
    return np.resize(tone, int(16000 * seconds)).astype(np.float64)


class CrashRecoveryTests(unittest.IsolatedAsyncioTestCase):
    def test_a_dead_helper_is_started_again(self):
        watcher = AudioOriginWatcher(threading.Event())
        runs = []
        watcher._run_helper = lambda: runs.append(1) or len(runs) < 3
        watcher._stop.wait = lambda delay: False
        watcher._run()
        self.assertEqual(len(runs), 3)

    async def test_recognition_restarts_after_a_crash(self):
        runs = []

        async def flaky(*args):
            runs.append(1)
            if len(runs) < 2:
                raise RuntimeError("boom")

        with mock.patch.object(app_module, "recognize_windows", flaky),                 mock.patch.object(app_module.asyncio, "sleep", mock.AsyncMock()):
            await app_module.supervise_recognition(None, threading.Event(), None, None)
        self.assertEqual(len(runs), 2)

    def test_the_visualizer_thread_exits_when_the_device_cannot_open(self):
        audio = mock.Mock()
        audio.open.side_effect = OSError("no device")
        before = set(threading.enumerate())
        with self.assertRaises(OSError):
            capture._CallbackAudioStream(audio, device_index=0, channels=2, rate=48000, block=4800, on_viz=print)
        for thread in set(threading.enumerate()) - before:
            thread.join(2)
            self.assertFalse(thread.is_alive())

    def test_a_whisper_worker_that_fails_to_start_is_not_left_running(self):
        proc = mock.Mock()
        proc.stdout.readline.return_value = "not json"
        proc.poll.return_value = None
        with mock.patch.object(whisper_worker.subprocess, "Popen", return_value=proc):
            self.assertFalse(whisper_worker._WhisperWorker("python")._ensure_started())
        proc.terminate.assert_called_once()


class HelperGivenUpTests(AppStateCase):
    def test_a_helper_that_can_never_start_is_given_up_on(self):
        watcher = AudioOriginWatcher(threading.Event())
        starts = []

        def blocked(*args, **kwargs):
            starts.append(1)
            if len(starts) >= 20:
                watcher._stop.set()
            return mock.Mock(stdout=iter(()))

        watcher._stop.wait = lambda delay: watcher._stop.is_set()
        with mock.patch.object(audio_origin.subprocess, "Popen", blocked):
            watcher._run()
        self.assertEqual(len(starts), 5)


class RecognizerRestartTests(AppStateCase):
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


class YamnetWorkerTimeoutTests(unittest.TestCase):
    def test_a_worker_that_stops_answering_is_dropped_instead_of_blocking(self):
        import audio_classifier
        import numpy as np

        killed = threading.Event()

        class Pipe:
            def readline(self):
                killed.wait(5)
                return ""

            def write(self, text):
                return len(text)

            def flush(self):
                pass

            def close(self):
                pass

        class Proc:
            stdin = stdout = Pipe()
            stderr = None

            def poll(self):
                return 1 if killed.is_set() else None

            def kill(self):
                killed.set()

            terminate = kill

            def wait(self, timeout=None):
                return 1

        backend = audio_classifier.YamnetOnnxBackend.__new__(audio_classifier.YamnetOnnxBackend)
        backend._lock = threading.Lock()
        backend._mode, backend._worker, backend._session = "subprocess", Proc(), None
        backend._class_names = ["Music"]
        with mock.patch.object(audio_classifier, "YAMNET_REPLY_TIMEOUT", 0.2):
            started = time.monotonic()
            result = backend.infer_top(np.zeros(16000, dtype=np.float32))

        self.assertEqual(result, [])
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(backend._mode, "unavailable")


class LearningAtExitTests(unittest.IsolatedAsyncioTestCase):
    async def test_learning_in_progress_is_waited_for(self):
        from local_catalog import LocalCatalog
        from recognition import Recognition
        with mock.patch.dict(os.environ, {}, clear=True):
            rec = Recognition(None, mock.Mock(), LocalCatalog(None, threading.Event(), cache_path=None))
        release, learned = threading.Event(), []

        def learn(track, clip, rate):
            release.wait(2.0)
            learned.append(track["title"])
            return True

        rec.local = SimpleNamespace(learn=learn)
        rec._schedule_learn({"title": "Song", "artist": "Band"}, np.zeros(16000 * 5, dtype=np.float32), 16000)
        threading.Timer(0.2, release.set).start()
        await rec.drain_learning()
        self.assertEqual(learned, ["Song"])
        rec.close()


class DeviceSwitchTests(unittest.TestCase):
    def test_audio_from_the_previous_device_is_dropped(self):
        ring = session_store.RollingAudioBuffer()
        ring.append_pcm(bytes(2 * 16000 * 5), 16000, 1)
        state = SimpleNamespace(ring_buffer=ring, latest_window=("window",))
        session_store.drop_captured_audio(state)
        self.assertIsNone(state.latest_window)
        self.assertIsNone(ring.get_recent(15.0))
        ring.append_pcm(bytes(2 * 16000 * 3), 16000, 1)  # the new device, same format
        self.assertEqual(ring.available_seconds(), 3.0)


if __name__ == "__main__":
    unittest.main()

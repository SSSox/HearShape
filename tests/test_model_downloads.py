"""Downloading models and the GPU pack: order, cancelling, failures."""

import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest import mock
import unittest

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent)]

import app as app_module
import model_manager


class DownloadQueueTests(unittest.IsolatedAsyncioTestCase):
    def test_two_model_downloads_run_one_after_the_other(self):
        running, overlap = [], []

        def download(model_dir, *, offline):
            running.append(1)
            overlap.append(len(running))
            time.sleep(0.05)
            running.pop()
            return True

        with mock.patch.object(model_manager, "_download_yamnet_files", download):
            threads = [threading.Thread(target=model_manager.download_yamnet_model) for _ in range(3)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(5)
        self.assertEqual(overlap, [1, 1, 1])


class ModelDownloadCancelTests(unittest.TestCase):
    def test_cancel_before_the_download_thread_starts_is_kept(self):
        import model_manager
        started = []

        class LateThread:
            def __init__(self, target, **_):
                self.target = target

            def start(self):
                started.append(self.target)

        with mock.patch.dict(os.environ, {"HEARSHAPE_OFFLINE": "0", "HEARSHAPE_AUTO_DOWNLOAD_MODELS": ""}), \
                mock.patch.object(model_manager, "has_valid_yamnet", return_value=False), \
                mock.patch.object(model_manager, "detect_onnx_python", return_value="inprocess"), \
                mock.patch.object(model_manager.threading, "Thread", LateThread), \
                mock.patch.object(model_manager, "_download_yamnet_files", return_value=True) as download:
            self.assertTrue(model_manager.schedule_yamnet_download(None, allow_auto=True))
            model_manager.cancel_yamnet_download()
            started[0]()
            download.assert_not_called()
        model_manager._DOWNLOAD_CANCEL.clear()


class ModelDownloadTests(unittest.TestCase):
    def test_cancelling_stops_the_download_instead_of_trying_the_next_mirror(self):
        import model_manager

        cancel = threading.Event()
        asked = []

        class Reply:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, size):
                cancel.set()
                return b"x" * 1024

        def urlopen(request, timeout=0):
            asked.append(request.full_url)
            return Reply()

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(model_manager.urllib.request, "urlopen", urlopen):
            dest = Path(tmp) / "model.onnx"
            done = model_manager._download_file(("http://one.invalid/m", "http://two.invalid/m"), dest, 1, cancel=cancel)

            self.assertFalse(done)
            self.assertEqual(asked, ["http://one.invalid/m"])
            self.assertEqual(list(Path(tmp).iterdir()), [], "no partial file is left behind")


class GpuSetupTests(unittest.IsolatedAsyncioTestCase):
    async def test_failed_card_check_is_logged(self):
        import app as app_module

        def broken():
            raise RuntimeError("driver crashed")

        state = SimpleNamespace(recognizer=SimpleNamespace(whisper_device="auto", apply_whisper_device=broken))
        with mock.patch.object(app_module, "gpu_pack_status", return_value={"downloading": False}), \
                mock.patch.object(app_module, "publish"), \
                self.assertLogs(app_module.log, "WARNING") as logs:
            await app_module._finish_gpu_setup(state)
        self.assertIn("driver crashed", logs.output[0])


if __name__ == "__main__":
    unittest.main()

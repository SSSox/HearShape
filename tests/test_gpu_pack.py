"""The graphics card library for Whisper: download, choice in settings and fallback to the processor."""

import asyncio
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock
import wave
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app as hearshape
import model_manager
from recognition import Recognition
from session_store import load_app_prefs
from whisper_worker import _WhisperWorker


def _wheel(*names: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in names:
            archive.writestr(name, b"library " + name.encode())
    return buffer.getvalue()


GOOD_WHEEL = _wheel("nvidia/cublas/bin/cublas64_12.dll", "nvidia/cublas/bin/cublasLt64_12.dll", "../escaped.dll",
                    "nvidia_cublas_cu12-1.dist-info/licenses/License.txt")


class _Response(io.BytesIO):
    status = 200


class DownloadTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.models = Path(temp.name) / "models"
        env = mock.patch.dict(os.environ, {"HEARSHAPE_MODELS_DIR": str(self.models)})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(model_manager._GPU_CANCEL.clear)
        self.addCleanup(model_manager._GPU_STATE.update, downloading=False, received=0, error="")
        model_manager._GPU_CANCEL.clear()
        model_manager._GPU_STATE.update(downloading=True, received=0, error="")

    def install(self, payload: bytes, sha256: str = "") -> list[str]:
        with mock.patch.object(model_manager, "CUBLAS_SHA256", sha256 or hashlib.sha256(payload).hexdigest()), \
                mock.patch.object(model_manager.urllib.request, "urlopen", lambda *a, **k: _Response(payload)):
            model_manager._install_gpu_pack()
        return sorted(p.name for p in self.models.parent.rglob("*") if p.is_file())

    def test_only_the_two_libraries_are_kept(self):
        files = self.install(GOOD_WHEEL)
        self.assertEqual(files, ["NVIDIA-License.txt", "cublas64_12.dll", "cublasLt64_12.dll"])
        self.assertTrue(model_manager.has_gpu_pack())
        self.assertEqual(model_manager.gpu_pack_status()["error"], "")
        self.assertFalse(model_manager.gpu_pack_status()["downloading"])

    def test_a_file_with_the_wrong_checksum_installs_nothing(self):
        self.assertEqual(self.install(GOOD_WHEEL, sha256="0" * 64), [])
        self.assertEqual(model_manager.gpu_pack_status()["error"], "download")

    def test_an_archive_without_a_library_installs_nothing(self):
        self.assertEqual(self.install(_wheel("nvidia/cublas/bin/cublas64_12.dll")), [])
        self.assertEqual(model_manager.gpu_pack_status()["error"], "unpack")

    def test_a_cancelled_download_leaves_nothing_and_no_error(self):
        model_manager.cancel_gpu_pack_download()
        self.assertEqual(self.install(GOOD_WHEEL), [])
        self.assertEqual(model_manager.gpu_pack_status()["error"], "")

    def test_too_little_disk_space_is_said_before_downloading(self):
        with mock.patch.object(model_manager.shutil, "disk_usage", return_value=SimpleNamespace(free=10_000)):
            self.assertEqual(self.install(GOOD_WHEEL), [])
        self.assertEqual(model_manager.gpu_pack_status()["error"], "disk")

    def test_the_card_download_does_not_touch_the_sound_model_status(self):
        self.install(GOOD_WHEEL)
        self.assertFalse(model_manager.model_status()["downloading"])


FAKE_FASTER_WHISPER = '''
import os

class _Segment:
    def __init__(self, text):
        self.text = text

class _Info:
    language = "en"

class WhisperModel:
    def __init__(self, name, device, compute_type, local_files_only):
        self.device = device

    def transcribe(self, audio, **kwargs):
        broken = os.environ.get("FAKE_CARD", "")
        if self.device == "cuda" and (broken == "no library" or (broken == "fails later" and audio.any())):
            raise RuntimeError("cublas64_12.dll is not found")
        if self.device == "cuda" and broken == "crashes":
            os._exit(3)
        return [_Segment("heard on " + self.device)], _Info()
'''


class WorkerFallbackTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = temp.name
        Path(self.folder, "faster_whisper.py").write_text(FAKE_FASTER_WHISPER, encoding="utf-8")
        self.wav = str(Path(self.folder, "clip.wav"))
        with wave.open(self.wav, "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(16000)
            out.writeframes(b"\x10\x00" * 16000)

    def worker(self, card: str, gpu_dir: str | None = None) -> _WhisperWorker:
        env = mock.patch.dict(os.environ, {"PYTHONPATH": self.folder, "FAKE_CARD": card})
        env.start()
        self.addCleanup(env.stop)
        worker = _WhisperWorker(sys.executable, self.folder if gpu_dir is None else gpu_dir)
        self.addCleanup(worker.close)
        return worker

    def test_the_card_is_used_when_it_works(self):
        worker = self.worker("")
        self.assertEqual(worker.start(), "cuda")
        self.assertEqual(worker.transcribe_file(self.wav), "heard on cuda")

    def test_without_a_gpu_folder_the_processor_is_used(self):
        self.assertEqual(self.worker("", gpu_dir="").start(), "cpu")

    def test_a_missing_library_falls_back_at_start(self):
        worker = self.worker("no library")
        self.assertEqual(worker.start(), "cpu")
        self.assertEqual(worker.transcribe_file(self.wav), "heard on cpu")

    def test_a_card_that_fails_later_still_answers_that_request(self):
        worker = self.worker("fails later")
        self.assertEqual(worker.start(), "cuda")
        self.assertEqual(worker.transcribe_file(self.wav), "heard on cpu")
        self.assertEqual(worker.device, "cpu")

    def test_a_closed_worker_does_not_start_again_or_switch_lyrics_off(self):
        worker = self.worker("")
        worker.start()
        worker.close()
        self.assertEqual(worker.transcribe_file(self.wav), "")
        self.assertIsNone(worker._proc)
        self.assertFalse(worker.unavailable)

    def test_a_card_that_kills_the_process_does_not_switch_lyrics_off(self):
        worker = self.worker("crashes")
        self.assertEqual(worker.start(), "cpu")
        self.assertFalse(worker.unavailable)


class ChoiceTests(unittest.TestCase):
    def recognizer(self, python: str = "inprocess") -> Recognition:
        rec = Recognition.__new__(Recognition)
        rec._whisper_worker, rec._whisper_python, rec._whisper_checking = None, python, False
        rec.whisper_device = "auto"
        return rec

    def test_the_card_needs_the_driver_the_library_and_the_choice(self):
        rec = self.recognizer()
        for driver, pack, choice, used in ((True, True, "auto", True), (True, True, "cpu", False),
                                           (False, True, "auto", False), (True, False, "auto", False)):
            rec.whisper_device = choice
            with mock.patch("recognition.nvidia_driver_present", return_value=driver), \
                    mock.patch("recognition.has_gpu_pack", return_value=pack):
                self.assertEqual(bool(rec._whisper_gpu_dir()), used, (driver, pack, choice))

    def test_changing_the_choice_replaces_the_worker(self):
        rec = self.recognizer()
        card = rec._get_whisper_worker("C:/libs")
        self.assertIs(rec._get_whisper_worker("C:/libs"), card)
        processor = rec._get_whisper_worker("")
        self.assertIsNot(processor, card)
        self.assertEqual(card._python_exe, sys.executable)

    def test_choosing_the_processor_lets_go_of_the_card_at_once(self):
        rec = self.recognizer("python")
        card = rec._get_whisper_worker("C:/libs")
        card.close = mock.Mock()
        rec.whisper_device = "cpu"
        rec.apply_whisper_device()
        card.close.assert_called_once()
        self.assertEqual(rec._whisper_worker.gpu_dir, "")

    def test_the_saved_choice_is_loaded_and_garbage_is_ignored(self):
        with tempfile.TemporaryDirectory() as temp:
            for saved, expected in (("cpu", "cpu"), ("auto", "auto"), ("quantum", "auto"), (None, "auto")):
                Path(temp, "app_prefs.json").write_text(json.dumps({"whisper_device": saved}), encoding="utf-8")
                self.assertEqual(load_app_prefs(Path(temp))["whisper_device"], expected, saved)


class EndpointTests(unittest.TestCase):
    def call(self, body, *, origin=None, offline=False):
        host = f"{hearshape.HOST}:{hearshape.PORT}"
        headers = SimpleNamespace(getlist=lambda name: [host] if name == "host" else [origin or f"http://{host}"])

        async def payload():
            return body

        async def run():
            reply = await hearshape.manage_gpu_pack(SimpleNamespace(headers=headers, json=payload))
            return getattr(reply, "status_code", 200)

        with mock.patch.object(hearshape, "effective_offline", return_value=offline), \
                mock.patch.object(hearshape, "schedule_gpu_pack_download", return_value=True) as start, \
                mock.patch.object(hearshape, "_start_gpu_setup"), \
                mock.patch.object(hearshape, "_save_app_prefs"), \
                mock.patch.object(hearshape, "publish"):
            return asyncio.run(run()), start.call_count

    def test_only_the_own_page_may_start_the_download_and_only_online(self):
        self.assertEqual(self.call({"action": "download"}, origin="http://evil.example"), (403, 0))
        self.assertEqual(self.call({"action": "download"}, offline=True), (409, 0))
        self.assertEqual(self.call({"action": "format c"}), (400, 0))
        self.assertEqual(self.call(["download"]), (400, 0))
        self.assertEqual(self.call({"action": "download"}), (200, 1))


if __name__ == "__main__":
    unittest.main()

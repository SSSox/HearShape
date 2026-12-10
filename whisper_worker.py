"""Resident faster-whisper subprocess worker and Python interpreter discovery for lyrics fallback."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading

from logging_setup import get_logger

log = get_logger("recognition")

WHISPER_REPLY_TIMEOUT = 40.0  # below the 45 s timeout of the background lyrics lookup
WHISPER_START_TIMEOUT = 90.0  # loading a cached model on a slow disk


def _readline_with_timeout(proc, seconds: float, worker: str = "Whisper") -> str:
    """One reply line, or "" after killing a worker that stopped answering."""
    box: list[str] = []

    def read() -> None:
        try:
            box.append(proc.stdout.readline())
        except (OSError, ValueError):
            pass

    reader = threading.Thread(target=read, name="whisper-reply", daemon=True)
    reader.start()
    reader.join(seconds)
    if reader.is_alive():
        log.warning("%s worker did not answer in %.0f s; stopping it", worker, seconds)
        proc.kill()  # closes the pipe, which ends the read
        reader.join(2.0)
        return ""
    return box[0] if box else ""


_WHISPER_WORKER_SCRIPT = r"""
import json, os, sys, wave
import numpy as np
from faster_whisper import WhisperModel

names = [m for m in [os.getenv("HEARSHAPE_WHISPER_MODEL", "").strip(), "small", "base", "tiny"] if m]

def run(model, audio):
    segs, info = model.transcribe(
        audio,
        vad_filter=False,
        condition_on_previous_text=False,
        no_speech_threshold=0.78,
        log_prob_threshold=-1.2,
        beam_size=2,
        temperature=[0.0, 0.4],  # the default retries six times on noisy singing
    )
    return " ".join(s.text.strip() for s in segs if s.text.strip()), getattr(info, "language", "")

def load(device, compute_type):
    for name in names:
        try:
            model = WhisperModel(name, device=device, compute_type=compute_type, local_files_only=True)
            if device == "cuda":
                run(model, np.zeros(16000, dtype=np.float32))  # a missing library only shows on first use
            return model, name
        except Exception:
            continue
    return None, ""

device, model = "cuda", None
if os.getenv("HEARSHAPE_WHISPER_GPU") == "1":
    model, loaded_name = load("cuda", "int8_float16")
if model is None:
    device = "cpu"
    model, loaded_name = load("cpu", "int8")

if model is None:
    print(json.dumps({"ready": False, "error": "no_model"}), flush=True)
    sys.exit(2)

def _load_wav_16k(path):
    # Read 16 kHz PCM WAV directly via stdlib wave + numpy so older PyAV versions never crash on metadata_errors!
    with wave.open(path, "rb") as wf:
        raw = wf.readframes(wf.getnframes())
        nch = wf.getnchannels()
    audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if nch > 1:
        audio = audio.reshape(-1, nch).mean(axis=1)
    return audio

print(json.dumps({"ready": True, "model": loaded_name, "device": device}), flush=True)
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        req = json.loads(line)
        wav_path = req.get("wav", "")
        if not wav_path:
            print(json.dumps({"text": ""}), flush=True)
            continue
        audio_input = _load_wav_16k(wav_path)
        try:
            text, lang = run(model, audio_input)
        except Exception:
            if device != "cuda":
                raise
            # The card ran out of memory or the driver failed: carry on with the processor.
            device = "cpu"
            model, loaded_name = load("cpu", "int8")
            text, lang = run(model, audio_input)
        print(json.dumps({"text": text, "lang": lang, "device": device}, ensure_ascii=False), flush=True)
    except Exception as err:
        print(json.dumps({"text": "", "error": str(err)[:180]}, ensure_ascii=False), flush=True)
"""


def has_cached_whisper_model() -> bool:
    """Return True when a local HuggingFace faster-whisper model cache exists."""
    try:
        hub = Path.home() / ".cache" / "huggingface" / "hub"
        if not hub.exists():
            return False
        return any("faster-whisper" in p.name.lower() for p in hub.iterdir())
    except (RuntimeError, OSError):
        return False


def detect_whisper_python() -> str | None:
    """Detect faster-whisper in current Python OR system Python if a local Whisper model is cached."""
    if not has_cached_whisper_model():
        return None
    try:
        if importlib.util.find_spec("faster_whisper") is not None:
            return "inprocess"
    except Exception:
        pass
    sys_py = shutil.which("python")
    if sys_py and Path(sys_py).resolve() != Path(sys.executable).resolve():
        try:
            proc = subprocess.run(
                [sys_py, "-c", "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('faster_whisper') else 1)"],
                capture_output=True,
                timeout=3,
                check=False,
            )
            if proc.returncode == 0:
                return sys_py
        except (OSError, subprocess.SubprocessError):
            pass
    return None


class _WhisperWorker:
    """Resident faster-whisper subprocess worker so the cached model loads ONCE instead of every call."""

    def __init__(self, python_exe: str, gpu_dir: str = ""):
        self._python_exe = python_exe
        self.gpu_dir = gpu_dir  # folder with the graphics card library; "" means the processor
        self.device = ""  # what the running worker really uses: "cuda", "cpu" or "" before the first start
        self._gpu_failed = False
        self._closed = False
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._starting: subprocess.Popen | None = None
        self.unavailable = False

    def _ensure_started(self) -> bool:
        if self.unavailable or self._closed:
            return False
        if self._proc is not None and self._proc.poll() is None:
            return True
        self._proc = None
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = None
        use_gpu = bool(self.gpu_dir) and not self._gpu_failed
        env = dict(os.environ)
        env.pop("HEARSHAPE_WHISPER_GPU", None)
        if use_gpu:
            env["HEARSHAPE_WHISPER_GPU"] = "1"
            # CTranslate2 looks for the library on PATH only; add_dll_directory is not enough.
            env["PATH"] = self.gpu_dir + os.pathsep + env.get("PATH", "")
        try:
            proc = subprocess.Popen(
                [self._python_exe, "-u", "-c", _WHISPER_WORKER_SCRIPT],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=creation_flags,
                env=env,
            )
            assert proc.stdout is not None
            self._starting = proc
            ready_line = _readline_with_timeout(proc, WHISPER_START_TIMEOUT)
            if not ready_line:
                self._terminate_proc(proc)
                if self._closed:  # killed by close(), which says nothing about the card or the model
                    return False
                if use_gpu:  # the card brought the process down: try the processor
                    self._gpu_failed = True
                    return self._ensure_started()
                self.unavailable = True
                return False
            info = json.loads(ready_line)
            if not info.get("ready"):
                self.unavailable = True
                self._terminate_proc(proc)
                return False
            self._proc = proc
            self.device = str(info.get("device") or "cpu")
            log.info("Resident Whisper worker ready (model=%s, device=%s)", info.get("model") or "cached", self.device)
            return True
        except Exception as err:
            log.debug("Resident Whisper worker startup failed: %s", err)
            self._terminate_proc(proc)
            return False

    @staticmethod
    def _terminate_proc(proc: subprocess.Popen | None) -> None:
        if proc is None:
            return
        for pipe in (getattr(proc, "stdin", None), getattr(proc, "stdout", None), getattr(proc, "stderr", None)):
            if pipe is not None:
                try:
                    pipe.close()
                except Exception:
                    pass
        try:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=1.5)
        except Exception:
            try:
                proc.kill()
                proc.wait(timeout=1.0)
            except Exception:
                pass

    def __del__(self) -> None:
        try:
            self._terminate_proc(getattr(self, "_proc", None))
            self._proc = None
        except Exception:
            pass

    def transcribe_file(self, wav_path: str) -> str:
        with self._lock:
            if not self._ensure_started() or self._proc is None:
                return ""
            try:
                assert self._proc.stdin is not None and self._proc.stdout is not None
                self._proc.stdin.write(json.dumps({"wav": wav_path}) + "\n")
                self._proc.stdin.flush()
                line = _readline_with_timeout(self._proc, WHISPER_REPLY_TIMEOUT)
                if not line:
                    self._gpu_failed = self._gpu_failed or self.device == "cuda"
                    self._terminate_proc(self._proc)
                    self._proc = None
                    return ""
                resp = json.loads(line)
                self.device = str(resp.get("device") or self.device)
                if resp.get("error"):
                    log.debug("Whisper worker transcribe error: %s", resp["error"])
                return str(resp.get("text") or "").strip()
            except Exception as err:
                log.debug("Whisper worker I/O error: %s", err)
                self._terminate_proc(self._proc)
                self._proc = None
                return ""

    def start(self) -> str:
        """Start now and say what it runs on, or "" if it cannot start."""
        with self._lock:
            return self.device if self._ensure_started() else ""

    def close(self) -> None:
        # Kill first: a transcription in progress holds the lock and would delay the exit.
        self._closed = True
        for proc in (self._proc, self._starting):
            if proc is not None and proc.poll() is None:
                try:
                    proc.kill()
                except OSError:
                    pass
        with self._lock:
            self._terminate_proc(self._proc)
            self._proc = None

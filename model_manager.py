"""Manage optional downloads: the YAMNet sound-event model and the graphics card library for Whisper."""

import csv
import hashlib
import importlib.util
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import urllib.request
import zipfile

from logging_setup import get_logger

log = get_logger("model_manager")

DEFAULT_MODEL_DIR = Path(__file__).with_name("models")
YAMNET_ONNX_NAME = "yamnet.onnx"
YAMNET_CLASS_MAP_NAME = "yamnet_class_map.csv"

# SHA-256 digests for standard AudioSet 521-class YAMNet ONNX + class map.
# Every downloaded or local model artifact must match these digests before ONNX Runtime loads it.
YAMNET_ONNX_SHA256 = "844ee869ca5426d12c6aa1876280c40099487bda74827da1ccbeeaffbe7143dd"
YAMNET_CLASS_MAP_SHA256 = "cdf24d193e196d9e95912a2667051ae203e92a2ba09449218ccb40ef787c6df2"

# Trusted public mirrors for standard AudioSet 521-class YAMNet ONNX + class map (verified via SHA-256).
YAMNET_ONNX_URLS = (
    "https://huggingface.co/mydubber-org/yamnet-onnx/resolve/main/yamnet.onnx",
    "https://huggingface.co/audiomagic/yamnet-onnx/resolve/main/yamnet.onnx",
)
YAMNET_CLASS_MAP_URLS = (
    "https://raw.githubusercontent.com/tensorflow/models/f8af2291cced43fc9f1d9b41ddbf772ae7b0d7d2/research/audioset/yamnet/yamnet_class_map.csv",
    "https://huggingface.co/mydubber-org/yamnet-onnx/resolve/main/yamnet_class_map.csv",
)

_DOWNLOAD_LOCK = threading.Lock()
_DOWNLOAD_CANCEL = threading.Event()
_ONE_DOWNLOAD = threading.Lock()  # the automatic and the manual download share the files
_cancel_count = 0
_DOWNLOAD_STATE = {"running": False, "last_error": "", "cancelled": False}
_ONNX_PYTHON_UNSET = object()
_ONNX_PYTHON_CACHE = _ONNX_PYTHON_UNSET
_HASH_CACHE: dict[tuple[str, int, int, str], bool] = {}

# Whisper on an NVIDIA card lacks one library, cuBLAS: NVIDIA's own wheel on PyPI, pinned.
# Checked with CTranslate2 4.9 on an RTX 5070: cuDNN and NVRTC are not loaded.
CUBLAS_URL = (
    "https://files.pythonhosted.org/packages/20/e2/fc9a0e985249d873150276d5afb02e39a66817fedbf1a385724393e505ed/"
    "nvidia_cublas_cu12-12.9.2.10-py3-none-win_amd64.whl"
)
CUBLAS_SHA256 = "623f43027d40d44ceadf0043f002bd25cf353e8f13ce90b9a87057019f560661"
CUBLAS_BYTES = 553_162_896
CUBLAS_DLLS = ("cublas64_12.dll", "cublasLt64_12.dll")
GPU_PACK_NEEDS_BYTES = 1_500_000_000  # the wheel and the unpacked libraries side by side

_GPU_LOCK = threading.Lock()
_GPU_CANCEL = threading.Event()
_GPU_STATE = {"downloading": False, "received": 0, "error": ""}


def get_model_dir() -> Path:
    custom = os.getenv("HEARSHAPE_MODELS_DIR", "").strip()
    return Path(custom).expanduser() if custom else DEFAULT_MODEL_DIR


def yamnet_paths(model_dir: Path | None = None) -> tuple[Path, Path]:
    base = model_dir or get_model_dir()
    return base / YAMNET_ONNX_NAME, base / YAMNET_CLASS_MAP_NAME


def detect_onnx_python(*, refresh: bool = False) -> str | None:
    """Find whether onnxruntime is available in-process OR in system Python (cached)."""
    global _ONNX_PYTHON_CACHE
    if not refresh and _ONNX_PYTHON_CACHE is not _ONNX_PYTHON_UNSET:
        return _ONNX_PYTHON_CACHE  # type: ignore[return-value]
    result: str | None = None
    try:
        if importlib.util.find_spec("onnxruntime") is not None:
            result = "inprocess"
    except Exception:
        pass
    if result is None:
        sys_py = shutil.which("python")
        if sys_py:
            try:
                if Path(sys_py).resolve() != Path(sys.executable).resolve():
                    proc = subprocess.run(
                        [
                            sys_py, "-c",
                            "import importlib.util, sys; "
                            "ok = importlib.util.find_spec('onnxruntime') and importlib.util.find_spec('numpy'); "
                            "sys.exit(0 if ok else 1)",
                        ],
                        capture_output=True,
                        timeout=4,
                        check=False,
                    )
                    if proc.returncode == 0:
                        result = sys_py
            except (OSError, subprocess.SubprocessError):
                pass
    _ONNX_PYTHON_CACHE = result
    return result


def load_yamnet_class_names(csv_path: Path) -> list[str]:
    """Load the 521 AudioSet display names from yamnet_class_map.csv."""
    if not csv_path.exists():
        return []
    names: list[str] = []
    try:
        with csv_path.open("r", encoding="utf-8", errors="replace") as fh:
            reader = csv.DictReader(fh)
            if reader.fieldnames and "display_name" in reader.fieldnames:
                for row in reader:
                    name = (row.get("display_name") or "").strip()
                    if name:
                        names.append(name)
            else:
                fh.seek(0)
                for row in csv.reader(fh):
                    if len(row) >= 3 and row[0].isdigit():
                        names.append(row[2].strip())
    except OSError as err:
        log.debug("Failed reading YAMNet class map: %s", err)
        return []
    return names


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(128 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


_SHA256_HEX = re.compile(r"[0-9a-f]{64}")


def _expected_digest(env_name: str, built_in: str) -> str:
    """A digest set in the environment replaces the built-in one only if it is a full SHA-256 hex string."""
    value = os.getenv(env_name, "").strip().lower()
    if _SHA256_HEX.fullmatch(value):
        return value
    if value:
        log.warning("%s is not a SHA-256 digest; using the built-in one", env_name)
    return built_in


def verify_file_sha256(path: Path, expected_sha256: str) -> bool:
    """Verify file integrity against an expected SHA-256 hex digest (stat-cached). No valid digest means not verified."""
    expected = (expected_sha256 or "").strip().lower()
    if not _SHA256_HEX.fullmatch(expected):
        return False
    try:
        st = path.stat()
    except OSError:
        return False
    key = (str(path.resolve()), st.st_mtime_ns, st.st_size, expected)
    cached = _HASH_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        ok = _file_sha256(path) == expected
    except OSError:
        ok = False
    if len(_HASH_CACHE) > 64:
        _HASH_CACHE.clear()
    _HASH_CACHE[key] = ok
    return ok


def has_valid_yamnet(model_dir: Path | None = None) -> bool:
    onnx_path, csv_path = yamnet_paths(model_dir)
    try:
        if not (
            onnx_path.is_file()
            and onnx_path.stat().st_size > 1_000_000
            and csv_path.is_file()
            and csv_path.stat().st_size > 2_000
        ):
            return False
    except OSError:
        return False
    expected_onnx = _expected_digest("HEARSHAPE_YAMNET_ONNX_SHA256", YAMNET_ONNX_SHA256)
    expected_csv = _expected_digest("HEARSHAPE_YAMNET_CLASS_MAP_SHA256", YAMNET_CLASS_MAP_SHA256)
    return verify_file_sha256(onnx_path, expected_onnx) and verify_file_sha256(csv_path, expected_csv)


def _download_file(
    urls: tuple[str, ...], dest: Path, min_bytes: int, expected_sha256: str = "",
    *, cancel: threading.Event | None = None, progress=None,
) -> bool:
    cancel = cancel or _DOWNLOAD_CANCEL
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    expected = (expected_sha256 or "").strip().lower()
    for url in urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "HearShape/2.0"})
            hasher = hashlib.sha256()
            written = 0
            cancelled = False
            with urllib.request.urlopen(req, timeout=25) as resp:
                if getattr(resp, "status", 200) != 200:
                    continue
                with tmp.open("wb") as out:
                    while True:
                        if cancel.is_set():
                            cancelled = True
                            break
                        chunk = resp.read(128 * 1024)
                        if not chunk:
                            break
                        out.write(chunk)
                        hasher.update(chunk)
                        written += len(chunk)
                        if progress is not None:
                            progress(written)
            if cancelled:
                # Windows cannot delete a file that is still open, so this waits for the `with` above.
                tmp.unlink(missing_ok=True)
                return False
            if written < min_bytes:
                log.warning("Downloaded file too small (%d bytes) from %s", written, url)
                tmp.unlink(missing_ok=True)
                continue
            digest = hasher.hexdigest().lower()
            if expected and digest != expected:
                log.warning("SHA-256 mismatch for %s from %s (got %s, expected %s)", dest.name, url, digest, expected)
                tmp.unlink(missing_ok=True)
                continue
            os.replace(tmp, dest)
            return True
        except Exception as err:
            log.debug("Download failed from %s: %s", url, err)
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
    return False


def cancel_yamnet_download() -> bool:
    """Request cancellation of any active YAMNet model download."""
    global _cancel_count
    with _DOWNLOAD_LOCK:
        _cancel_count += 1
        running = bool(_DOWNLOAD_STATE["running"])
        _DOWNLOAD_CANCEL.set()
        if running:
            _DOWNLOAD_STATE["cancelled"] = True
            _DOWNLOAD_STATE["last_error"] = "Cancelled by user"
        return running


def download_yamnet_model(model_dir: Path | None = None, *, offline: bool = False, cancels: int | None = None) -> bool:
    """Download the model once even if asked twice; a cancel also drops the waiting request.

    `cancels` is the cancel count the caller read when it decided to download: a cancel that
    arrives before this function starts running still counts.
    """
    if cancels is None:
        cancels = _cancel_count
    with _ONE_DOWNLOAD:
        if cancels != _cancel_count:
            return False
        return _download_yamnet_files(model_dir, offline=offline)


def _download_yamnet_files(model_dir: Path | None, *, offline: bool) -> bool:
    """Download YAMNet ONNX (~15 MB) + AudioSet 521-class CSV if missing (SHA-256 verified)."""
    if offline or os.getenv("HEARSHAPE_OFFLINE") == "1":
        return False
    onnx_path, csv_path = yamnet_paths(model_dir)
    expected_onnx = _expected_digest("HEARSHAPE_YAMNET_ONNX_SHA256", YAMNET_ONNX_SHA256)
    expected_csv = _expected_digest("HEARSHAPE_YAMNET_CLASS_MAP_SHA256", YAMNET_CLASS_MAP_SHA256)
    with _DOWNLOAD_LOCK:
        if has_valid_yamnet(model_dir):
            return True
        _DOWNLOAD_CANCEL.clear()
        _DOWNLOAD_STATE["running"] = True
        _DOWNLOAD_STATE["cancelled"] = False
        _DOWNLOAD_STATE["last_error"] = ""
    try:
        ok_csv = csv_path.is_file() and csv_path.stat().st_size > 2_000 and verify_file_sha256(csv_path, expected_csv)
        if not ok_csv and not _DOWNLOAD_CANCEL.is_set():
            ok_csv = _download_file(YAMNET_CLASS_MAP_URLS, csv_path, min_bytes=2_000, expected_sha256=expected_csv)
        ok_onnx = onnx_path.is_file() and onnx_path.stat().st_size > 1_000_000 and verify_file_sha256(onnx_path, expected_onnx)
        if not ok_onnx and not _DOWNLOAD_CANCEL.is_set():
            ok_onnx = _download_file(YAMNET_ONNX_URLS, onnx_path, min_bytes=1_000_000, expected_sha256=expected_onnx)
        if ok_onnx and ok_csv:
            log.info("YAMNet ONNX model verified and ready at %s", onnx_path)
            return True
        if _DOWNLOAD_CANCEL.is_set():
            _DOWNLOAD_STATE["cancelled"] = True
            _DOWNLOAD_STATE["last_error"] = "Cancelled by user"
        else:
            _DOWNLOAD_STATE["last_error"] = "Download unavailable or checksum mismatch (using Acoustic DSP classifier)"
        return False
    finally:
        with _DOWNLOAD_LOCK:
            _DOWNLOAD_STATE["running"] = False


def schedule_yamnet_download(
    model_dir: Path | None = None,
    on_ready=None,
    *,
    offline: bool = False,
    allow_auto: bool = False,
) -> bool:
    """Start non-blocking background download only when explicitly opted in (allow_auto=True or env =1)."""
    if offline or os.getenv("HEARSHAPE_OFFLINE") == "1":
        return False
    env_flag = os.getenv("HEARSHAPE_AUTO_DOWNLOAD_MODELS", "").strip().lower()
    if env_flag in ("0", "false", "off"):
        return False
    if not allow_auto and env_flag not in ("1", "true", "on"):
        return False
    if has_valid_yamnet(model_dir):
        return False
    if detect_onnx_python() is None:
        return False

    def worker():
        if download_yamnet_model(model_dir, offline=offline, cancels=cancels) and on_ready is not None:
            try:
                on_ready()
            except Exception:
                pass

    with _DOWNLOAD_LOCK:
        if _DOWNLOAD_STATE["running"]:
            return False
        cancels = _cancel_count
    threading.Thread(target=worker, name="hearshape-yamnet-dl", daemon=True).start()
    return True


def model_status(model_dir: Path | None = None) -> dict:
    onnx_path, csv_path = yamnet_paths(model_dir)
    runtime = detect_onnx_python()
    ready = has_valid_yamnet(model_dir) and runtime is not None
    return {
        "yamnet_ready": ready,
        "yamnet_files_present": has_valid_yamnet(model_dir),
        "onnx_runtime": runtime or "none",
        "downloading": bool(_DOWNLOAD_STATE["running"]),
        "model_path": str(onnx_path),
        "class_map_path": str(csv_path),
        "backend": "YAMNet ONNX + DSP" if ready else "Acoustic DSP",
    }


def nvidia_driver_present() -> bool:
    system = Path(os.environ.get("SystemRoot", "C:/Windows"))
    return os.name == "nt" and (system / "System32" / "nvcuda.dll").is_file()


def gpu_pack_dir(model_dir: Path | None = None) -> Path:
    return (model_dir or get_model_dir()) / "cuda"


def has_gpu_pack(model_dir: Path | None = None) -> bool:
    return all((gpu_pack_dir(model_dir) / name).is_file() for name in CUBLAS_DLLS)


def gpu_pack_status() -> dict:
    return {
        "installed": has_gpu_pack(),
        "downloading": _GPU_STATE["downloading"],
        "percent": min(100, _GPU_STATE["received"] * 100 // CUBLAS_BYTES),
        "error": _GPU_STATE["error"],
    }


def cancel_gpu_pack_download() -> None:
    _GPU_CANCEL.set()


def schedule_gpu_pack_download() -> bool:
    """Download in the background. Only a click starts it, never the program on its own."""
    if os.getenv("HEARSHAPE_OFFLINE") == "1" or has_gpu_pack():
        return False
    with _GPU_LOCK:
        if _GPU_STATE["downloading"]:
            return False
        _GPU_STATE.update(downloading=True, received=0, error="")
        _GPU_CANCEL.clear()
    threading.Thread(target=_install_gpu_pack, name="hearshape-gpu-dl", daemon=True).start()
    return True


def _install_gpu_pack() -> None:
    folder = gpu_pack_dir()
    wheel = folder / "cublas.whl"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(folder).free < GPU_PACK_NEEDS_BYTES:
            _GPU_STATE["error"] = "disk"
        elif _download_file(
            (CUBLAS_URL,), wheel, min_bytes=1, expected_sha256=CUBLAS_SHA256,
            cancel=_GPU_CANCEL, progress=lambda done: _GPU_STATE.update(received=done),
        ):
            _unpack_dlls(wheel, folder)
            log.info("Graphics card library ready at %s", folder)
        elif not _GPU_CANCEL.is_set():
            _GPU_STATE["error"] = "download"
    except (OSError, KeyError, zipfile.BadZipFile) as err:
        log.warning("Could not install the graphics card library: %s", err)
        _GPU_STATE["error"] = "unpack"
    finally:
        try:
            wheel.unlink(missing_ok=True)
        except OSError:
            pass
        _GPU_STATE["downloading"] = False


def _unpack_dlls(wheel: Path, folder: Path) -> None:
    """Only the two named libraries, under their own names: no path from the archive is used."""
    parts = [(folder / name, folder / f"{name}.part") for name in CUBLAS_DLLS]
    try:
        with zipfile.ZipFile(wheel) as archive:
            for target, part in parts:
                with archive.open(f"nvidia/cublas/bin/{target.name}") as source, part.open("wb") as out:
                    shutil.copyfileobj(source, out, 1 << 20)
            for entry in archive.namelist():
                if entry.endswith(".dist-info/licenses/License.txt"):  # the licence travels with the library
                    (folder / "NVIDIA-License.txt").write_bytes(archive.read(entry))
        for target, part in parts:
            os.replace(part, target)
    finally:
        for _, part in parts:
            part.unlink(missing_ok=True)

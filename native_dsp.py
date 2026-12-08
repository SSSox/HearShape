"""Reversible ctypes bridge to the native Rust DSP library (`hearshape_native.dll`).

Provides drop-in accelerated kernels for chroma subsequence DTW, HPSS median masks,
acoustic landmark extraction, audio rescue STFT pipelines, waveform peak downsampling,
and real-time 30 Hz visualizer spectral features.

Set `HEARSHAPE_DISABLE_RUST=1` or `FAST_ANYTHING_DISABLE=1` to bypass native execution
and run the pure-Python/NumPy reference paths without code changes.
"""

from __future__ import annotations

import ctypes
from ctypes import POINTER, Structure, byref, c_double, c_float, c_int8, c_int32, c_size_t, c_uint8, c_uint32
import os
from pathlib import Path
import sys
from typing import Iterable

import numpy as np

ABI_VERSION = 1
VIZ_SPECTRUM_BINS = 48

_F32_P = POINTER(c_float)
_U32_P = POINTER(c_uint32)
_U8_P = POINTER(c_uint8)
_I8_P = POINTER(c_int8)


class _CMelodyScore(Structure):
    _fields_ = [
        ("score", c_double),
        ("aligned_sim", c_double),
        ("contrast", c_double),
        ("transposition", c_int32),
        ("_pad", c_int32),
        ("tempo_ratio", c_double),
    ]


class _CVizSpectralResult(Structure):
    _fields_ = [
        ("peak", c_float * VIZ_SPECTRUM_BINS),
        ("bands", c_float * 5),
        ("pitch", c_float * 12),
        ("low_norm", c_float),
        ("centroid", c_float),
        ("chroma", c_float),
        ("tonality", c_float),
        ("complexity", c_float),
    ]


_LIB: ctypes.CDLL | None = None
_LIB_PATH: Path | None = None
_LOAD_ATTEMPTED = False
_RUNTIME_ENABLED = True
_VIZ_NATIVE_OVERRIDE: bool | None = None

_REQUIRED_EXPORTS = (
    "hearshape_abi_version",
    "hearshape_score_chroma_pair",
    "hearshape_hpss_harmonic_gain",
    "hearshape_extract_fingerprints",
    "hearshape_isolate_harmonics_16k",
    "hearshape_dereverb_16k",
    "hearshape_phase_vocoder_stretch_16k",
    "hearshape_waveform_peaks",
    "hearshape_viz_frame_fft",
)


def _env_disabled() -> bool:
    for var in ("HEARSHAPE_DISABLE_RUST", "FAST_ANYTHING_DISABLE"):
        raw = os.environ.get(var, "").strip().lower()
        if raw in ("1", "true", "yes", "on"):
            return True
    return False


def _windows_arch_tag() -> str:
    import platform
    machine = platform.machine().strip().lower()
    ptr_bits = ctypes.sizeof(ctypes.c_void_p) * 8
    if "arm64" in machine or "aarch64" in machine:
        return "arm64" if ptr_bits == 64 else "x86"
    if ptr_bits == 32 or machine in ("x86", "i386", "i686"):
        return "x86"
    return "x64"


def _candidate_dll_paths() -> list[Path]:
    base = Path(__file__).resolve().parent
    if os.name == "nt":
        arch = _windows_arch_tag()
        names = [f"hearshape_native_{arch}.dll", "hearshape_native.dll"]
    elif sys.platform == "darwin":
        names = ["libhearshape_native.dylib"]
    else:
        names = ["libhearshape_native.so"]
    paths: list[Path] = []
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        for lib_name in names:
            paths.append(exe_dir / "native" / lib_name)
            paths.append(exe_dir / lib_name)
    for lib_name in names:
        paths.append(base / "native" / lib_name)
        paths.append(base / "rust" / "target" / "release" / lib_name)
        paths.append(base / lib_name)
    return paths


def _configure_signatures(lib: ctypes.CDLL) -> None:
    lib.hearshape_abi_version.argtypes = []
    lib.hearshape_abi_version.restype = c_uint32

    lib.hearshape_score_chroma_pair.argtypes = [
        _F32_P, c_size_t, _F32_P, c_size_t, _F32_P, c_size_t, POINTER(_CMelodyScore),
    ]
    lib.hearshape_score_chroma_pair.restype = c_int32

    lib.hearshape_hpss_harmonic_gain.argtypes = [
        _F32_P, c_size_t, c_size_t, c_size_t, c_size_t, c_float, _F32_P,
    ]
    lib.hearshape_hpss_harmonic_gain.restype = c_int32

    lib.hearshape_extract_fingerprints.argtypes = [
        _F32_P, c_size_t, c_size_t, _U32_P, _U32_P, c_size_t, POINTER(c_size_t),
    ]
    lib.hearshape_extract_fingerprints.restype = c_int32

    lib.hearshape_isolate_harmonics_16k.argtypes = [
        _F32_P, c_size_t, c_size_t, c_size_t, _F32_P,
    ]
    lib.hearshape_isolate_harmonics_16k.restype = c_int32

    lib.hearshape_dereverb_16k.argtypes = [
        _F32_P, c_size_t, c_float, c_float, c_size_t, _F32_P,
    ]
    lib.hearshape_dereverb_16k.restype = c_int32

    lib.hearshape_phase_vocoder_stretch_16k.argtypes = [
        _F32_P, c_size_t, c_double, _F32_P, c_size_t, POINTER(c_size_t),
    ]
    lib.hearshape_phase_vocoder_stretch_16k.restype = c_int32

    lib.hearshape_waveform_peaks.argtypes = [
        _F32_P, c_size_t, c_size_t, _F32_P, POINTER(c_size_t),
    ]
    lib.hearshape_waveform_peaks.restype = c_int32

    lib.hearshape_viz_frame_fft.argtypes = [
        _F32_P, c_size_t, c_size_t, _F32_P, _U32_P, _U8_P, _F32_P, _F32_P,
        _F32_P, _I8_P, _F32_P, POINTER(_CVizSpectralResult),
    ]
    lib.hearshape_viz_frame_fft.restype = c_int32


def _verify_and_configure(lib: ctypes.CDLL) -> bool:
    """Validate ABI version first, then verify all required exports and configure ctypes signatures."""
    abi_fn = getattr(lib, "hearshape_abi_version", None)
    if abi_fn is None:
        return False
    abi_fn.argtypes = []
    abi_fn.restype = c_uint32
    if int(abi_fn()) != ABI_VERSION:
        return False
    for symbol in _REQUIRED_EXPORTS:
        if getattr(lib, symbol, None) is None:
            return False
    _configure_signatures(lib)
    return True


def _get_lib() -> ctypes.CDLL | None:
    global _LIB, _LIB_PATH, _LOAD_ATTEMPTED
    if not _RUNTIME_ENABLED or _env_disabled():
        return None
    if _LOAD_ATTEMPTED:
        return _LIB
    _LOAD_ATTEMPTED = True
    for candidate in _candidate_dll_paths():
        if not candidate.is_file():
            continue
        try:
            loaded = ctypes.CDLL(str(candidate))
            if not _verify_and_configure(loaded):
                continue
            _LIB = loaded
            _LIB_PATH = candidate
            return _LIB
        except (OSError, AttributeError, ValueError, TypeError):
            continue
    return None


def reset_native_loader() -> None:
    """Reset cached native DLL load state (used by tests simulating stale/incomplete binaries)."""
    global _LIB, _LIB_PATH, _LOAD_ATTEMPTED
    _LIB = None
    _LIB_PATH = None
    _LOAD_ATTEMPTED = False


def is_viz_native_enabled() -> bool:
    """Visualizer 30 Hz micro-FFT defaults to NumPy (faster on small stereo frames); opt-in via HEARSHAPE_RUST_VIZ=1."""
    if _VIZ_NATIVE_OVERRIDE is not None:
        return _VIZ_NATIVE_OVERRIDE and is_native_available()
    raw = os.environ.get("HEARSHAPE_RUST_VIZ", "").strip().lower()
    return raw in ("1", "true", "yes", "on") and is_native_available()


def set_viz_native_enabled(enabled: bool | None) -> None:
    """Override visualizer native FFT path at runtime (used by A/B parity tests)."""
    global _VIZ_NATIVE_OVERRIDE
    _VIZ_NATIVE_OVERRIDE = None if enabled is None else bool(enabled)


def is_native_available() -> bool:
    """Return True when the native Rust DSP library is loaded and active."""
    return _get_lib() is not None


def native_library_path() -> Path | None:
    """Return the path of the active native library, or None if using Python fallback."""
    return _LIB_PATH if _get_lib() is not None else None


def set_native_enabled(enabled: bool) -> None:
    """Toggle native execution at runtime (used by A/B tests and benchmarks)."""
    global _RUNTIME_ENABLED
    _RUNTIME_ENABLED = bool(enabled)


def score_chroma_pair_native(
    query_chroma: np.ndarray,
    ref_chroma: np.ndarray,
    tempo_scales: Iterable[float],
) -> dict | None:
    """Accelerated `melody_matcher.score_chroma_pair` via Rust, or None on fallback."""
    lib = _get_lib()
    if lib is None:
        return None
    q = np.ascontiguousarray(query_chroma, dtype=np.float32)
    r = np.ascontiguousarray(ref_chroma, dtype=np.float32)
    if q.ndim != 2 or r.ndim != 2 or q.shape[1] != 12 or r.shape[1] != 12:
        return None
    scales = np.ascontiguousarray(tuple(tempo_scales), dtype=np.float32)
    out = _CMelodyScore()
    rc = lib.hearshape_score_chroma_pair(
        q.ctypes.data_as(_F32_P),
        q.shape[0],
        r.ctypes.data_as(_F32_P),
        r.shape[0],
        scales.ctypes.data_as(_F32_P) if len(scales) else None,
        len(scales),
        byref(out),
    )
    if rc != 0:
        return None
    return {
        "score": float(out.score),
        "aligned_sim": float(out.aligned_sim),
        "contrast": float(out.contrast),
        "transposition": int(out.transposition),
        "tempo_ratio": float(out.tempo_ratio),
    }


def hpss_harmonic_gain_native(
    mag: np.ndarray,
    time_kernel: int,
    freq_kernel: int,
    floor_blend: float,
) -> np.ndarray | None:
    """Accelerated HPSS soft harmonic mask for `(n_frames, n_bins)` float32 magnitude."""
    lib = _get_lib()
    if lib is None:
        return None
    arr = np.ascontiguousarray(mag, dtype=np.float32)
    if arr.ndim != 2 or arr.size == 0:
        return None
    n_frames, n_bins = arr.shape
    out = np.empty((n_frames, n_bins), dtype=np.float32)
    rc = lib.hearshape_hpss_harmonic_gain(
        arr.ctypes.data_as(_F32_P),
        n_frames,
        n_bins,
        int(time_kernel),
        int(freq_kernel),
        float(floor_blend),
        out.ctypes.data_as(_F32_P),
    )
    return out if rc == 0 else None


def extract_fingerprints_native(
    samples: np.ndarray,
    rate: int,
) -> tuple[np.ndarray, np.ndarray] | None:
    """Return `(packed_u32, frame_u32)` spectral landmarks via Rust, or None on fallback."""
    lib = _get_lib()
    if lib is None or rate <= 0:
        return None
    arr = np.ascontiguousarray(samples, dtype=np.float32).reshape(-1)
    if len(arr) == 0:
        return np.empty(0, dtype=np.uint32), np.empty(0, dtype=np.uint32)
    est_frames = max(0, (int(len(arr) * 8000 // rate) - 1024) // 256)
    cap = max(256, est_frames * 4 + 32)
    packed = np.empty(cap, dtype=np.uint32)
    frames = np.empty(cap, dtype=np.uint32)
    written = c_size_t(0)
    rc = lib.hearshape_extract_fingerprints(
        arr.ctypes.data_as(_F32_P),
        len(arr),
        int(rate),
        packed.ctypes.data_as(_U32_P),
        frames.ctypes.data_as(_U32_P),
        cap,
        byref(written),
    )
    if rc == -4 and written.value > cap:
        cap = int(written.value)
        packed = np.empty(cap, dtype=np.uint32)
        frames = np.empty(cap, dtype=np.uint32)
        rc = lib.hearshape_extract_fingerprints(
            arr.ctypes.data_as(_F32_P),
            len(arr),
            int(rate),
            packed.ctypes.data_as(_U32_P),
            frames.ctypes.data_as(_U32_P),
            cap,
            byref(written),
        )
    if rc != 0:
        return None
    count = int(written.value)
    return packed[:count], frames[:count]


def isolate_harmonics_16k_native(
    samples: np.ndarray,
    time_kernel: int = 15,
    freq_kernel: int = 13,
) -> np.ndarray | None:
    """Accelerated fused STFT + HPSS + COLA ISTFT at 16 kHz."""
    lib = _get_lib()
    if lib is None:
        return None
    arr = np.ascontiguousarray(samples, dtype=np.float32).reshape(-1)
    if len(arr) == 0:
        return arr.copy()
    out = np.empty(len(arr), dtype=np.float32)
    rc = lib.hearshape_isolate_harmonics_16k(
        arr.ctypes.data_as(_F32_P),
        len(arr),
        int(time_kernel),
        int(freq_kernel),
        out.ctypes.data_as(_F32_P),
    )
    return out if rc == 0 else None


def dereverb_16k_native(
    samples: np.ndarray,
    beta: float = 0.58,
    decay: float = 0.80,
    delay_frames: int = 3,
) -> np.ndarray | None:
    """Accelerated fused STFT + exponential dereverb + COLA ISTFT at 16 kHz."""
    lib = _get_lib()
    if lib is None:
        return None
    arr = np.ascontiguousarray(samples, dtype=np.float32).reshape(-1)
    if len(arr) == 0:
        return arr.copy()
    out = np.empty(len(arr), dtype=np.float32)
    rc = lib.hearshape_dereverb_16k(
        arr.ctypes.data_as(_F32_P),
        len(arr),
        float(beta),
        float(decay),
        int(delay_frames),
        out.ctypes.data_as(_F32_P),
    )
    return out if rc == 0 else None


def phase_vocoder_stretch_16k_native(
    samples: np.ndarray,
    stretch_ratio: float,
) -> np.ndarray | None:
    """Accelerated 16 kHz STFT phase-vocoder time-stretch."""
    lib = _get_lib()
    if lib is None:
        return None
    arr = np.ascontiguousarray(samples, dtype=np.float32).reshape(-1)
    if len(arr) == 0:
        return arr.copy()
    est_len = max(len(arr), int(round(len(arr) * max(stretch_ratio, 0.4)))) + 2048
    out = np.empty(est_len, dtype=np.float32)
    written = c_size_t(0)
    rc = lib.hearshape_phase_vocoder_stretch_16k(
        arr.ctypes.data_as(_F32_P),
        len(arr),
        float(stretch_ratio),
        out.ctypes.data_as(_F32_P),
        est_len,
        byref(written),
    )
    if rc == -4 and written.value > est_len:
        est_len = int(written.value)
        out = np.empty(est_len, dtype=np.float32)
        rc = lib.hearshape_phase_vocoder_stretch_16k(
            arr.ctypes.data_as(_F32_P),
            len(arr),
            float(stretch_ratio),
            out.ctypes.data_as(_F32_P),
            est_len,
            byref(written),
        )
    return out[:int(written.value)] if rc == 0 else None


def waveform_peaks_native(samples: np.ndarray, num_bars: int) -> list[float] | None:
    """Accelerated peak downsampling for melody preview waveforms."""
    lib = _get_lib()
    if lib is None or num_bars <= 0:
        return None
    arr = np.ascontiguousarray(samples, dtype=np.float32).reshape(-1)
    if len(arr) == 0:
        return []
    out = np.empty(min(int(num_bars), len(arr)), dtype=np.float32)
    written = c_size_t(0)
    rc = lib.hearshape_waveform_peaks(
        arr.ctypes.data_as(_F32_P),
        len(arr),
        int(num_bars),
        out.ctypes.data_as(_F32_P),
        byref(written),
    )
    if rc != 0:
        return None
    return [round(float(v), 3) for v in out[:int(written.value)]]


def viz_frame_fft_native(
    samples: np.ndarray,
    window: np.ndarray,
    bins_u32: np.ndarray,
    repeated_u8: np.ndarray,
    centers_f32: np.ndarray,
    freq_f32: np.ndarray,
    band_edges_f32: np.ndarray,
    pitch_notes_i8: np.ndarray,
    note_hues_f32: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, float, float, float, float, float] | None:
    """Accelerated single-frame 30 Hz visualizer FFT + bands + centroid + chroma + complexity."""
    lib = _get_lib()
    if lib is None:
        return None
    s = np.ascontiguousarray(samples, dtype=np.float32)
    if s.ndim != 2:
        return None
    fft_size, channels = s.shape
    out = _CVizSpectralResult()
    rc = lib.hearshape_viz_frame_fft(
        s.ctypes.data_as(_F32_P),
        fft_size,
        channels,
        window.ctypes.data_as(_F32_P),
        bins_u32.ctypes.data_as(_U32_P),
        repeated_u8.ctypes.data_as(_U8_P),
        centers_f32.ctypes.data_as(_F32_P),
        freq_f32.ctypes.data_as(_F32_P),
        band_edges_f32.ctypes.data_as(_F32_P),
        pitch_notes_i8.ctypes.data_as(_I8_P),
        note_hues_f32.ctypes.data_as(_F32_P),
        byref(out),
    )
    if rc != 0:
        return None
    peak = np.frombuffer(out.peak, dtype=np.float32).copy()
    bands = np.frombuffer(out.bands, dtype=np.float32).copy()
    pitch = np.frombuffer(out.pitch, dtype=np.float32).copy()
    return (
        peak,
        bands,
        pitch,
        float(out.low_norm),
        float(out.centroid),
        float(out.chroma),
        float(out.tonality),
        float(out.complexity),
    )

"""Hybrid Real-Time Sound Event Detection: YAMNet ONNX (521 AudioSet classes) + pure-NumPy Acoustic DSP."""

import base64
from dataclasses import dataclass, field
import json
import subprocess
import threading
import time

import numpy as np

from audio_analysis import decode_audio, resample_audio
from audio_ontology import SOUND_GROUPS, SoundGroup, map_audioset_label
from audio_rescue import _stft, extract_stereo
from logging_setup import get_logger
from whisper_worker import _readline_with_timeout
from model_manager import (
    detect_onnx_python,
    get_model_dir,
    has_valid_yamnet,
    load_yamnet_class_names,
    model_status,
    yamnet_paths,
)

log = get_logger("audio_classifier")

CLASSIFY_RATE = 16000
YAMNET_START_TIMEOUT = 60.0  # onnxruntime import and model load on a slow disk
YAMNET_REPLY_TIMEOUT = 10.0  # one clip takes well under a second
N_FFT = 1024
HOP = 256

_ONNX_WORKER_SCRIPT = r"""
import base64, json, sys
import numpy as np
import onnxruntime as ort

model_path = sys.argv[1]
sess = ort.InferenceSession(model_path, providers=["CPUExecutionProvider"])
inp = sess.get_inputs()[0]
inp_name = inp.name
inp_shape = list(inp.shape or [])
out_names = [o.name for o in sess.get_outputs()]

sys.stdout.write(json.dumps({"ready": True, "input_shape": inp_shape}) + "\n")
sys.stdout.flush()

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        req = json.loads(line)
        raw = base64.b64decode(req["pcm_b64"])
        wav = np.frombuffer(raw, dtype=np.float32)
        if len(wav) == 0:
            sys.stdout.write(json.dumps({"scores": []}) + "\n")
            sys.stdout.flush()
            continue
        # Adapt dynamically to either [N] waveform input or [B, 15600] framed waveform input.
        if len(inp_shape) == 2 and (inp_shape[1] == 15600 or inp_shape[1] is None):
            frame_len = int(inp_shape[1]) if isinstance(inp_shape[1], int) else 15600
            if len(wav) < frame_len:
                padded = np.zeros(frame_len, dtype=np.float32)
                padded[:len(wav)] = wav
                batch = padded[np.newaxis, :]
            else:
                step = max(frame_len // 2, 7800)
                starts = list(range(0, max(1, len(wav) - frame_len + 1), step))[-4:]
                batch = np.stack([wav[s:s + frame_len] for s in starts], axis=0).astype(np.float32)
            out = sess.run([out_names[0]], {inp_name: batch})[0]
        else:
            out = sess.run([out_names[0]], {inp_name: wav.astype(np.float32)})[0]
        arr = np.asarray(out, dtype=np.float32)
        if arr.ndim == 2:
            scores = np.mean(arr, axis=0)
        else:
            scores = arr.reshape(-1)
        top_idx = np.argsort(scores)[-18:][::-1]
        top = [[int(i), round(float(scores[i]), 4)] for i in top_idx if float(scores[i]) >= 0.05]
        sys.stdout.write(json.dumps({"top": top}) + "\n")
        sys.stdout.flush()
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": str(exc)}) + "\n")
        sys.stdout.flush()
"""


@dataclass(frozen=True)
class SoundDetection:
    group_id: str
    label: str
    label_en: str
    category: str
    icon: str
    confidence: float
    source: str                 # "yamnet" | "dsp" | "hybrid" | "shazam_ambient"
    raw_labels: tuple[str, ...] = ()
    band_loudness: float = 0.0  # Relative 0..1 loudness share in the sound's characteristic frequency band

    def to_dict(self) -> dict:
        return {
            "id": self.group_id,
            "label": self.label,
            "label_en": self.label_en,
            "category": self.category,
            "icon": self.icon,
            "confidence": round(float(self.confidence), 3),
            "source": self.source,
            "raw_labels": list(self.raw_labels),
            "band_loudness": round(float(self.band_loudness), 3),
        }


@dataclass(frozen=True)
class ClassificationFrame:
    detections: list[SoundDetection]
    backend: str                # "YAMNet ONNX + DSP" | "Acoustic DSP"
    elapsed_ms: float
    rms: float
    spectrum_bars: list[float]  # 16 compact 0..1 visual equalizer levels
    dsp_metrics: dict
    instruments: dict[str, float] = field(default_factory=dict)


INSTRUMENT_CLASSES = {
    "piano": ("piano", "electric piano"),
    "guitar": ("guitar", "electric guitar", "acoustic guitar", "steel guitar, slide guitar", "tapping (guitar technique)"),
    "synth": ("synthesizer",),
    "snare": ("snare drum", "drum roll"),
    "hat": ("hi-hat", "cymbal"),
    "kick": ("bass drum",),
    "bass_inst": ("bass guitar", "double bass"),
}


def instrument_confidence(predictions):
    """Keep model class confidence separate from spectral transient estimates."""
    scores = {label.strip().casefold(): float(score) for label, score in predictions}
    return {
        cue: round(min(1.0, max(0.0, (max((scores.get(label, 0.0) for label in labels)) - .33) / .49)), 3)
        for cue, labels in INSTRUMENT_CLASSES.items()
    }


class YamnetOnnxBackend:
    """Runs YAMNet ONNX either in-process or via a single persistent system-Python worker (~18 ms/call)."""

    def __init__(self, model_dir=None):
        self._model_dir = model_dir or get_model_dir()
        self._lock = threading.Lock()
        self._class_names: list[str] = []
        self._session = None
        self._inp_name = ""
        self._inp_shape: list = []
        self._out_name = ""
        self._worker: subprocess.Popen | None = None
        self._mode: str = "uninitialized"   # "inprocess" | "subprocess" | "unavailable"
        self._try_init()

    @property
    def available(self) -> bool:
        return self._mode in ("inprocess", "subprocess")

    def reload(self) -> bool:
        with self._lock:
            self._close_worker_unlocked()
            self._session = None
            self._mode = "uninitialized"
            self._try_init()
            return self.available

    def _try_init(self) -> None:
        if not has_valid_yamnet(self._model_dir):
            self._mode = "unavailable"
            return
        onnx_path, csv_path = yamnet_paths(self._model_dir)
        self._class_names = load_yamnet_class_names(csv_path)
        if len(self._class_names) < 100:
            self._mode = "unavailable"
            return

        runtime = detect_onnx_python()
        if runtime is None:
            self._mode = "unavailable"
            return

        if runtime == "inprocess":
            try:
                import onnxruntime as ort  # type: ignore
                sess = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
                inp = sess.get_inputs()[0]
                self._session = sess
                self._inp_name = inp.name
                self._inp_shape = list(inp.shape or [])
                self._out_name = sess.get_outputs()[0].name
                self._mode = "inprocess"
                log.info("YAMNet ONNX loaded in-process (%d AudioSet classes)", len(self._class_names))
                return
            except Exception as err:
                log.warning("In-process YAMNet load failed: %s", err)
                self._mode = "unavailable"
                return

        # Resident system-Python ONNX worker (eliminates subprocess startup lag!)
        try:
            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.Popen(
                [runtime, "-u", "-c", _ONNX_WORKER_SCRIPT, str(onnx_path)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=creation_flags,
            )
            assert proc.stdout is not None
            ready_line = _readline_with_timeout(proc, YAMNET_START_TIMEOUT, "YAMNet").strip()
            msg = json.loads(ready_line) if ready_line else {}
            if msg.get("ready"):
                self._worker = proc
                self._mode = "subprocess"
                log.info("YAMNet ONNX resident worker ready (%d AudioSet classes)", len(self._class_names))
                return
            proc.terminate()
        except Exception as err:
            log.debug("YAMNet ONNX resident worker unavailable: %s", err)
        self._mode = "unavailable"

    def close(self) -> None:
        with self._lock:
            self._close_worker_unlocked()

    def _close_worker_unlocked(self) -> None:
        if self._worker is not None:
            proc = self._worker
            self._worker = None
            for pipe in (getattr(proc, "stdin", None), getattr(proc, "stdout", None), getattr(proc, "stderr", None)):
                if pipe is not None:
                    try:
                        pipe.close()
                    except Exception:
                        pass
            try:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=1.0)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=1.0)
                except Exception:
                    pass

    def __del__(self) -> None:
        try:
            self._close_worker_unlocked()
        except Exception:
            pass

    def infer_top(self, audio_16k_norm: np.ndarray) -> list[tuple[str, float]]:
        """Run YAMNet inference on normalized [-1, 1] 16 kHz float32 audio -> [(class_name, prob), ...]."""
        if not self.available or len(audio_16k_norm) < 4000:
            return []
        clip = np.clip(audio_16k_norm[-int(CLASSIFY_RATE * 3.0):], -1.0, 1.0).astype(np.float32)

        with self._lock:
            if self._mode == "inprocess" and self._session is not None:
                try:
                    if len(self._inp_shape) == 2 and (self._inp_shape[1] == 15600 or self._inp_shape[1] is None):
                        frame_len = int(self._inp_shape[1]) if isinstance(self._inp_shape[1], int) else 15600
                        if len(clip) < frame_len:
                            padded = np.zeros(frame_len, dtype=np.float32)
                            padded[:len(clip)] = clip
                            batch = padded[np.newaxis, :]
                        else:
                            step = max(frame_len // 2, 7800)
                            starts = list(range(0, max(1, len(clip) - frame_len + 1), step))[-4:]
                            batch = np.stack([clip[s:s + frame_len] for s in starts], axis=0)
                        out = self._session.run([self._out_name], {self._inp_name: batch})[0]
                    else:
                        out = self._session.run([self._out_name], {self._inp_name: clip})[0]
                    arr = np.asarray(out, dtype=np.float32)
                    scores = np.mean(arr, axis=0) if arr.ndim == 2 else arr.reshape(-1)
                    top_idx = np.argsort(scores)[-18:][::-1]
                    return [
                        (self._class_names[int(i)], float(scores[int(i)]))
                        for i in top_idx
                        if int(i) < len(self._class_names) and float(scores[int(i)]) >= 0.05
                    ]
                except Exception as err:
                    log.debug("In-process YAMNet inference failed: %s", err)
                    return []

            if self._mode == "subprocess" and self._worker is not None:
                if self._worker.poll() is not None:
                    self._mode = "unavailable"
                    self._worker = None
                    return []
                try:
                    assert self._worker.stdin is not None and self._worker.stdout is not None
                    b64 = base64.b64encode(clip.tobytes()).decode("ascii")
                    self._worker.stdin.write(json.dumps({"pcm_b64": b64}) + "\n")
                    self._worker.stdin.flush()
                    resp_line = _readline_with_timeout(self._worker, YAMNET_REPLY_TIMEOUT, "YAMNet").strip()
                    if not resp_line:
                        if self._worker.poll() is not None:  # stopped after the timeout, or died
                            self._close_worker_unlocked()
                            self._mode = "unavailable"
                        return []
                    msg = json.loads(resp_line)
                    top = msg.get("top") or []
                    return [
                        (self._class_names[int(idx)], float(score))
                        for idx, score in top
                        if int(idx) < len(self._class_names)
                    ]
                except Exception as err:
                    log.debug("Subprocess YAMNet inference failed: %s", err)
                    self._close_worker_unlocked()
                    self._mode = "unavailable"
                    return []
        return []


def _extract_dsp_scene(
    mono_16k: np.ndarray,
    mid_16k: np.ndarray | None = None,
    side_ratio: float = 0.0,
) -> tuple[dict[str, float], list[float], dict]:
    """Pure-NumPy multi-feature acoustic sound detector (<6 ms, zero external dependencies)."""
    scores: dict[str, float] = {}
    if len(mono_16k) < N_FFT * 2:
        return scores, [0.0] * 16, {}

    rms = float(np.sqrt(np.mean(mono_16k.astype(np.float64) ** 2)))
    if rms < 25.0:
        return scores, [0.0] * 16, {"rms": rms}

    work = (mono_16k / max(rms, 1.0)).astype(np.float32)
    Z = _stft(work)
    mag = np.abs(Z)
    power = mag ** 2
    freqs = np.fft.rfftfreq(N_FFT, d=1.0 / CLASSIFY_RATE)
    total_pow = float(np.sum(np.mean(power, axis=0))) + 1e-12

    # 16 log-spaced visual bars (60..7000 Hz) using normalized relative dB range [-34 dB .. 0 dB]
    # so the spectrum visualizer shows real bass/mid/treble shape instead of saturating at 100%!
    edges = np.geomspace(60.0, 7000.0, 17)
    mean_pow = np.mean(power, axis=0)
    raw_band_mags = np.zeros(16, dtype=np.float32)
    for i in range(16):
        mask = (freqs >= edges[i]) & (freqs < edges[i + 1])
        if np.any(mask):
            raw_band_mags[i] = float(np.sqrt(np.mean(mean_pow[mask])))
    peak_band = float(np.max(raw_band_mags)) + 1e-8
    bars: list[float] = []
    for i in range(16):
        db_rel = 20.0 * float(np.log10(max(float(raw_band_mags[i]), 1e-8) / peak_band))
        level = min(1.0, max(0.06, (db_rel + 34.0) / 34.0))
        bars.append(round(level, 3))

    # Relative energy shares per semantic band (used for expandable per-sound diagnostic metrics)
    band_shares = {
        "rain": min(1.0, float(np.sum(mean_pow[(freqs >= 1800.0) & (freqs <= 7400.0)]) / total_pow) * 2.2),
        "ambient": min(1.0, float(np.sum(mean_pow[(freqs >= 180.0) & (freqs <= 1800.0)]) / total_pow) * 0.65),
        "vinyl": min(1.0, float(np.sum(mean_pow[freqs >= 3800.0]) / total_pow) * 3.0),
        "thunder": min(1.0, float(np.sum(mean_pow[(freqs >= 25.0) & (freqs <= 125.0)]) / total_pow) * 1.8),
        "wind": min(1.0, float(np.sum(mean_pow[(freqs >= 130.0) & (freqs <= 900.0)]) / total_pow) * 1.1),
        "speech": min(1.0, float(np.sum(mean_pow[(freqs >= 300.0) & (freqs <= 3200.0)]) / total_pow) * 0.9),
        "music": min(1.0, float(np.sum(mean_pow[(freqs >= 80.0) & (freqs <= 5500.0)]) / total_pow)),
    }

    # --- 1. Music / Tonal Harmonics (narrow harmonic peaks in active bins + chroma contrast) ---
    mus_mask = (freqs >= 80.0) & (freqs <= 5500.0)
    mus_pow = np.mean(power[:, mus_mask], axis=0) + 1e-12
    # Compare active bins against their local 15-bin neighborhood median (separates tonal notes from smooth speech formants!)
    pad_m = np.pad(mus_pow, (7, 7), mode="edge")
    local_med = np.median(np.lib.stride_tricks.sliding_window_view(pad_m, 15), axis=-1) + 1e-12
    active_bins = mus_pow > (float(np.max(mus_pow)) * 0.015)
    if np.any(active_bins):
        active_prom = np.sort(mus_pow[active_bins] / local_med[active_bins])
        top_prom = float(np.mean(active_prom[-min(6, len(active_prom)):]))
    else:
        top_prom = 1.0
    mus_flatness = float(np.exp(np.mean(np.log(mus_pow))) / float(np.mean(mus_pow)))

    # 12-bin chroma contrast (music strongly concentrates energy on musical pitch classes)
    chroma = np.zeros(12, dtype=np.float32)
    c_mask = (freqs >= 110.0) & (freqs <= 3520.0)
    m_freqs = freqs[c_mask]
    m_mag = np.sqrt(mean_pow[c_mask] + 1e-12)
    midi = np.round(69.0 + 12.0 * np.log2(m_freqs / 440.0)).astype(np.intp) % 12
    np.add.at(chroma, midi, m_mag)
    chroma_std = float(np.std(chroma) / max(float(np.mean(chroma)), 1e-8))

    music_score = 0.0
    if top_prom > 3.2 and mus_flatness < 0.72:
        tonal_part = min(1.0, (top_prom - 3.0) / 14.0)
        chroma_part = min(1.0, max(0.0, (chroma_std - 0.14) / 0.42))
        flat_part = min(1.0, max(0.0, (0.72 - mus_flatness) / 0.52))
        music_score = float(0.50 * tonal_part + 0.30 * chroma_part + 0.20 * flat_part)
    if music_score >= 0.25:
        scores["music"] = round(min(0.98, music_score), 3)

    # --- 2. Rain (continuous stationary broadband floor in 1.8 - 7.4 kHz + high-band flatness) ---
    rain_mask = (freqs >= 1800.0) & (freqs <= 7400.0)
    rain_mag = mag[:, rain_mask]
    rain_p20 = np.percentile(rain_mag, 20, axis=0)
    rain_p80 = np.percentile(rain_mag, 80, axis=0)
    rain_persist = float(np.mean(rain_p20) / max(float(np.mean(rain_p80)), 1e-6))
    rain_floor_pow = rain_p20 ** 2 + 1e-12
    rain_floor_flat = float(np.exp(np.mean(np.log(rain_floor_pow))) / float(np.mean(rain_floor_pow)))
    rain_floor_share = float(np.sum(rain_floor_pow) / total_pow)

    if rain_persist >= 0.34 and rain_floor_flat >= 0.38 and rain_floor_share >= 0.0055:
        p_norm = min(1.0, (rain_persist - 0.30) / 0.32)
        f_norm = min(1.0, (rain_floor_flat - 0.35) / 0.38)
        e_norm = min(1.0, float(np.log10(rain_floor_share / 0.004 + 1.0)) / 1.15)
        rain_score = float(0.42 * p_norm + 0.33 * f_norm + 0.25 * e_norm)
        if rain_score >= 0.34:
            scores["rain"] = round(min(0.96, rain_score), 3)

    # --- 3. Vinyl Crackle (sparse sharp high-frequency impulses > 3.8 kHz with high kurtosis & low duty) ---
    spec_full = np.fft.rfft(work)
    full_freqs = np.fft.rfftfreq(len(work), d=1.0 / CLASSIFY_RATE)
    hf_sig = np.fft.irfft(spec_full * (full_freqs >= 3800.0).astype(np.float32), n=len(work))
    hf_abs = np.abs(hf_sig)
    hf_peak = float(np.percentile(hf_abs, 99.8))
    hf_med = float(np.median(hf_abs)) + 1e-6
    hf_std = float(np.std(hf_sig)) + 1e-6
    hf_kurt = float(np.mean(((hf_sig - float(np.mean(hf_sig))) / hf_std) ** 4))
    spike_thresh = max(7.5 * hf_med, 5.2 * hf_std)
    # Ignore digital full-scale clipping transients when detecting analog vinyl crackle.
    non_clip_mask = np.abs(mono_16k) < 31000.0
    spike_mask = (hf_abs > spike_thresh) & non_clip_mask
    spike_duty = float(np.mean(spike_mask))
    # Count isolated crackle bursts (group samples within 8 ms = 128 samples)
    spike_idx = np.flatnonzero(spike_mask)
    if len(spike_idx) > 0:
        burst_count = 1 + int(np.sum(np.diff(spike_idx) > 128))
    else:
        burst_count = 0
    dur_sec = max(0.5, len(work) / CLASSIFY_RATE)
    bursts_per_sec = burst_count / dur_sec
    if hf_peak >= 0.08 and hf_kurt >= 16.0 and 2.5 <= bursts_per_sec <= 75.0 and spike_duty < 0.018:
        k_norm = min(1.0, (hf_kurt - 14.0) / 40.0)
        b_norm = min(1.0, bursts_per_sec / 20.0)
        vinyl_score = float(0.55 * k_norm + 0.45 * b_norm)
        if vinyl_score >= 0.38:
            scores["vinyl"] = round(min(0.92, vinyl_score), 3)

    # --- 4. Thunder / Low-Frequency Rumble (25..125 Hz broadband rumble with slow swell) ---
    sub_mask = (freqs >= 25.0) & (freqs <= 125.0)
    sub_pow_bins = mean_pow[sub_mask] + 1e-12
    sub_share = float(np.sum(sub_pow_bins) / total_pow)
    sub_flat = float(np.exp(np.mean(np.log(sub_pow_bins))) / float(np.mean(sub_pow_bins)))
    sub_env = np.mean(mag[:, sub_mask], axis=1)
    sub_dyn = float(np.percentile(sub_env, 92) / max(float(np.percentile(sub_env, 25)), 1e-6))
    if sub_share >= 0.16 and sub_flat >= 0.45 and sub_dyn >= 2.2:
        th_score = 0.45 * min(1.0, (sub_share - 0.12) / 0.30) + 0.30 * min(1.0, (sub_flat - 0.40) / 0.40) + 0.25 * min(1.0, (sub_dyn - 1.8) / 3.0)
        if th_score >= 0.38:
            scores["thunder"] = round(min(0.92, th_score), 3)

    # --- 5. Wind (broadband 130..900 Hz swooshing without bright high-band rain floor) ---
    wind_mask = (freqs >= 130.0) & (freqs <= 900.0)
    wind_pow = mean_pow[wind_mask] + 1e-12
    wind_share = float(np.sum(wind_pow) / total_pow)
    wind_flat = float(np.exp(np.mean(np.log(wind_pow))) / float(np.mean(wind_pow)))
    wind_p20 = float(np.mean(np.percentile(mag[:, wind_mask], 20, axis=0)))
    wind_p80 = float(np.mean(np.percentile(mag[:, wind_mask], 80, axis=0)))
    wind_persist = wind_p20 / max(wind_p80, 1e-6)
    if wind_share >= 0.45 and wind_flat >= 0.58 and wind_persist >= 0.38 and rain_floor_share < 0.015 and music_score < 0.45:
        w_score = 0.45 * min(1.0, (wind_flat - 0.52) / 0.35) + 0.35 * min(1.0, (wind_share - 0.40) / 0.40) + 0.20 * min(1.0, wind_persist / 0.70)
        if w_score >= 0.40:
            scores["wind"] = round(min(0.90, w_score), 3)

    # --- 6. Ambient / Atmospheric Drone Layer (sustained mid-band reverb/pad persistence below rain hiss) ---
    pad_mask = (freqs >= 180.0) & (freqs <= 1800.0)
    pad_mag = mag[:, pad_mask]
    if pad_mag.shape[0] > 8:
        a = pad_mag[:-4]
        b = pad_mag[4:]
        reverb_ratio = float(np.sum(a * b) / max(float(np.linalg.norm(a) * np.linalg.norm(b)), 1e-8))
        norms = np.maximum(np.linalg.norm(pad_mag, axis=1, keepdims=True), 1e-8)
        unit = pad_mag / norms
        flux = float(np.mean(np.linalg.norm(np.diff(unit, axis=0), axis=1)))
    else:
        reverb_ratio = 0.0
        flux = 0.5
    pad_persist = float(np.mean(np.percentile(pad_mag, 20, axis=0)) / max(float(np.mean(np.percentile(pad_mag, 80, axis=0))), 1e-6))
    if reverb_ratio >= 0.70 and flux <= 0.34 and (pad_persist >= 0.30 or reverb_ratio >= 0.80):
        amb_score = float(
            0.48 * min(1.0, (reverb_ratio - 0.64) / 0.26)
            + 0.32 * min(1.0, (0.38 - flux) / 0.26)
            + 0.20 * min(1.0, max(0.0, (pad_persist - 0.20) / 0.40))
        )
        if amb_score >= 0.38:
            scores["ambient"] = round(min(0.92, amb_score), 3)

    # --- 7. Human Speech (syllabic 2.5-7.5 Hz modulation in 300-3200 Hz + pause dynamics) ---
    speech_src = work
    if mid_16k is not None and len(mid_16k) >= N_FFT * 2:
        m_rms = float(np.sqrt(np.mean(mid_16k.astype(np.float64) ** 2)))
        if m_rms > 25.0:
            speech_src = (mid_16k / m_rms).astype(np.float32)
    Z_sp = _stft(speech_src) if speech_src is not work else Z
    mag_sp = np.abs(Z_sp)
    voc_mask = (freqs >= 300.0) & (freqs <= 3200.0)
    voc_pow_share = float(np.sum(np.mean(mag_sp[:, voc_mask] ** 2, axis=0)) / (float(np.sum(np.mean(mag_sp ** 2, axis=0))) + 1e-12))
    voc_env = np.mean(mag_sp[:, voc_mask], axis=1)
    speech_mod = 0.0
    voc_pause_ratio = 0.0
    if len(voc_env) >= 32:
        env_c = voc_env - float(np.mean(voc_env))
        env_spec = np.abs(np.fft.rfft(env_c)) ** 2
        env_freqs = np.fft.rfftfreq(len(env_c), d=HOP / CLASSIFY_RATE)
        syl = (env_freqs >= 2.5) & (env_freqs <= 7.5)
        speech_mod = float(np.sum(env_spec[syl]) / max(float(np.sum(env_spec)), 1e-12))
        voc_pause_ratio = float(np.percentile(voc_env, 90) / max(float(np.percentile(voc_env, 15)), 1e-5))
    # Pure speech OR strong voice overlaid on music: require strong syllabic modulation + dynamic pauses + vocal band focus.
    speech_min_mod = 0.30 if music_score < 0.40 else 0.40
    if speech_mod >= speech_min_mod and voc_pow_share >= 0.42 and voc_pause_ratio >= 2.4:
        sp_score = (
            0.48 * min(1.0, (speech_mod - 0.24) / 0.38)
            + 0.27 * min(1.0, (voc_pow_share - 0.35) / 0.45)
            + 0.25 * min(1.0, (voc_pause_ratio - 2.0) / 5.0)
        )
        # Mildly damp if strong musical chroma & steady reverb suggest singing rather than conversation
        if music_score >= 0.65 and voc_pause_ratio < 3.6:
            sp_score *= 0.72
        if sp_score >= 0.38:
            scores["speech"] = round(min(0.95, sp_score), 3)

    # --- 8. Notification / Chime (brief narrow tonal burst in 800-4500 Hz) ---
    chime_mask = (freqs >= 800.0) & (freqs <= 4500.0)
    chime_env = np.max(mag[:, chime_mask], axis=1)
    chime_med = float(np.median(chime_env)) + 1e-6
    chime_peak = float(np.max(chime_env))
    chime_ratio = chime_peak / chime_med
    chime_duty = float(np.mean(chime_env > chime_med * 3.5))
    if chime_ratio >= 6.5 and 0.015 <= chime_duty <= 0.16 and music_score < 0.45:
        notif_score = min(0.88, 0.35 + (chime_ratio - 6.0) / 14.0)
        if notif_score >= 0.42:
            scores["notification"] = round(notif_score, 3)

    dsp_metrics = {
        "rms": round(rms, 1),
        "music_score": round(music_score, 3),
        "rain_persist": round(rain_persist, 3),
        "rain_floor_flat": round(rain_floor_flat, 3),
        "rain_floor_share": round(rain_floor_share, 4),
        "hf_kurtosis": round(hf_kurt, 2),
        "crackle_rate": round(bursts_per_sec, 1),
        "sub_share": round(sub_share, 3),
        "reverb_ratio": round(reverb_ratio, 3),
        "flux": round(flux, 3),
        "speech_mod": round(speech_mod, 3),
        "stereo_side_ratio": round(side_ratio, 3),
        "band_shares": band_shares,
    }
    return scores, bars, dsp_metrics


class AudioSceneClassifier:
    """Hybrid Sound Event Detection combining YAMNet ONNX (when installed) and fast Acoustic DSP."""

    def __init__(self, model_dir=None, enable_yamnet: bool = True):
        self._model_dir = model_dir or get_model_dir()
        self._yamnet = YamnetOnnxBackend(self._model_dir) if enable_yamnet else None

    @property
    def backend_name(self) -> str:
        if self._yamnet is not None and self._yamnet.available:
            return "YAMNet ONNX + DSP"
        return "Acoustic DSP"

    def reload_models(self) -> bool:
        if self._yamnet is None:
            self._yamnet = YamnetOnnxBackend(self._model_dir)
            return self._yamnet.available
        return self._yamnet.reload()

    def status(self) -> dict:
        info = model_status(self._model_dir)
        info["active_backend"] = self.backend_name
        return info

    def close(self) -> None:
        if self._yamnet is not None:
            self._yamnet.close()

    def classify(self, raw: bytes, rate: int, channels: int) -> ClassificationFrame:
        started = time.perf_counter()
        left, right = extract_stereo(raw, channels)
        if len(left) == 0 or rate <= 0:
            return ClassificationFrame([], self.backend_name, 0.0, 0.0, [0.0] * 16, {})

        side_ratio = 0.0
        mid = None
        if right is not None:
            mid = (left + right) * 0.5
            side = (left - right) * 0.5
            mid_rms = float(np.sqrt(np.mean(mid ** 2)))
            side_rms = float(np.sqrt(np.mean(side ** 2)))
            side_ratio = side_rms / max(mid_rms, 1.0)
            mono = mid if mid_rms >= side_rms * 0.5 else left
        else:
            mono = decode_audio(raw, channels)

        tail_len = int(rate * 4.0)
        mono_tail = mono[-tail_len:] if len(mono) > tail_len else mono
        mono_16k, _ = resample_audio(mono_tail, rate, CLASSIFY_RATE) if rate != CLASSIFY_RATE else (mono_tail, rate)
        mid_16k = None
        if mid is not None:
            mid_tail = mid[-tail_len:] if len(mid) > tail_len else mid
            mid_16k, _ = resample_audio(mid_tail, rate, CLASSIFY_RATE) if rate != CLASSIFY_RATE else (mid_tail, rate)

        dsp_scores, bars, dsp_metrics = _extract_dsp_scene(mono_16k, mid_16k=mid_16k, side_ratio=side_ratio)

        # Neural YAMNet ONNX pass (when model + runtime ready)
        yamnet_groups: dict[str, tuple[float, list[str]]] = {}
        yamnet_used = False
        instruments = {}
        if self._yamnet is not None and self._yamnet.available and len(mono_16k) >= 4000:
            audio_norm = np.clip(mono_16k / 32768.0, -1.0, 1.0).astype(np.float32)
            top_preds = self._yamnet.infer_top(audio_norm)
            if top_preds:
                yamnet_used = True
                instruments = instrument_confidence(top_preds)
                for raw_label, prob in top_preds:
                    group = map_audioset_label(raw_label)
                    if group is None:
                        continue
                    prev_prob, prev_raw = yamnet_groups.get(group.id, (0.0, []))
                    # Combine probabilities within same semantic group via noisy-OR / capped max-boost
                    merged_prob = min(0.99, max(prev_prob, prob) + 0.15 * min(prev_prob, prob))
                    if raw_label not in prev_raw and len(prev_raw) < 4:
                        prev_raw.append(raw_label)
                    yamnet_groups[group.id] = (merged_prob, prev_raw)

        # Fuse neural YAMNet + DSP detections cleanly
        detections: list[SoundDetection] = []
        all_group_ids = set(dsp_scores.keys()) | set(yamnet_groups.keys())
        for gid in all_group_ids:
            group: SoundGroup | None = SOUND_GROUPS.get(gid)
            if group is None:
                continue
            d_prob = dsp_scores.get(gid, 0.0)
            y_prob, raw_labels = yamnet_groups.get(gid, (0.0, []))
            if yamnet_used:
                if y_prob > 0.0 and d_prob > 0.0:
                    conf = 0.72 * y_prob + 0.28 * d_prob
                    src = "hybrid"
                elif y_prob > 0.0:
                    conf = y_prob
                    src = "yamnet"
                else:
                    # DSP-only detection while YAMNet ran (e.g. subtle vinyl crackle or ambient reverb)
                    conf = d_prob * 0.85
                    src = "dsp"
            else:
                conf = d_prob
                src = "dsp"

            if conf >= 0.22:
                b_shares = dsp_metrics.get("band_shares") or {}
                b_loud = float(b_shares.get(gid, min(0.85, conf * 0.55)))
                detections.append(SoundDetection(
                    group_id=group.id,
                    label=group.label,
                    label_en=group.label_en,
                    category=group.category,
                    icon=group.icon,
                    confidence=round(min(0.99, conf), 3),
                    source=src,
                    raw_labels=tuple(raw_labels),
                    band_loudness=round(min(0.98, max(0.08, b_loud)), 3),
                ))

        detections.sort(key=lambda d: (-d.confidence, -SOUND_GROUPS[d.group_id].priority))
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return ClassificationFrame(
            detections=detections,
            backend="YAMNet ONNX + DSP" if yamnet_used else "Acoustic DSP",
            elapsed_ms=round(elapsed_ms, 2),
            rms=float(dsp_metrics.get("rms", 0.0)),
            spectrum_bars=bars,
            dsp_metrics=dsp_metrics,
            instruments=instruments,
        )

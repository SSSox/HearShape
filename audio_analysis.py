"""Audio decoding, resampling, WAV encoding, and lightweight acoustic change detection."""

import io
import math
import wave
from dataclasses import dataclass

import numpy as np

ANALYSIS_RATE = 16000
N_BANDS = 16
# Log-spaced edges between 60 Hz and 6000 Hz covering vocal + musical fundamentals/harmonics.
BAND_EDGES_HZ = np.geomspace(60.0, 6000.0, N_BANDS + 1)


def decode_audio(raw: bytes, channels: int) -> np.ndarray:
    """Convert raw 16-bit little-endian interleaved PCM bytes to mono float32 samples."""
    if not raw or channels <= 0:
        return np.empty(0, dtype=np.float32)
    frame_bytes = 2 * channels
    usable = (len(raw) // frame_bytes) * frame_bytes
    if usable == 0:
        return np.empty(0, dtype=np.float32)
    samples = np.frombuffer(raw[:usable], dtype="<i2").reshape(-1, channels)
    if channels == 1:
        return samples[:, 0].astype(np.float32)
    if channels == 2:
        left = samples[:, 0].astype(np.float32)
        right = samples[:, 1].astype(np.float32)
        mono = (left + right) * 0.5
        left_power = float(np.dot(left, left))
        right_power = float(np.dot(right, right))
        if float(np.dot(mono, mono)) < max(left_power, right_power) * 0.25:
            return left if left_power >= right_power else right
        return mono

    mono = samples.mean(axis=1, dtype=np.float32)
    mono_power = float(np.mean(mono ** 2))
    channel_power = np.mean(samples.astype(np.float32) ** 2, axis=0)
    loudest = int(channel_power.argmax())
    if mono_power < float(channel_power[loudest]) * 0.25:
        mono = samples[:, loudest].astype(np.float32)
    return mono


def _lowpass_kernel(cutoff_ratio: float, taps: int = 31) -> np.ndarray:
    """Windowed-sinc lowpass FIR kernel for anti-aliased downsampling."""
    mid = (taps - 1) / 2.0
    n = np.arange(taps, dtype=np.float64) - mid
    h = np.sinc(2.0 * cutoff_ratio * n) * np.hamming(taps)
    h /= np.sum(h)
    return h.astype(np.float32)


def resample_audio(samples: np.ndarray, src_rate: int, target_rate: int = ANALYSIS_RATE) -> tuple[np.ndarray, int]:
    """Resample mono float32 audio cleanly with anti-aliasing when downsampling."""
    if src_rate <= 0 or target_rate <= 0 or src_rate == target_rate or len(samples) < 4:
        return samples, src_rate

    if src_rate > target_rate:
        # Anti-alias lowpass at 0.45 * target_rate / src_rate to keep audio crisp up to ~7.2 kHz at 16 kHz.
        cutoff = min(0.45 * (target_rate / src_rate), 0.45)
        if len(samples) >= 31:
            kernel = _lowpass_kernel(cutoff, taps=31)
            filtered = np.convolve(samples, kernel, mode="same").astype(np.float32)
        else:
            filtered = samples

        if src_rate % target_rate == 0:
            step = src_rate // target_rate
            return np.ascontiguousarray(filtered[::step]), target_rate

        out_len = max(1, int(round(len(filtered) * target_rate / src_rate)))
        positions = np.linspace(0, len(filtered) - 1, out_len, dtype=np.float64)
        left = positions.astype(np.intp)
        right = np.minimum(left + 1, len(filtered) - 1)
        weight = (positions - left).astype(np.float32)
        out = filtered[left] * (1.0 - weight) + filtered[right] * weight
        return out.astype(np.float32), target_rate

    # Upsampling fallback (rare, e.g. 8kHz input).
    out_len = max(1, int(round(len(samples) * target_rate / src_rate)))
    positions = np.linspace(0, len(samples) - 1, out_len, dtype=np.float64)
    left = positions.astype(np.intp)
    right = np.minimum(left + 1, len(samples) - 1)
    weight = (positions - left).astype(np.float32)
    out = samples[left] * (1.0 - weight) + samples[right] * weight
    return out.astype(np.float32), target_rate


def wav_sample(samples: np.ndarray, rate: int, target_rate: int | None = None) -> bytes:
    """Normalize and encode mono float32 audio into 16-bit PCM WAV bytes."""
    if target_rate and rate > target_rate:
        samples, rate = resample_audio(samples, rate, target_rate)
    elif rate > 48000:
        samples, rate = resample_audio(samples, rate, 48000)

    if len(samples) == 0:
        pcm = np.zeros(0, dtype="<i2")
    else:
        peak = float(np.max(np.abs(samples)))
        if peak > 1.0:
            # Boost quiet audio up to 8x, and gently attenuate if peak exceeds int16 ceiling.
            gain = min(8.0, 26000.0 / peak)
            if peak * gain > 32000.0:
                gain = 32000.0 / peak
            scaled = np.clip(samples * gain, -32767.0, 32767.0)
        else:
            scaled = samples
        pcm = scaled.astype("<i2")

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setparams((1, 2, int(rate), 0, "NONE", ""))
        audio.writeframes(pcm.tobytes())
    return buffer.getvalue()


@dataclass(frozen=True)
class AudioFeatures:
    bands: np.ndarray       # Normalized 16-band mean-centered log-spectrum profile
    chroma: np.ndarray      # Normalized 12-bin pitch-class profile
    rms: float              # Linear RMS amplitude (int16 scale)
    log_rms: float          # log1p(rms)
    flatness: float         # Spectral flatness in [0, 1]
    centroid: float         # Normalized log spectral centroid in [0, 1]
    flux: float             # Frame-to-frame spectral flux (rhythmic character)


def compute_audio_features(samples: np.ndarray, rate: int, tail_seconds: float = 3.0) -> AudioFeatures | None:
    """Extract compact spectral & chroma features from the tail of a mono sample buffer."""
    if len(samples) == 0 or rate <= 0:
        return None

    tail_count = int(rate * tail_seconds)
    segment = samples[-tail_count:] if len(samples) > tail_count else samples
    if rate != ANALYSIS_RATE:
        segment, rate = resample_audio(segment, rate, ANALYSIS_RATE)

    if len(segment) < 1024:
        return None

    rms = float(np.sqrt(np.mean(segment.astype(np.float64) ** 2)))
    if rms < 1.0:
        return None

    # Normalize to unit RMS so spectral features are volume-invariant.
    norm_seg = segment / max(rms, 1.0)
    frame_len = 2048
    hop = 1024
    if len(norm_seg) < frame_len:
        padded = np.zeros(frame_len, dtype=np.float32)
        padded[:len(norm_seg)] = norm_seg
        frames = padded[np.newaxis, :]
    else:
        frames = np.lib.stride_tricks.sliding_window_view(norm_seg, frame_len)[::hop]

    window = np.hanning(frame_len).astype(np.float32)
    spectra = np.abs(np.fft.rfft(frames * window, axis=1))
    power = np.mean(spectra ** 2, axis=0)
    freqs = np.fft.rfftfreq(frame_len, d=1.0 / rate)

    # 16 log-spaced spectral bands -> mean-centered log-spectral shape (timbre contrast, volume-invariant).
    raw_bands = np.zeros(N_BANDS, dtype=np.float32)
    for idx in range(N_BANDS):
        lo, hi = BAND_EDGES_HZ[idx], BAND_EDGES_HZ[idx + 1]
        mask = (freqs >= lo) & (freqs < hi)
        if np.any(mask):
            raw_bands[idx] = float(np.log10(np.mean(power[mask]) + 1e-6))
    bands = raw_bands - float(np.mean(raw_bands))
    band_norm = float(np.linalg.norm(bands))
    if band_norm > 1e-8:
        bands = bands / band_norm

    # 12-bin chroma (pitch classes from 110 Hz to 3520 Hz), baseline-subtracted for sharp harmonic contrast.
    chroma = np.zeros(12, dtype=np.float32)
    musical = (freqs >= 110.0) & (freqs <= 3520.0)
    if np.any(musical):
        m_freqs = freqs[musical]
        m_mag = np.sqrt(power[musical] + 1e-12)
        midi = np.round(69.0 + 12.0 * np.log2(m_freqs / 440.0)).astype(np.intp) % 12
        np.add.at(chroma, midi, m_mag)
    chroma = chroma - float(np.mean(chroma))
    chroma_norm = float(np.linalg.norm(chroma))
    if chroma_norm > 1e-8:
        chroma = chroma / chroma_norm

    # Spectral flatness, normalized log-centroid, and temporal flux over musical range (60..6000 Hz).
    band_mask = (freqs >= 60.0) & (freqs <= 6000.0)
    spec_slice = np.maximum(power[band_mask], 1e-12)
    arith = float(np.mean(spec_slice))
    geom = float(np.exp(np.mean(np.log(spec_slice))))
    flatness = min(1.0, max(0.0, geom / max(arith, 1e-12)))

    mag_slice = np.sqrt(spec_slice)
    m_freqs = freqs[band_mask]
    centroid_hz = float(np.sum(m_freqs * mag_slice) / max(float(np.sum(mag_slice)), 1e-12))
    centroid = min(1.0, max(0.0, (math.log2(max(centroid_hz, 60.0) / 60.0)) / math.log2(6000.0 / 60.0)))

    if len(spectra) > 1:
        frame_norm = spectra[:, band_mask]
        frame_sums = np.maximum(np.linalg.norm(frame_norm, axis=1, keepdims=True), 1e-8)
        unit_frames = frame_norm / frame_sums
        flux = float(np.mean(np.linalg.norm(np.diff(unit_frames, axis=0), axis=1)))
    else:
        flux = 0.0

    return AudioFeatures(
        bands=bands,
        chroma=chroma,
        rms=rms,
        log_rms=math.log1p(rms),
        flatness=flatness,
        centroid=centroid,
        flux=flux,
    )


class AcousticChangeDetector:
    """Detects abrupt & same-genre track transitions (skips, crossfades, gapless switches) using low-cost DSP."""

    def __init__(self, strong_threshold: float = 0.29, sustained_threshold: float = 0.17, jump_threshold: float = 0.29):
        self.strong_threshold = strong_threshold
        self.sustained_threshold = sustained_threshold
        self.jump_threshold = jump_threshold
        self._bands: np.ndarray | None = None
        self._chroma: np.ndarray | None = None
        self._log_rms: float = 0.0
        self._centroid: float = 0.0
        self._flux: float = 0.0
        self._prev: AudioFeatures | None = None
        self._updates: int = 0
        self._high_streak: int = 0

    @property
    def has_baseline(self) -> bool:
        return self._bands is not None

    def reset(self) -> None:
        self._bands = None
        self._chroma = None
        self._log_rms = 0.0
        self._centroid = 0.0
        self._flux = 0.0
        self._prev = None
        self._updates = 0
        self._high_streak = 0

    def seed(self, features: AudioFeatures | None) -> None:
        """Initialize the baseline profile for a newly recognized song."""
        if features is None:
            self.reset()
            return
        self._bands = features.bands.copy()
        self._chroma = features.chroma.copy()
        self._log_rms = features.log_rms
        self._centroid = features.centroid
        self._flux = features.flux
        self._prev = features
        self._updates = 1
        self._high_streak = 0

    def blend_confirm(self, features: AudioFeatures | None) -> None:
        """Gently absorb a confirmed new section (verse -> chorus/bridge) of the SAME song into baseline."""
        if features is None:
            return
        if self._bands is None or self._chroma is None:
            self.seed(features)
            return
        alpha = 0.35
        self._bands = (1.0 - alpha) * self._bands + alpha * features.bands
        b_norm = float(np.linalg.norm(self._bands))
        if b_norm > 1e-8:
            self._bands /= b_norm
        self._chroma = (1.0 - alpha) * self._chroma + alpha * features.chroma
        c_norm = float(np.linalg.norm(self._chroma))
        if c_norm > 1e-8:
            self._chroma /= c_norm
        self._log_rms = (1.0 - alpha) * self._log_rms + alpha * features.log_rms
        self._centroid = (1.0 - alpha) * self._centroid + alpha * features.centroid
        self._flux = (1.0 - alpha) * self._flux + alpha * features.flux
        self._prev = features
        self._high_streak = 0
        self._updates += 1

    @staticmethod
    def _distance(a_bands, a_chroma, a_log_rms, a_centroid, a_flux, f: AudioFeatures) -> float:
        spec_dist = max(0.0, min(1.0, (1.0 - float(np.dot(f.bands, a_bands))) * 0.5))
        chroma_dist = max(0.0, min(1.0, (1.0 - float(np.dot(f.chroma, a_chroma))) * 0.5))
        centroid_delta = min(1.0, abs(f.centroid - a_centroid) * 2.5)
        flux_delta = min(1.0, abs(f.flux - a_flux) * 2.0)
        rms_delta = min(1.0, abs(f.log_rms - a_log_rms) / 2.5)
        return (
            0.46 * spec_dist
            + 0.32 * chroma_dist
            + 0.10 * centroid_delta
            + 0.06 * flux_delta
            + 0.06 * rms_delta
        )

    def peek_distance(self, features: AudioFeatures | None) -> float:
        """Measure acoustic distance to the locked song baseline WITHOUT mutating detector state."""
        if features is None or self._bands is None or self._chroma is None:
            return 0.0
        base_score = self._distance(
            self._bands, self._chroma, self._log_rms, self._centroid, self._flux, features
        )
        step_score = (
            self._distance(
                self._prev.bands, self._prev.chroma, self._prev.log_rms,
                self._prev.centroid, self._prev.flux, features,
            )
            if self._prev is not None
            else 0.0
        )
        return max(base_score, step_score)

    def observe(self, features: AudioFeatures | None) -> tuple[bool, float]:
        """Compare a fresh window against the locked song's baseline + immediate previous frame."""
        if features is None:
            return False, 0.0
        if self._bands is None or self._chroma is None:
            self.seed(features)
            return False, 0.0

        base_score = self._distance(
            self._bands, self._chroma, self._log_rms, self._centroid, self._flux, features
        )
        step_score = (
            self._distance(
                self._prev.bands, self._prev.chroma, self._prev.log_rms,
                self._prev.centroid, self._prev.flux, features,
            )
            if self._prev is not None
            else 0.0
        )
        score = max(base_score, step_score)
        self._prev = features

        if self._updates >= 1:
            if base_score >= self.strong_threshold or step_score >= self.jump_threshold:
                self._high_streak += 1
                return True, score
            if base_score >= self.sustained_threshold:
                self._high_streak += 1
                if self._high_streak >= 2:
                    return True, score
                return False, score

        # Still the same song: slowly adapt baseline via EMA to follow verse/chorus evolution.
        self._high_streak = 0
        alpha = 0.22 if self._updates < 3 else 0.10
        self._bands = (1.0 - alpha) * self._bands + alpha * features.bands
        b_norm = float(np.linalg.norm(self._bands))
        if b_norm > 1e-8:
            self._bands /= b_norm
        self._chroma = (1.0 - alpha) * self._chroma + alpha * features.chroma
        c_norm = float(np.linalg.norm(self._chroma))
        if c_norm > 1e-8:
            self._chroma /= c_norm
        self._log_rms = (1.0 - alpha) * self._log_rms + alpha * features.log_rms
        self._centroid = (1.0 - alpha) * self._centroid + alpha * features.centroid
        self._flux = (1.0 - alpha) * self._flux + alpha * features.flux
        self._updates += 1
        return False, score

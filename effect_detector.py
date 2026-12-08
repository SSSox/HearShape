"""Analyze intrinsic sound characteristics vs. confirmed/suspected external audio modifications & spectral metrics."""

from dataclasses import dataclass
import math

import numpy as np

from audio_analysis import decode_audio, resample_audio
from audio_rescue import _stft, extract_stereo

EFFECT_RATE = 16000
N_FFT = 1024
HOP = 256
BASS_BOOST_DB = 30.0

# Map winning rescue variant -> (playback_speed_ratio, label, kind, pitch_preserved)
_VARIANT_SPEED_MAP = {
    "slowed_115": (round(1.0 / 1.15, 2), "Slowed 0.87×", "slowed", False),
    "slowed_125": (round(1.0 / 1.25, 2), "Slowed 0.80×", "slowed", False),
    "slowed_135": (round(1.0 / 1.35, 2), "Slowed 0.74×", "slowed", False),
    "slowed_145": (round(1.0 / 1.45, 2), "Slowed 0.69×", "slowed", False),
    "slowed_154": (round(1.0 / 1.54, 2), "Slowed 0.65×", "slowed", False),
    "slowed_167": (round(1.0 / 1.67, 2), "Slowed 0.60×", "slowed", False),
    "slowed_185": (round(1.0 / 1.85, 2), "Slowed 0.54×", "slowed", False),
    "slowed_107": (round(1.0 / 1.07, 2), "Slowed 0.93×", "slowed", False),
    "tempo_118": (0.85, "Slowed 0.85× (без смены тона)", "slowed", True),
    "tempo_133": (0.75, "Slowed 0.75× (без смены тона)", "slowed", True),
    "tempo_154": (0.65, "Slowed 0.65× (без смены тона)", "slowed", True),
    "tempo_182": (0.55, "Slowed 0.55× (без смены тона)", "slowed", True),
    "tempo_080": (1.25, "Sped-Up 1.25× (без смены тона)", "spedup", True),
    "spedup_091": (round(1.0 / 0.91, 2), "Sped-Up 1.10×", "spedup", False),
    "spedup_085": (round(1.0 / 0.85, 2), "Sped-Up 1.18×", "spedup", False),
    "spedup_079": (round(1.0 / 0.79, 2), "Nightcore 1.27×", "nightcore", False),
    "spedup_073": (round(1.0 / 0.73, 2), "Nightcore 1.37×", "nightcore", False),
}


@dataclass(frozen=True)
class EffectProfile:
    speed_ratio: float
    pitch_semitones: float
    bpm: float | None
    reverb_score: float
    reverb_level: str           # "dry" | "light" | "room" | "hall"
    bass_boost_db: float
    is_bass_boosted: bool
    rolloff_hz: float           # 85% cumulative magnitude rolloff (same magnitude spectrum as centroid!)
    is_lofi: bool
    clip_ratio: float
    is_distorted: bool
    stereo_width: float
    is_8d: bool
    centroid_hz: float          # Spectral centroid on same magnitude spectrum (60..7500 Hz)
    chips: tuple[dict, ...]
    track_characteristics: tuple[dict, ...] = ()
    external_modifications: tuple[dict, ...] = ()
    modifications_need_reference: bool = False

    def to_dict(self) -> dict:
        return {
            "speed_ratio": self.speed_ratio,
            "pitch_semitones": self.pitch_semitones,
            "bpm": self.bpm,
            "reverb_score": self.reverb_score,
            "reverb_level": self.reverb_level,
            "bass_boost_db": self.bass_boost_db,
            "is_bass_boosted": self.is_bass_boosted,
            "rolloff_hz": self.rolloff_hz,
            "is_lofi": self.is_lofi,
            "clip_ratio": self.clip_ratio,
            "is_distorted": self.is_distorted,
            "stereo_width": self.stereo_width,
            "is_8d": self.is_8d,
            "centroid_hz": self.centroid_hz,
            "chips": list(self.chips),
            "track_characteristics": list(self.track_characteristics),
            "external_modifications": list(self.external_modifications),
            "modifications_need_reference": self.modifications_need_reference,
        }


def _estimate_bpm(mag: np.ndarray, hop: int, rate: int) -> float | None:
    """Fast onset-strength autocorrelation BPM estimator in [64, 175] BPM with octave-error damping."""
    if mag.shape[0] < 48:
        return None
    diff = np.maximum(0.0, np.diff(mag, axis=0))
    onset = np.mean(diff, axis=1)
    onset = onset - float(np.mean(onset))
    norm = float(np.dot(onset, onset))
    if norm < 1e-8:
        return None
    fps = rate / float(hop)  # ~62.5 frames/sec
    min_lag = max(5, int(round(fps * 60.0 / 172.0)))
    max_lag = min(len(onset) - 4, int(round(fps * 60.0 / 64.0)))
    if max_lag <= min_lag:
        return None

    best_lag = 0
    best_score = 0.0
    best_raw = 0.0
    for lag in range(min_lag, max_lag + 1):
        raw_c = float(np.dot(onset[:-lag], onset[lag:])) / norm
        # Gentle tempo prior centered around 110 BPM avoids double-tempo 178 BPM bias on ambient/slowed tracks
        cand_bpm = 60.0 * fps / float(lag)
        prior = math.exp(-0.5 * ((math.log2(cand_bpm / 108.0)) / 0.55) ** 2)
        score = raw_c * (0.75 + 0.25 * prior)
        if score > best_score:
            best_score = score
            best_raw = raw_c
            best_lag = lag
    if best_raw < 0.14 or best_lag <= 0:
        return None
    bpm = 60.0 * fps / float(best_lag)
    return round(bpm, 1)


def _detect_8d_panning(left: np.ndarray, right: np.ndarray | None, rate: int) -> tuple[float, bool]:
    """Compute stereo width and detect slow smooth L/R 8D audio panning sweeps."""
    if right is None or len(left) < rate:
        return 0.0, False
    mid = (left + right) * 0.5
    side = (left - right) * 0.5
    mid_rms = float(np.sqrt(np.mean(mid ** 2)))
    side_rms = float(np.sqrt(np.mean(side ** 2)))
    width = round(side_rms / max(mid_rms, 1.0), 3)

    block = max(256, int(rate * 0.2))
    n_blocks = len(left) // block
    if n_blocks < 8:
        return width, False
    l_blk = left[:n_blocks * block].reshape(n_blocks, block)
    r_blk = right[:n_blocks * block].reshape(n_blocks, block)
    l_rms = np.sqrt(np.mean(l_blk ** 2, axis=1))
    r_rms = np.sqrt(np.mean(r_blk ** 2, axis=1))
    denom = l_rms + r_rms + 1e-6
    pan = (r_rms - l_rms) / denom
    pan_min = float(np.min(pan))
    pan_max = float(np.max(pan))
    pan_range = pan_max - pan_min
    mean_step = float(np.mean(np.abs(np.diff(pan))))
    is_8d = pan_min <= -0.22 and pan_max >= 0.22 and pan_range >= 0.62 and mean_step <= 0.35
    return width, is_8d


def analyze_audio_effects(
    raw: bytes,
    rate: int,
    channels: int,
    *,
    rescue_variant: str = "",
    has_vinyl: bool = False,
) -> EffectProfile:
    """Analyze intrinsic sound character, confirmed speed/pitch edits, suspected spectral FX, and consistent spectral metrics."""
    left, right = extract_stereo(raw, channels)
    if len(left) == 0 or rate <= 0:
        return EffectProfile(1.0, 0.0, None, 0.0, "dry", 0.0, False, 0.0, False, 0.0, False, 0.0, False, 0.0, ())

    mono = decode_audio(raw, channels)
    tail_n = int(rate * 4.5)
    mono_tail = mono[-tail_n:] if len(mono) > tail_n else mono
    l_tail = left[-tail_n:] if len(left) > tail_n else left
    r_tail = right[-tail_n:] if right is not None and len(right) > tail_n else right

    clip_ratio = round(float(np.mean(np.abs(mono_tail) >= 32100.0)), 4)
    is_distorted = clip_ratio >= 0.015

    stereo_width, is_8d = _detect_8d_panning(l_tail, r_tail, rate)

    work, _ = resample_audio(mono_tail, rate, EFFECT_RATE) if rate != EFFECT_RATE else (mono_tail, rate)
    rms = float(np.sqrt(np.mean(work.astype(np.float64) ** 2)))
    if rms < 25.0 or len(work) < N_FFT * 2:
        return EffectProfile(1.0, 0.0, None, 0.0, "dry", 0.0, False, 0.0, False, clip_ratio, is_distorted, stereo_width, is_8d, 0.0, ())

    Z = _stft((work / rms).astype(np.float32))
    mag = np.abs(Z)
    power = mag ** 2
    freqs = np.fft.rfftfreq(N_FFT, d=1.0 / EFFECT_RATE)
    mean_pow = np.mean(power, axis=0) + 1e-12
    mean_mag = np.mean(mag, axis=0) + 1e-12

    # 1. Confirmed Speed & Pitch shift (ONLY from verified fingerprint speed-rescue!)
    speed_ratio = 1.0
    pitch_st = 0.0
    speed_chip = None
    if rescue_variant in _VARIANT_SPEED_MAP:
        speed_ratio, speed_label, speed_kind, pitch_preserved = _VARIANT_SPEED_MAP[rescue_variant]
        pitch_st = 0.0 if pitch_preserved else round(12.0 * math.log2(speed_ratio), 1)
        sign = "+" if pitch_st > 0 else ""
        speed_chip = {
            "id": speed_kind,
            "label": speed_label,
            "detail": f"{sign}{pitch_st} st",
            "kind": "speed",
            "confirmed": True,
        }

    # 2. Reverb estimation (lag-4 ~64ms and lag-8 ~128ms decay correlation in 160..3200 Hz)
    rev_mask = (freqs >= 160.0) & (freqs <= 3200.0)
    rev_mag = mag[:, rev_mask]
    reverb_score = 0.0
    if rev_mag.shape[0] > 12:
        a4, b4 = rev_mag[:-4], rev_mag[4:]
        c4 = float(np.sum(a4 * b4) / max(float(np.linalg.norm(a4) * np.linalg.norm(b4)), 1e-8))
        a8, b8 = rev_mag[:-8], rev_mag[8:]
        c8 = float(np.sum(a8 * b8) / max(float(np.linalg.norm(a8) * np.linalg.norm(b8)), 1e-8))
        reverb_score = round(0.55 * c4 + 0.45 * c8, 3)

    if reverb_score >= 0.74 or (rescue_variant.startswith("slowed_") and reverb_score >= 0.56):
        reverb_level = "hall"
    elif reverb_score >= 0.62 or rescue_variant == "clean_rain_reverb":
        reverb_level = "room"
    elif reverb_score >= 0.48:
        reverb_level = "light"
    else:
        reverb_level = "dry"

    # 3. Bass Boost (40..170 Hz vs 250..2200 Hz mean power ratio in dB)
    bass_mask = (freqs >= 40.0) & (freqs <= 170.0)
    mid_mask = (freqs >= 250.0) & (freqs <= 2200.0)
    bass_pow = float(np.mean(mean_pow[bass_mask]))
    mid_pow = float(np.mean(mean_pow[mid_mask]))
    bass_boost_db = round(10.0 * math.log10(max(bass_pow, 1e-12) / max(mid_pow, 1e-12)), 1)
    # Released songs often sit 10-25 dB above their mids, so one recording only shows an extreme boost.
    is_bass_boosted = bass_boost_db >= BASS_BOOST_DB

    # 4. Consistent Spectral Centroid AND 85% Spectral Rolloff on the EXACT SAME magnitude spectrum (60..7500 Hz)!
    # Using mean_mag for both ensures mathematical consistency (rolloff_85 >= centroid on normal music spectra).
    aud_mask = (freqs >= 60.0) & (freqs <= 7500.0)
    aud_mag = mean_mag[aud_mask]
    aud_freqs = freqs[aud_mask]
    mag_sum = float(np.sum(aud_mag)) + 1e-12
    centroid_hz = round(float(np.sum(aud_freqs * aud_mag) / mag_sum), 1)
    cumsum_mag = np.cumsum(aud_mag)
    roll_idx = int(np.searchsorted(cumsum_mag, cumsum_mag[-1] * 0.85))
    rolloff_hz = round(float(aud_freqs[min(roll_idx, len(aud_freqs) - 1)]), 0)

    # Low-pass / Lo-fi threshold calibrated for magnitude-spectrum 85% rolloff;
    # when vinyl crackle is present, evaluate rolloff on frame-median magnitude so 1ms clicks don't mask muffled music!
    if has_vinyl:
        med_mag = np.median(mag[:, aud_mask], axis=0) + 1e-12
        c_med = np.cumsum(med_mag)
        med_roll_hz = float(aud_freqs[min(int(np.searchsorted(c_med, c_med[-1] * 0.85)), len(aud_freqs) - 1)])
        is_lofi = med_roll_hz <= 3100.0
    else:
        is_lofi = rolloff_hz > 0 and rolloff_hz <= 2200.0

    # 5. Tempo (BPM)
    bpm = _estimate_bpm(mag[:, (freqs >= 60.0) & (freqs <= 4000.0)], HOP, EFFECT_RATE)

    # 6. Honest 3-Way Separation:
    #    A) track_characteristics: inherent sonic qualities (Atmospheric, Reverb, Warm Timbre, Wide Stereo)
    #    B) external_modifications: confirmed speed/pitch edits OR suspected spectral edits (flagged as needing reference!)
    characteristics: list[dict] = []
    modifications: list[dict] = []

    if reverb_level in ("hall", "room"):
        if reverb_score >= 0.72:
            characteristics.append({"id": "atmospheric", "label": "Atmospheric", "detail": "", "kind": "char"})
        # When speed is 1.0x (unmodified track like Cigarettes After Sex), Reverb is a track characteristic, NOT claimed as an external edit!
        if speed_chip is None:
            characteristics.append({
                "id": "reverb_char",
                "label": "Reverb",
                "detail": "Hall" if reverb_level == "hall" else "Room",
                "kind": "reverb",
            })
    if stereo_width >= 0.55 and not is_8d:
        characteristics.append({"id": "wide_stereo", "label": "Wide Stereo", "detail": "", "kind": "char"})
    if centroid_hz > 0 and centroid_hz <= 1450.0 and not is_lofi and speed_chip is None:
        characteristics.append({"id": "warm_tone", "label": "Warm / Soft Highs", "detail": "", "kind": "char"})
    elif centroid_hz >= 2450.0 and speed_chip is None:
        characteristics.append({"id": "bright_tone", "label": "Bright / Energetic", "detail": "", "kind": "char"})

    if speed_chip is not None:
        modifications.append(speed_chip)
        if reverb_level in ("hall", "room"):
            modifications.append({
                "id": "reverb",
                "label": "Reverb",
                "detail": "Hall" if reverb_level == "hall" else "Room",
                "kind": "reverb",
                "confirmed": True,
            })
    if is_lofi:
        modifications.append({
            "id": "lofi",
            "label": "Low-pass / Lo-fi",
            "detail": f"≤{int(rolloff_hz)} Hz",
            "kind": "eq",
            "confirmed": False,
        })
    if is_bass_boosted:
        modifications.append({
            "id": "bass_boost",
            "label": "Bass Boost",
            "detail": f"+{bass_boost_db:.0f} dB",
            "kind": "eq",
            "confirmed": False,
        })
    if is_8d:
        modifications.append({
            "id": "8d",
            "label": "8D Audio",
            "detail": "Panning",
            "kind": "spatial",
            "confirmed": False,
        })
    if is_distorted:
        modifications.append({
            "id": "distortion",
            "label": "Distortion",
            "detail": f"{clip_ratio * 100:.1f}% clip",
            "kind": "fx",
            "confirmed": False,
        })

    needs_ref = any(not m.get("confirmed", False) for m in modifications)

    # Backward-compatible flat `chips` combining external modifications + primary reverb characteristic
    compat_chips = list(modifications)
    if not any(c["id"] == "reverb" for c in compat_chips) and reverb_level in ("hall", "room"):
        compat_chips.append({
            "id": "reverb",
            "label": "Reverb",
            "detail": "Hall" if reverb_level == "hall" else "Room",
            "kind": "reverb",
            "confirmed": False,
        })

    return EffectProfile(
        speed_ratio=speed_ratio,
        pitch_semitones=pitch_st,
        bpm=bpm,
        reverb_score=reverb_score,
        reverb_level=reverb_level,
        bass_boost_db=bass_boost_db,
        is_bass_boosted=is_bass_boosted,
        rolloff_hz=rolloff_hz,
        is_lofi=is_lofi,
        clip_ratio=clip_ratio,
        is_distorted=is_distorted,
        stereo_width=stereo_width,
        is_8d=is_8d,
        centroid_hz=centroid_hz,
        chips=tuple(compat_chips),
        track_characteristics=tuple(characteristics),
        external_modifications=tuple(modifications),
        modifications_need_reference=needs_ref,
    )

"""Pure-NumPy audio rescue DSP for slowed/sped-up, reverb, rain/noise, background voices, and mixed tracks."""

from dataclasses import dataclass
import math

import numpy as np

from audio_analysis import decode_audio, resample_audio
from logging_setup import get_logger
from native_dsp import (
    dereverb_16k_native,
    isolate_harmonics_16k_native,
    phase_vocoder_stretch_16k_native,
)

log = get_logger("audio_rescue")

DSP_RATE = 16000
N_FFT = 1024
HOP = 256
_HANN = np.hanning(N_FFT).astype(np.float32)


def extract_stereo(raw: bytes, channels: int) -> tuple[np.ndarray, np.ndarray | None]:
    """Decode raw int16 PCM into (mono, side) or (left, right) stereo channels when available."""
    if not raw or channels <= 0:
        empty = np.empty(0, dtype=np.float32)
        return empty, None
    frame_bytes = 2 * channels
    usable = (len(raw) // frame_bytes) * frame_bytes
    if usable == 0:
        empty = np.empty(0, dtype=np.float32)
        return empty, None
    arr = np.frombuffer(raw[:usable], dtype="<i2").reshape(-1, channels)
    if channels == 2:
        return arr[:, 0].astype(np.float32), arr[:, 1].astype(np.float32)
    return decode_audio(raw, channels), None


def _stft(samples: np.ndarray) -> np.ndarray:
    """Compute complex STFT with Hann window (shape: [n_frames, n_fft // 2 + 1])."""
    if len(samples) < N_FFT:
        padded = np.zeros(N_FFT, dtype=np.float32)
        padded[:len(samples)] = samples
        return np.fft.rfft(padded * _HANN)[np.newaxis, :]
    pad = N_FFT // 2
    padded = np.pad(samples.astype(np.float32), (pad, pad), mode="reflect")
    frames = np.lib.stride_tricks.sliding_window_view(padded, N_FFT)[::HOP]
    return np.fft.rfft(frames * _HANN, axis=1)


def _istft(spec: np.ndarray, out_len: int) -> np.ndarray:
    """Overlap-add ISTFT matching _stft() with exact COLA normalization."""
    n_frames = spec.shape[0]
    pad = N_FFT // 2
    total = (n_frames - 1) * HOP + N_FFT
    out = np.zeros(total, dtype=np.float32)
    win_sum = np.zeros(total, dtype=np.float32)
    time_frames = np.fft.irfft(spec, n=N_FFT, axis=1).astype(np.float32) * _HANN
    win_sq = _HANN ** 2
    for idx in range(n_frames):
        start = idx * HOP
        out[start:start + N_FFT] += time_frames[idx]
        win_sum[start:start + N_FFT] += win_sq
    valid = win_sum > 1e-6
    out[valid] /= win_sum[valid]
    if total >= pad + out_len:
        return out[pad:pad + out_len]
    return out[:out_len]


def bandpass_music(samples: np.ndarray, rate: int, low_hz: float = 70.0, high_hz: float = 6500.0) -> np.ndarray:
    """Keep musical fingerprinting band (70–6500 Hz), removing rumble and ultrasonic hiss."""
    if len(samples) < 64 or rate <= 0:
        return samples
    spec = np.fft.rfft(samples.astype(np.float32))
    freqs = np.fft.rfftfreq(len(samples), d=1.0 / rate)
    mask = ((freqs >= low_hz) & (freqs <= min(high_hz, rate * 0.48))).astype(np.float32)
    return np.fft.irfft(spec * mask, n=len(samples)).astype(np.float32)


def denoise_stationary(samples: np.ndarray, rate: int, strength: float = 3.6, floor: float = 0.06) -> np.ndarray:
    """Suppress continuous rain, wind, fireplace, fan, or static noise via Rayleigh-calibrated minimum-statistics Wiener gating."""
    if len(samples) < N_FFT:
        return samples
    work, _ = resample_audio(samples, rate, DSP_RATE) if rate != DSP_RATE else (samples, rate)
    Z = _stft(work)
    mag = np.abs(Z)
    power = mag ** 2
    # For Rayleigh-distributed stationary noise (rain/wind/static), p20(mag)^2 ≈ 0.32 * mean_noise_power.
    noise_mag = np.percentile(mag, 20, axis=0)
    if len(noise_mag) >= 3:
        noise_mag = np.convolve(noise_mag, np.array([0.2, 0.6, 0.2], dtype=np.float32), mode="same")
    noise_power = (noise_mag ** 2)[np.newaxis, :]
    gain = np.maximum(floor, (power - strength * noise_power) / (power + 1e-12))
    cleaned = _istft(Z * gain.astype(np.float32), len(work))
    if rate != DSP_RATE:
        cleaned, _ = resample_audio(cleaned, DSP_RATE, rate)
    return cleaned


def dereverb_audio(samples: np.ndarray, rate: int, beta: float = 0.58, decay: float = 0.80, delay_frames: int = 3) -> np.ndarray:
    """Suppress late reverberation tails so smeared musical onsets & peaks re-sharpen for fingerprinting."""
    if len(samples) < N_FFT * 2:
        return samples
    work, _ = resample_audio(samples, rate, DSP_RATE) if rate != DSP_RATE else (samples, rate)
    cleaned = dereverb_16k_native(work, beta=beta, decay=decay, delay_frames=delay_frames)
    if cleaned is None:
        Z = _stft(work)
        mag = np.abs(Z)
        n_frames, n_bins = mag.shape
        reverb = np.zeros_like(mag)
        running = np.zeros(n_bins, dtype=np.float32)
        alpha = 1.0 - decay
        for t in range(delay_frames, n_frames):
            running = decay * running + alpha * mag[t - delay_frames]
            reverb[t] = running
        gain = np.maximum(0.14, (mag - beta * reverb) / (mag + 1e-12))
        cleaned = _istft(Z * gain.astype(np.float32), len(work))
    if rate != DSP_RATE:
        cleaned, _ = resample_audio(cleaned, DSP_RATE, rate)
    return cleaned


def isolate_music_harmonics(samples: np.ndarray, rate: int, time_kernel: int = 15, freq_kernel: int = 13) -> np.ndarray:
    """Harmonic-Percussive separation: keeps sustained musical harmonics, suppresses rain drops, speech bursts & SFX."""
    if len(samples) < N_FFT * 2:
        return samples
    work, _ = resample_audio(samples, rate, DSP_RATE) if rate != DSP_RATE else (samples, rate)
    cleaned = isolate_harmonics_16k_native(work, time_kernel=time_kernel, freq_kernel=freq_kernel)
    if cleaned is None:
        Z = _stft(work)
        mag = np.abs(Z)
        n_frames, n_bins = mag.shape
        if n_frames < time_kernel or n_bins < freq_kernel:
            return samples

        # Horizontal (time) median extracts sustained harmonic musical tones.
        t_pad = time_kernel // 2
        padded_t = np.pad(mag, ((t_pad, t_pad), (0, 0)), mode="edge")
        harmonic = np.median(np.lib.stride_tricks.sliding_window_view(padded_t, time_kernel, axis=0), axis=-1)

        # Vertical (frequency) median extracts broadband percussive / rain / speech plosives.
        f_pad = freq_kernel // 2
        padded_f = np.pad(mag, ((0, 0), (f_pad, f_pad)), mode="edge")
        percussive = np.median(np.lib.stride_tricks.sliding_window_view(padded_f, freq_kernel, axis=1), axis=-1)

        h2 = harmonic ** 2
        p2 = percussive ** 2
        mask = h2 / (h2 + p2 + 1e-12)
        # Softly blend so sharp musical attacks still retain enough transient detail.
        gain = np.clip(0.15 + 0.85 * mask, 0.15, 1.0).astype(np.float32)
        cleaned = _istft(Z * gain, len(work))
    if rate != DSP_RATE:
        cleaned, _ = resample_audio(cleaned, DSP_RATE, rate)
    return cleaned


def clean_rain_and_reverb(samples: np.ndarray, rate: int) -> np.ndarray:
    """Combined single-STFT stationary denoiser + late-reverb suppressor (fast, ~6 ms)."""
    if len(samples) < N_FFT * 2:
        return samples
    work, _ = resample_audio(samples, rate, DSP_RATE) if rate != DSP_RATE else (samples, rate)
    Z = _stft(work)
    mag = np.abs(Z)
    power = mag ** 2

    # 1. Stationary noise floor (rain / wind / static; Rayleigh-calibrated factor 3.4)
    noise_mag = np.percentile(mag, 20, axis=0)
    if len(noise_mag) >= 3:
        noise_mag = np.convolve(noise_mag, np.array([0.2, 0.6, 0.2], dtype=np.float32), mode="same")
    g_noise = np.maximum(0.06, (power - 3.4 * (noise_mag ** 2)[np.newaxis, :]) / (power + 1e-12))

    # 2. Late reverb tail on denoised magnitude
    mag_dn = mag * g_noise
    n_frames, n_bins = mag_dn.shape
    reverb = np.zeros_like(mag_dn)
    running = np.zeros(n_bins, dtype=np.float32)
    for t in range(3, n_frames):
        running = 0.80 * running + 0.20 * mag_dn[t - 3]
        reverb[t] = running
    g_rev = np.maximum(0.14, (mag_dn - 0.55 * reverb) / (mag_dn + 1e-12))

    cleaned = _istft(Z * (g_noise * g_rev).astype(np.float32), len(work))
    if rate != DSP_RATE:
        cleaned, _ = resample_audio(cleaned, DSP_RATE, rate)
    return cleaned


def change_speed(samples: np.ndarray, rate: int, factor: float) -> np.ndarray:
    """Tape-style speed & pitch correction (e.g., factor=1.15 reverses 0.87x slowed edits)."""
    if len(samples) < 16 or factor <= 0.2 or abs(factor - 1.0) < 1e-3:
        return samples
    out_len = max(16, int(round(len(samples) / factor)))
    positions = np.linspace(0.0, len(samples) - 1, out_len, dtype=np.float64)
    left = positions.astype(np.intp)
    right = np.minimum(left + 1, len(samples) - 1)
    weight = (positions - left).astype(np.float32)
    return (samples[left] * (1.0 - weight) + samples[right] * weight).astype(np.float32)


def voice_cancel_stereo(left: np.ndarray, right: np.ndarray, rate: int) -> np.ndarray:
    """Cancel center-panned speech/voiceover/Discord via exact stereo Side extraction (L - R) / 2."""
    side = (left.astype(np.float32) - right.astype(np.float32)) * 0.5
    return bandpass_music(side, rate)


def _phase_vocoder_stretch(samples: np.ndarray, rate: int, stretch_ratio: float) -> np.ndarray:
    """STFT phase vocoder time-stretch without altering pitch (stretch_ratio > 1 -> longer)."""
    if len(samples) < N_FFT * 2 or stretch_ratio <= 0.4 or abs(stretch_ratio - 1.0) < 1e-3:
        return samples.astype(np.float32)
    work, _ = resample_audio(samples, rate, DSP_RATE) if rate != DSP_RATE else (samples.astype(np.float32), rate)
    stretched = phase_vocoder_stretch_16k_native(work, stretch_ratio)
    if stretched is None:
        Z = _stft(work)
        n_frames, n_bins = Z.shape
        if n_frames < 4:
            return samples.astype(np.float32)

        # Halves round up, as in the Rust core: Python's round() goes to the even number instead.
        out_frames = max(4, int(math.floor(n_frames * stretch_ratio + 0.5)))
        time_steps = np.linspace(0.0, n_frames - 1.001, out_frames, dtype=np.float64)
        omega = 2.0 * np.pi * HOP * np.arange(n_bins, dtype=np.float64) / N_FFT

        mag = np.abs(Z)
        angle = np.angle(Z)
        phase_acc = angle[0].astype(np.float64).copy()
        out_spec = np.empty((out_frames, n_bins), dtype=np.complex64)

        for idx, t_pos in enumerate(time_steps):
            i0 = int(np.floor(t_pos))
            i1 = min(i0 + 1, n_frames - 1)
            frac = t_pos - i0
            cur_mag = mag[i0] * (1.0 - frac) + mag[i1] * frac
            if idx > 0:
                dphi = angle[i1] - angle[i0] - omega
                dphi = dphi - 2.0 * np.pi * np.round(dphi / (2.0 * np.pi))
                phase_acc += omega + dphi
            out_spec[idx] = (cur_mag * np.exp(1j * phase_acc)).astype(np.complex64)

        out_len = max(N_FFT, int(math.floor(len(work) * stretch_ratio + 0.5)))
        stretched = _istft(out_spec, out_len)
    if rate != DSP_RATE:
        stretched, _ = resample_audio(stretched, DSP_RATE, rate)
    return stretched.astype(np.float32)


def pitch_shift_semitones(samples: np.ndarray, rate: int, semitones: float) -> np.ndarray:
    """Shift pitch by `semitones` while preserving original tempo (catches key-shifted covers/copyright edits)."""
    if len(samples) < N_FFT * 2 or abs(semitones) < 0.05:
        return samples.astype(np.float32)
    pitch_factor = float(2.0 ** (semitones / 12.0))
    # Time-stretch by pitch_factor, then resample back by pitch_factor -> exact original duration, shifted pitch!
    stretched = _phase_vocoder_stretch(samples, rate, pitch_factor)
    shifted = change_speed(stretched, rate, pitch_factor)
    return shifted.astype(np.float32)


def normalize_eq_spectrum(samples: np.ndarray, rate: int) -> np.ndarray:
    """Flatten extreme Bass-Boost / muffled phone / Lo-Fi spectral tilt so landmark peaks stand out cleanly."""
    if len(samples) < N_FFT * 2 or rate <= 0:
        return samples.astype(np.float32)
    work, _ = resample_audio(samples, rate, DSP_RATE) if rate != DSP_RATE else (samples.astype(np.float32), rate)
    Z = _stft(work)
    mag = np.abs(Z)
    freqs = np.fft.rfftfreq(N_FFT, d=1.0 / DSP_RATE)
    # Compute smooth long-term spectral envelope and gently equalize toward flat musical response (120..5200 Hz)
    lt_env = np.mean(mag, axis=0) + 1e-6
    kernel = np.ones(11, dtype=np.float32) / 11.0
    smooth_env = np.convolve(np.pad(lt_env, 5, mode="edge"), kernel, mode="valid")
    mid_ref = float(np.median(smooth_env[(freqs >= 350.0) & (freqs <= 2500.0)])) + 1e-6
    # Half-power whitening (exponent 0.55) restores clarity without amplifying silence hiss
    eq_gain = np.power(mid_ref / np.maximum(smooth_env, mid_ref * 0.08), 0.55)
    band_mask = ((freqs >= 90.0) & (freqs <= 5800.0)).astype(np.float32)
    eq_gain = np.clip(eq_gain, 0.28, 3.2).astype(np.float32) * band_mask
    cleaned = _istft(Z * eq_gain[np.newaxis, :], len(work))
    # Gentle RMS envelope leveling (helps 8D panning and dynamic-range pumping)
    win = max(64, int(DSP_RATE * 0.25))
    if len(cleaned) > win:
        sq = cleaned ** 2
        csum = np.cumsum(np.pad(sq, (win // 2, win - win // 2), mode="edge"))
        local_rms = np.sqrt(np.maximum((csum[win:] - csum[:-win]) / win, 1e-4))
        target_rms = float(np.median(local_rms)) + 1e-4
        cleaned = cleaned * np.clip(target_rms / np.maximum(local_rms, target_rms * 0.2), 0.45, 2.2)
    if rate != DSP_RATE:
        cleaned, _ = resample_audio(cleaned, DSP_RATE, rate)
    return cleaned.astype(np.float32)


def enhance_vocals_for_lyrics(samples: np.ndarray, rate: int, right: np.ndarray | None = None) -> np.ndarray:
    """Enhance sung vocals (190..4200 Hz + stereo center isolation + light denoise) for accurate Whisper lyrics."""
    if len(samples) < N_FFT or rate <= 0:
        return samples.astype(np.float32)
    if right is not None and len(right) == len(samples):
        left_f = samples.astype(np.float32)
        right_f = right.astype(np.float32)
        mid = (left_f + right_f) * 0.5
        side = (left_f - right_f) * 0.5
        # Soft STFT center-channel mask: suppress wide stereo instruments while keeping center-panned singer!
        m_16k, _ = resample_audio(mid, rate, DSP_RATE) if rate != DSP_RATE else (mid, DSP_RATE)
        s_16k, _ = resample_audio(side, rate, DSP_RATE) if rate != DSP_RATE else (side, DSP_RATE)
        if len(m_16k) >= N_FFT * 2 and len(s_16k) == len(m_16k):
            Zm = _stft(m_16k)
            Zs = _stft(s_16k)
            mm = np.abs(Zm)
            sm = np.abs(Zs)
            # Wiener-style center voice mask: keeps center vocals, gently attenuates wide stereo accompaniment
            center_gain = np.clip((mm ** 2) / (mm ** 2 + 0.65 * (sm ** 2) + 1e-12), 0.25, 1.0).astype(np.float32)
            voc = _istft(Zm * center_gain, len(m_16k))
            dn = denoise_stationary(voc, DSP_RATE, strength=1.4, floor=0.14)
            out = bandpass_music(dn, DSP_RATE, low_hz=190.0, high_hz=4200.0)
            if rate != DSP_RATE:
                out, _ = resample_audio(out, DSP_RATE, rate)
            return out.astype(np.float32)
        mono = mid
    else:
        mono = samples.astype(np.float32)
    dn = denoise_stationary(mono, rate, strength=1.5, floor=0.14)
    return bandpass_music(dn, rate, low_hz=190.0, high_hz=4200.0)


def select_best_music_window(
    samples: np.ndarray,
    rate: int,
    *,
    target_seconds: float = 10.0,
    max_candidates: int = 3,
) -> list[tuple[int, int]]:
    """Find the most musically salient (energetic + tonal + active) window offsets inside a clip or buffer."""
    total = len(samples)
    if total == 0 or rate <= 0:
        return []
    win_len = min(total, max(int(rate * 3.0), int(round(rate * target_seconds))))
    if total <= win_len + int(rate * 1.5):
        return [(0, total)]

    step = max(int(rate * 1.0), (total - win_len) // 16)
    scored: list[tuple[float, int]] = []
    for start in range(0, total - win_len + 1, step):
        seg = samples[start:start + win_len]
        rms = float(np.sqrt(np.mean(seg ** 2)))
        if rms < 40.0:
            continue
        # Score by loudness + harmonic crest (prefers rich chorus/melody over quiet intros or flat static)
        sub = seg[::max(1, rate // 8000)]
        n_fft = min(2048, len(sub))
        if n_fft >= 256:
            spec = np.abs(np.fft.rfft(sub[:n_fft] * np.hanning(n_fft)))
            p_mean = float(np.mean(spec)) + 1e-6
            tonal_crest = min(12.0, float(np.percentile(spec, 95)) / p_mean)
        else:
            tonal_crest = 1.0
        # Slight preference for middle sections (chorus) over very first second
        center_pos = (start + win_len * 0.5) / total
        pos_bonus = 1.0 + 0.15 * (1.0 - abs(center_pos - 0.45))
        score = math.log1p(rms / 500.0) * (0.65 + 0.35 * (tonal_crest / 6.0)) * pos_bonus
        scored.append((score, start))

    if not scored:
        return [(0, win_len)]
    scored.sort(key=lambda x: x[0], reverse=True)
    picked: list[tuple[int, int]] = []
    min_gap = int(win_len * 0.45)
    for _, st in scored:
        if all(abs(st - prev_st) >= min_gap for prev_st, _ in picked):
            picked.append((st, min(total, st + win_len)))
            if len(picked) >= max_candidates:
                break
    return picked or [(0, win_len)]


def shield_music_from_noise(
    left: np.ndarray,
    rate: int,
    right: np.ndarray | None = None,
    *,
    suppress_center_speech: bool = False,
) -> np.ndarray:
    """Unified single-pass noise shield: soft center-speech attenuation + denoise/de-reverb + HPSS harmonic isolation."""
    if len(left) < N_FFT * 2 or rate <= 0:
        return left.astype(np.float32)

    if right is not None and len(right) == len(left):
        l_f = left.astype(np.float32)
        r_f = right.astype(np.float32)
        mid = (l_f + r_f) * 0.5
        side = (l_f - r_f) * 0.5
        m_16k, _ = resample_audio(mid, rate, DSP_RATE) if rate != DSP_RATE else (mid, DSP_RATE)
        s_16k, _ = resample_audio(side, rate, DSP_RATE) if rate != DSP_RATE else (side, DSP_RATE)
        if suppress_center_speech:
            # Smooth frequency-selective center-speech attenuation in 260..3000 Hz while preserving stereo music & bass!
            Zm = _stft(m_16k)
            Zs = _stft(s_16k)
            mm = np.abs(Zm)
            sm = np.abs(Zs)
            freqs = np.fft.rfftfreq(N_FFT, d=1.0 / DSP_RATE)
            speech_band = ((freqs >= 260.0) & (freqs <= 3000.0)).astype(np.float32)[np.newaxis, :]
            # Where side energy is healthy, softly attenuate centered voice without nuking mono bass/chords
            side_dom = (sm ** 2) / (sm ** 2 + 0.55 * (mm ** 2) + 1e-12)
            mid_keep = np.clip(0.32 + 0.68 * side_dom, 0.32, 1.0).astype(np.float32)
            Z_mix = Zm * (1.0 - speech_band * (1.0 - mid_keep)) + 0.85 * Zs * speech_band
            work = _istft(Z_mix.astype(np.complex64), len(m_16k))
        else:
            work = m_16k
    else:
        work, _ = resample_audio(left.astype(np.float32), rate, DSP_RATE) if rate != DSP_RATE else (left.astype(np.float32), DSP_RATE)

    # 1. Stationary noise floor & mild late-reverb suppression (fans, rain, AC, static hiss)
    cleaned = clean_rain_and_reverb(work, DSP_RATE)
    # 2. HPSS harmonic isolation (strips keyboard/mouse clicks, game SFX, footsteps, notification pings)
    harmonic = isolate_music_harmonics(cleaned, DSP_RATE)
    # 3. Mild spectral whitening so Shazam landmarks stand out cleanly over residual coloration
    shielded = normalize_eq_spectrum(harmonic, DSP_RATE)
    if rate != DSP_RATE:
        shielded, _ = resample_audio(shielded, DSP_RATE, rate)
    return shielded.astype(np.float32)


@dataclass(frozen=True)
class AudioCondition:
    has_music_content: bool     # False only for dead flat static/hiss/hum (saves Shazam quota!)
    stereo_side_ratio: float    # >0.22 indicates rich stereo music that survives center-voice cancellation
    noise_floor_ratio: float    # >0.25 indicates continuous rain/wind/static floor
    reverb_ratio: float         # >0.52 indicates heavy temporal smearing / reverb
    centroid_hz: float          # Low (<950 Hz) hints slowed; high (>2200 Hz) hints sped-up
    speech_mod_ratio: float     # Elevated 3-7 Hz envelope modulation hints strong foreground speech
    transient_noise_ratio: float = 0.0  # Broadband impulsive noise (clicks, typing, game SFX, claps)


def analyze_audio_condition(raw: bytes, rate: int, channels: int) -> AudioCondition:
    """Diagnose audio effects/noise in < 2 ms to prioritize the best DSP rescue filter."""
    left, right = extract_stereo(raw, channels)
    if len(left) == 0 or rate <= 0:
        return AudioCondition(False, 0.0, 1.0, 0.0, 0.0, 0.0)

    if right is not None:
        mid = (left + right) * 0.5
        side = (left - right) * 0.5
        mid_rms = float(np.sqrt(np.mean(mid ** 2)))
        side_rms = float(np.sqrt(np.mean(side ** 2)))
        side_ratio = side_rms / max(mid_rms, 1.0)
        mono = mid if mid_rms >= side_rms * 0.5 else left
    else:
        side_ratio = 0.0
        mono = left

    tail = mono[-int(rate * 4.0):] if len(mono) > int(rate * 4.0) else mono
    work, _ = resample_audio(tail, rate, DSP_RATE) if rate != DSP_RATE else (tail, rate)
    rms = float(np.sqrt(np.mean(work ** 2)))
    if rms < 30.0 or len(work) < N_FFT:
        return AudioCondition(False, side_ratio, 1.0, 0.0, 0.0, 0.0)

    Z = _stft(work / max(rms, 1.0))
    mag = np.abs(Z)
    freqs = np.fft.rfftfreq(N_FFT, d=1.0 / DSP_RATE)
    mus_mask = (freqs >= 80.0) & (freqs <= 6000.0)
    mus_mag = mag[:, mus_mask]
    mus_freqs = freqs[mus_mask]

    # Stationary noise floor ratio (rain/wind/hiss vs intermittent musical peaks)
    p20 = np.percentile(mus_mag, 20, axis=0)
    p80 = np.percentile(mus_mag, 80, axis=0)
    noise_floor_ratio = float(np.mean(p20) / max(float(np.mean(p80)), 1e-6))

    # Spectral flatness & peakiness -> filter out pure uniform static/fan hiss
    mean_pow = np.mean(mus_mag ** 2, axis=0) + 1e-12
    flatness = float(np.exp(np.mean(np.log(mean_pow))) / float(np.mean(mean_pow)))
    peak_crest = float(np.max(mean_pow) / max(float(np.median(mean_pow)), 1e-12))
    has_music = not (flatness > 0.84 and peak_crest < 4.5)

    # Reverb indicator: strong lag-4 (~64ms) temporal autocorrelation of frame magnitudes
    if mus_mag.shape[0] > 8:
        a = mus_mag[:-4]
        b = mus_mag[4:]
        denom = float(np.linalg.norm(a) * np.linalg.norm(b))
        reverb_ratio = float(np.sum(a * b) / max(denom, 1e-8))
    else:
        reverb_ratio = 0.0

    # Spectral centroid (Hz)
    avg_mag = np.mean(mus_mag, axis=0)
    centroid_hz = float(np.sum(mus_freqs * avg_mag) / max(float(np.sum(avg_mag)), 1e-8))

    # Speech modulation ratio: 3–7 Hz syllabic envelope energy in vocal band (300–3200 Hz)
    voc_mask = (freqs >= 300.0) & (freqs <= 3200.0)
    env = np.mean(mag[:, voc_mask], axis=1)
    if len(env) >= 32:
        env = env - np.mean(env)
        env_spec = np.abs(np.fft.rfft(env)) ** 2
        env_freqs = np.fft.rfftfreq(len(env), d=HOP / DSP_RATE)
        syl = (env_freqs >= 2.5) & (env_freqs <= 7.5)
        speech_mod_ratio = float(np.sum(env_spec[syl]) / max(float(np.sum(env_spec)), 1e-12))
    else:
        speech_mod_ratio = 0.0

    # Broadband percussive & impulsive noise ratio (clicks, keyboard typing, game SFX, broadband interference)
    if mus_mag.shape[0] >= 5 and mus_mag.shape[1] >= 7:
        p_t = np.pad(mus_mag, ((2, 2), (0, 0)), mode="edge")
        h_med = np.median(np.lib.stride_tricks.sliding_window_view(p_t, 5, axis=0), axis=-1)
        p_f = np.pad(mus_mag, ((0, 0), (3, 3)), mode="edge")
        p_med = np.median(np.lib.stride_tricks.sliding_window_view(p_f, 7, axis=1), axis=-1)
        p_share = float(np.sum(p_med ** 2) / max(float(np.sum(h_med ** 2 + p_med ** 2)), 1e-12))
        w_norm = work / max(rms, 1.0)
        spike_rate = float(np.mean(np.abs(np.diff(w_norm)) > 3.5))
        transient_noise_ratio = min(1.0, max(0.0, p_share * 2.1 + min(0.5, spike_rate * 45.0)))
    else:
        transient_noise_ratio = 0.0

    return AudioCondition(
        has_music_content=has_music,
        stereo_side_ratio=round(side_ratio, 3),
        noise_floor_ratio=round(noise_floor_ratio, 3),
        reverb_ratio=round(reverb_ratio, 3),
        centroid_hz=round(centroid_hz, 1),
        speech_mod_ratio=round(speech_mod_ratio, 3),
        transient_noise_ratio=round(transient_noise_ratio, 3),
    )


@dataclass(frozen=True)
class RescueVariant:
    name: str       # Internal identifier (e.g., "slowed_115", "voice_cancel", "rain_harmonic")
    label: str      # Human-readable source tag (e.g., "Slowed ×0.87 + DeReverb")


RESCUE_VARIANTS = {
    "noise_shield": RescueVariant("noise_shield", "Noise-Shielded (Denoise + Harmonic)"),
    "clean_rain_reverb": RescueVariant("clean_rain_reverb", "Cleaned (Rain/Reverb)"),
    "voice_cancel": RescueVariant("voice_cancel", "Voice-Cancelled"),
    "backing_extract": RescueVariant("backing_extract", "Backing-Track (Cover Vocal Removed)"),
    "vocal_isolate_eq": RescueVariant("vocal_isolate_eq", "Mid-Harmonic + EQ"),
    "harmonic_music": RescueVariant("harmonic_music", "Harmonic-Isolated"),
    "eq_balanced": RescueVariant("eq_balanced", "EQ-Balanced (De-Boom/Lo-Fi)"),
    "slowed_115": RescueVariant("slowed_115", "Slowed ×0.87 + DeReverb"),
    "slowed_125": RescueVariant("slowed_125", "Slowed ×0.80 + DeReverb"),
    "slowed_135": RescueVariant("slowed_135", "Slowed ×0.74 + DeReverb"),
    "slowed_145": RescueVariant("slowed_145", "Slowed ×0.69 + DeReverb"),
    "slowed_154": RescueVariant("slowed_154", "Slowed ×0.65 + DeReverb"),
    "slowed_167": RescueVariant("slowed_167", "Slowed ×0.60 + DeReverb"),
    "slowed_185": RescueVariant("slowed_185", "Slowed ×0.54 + DeReverb"),
    "slowed_107": RescueVariant("slowed_107", "Slowed ×0.93 + DeReverb"),
    "tempo_118": RescueVariant("tempo_118", "Slowed ×0.85 (Pitch Kept)"),
    "tempo_133": RescueVariant("tempo_133", "Slowed ×0.75 (Pitch Kept)"),
    "tempo_154": RescueVariant("tempo_154", "Slowed ×0.65 (Pitch Kept)"),
    "tempo_182": RescueVariant("tempo_182", "Slowed ×0.55 (Pitch Kept)"),
    "tempo_080": RescueVariant("tempo_080", "Sped-Up ×1.25 (Pitch Kept)"),
    "spedup_091": RescueVariant("spedup_091", "Sped-Up ×1.10"),
    "spedup_085": RescueVariant("spedup_085", "Sped-Up ×1.18"),
    "spedup_079": RescueVariant("spedup_079", "Nightcore ×1.27"),
    "spedup_073": RescueVariant("spedup_073", "Nightcore ×1.37"),
    "pitch_up_1": RescueVariant("pitch_up_1", "Pitch +1 пт (ключ)"),
    "pitch_down_1": RescueVariant("pitch_down_1", "Pitch -1 пт (ключ)"),
    "pitch_up_2": RescueVariant("pitch_up_2", "Pitch +2 пт (ключ)"),
    "pitch_down_2": RescueVariant("pitch_down_2", "Pitch -2 пт (ключ)"),
    "pitch_up_3": RescueVariant("pitch_up_3", "Pitch +3 пт (ключ)"),
    "pitch_down_3": RescueVariant("pitch_down_3", "Pitch -3 пт (ключ)"),
    "left_harmonic": RescueVariant("left_harmonic", "Left-Channel Isolated"),
    "right_harmonic": RescueVariant("right_harmonic", "Right-Channel Isolated"),
}


def build_rescue_plan(
    condition: AudioCondition,
    rescue_mode: str = "auto",
    sticky_hint: str | None = None,
) -> list[RescueVariant]:
    """Order rescue DSP variants by likelihood given mode, audio diagnostics, and last winning filter."""
    if rescue_mode == "off":
        return []

    order: list[str] = []

    def add(*names: str):
        for name in names:
            if name in RESCUE_VARIANTS and name not in order:
                order.append(name)

    if sticky_hint and sticky_hint in RESCUE_VARIANTS:
        add(sticky_hint)

    if rescue_mode == "slowed":
        add(
            "slowed_115", "slowed_125", "slowed_154", "tempo_154",
            "slowed_135", "tempo_133", "slowed_145", "slowed_107",
            "tempo_118", "slowed_167", "slowed_185", "tempo_182",
            "clean_rain_reverb", "spedup_085", "spedup_079",
        )
    elif rescue_mode == "spedup":
        add("spedup_085", "spedup_079", "spedup_073", "spedup_091", "tempo_080", "clean_rain_reverb")
    elif rescue_mode == "noisy":
        if condition.stereo_side_ratio >= 0.22 and condition.speech_mod_ratio >= 0.28:
            add("voice_cancel", "noise_shield")
        else:
            add("noise_shield")
            if condition.stereo_side_ratio >= 0.18:
                add("voice_cancel")
        add("clean_rain_reverb", "harmonic_music")
        if condition.stereo_side_ratio >= 0.12:
            add("left_harmonic", "right_harmonic")
        add("slowed_115", "slowed_154", "tempo_154", "spedup_085")
    else:
        # Auto smart ranking based on live audio diagnostics
        noisy_scene = (
            condition.noise_floor_ratio >= 0.24
            or condition.reverb_ratio >= 0.50
            or condition.transient_noise_ratio >= 0.30
        )
        if condition.stereo_side_ratio >= 0.22 and condition.speech_mod_ratio >= 0.24:
            add("backing_extract")
        if noisy_scene:
            add("noise_shield")
        # The two usual "slowed" speeds go early: queued behind every cleaning filter,
        # they got their turn minutes into the song.
        if condition.centroid_hz <= 2450.0:
            add("noise_shield", "slowed_115", "slowed_125")
        if condition.noise_floor_ratio >= 0.24 or condition.reverb_ratio >= 0.50:
            add("clean_rain_reverb")
        if condition.centroid_hz > 0 and condition.centroid_hz < 1250.0:
            add("slowed_115", "slowed_125", "slowed_154", "slowed_135", "slowed_145", "slowed_107", "slowed_167")
        elif condition.centroid_hz > 2450.0:
            # High threshold avoids misclassifying normal bright female vocals / J-pop / piano covers as Nightcore!
            add("spedup_085", "spedup_079", "spedup_073", "spedup_091", "tempo_080")
        # High-value general-purpose rescue order:
        # EQ + cover backing extraction + unified Noise Shield first, then slowed/pitch-preserved & sped-up!
        add("eq_balanced")
        if condition.stereo_side_ratio >= 0.18:
            add("backing_extract")
        add(
            "noise_shield",
            "clean_rain_reverb",
            "slowed_115",
            "slowed_154",
            "tempo_154",
            "slowed_125",
            "tempo_133",
            "spedup_085",
            "slowed_135",
            "slowed_145",
            "tempo_118",
            "harmonic_music",
        )
        if condition.stereo_side_ratio >= 0.18:
            add("voice_cancel")
        add(
            "pitch_up_1",
            "pitch_down_1",
            "vocal_isolate_eq",
            "spedup_079",
            "slowed_167",
            "slowed_185",
            "tempo_182",
            "slowed_107",
            "spedup_073",
            "spedup_091",
            "tempo_080",
            "pitch_up_2",
            "pitch_down_2",
            "pitch_up_3",
            "pitch_down_3",
        )
        if condition.stereo_side_ratio >= 0.15:
            add("left_harmonic", "right_harmonic")

    if condition.stereo_side_ratio < 0.02:  # mono has no centre to cancel
        order = [name for name in order if name != "voice_cancel"]
    return [RESCUE_VARIANTS[name] for name in order]


def apply_rescue_variant(raw: bytes, rate: int, channels: int, variant_name: str) -> tuple[np.ndarray, int]:
    """Generate a cleaned/transformed mono 16 kHz audio clip for the requested rescue variant."""
    left, right = extract_stereo(raw, channels)
    if len(left) == 0:
        return np.empty(0, dtype=np.float32), DSP_RATE

    # Downsample inputs cleanly to 16 kHz first so STFT DSP runs in ~5-12 ms!
    l_16k, _ = resample_audio(left, rate, DSP_RATE) if rate != DSP_RATE else (left, DSP_RATE)
    if right is not None:
        r_16k, _ = resample_audio(right, rate, DSP_RATE) if rate != DSP_RATE else (right, DSP_RATE)
        mono_16k = decode_audio(raw, channels)
        mono_16k, _ = resample_audio(mono_16k, rate, DSP_RATE) if rate != DSP_RATE else (mono_16k, DSP_RATE)
    else:
        r_16k = None
        mono_16k = l_16k

    if variant_name == "noise_shield":
        suppress_speech = False
        if r_16k is not None:
            mid_rms = float(np.sqrt(np.mean(((l_16k + r_16k) * 0.5) ** 2)))
            side_rms = float(np.sqrt(np.mean(((l_16k - r_16k) * 0.5) ** 2)))
            suppress_speech = (side_rms / max(mid_rms, 1.0)) >= 0.22
        return shield_music_from_noise(l_16k, DSP_RATE, r_16k, suppress_center_speech=suppress_speech), DSP_RATE

    if variant_name == "clean_rain_reverb":
        return clean_rain_and_reverb(mono_16k, DSP_RATE), DSP_RATE

    if variant_name == "voice_cancel":
        if r_16k is not None:
            side = voice_cancel_stereo(l_16k, r_16k, DSP_RATE)
            return clean_rain_and_reverb(side, DSP_RATE), DSP_RATE
        return isolate_music_harmonics(mono_16k, DSP_RATE), DSP_RATE

    if variant_name == "backing_extract":
        if r_16k is not None:
            side = voice_cancel_stereo(l_16k, r_16k, DSP_RATE)
            return normalize_eq_spectrum(clean_rain_and_reverb(side, DSP_RATE), DSP_RATE), DSP_RATE
        return normalize_eq_spectrum(isolate_music_harmonics(mono_16k, DSP_RATE), DSP_RATE), DSP_RATE

    if variant_name == "vocal_isolate_eq":
        dn = dereverb_audio(mono_16k, DSP_RATE, beta=0.45)
        return normalize_eq_spectrum(isolate_music_harmonics(dn, DSP_RATE), DSP_RATE), DSP_RATE

    if variant_name == "harmonic_music":
        dn = denoise_stationary(mono_16k, DSP_RATE, strength=1.5)
        return isolate_music_harmonics(dn, DSP_RATE), DSP_RATE

    if variant_name == "eq_balanced":
        return normalize_eq_spectrum(mono_16k, DSP_RATE), DSP_RATE

    pitch_shifts = {
        "pitch_up_1": 1.0,
        "pitch_down_1": -1.0,
        "pitch_up_2": 2.0,
        "pitch_down_2": -2.0,
        "pitch_up_3": 3.0,
        "pitch_down_3": -3.0,
    }
    if variant_name in pitch_shifts:
        cleaned = denoise_stationary(mono_16k, DSP_RATE, strength=1.8)
        return pitch_shift_semitones(cleaned, DSP_RATE, pitch_shifts[variant_name]), DSP_RATE

    if variant_name == "left_harmonic":
        dn = denoise_stationary(l_16k, DSP_RATE, strength=1.4)
        return isolate_music_harmonics(dn, DSP_RATE), DSP_RATE

    if variant_name == "right_harmonic":
        src = r_16k if r_16k is not None else l_16k
        dn = denoise_stationary(src, DSP_RATE, strength=1.4)
        return isolate_music_harmonics(dn, DSP_RATE), DSP_RATE

    speed_factors = {
        "slowed_115": 1.15,
        "slowed_125": 1.25,
        "slowed_135": 1.35,
        "slowed_145": 1.45,
        "slowed_154": 1.54,
        "slowed_167": 1.67,
        "slowed_185": 1.85,
        "slowed_107": 1.07,
        "spedup_091": 0.91,
        "spedup_085": 0.85,
        "spedup_079": 0.79,
        "spedup_073": 0.73,
    }
    if variant_name in speed_factors:
        factor = speed_factors[variant_name]
        # Clean rain & reverb FIRST (for slowed+reverb and noisy nightcore), then restore original speed & pitch!
        cleaned = clean_rain_and_reverb(mono_16k, DSP_RATE) if factor > 1.0 else denoise_stationary(mono_16k, DSP_RATE, strength=2.6)
        corrected = change_speed(cleaned, DSP_RATE, factor)
        # Keep slowed-back sped-up/nightcore clips strictly <= 11.5 s (Shazam rejects >= 15 s!).
        max_len = int(DSP_RATE * 11.5)
        if len(corrected) > max_len:
            corrected = corrected[-max_len:]
        return corrected, DSP_RATE

    # Pitch-preserving time-stretch (reverses YouTube / VLC / browser playback speed sliders like 0.65x, 0.75x, 0.55x)
    tempo_stretch_ratios = {
        "tempo_118": 0.85,
        "tempo_133": 0.75,
        "tempo_154": 0.65,
        "tempo_182": 0.55,
        "tempo_080": 1.25,
    }
    if variant_name in tempo_stretch_ratios:
        stretch_ratio = tempo_stretch_ratios[variant_name]
        cleaned = dereverb_audio(mono_16k, DSP_RATE, beta=0.35) if stretch_ratio < 1.0 else denoise_stationary(mono_16k, DSP_RATE, strength=2.0)
        corrected = _phase_vocoder_stretch(cleaned, DSP_RATE, stretch_ratio)
        max_len = int(DSP_RATE * 11.5)
        if len(corrected) > max_len:
            corrected = corrected[-max_len:]
        return corrected, DSP_RATE

    return mono_16k, DSP_RATE

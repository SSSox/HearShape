"""Key- and tempo-tolerant melody & harmony sequence matcher for covers and instrumentals.

Uses CENS-like log-compressed 12-bin pitch-class chroma + temporal delta-chroma
with transposition-invariant (all 12 semitone shifts) and multi-tempo subsequence
alignment, plus off-diagonal contrast to avoid false positives on generic chord loops.
"""

from __future__ import annotations

import math
import re
import unicodedata

import numpy as np

from native_dsp import hpss_harmonic_gain_native, score_chroma_pair_native

CHROMA_RATE = 8000
CHROMA_NFFT = 2048
CHROMA_HOP = 1024  # ~0.128 s per frame
MAX_CHROMA_FRAMES = 900  # ~115 s per reference track
TEMPO_SCALES = (0.64, 0.72, 0.80, 0.88, 0.94, 1.00, 1.06, 1.14, 1.24, 1.35, 1.44)

_WINDOW = np.hanning(CHROMA_NFFT).astype(np.float32)


def _build_chroma36_filterbank() -> np.ndarray:
    """Build a (36, NFFT//2 + 1) third-semitone Gaussian filterbank (C2..B6) for automatic tuning alignment."""
    freqs = np.fft.rfftfreq(CHROMA_NFFT, d=1.0 / CHROMA_RATE)
    fb = np.zeros((36, len(freqs)), dtype=np.float32)
    valid = (freqs >= 62.0) & (freqs <= 2150.0)
    midi = np.zeros_like(freqs, dtype=np.float64)
    midi[valid] = 69.0 + 12.0 * np.log2(freqs[valid] / 440.0)
    sigma = 0.22
    for third_idx in range(36 * 3, 96 * 3):  # C2..B6 in 1/3-semitone steps
        note_val = third_idx / 3.0
        bin36 = third_idx % 36
        # Slightly emphasize melodic range (C4..B5) over low bass mud
        octave_weight = 1.25 if 60.0 <= note_val <= 84.0 else (0.95 if note_val < 60.0 else 1.05)
        dist = midi - note_val
        w = np.exp(-0.5 * (dist / sigma) ** 2) * octave_weight
        w[~valid] = 0.0
        fb[bin36] += w.astype(np.float32)
    row_sums = fb.sum(axis=1, keepdims=True)
    fb = np.divide(fb, np.maximum(row_sums, 1e-6))
    return fb


_CHROMA36_FB = _build_chroma36_filterbank()


def _resample_to_chroma_rate(samples: np.ndarray, rate: int) -> np.ndarray:
    arr = np.asarray(samples, dtype=np.float32).reshape(-1)
    if len(arr) == 0 or rate <= 0:
        return np.zeros(0, dtype=np.float32)
    if rate == CHROMA_RATE:
        return arr
    out_len = int(len(arr) * CHROMA_RATE // rate)
    if out_len < CHROMA_NFFT:
        return np.zeros(0, dtype=np.float32)
    pos = np.arange(out_len, dtype=np.float64) * (rate / CHROMA_RATE)
    left = pos.astype(np.intp)
    frac = (pos - left).astype(np.float32)
    right = np.minimum(left + 1, len(arr) - 1)
    return arr[left] * (1.0 - frac) + arr[right] * frac


def extract_chroma_sequence(samples: np.ndarray, rate: int, *, max_frames: int = MAX_CHROMA_FRAMES) -> np.ndarray:
    """Extract an L2-normalized (T, 12) float32 chroma sequence (~7.8 frames/sec)."""
    sig = _resample_to_chroma_rate(samples, rate)
    if len(sig) < CHROMA_NFFT:
        return np.zeros((0, 12), dtype=np.float32)

    peak = float(np.max(np.abs(sig)))
    if peak < 1e-4:
        return np.zeros((0, 12), dtype=np.float32)
    sig = sig / peak

    frames = np.lib.stride_tricks.sliding_window_view(sig, CHROMA_NFFT)[::CHROMA_HOP]
    if len(frames) > max_frames:
        frames = frames[:max_frames]

    # Process in moderate batches to keep memory bounded
    raw_mags = []
    for start in range(0, len(frames), 256):
        batch = frames[start:start + 256] * _WINDOW
        raw_mags.append(np.abs(np.fft.rfft(batch, axis=1)).astype(np.float32))
    full_mag = np.concatenate(raw_mags, axis=0) if raw_mags else np.zeros((0, CHROMA_NFFT // 2 + 1), dtype=np.float32)
    if len(full_mag) == 0:
        return np.zeros((0, 12), dtype=np.float32)

    # Harmonic-Percussive Separation (HPSS) in magnitude spectrogram strips drums, claps & rain before chroma!
    if full_mag.shape[0] >= 7 and full_mag.shape[1] >= 9:
        native_gain = hpss_harmonic_gain_native(full_mag, 7, 9, 0.18)
        if native_gain is not None:
            harm_mag = full_mag * native_gain
        else:
            p_t = np.pad(full_mag, ((3, 3), (0, 0)), mode="edge")
            h_med = np.median(np.lib.stride_tricks.sliding_window_view(p_t, 7, axis=0), axis=-1)
            p_f = np.pad(full_mag, ((0, 0), (4, 4)), mode="edge")
            p_med = np.median(np.lib.stride_tricks.sliding_window_view(p_f, 9, axis=1), axis=-1)
            h2 = h_med ** 2
            h_mask = h2 / (h2 + p_med ** 2 + 1e-12)
            harm_mag = full_mag * np.clip(0.18 + 0.82 * h_mask, 0.18, 1.0)
    else:
        harm_mag = full_mag

    # 36-bin third-semitone chroma -> automatic tuning alignment (fixes A4=432Hz, flat acoustic guitars, live covers!)
    log_mag = np.log1p(harm_mag * 6.0)
    chroma36 = log_mag @ _CHROMA36_FB.T
    # Pick which 1/3-semitone phase (0=440Hz, 1=+33c, 2=-33c) carries sharpest harmonic energy
    phase_scores = (
        float(np.mean(chroma36[:, 0::3])),
        float(np.mean(chroma36[:, 1::3])),
        float(np.mean(chroma36[:, 2::3])),
    )
    best_phase = int(np.argmax(phase_scores))
    # Map phase 1 (+33c) -> roll -1, phase 2 (-33c) -> roll +1, phase 0 -> roll 0
    tuning_roll = 0 if best_phase == 0 else (-1 if best_phase == 1 else 1)
    aligned36 = np.roll(chroma36, tuning_roll, axis=1) if tuning_roll else chroma36
    chroma_harm = (
        0.78 * aligned36[:, 0::3]
        + 0.11 * np.roll(aligned36, 1, axis=1)[:, 0::3]
        + 0.11 * np.roll(aligned36, -1, axis=1)[:, 0::3]
    ).astype(np.float32)
    floor = np.percentile(chroma_harm, 35, axis=1, keepdims=True)
    chroma = np.maximum(0.0, chroma_harm - floor * 0.86)
    # Emphasize top-3 salient pitch classes per frame (melodic + chord color clarity)
    if chroma.shape[0] > 0:
        p65 = np.percentile(chroma, 65, axis=1, keepdims=True)
        melodic_boost = np.maximum(0.0, chroma - p65) * 0.45
        seq = (chroma + melodic_boost).astype(np.float32)
    else:
        seq = np.zeros((0, 12), dtype=np.float32)
    if len(seq) == 0:
        return seq

    # 3-frame gentle temporal smoothing (CENS style)
    if len(seq) >= 3:
        padded = np.pad(seq, ((1, 1), (0, 0)), mode="edge")
        seq = (0.25 * padded[:-2] + 0.50 * padded[1:-1] + 0.25 * padded[2:]).astype(np.float32)

    # Frame energy gate + L2 normalization
    norms = np.linalg.norm(seq, axis=1, keepdims=True)
    active = norms[:, 0] > 0.08
    seq = np.where(active[:, None], seq / np.maximum(norms, 1e-6), 0.0).astype(np.float32)
    return seq


def quantize_chroma(seq: np.ndarray) -> list[list[int]]:
    """Quantize (T, 12) float32 chroma in [0, 1] into compact uint8 JSON-friendly rows."""
    if seq is None or len(seq) == 0:
        return []
    q = np.clip(np.round(seq * 255.0), 0, 255).astype(np.uint8)
    return q.tolist()


def dequantize_chroma(rows: list | np.ndarray | None) -> np.ndarray:
    """Restore L2-normalized float32 (T, 12) chroma from quantized storage."""
    if rows is None or len(rows) == 0:
        return np.zeros((0, 12), dtype=np.float32)
    arr = np.asarray(rows, dtype=np.float32)
    if arr.ndim != 2 or arr.shape[1] != 12:
        return np.zeros((0, 12), dtype=np.float32)
    if float(np.max(arr)) > 1.5:
        arr = arr / 255.0
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    return np.where(norms > 1e-4, arr / np.maximum(norms, 1e-6), 0.0).astype(np.float32)


def _compute_delta_chroma(seq: np.ndarray) -> np.ndarray:
    """Positive temporal chroma transitions — captures melodic/harmonic movement."""
    if len(seq) < 2:
        return np.zeros_like(seq)
    diff = np.zeros_like(seq)
    diff[1:] = np.maximum(0.0, seq[1:] - 0.65 * seq[:-1])
    norms = np.linalg.norm(diff, axis=1, keepdims=True)
    return np.where(norms > 1e-4, diff / np.maximum(norms, 1e-6), 0.0).astype(np.float32)


def _resample_chroma_time(seq: np.ndarray, scale: float) -> np.ndarray:
    """Time-stretch a chroma sequence by `scale` (e.g., 0.88 means query plays slower -> compress to match faster ref)."""
    if abs(scale - 1.0) < 1e-3 or len(seq) < 4:
        return seq
    new_len = max(4, int(round(len(seq) * scale)))
    idx = np.linspace(0.0, len(seq) - 1, new_len, dtype=np.float64)
    lo = np.floor(idx).astype(np.intp)
    hi = np.minimum(lo + 1, len(seq) - 1)
    w = (idx - lo).astype(np.float32)[:, None]
    out = seq[lo] * (1.0 - w) + seq[hi] * w
    norms = np.linalg.norm(out, axis=1, keepdims=True)
    return np.where(norms > 1e-4, out / np.maximum(norms, 1e-6), 0.0).astype(np.float32)


def _banded_subsequence_score(sim: np.ndarray, offset: int, band: int = 5) -> float:
    """Compute local-warp subsequence alignment mean along diagonal `j = i + offset` within +/- `band`."""
    tq, tr = sim.shape
    if tq < 4 or tr < 4:
        return 0.0
    # Valid query range inside reference
    i_start = max(0, -offset)
    i_end = min(tq, tr - offset)
    length = i_end - i_start
    if length < max(8, int(tq * 0.55)):
        return 0.0

    width = 2 * band + 1
    prev = np.full(width, -1e9, dtype=np.float32)
    j0 = i_start + offset
    for b_idx, d in enumerate(range(-band, band + 1)):
        jj = j0 + d
        if 0 <= jj < tr:
            prev[b_idx] = sim[i_start, jj]

    # Gentle warp penalty keeps alignment faithful to rhythm while absorbing expressive piano/live rubato
    warp_pen = 0.032
    for i in range(i_start + 1, i_end):
        j_center = i + offset
        curr = np.full(width, -1e9, dtype=np.float32)
        for b_idx, d in enumerate(range(-band, band + 1)):
            jj = j_center + d
            if not (0 <= jj < tr):
                continue
            best_prev = prev[b_idx]
            if b_idx > 0:
                cand = prev[b_idx - 1] - warp_pen
                if cand > best_prev:
                    best_prev = cand
            if b_idx + 1 < width:
                cand = prev[b_idx + 1] - warp_pen
                if cand > best_prev:
                    best_prev = cand
            curr[b_idx] = best_prev + sim[i, jj]
        prev = curr

    best_total = float(np.max(prev))
    return max(0.0, best_total / max(1, length))


def score_chroma_pair(
    query_chroma: np.ndarray,
    ref_chroma: np.ndarray,
    *,
    tempo_scales: tuple[float, ...] = TEMPO_SCALES,
) -> dict:
    """Compare query chroma against a reference chroma across all 12 transpositions and tempo scales."""
    if len(query_chroma) < 10 or len(ref_chroma) < 10:
        return {"score": 0.0, "aligned_sim": 0.0, "contrast": 0.0, "transposition": 0, "tempo_ratio": 1.0}

    native = score_chroma_pair_native(query_chroma, ref_chroma, tempo_scales)
    if native is not None:
        return native

    return _score_chroma_pair_py(query_chroma, ref_chroma, tempo_scales=tempo_scales)


def _score_chroma_pair_py(
    query_chroma: np.ndarray,
    ref_chroma: np.ndarray,
    *,
    tempo_scales: tuple[float, ...] = TEMPO_SCALES,
) -> dict:
    """Pure-Python/NumPy reference implementation of `score_chroma_pair`."""
    if len(query_chroma) < 10 or len(ref_chroma) < 10:
        return {"score": 0.0, "aligned_sim": 0.0, "contrast": 0.0, "transposition": 0, "tempo_ratio": 1.0}
    # The Rust kernel treats NaN and infinity as silence; do the same.
    query_chroma = np.nan_to_num(query_chroma, nan=0.0, posinf=0.0, neginf=0.0)
    ref_chroma = np.nan_to_num(ref_chroma, nan=0.0, posinf=0.0, neginf=0.0)

    # Trim leading/trailing silent frames from query
    q_active = np.flatnonzero(np.linalg.norm(query_chroma, axis=1) > 0.1)
    if len(q_active) < 10:
        return {"score": 0.0, "aligned_sim": 0.0, "contrast": 0.0, "transposition": 0, "tempo_ratio": 1.0}
    q_trim = query_chroma[q_active[0]:q_active[-1] + 1]
    if len(q_trim) < 10:
        return {"score": 0.0, "aligned_sim": 0.0, "contrast": 0.0, "transposition": 0, "tempo_ratio": 1.0}

    ref_delta = _compute_delta_chroma(ref_chroma)
    tr = len(ref_chroma)

    best_combined = 0.0
    best_aligned = 0.0
    best_contrast = 0.0
    best_shift = 0
    best_tempo = 1.0

    for scale in tempo_scales:
        q_scaled = _resample_chroma_time(q_trim, scale)
        tq = len(q_scaled)
        if tq < 10 or tq > tr + int(tq * 0.35):
            continue
        q_delta = _compute_delta_chroma(q_scaled)

        # Precompute offset grid with minimum 65% overlap
        min_overlap = max(10, int(tq * 0.65))
        min_off = -(tq - min_overlap)
        max_off = tr - min_overlap
        if min_off > max_off:
            continue

        for shift in range(12):
            q_rot = np.roll(q_scaled, shift, axis=1)
            qd_rot = np.roll(q_delta, shift, axis=1)
            sim_c = q_rot @ ref_chroma.T
            sim_d = qd_rot @ ref_delta.T
            sim = (0.64 * sim_c + 0.36 * sim_d).astype(np.float32)

            # Vectorized diagonal mean scan to find top-3 candidate offsets quickly
            top_offs: list[tuple[float, int]] = []
            for off in range(min_off, max_off + 1):
                i0 = max(0, -off)
                i1 = min(tq, tr - off)
                length = i1 - i0
                if length < min_overlap:
                    continue
                diag = np.diagonal(sim, offset=off)
                val = float(np.mean(diag))
                if len(top_offs) < 3:
                    top_offs.append((val, off))
                    top_offs.sort(reverse=True)
                elif val > top_offs[-1][0]:
                    top_offs[-1] = (val, off)
                    top_offs.sort(reverse=True)

            if not top_offs or top_offs[0][0] < 0.32:
                continue

            # Refine top offsets with rubato-tolerant banded subsequence DTW (band=5 ~= +/-0.64s drift)
            aligned = 0.0
            for _, cand_off in top_offs:
                sc_off = _banded_subsequence_score(sim, cand_off, band=5)
                if sc_off > aligned:
                    aligned = sc_off
            # Off-diagonal background mean & z-score measure harmonic specificity vs generic chord loops
            bg = float(np.mean(sim))
            bg_std = float(np.std(sim))
            contrast = max(0.0, aligned - bg)
            z_norm = min(1.0, max(0.0, contrast / max(bg_std, 0.06)) / 4.2)
            # Signed semitone shift in [-5, +6]
            signed_shift = shift if shift <= 6 else shift - 12
            combined = 0.52 * aligned + 0.32 * min(1.0, contrast * 2.15) + 0.16 * z_norm
            if combined > best_combined:
                best_combined = combined
                best_aligned = aligned
                best_contrast = contrast
                best_shift = signed_shift
                best_tempo = round(1.0 / scale, 2)

    return {
        "score": round(best_combined, 4),
        "aligned_sim": round(best_aligned, 4),
        "contrast": round(best_contrast, 4),
        "transposition": int(best_shift),
        "tempo_ratio": float(best_tempo),
    }


def is_strong_match(entry: dict) -> bool:
    """A match that stands by itself: unrelated pop songs reach 0.60-0.65 across all shifts and tempos."""
    return (
        float(entry.get("score") or 0.0) >= 0.74
        and float(entry.get("aligned_sim") or 0.0) >= 0.72
        and float(entry.get("contrast") or 0.0) >= 0.22
    )


# About 18 s of sound (7.8 frames a second). On shorter clips unrelated songs align as well as the right one.
MIN_COMPOSITION_FRAMES = 140
# For a song the tab title names. Unrelated 30 s clips reached 0.60 against such candidates.
NAMED_SONG_SCORE = 0.61


def base_title(title: str) -> str:
    """The song name without version notes: 'IRIS OUT (Karaoke)' and 'IRIS OUT/米津玄師' are 'IRIS OUT'."""
    parts = re.split(r"\s*(?:[(\[（【]|[/／]|\s[-–—]\s|[+-]\d+\s*key)", str(title), maxsplit=1, flags=re.I)
    return parts[0].strip() or str(title).strip()


def song_key(title: str) -> str:
    """One composition across recordings."""
    title = unicodedata.normalize("NFKC", str(title))
    return re.sub(r"\W+", "", base_title(title)).casefold() or title.casefold()


def match_melody_candidates(
    query_chroma: np.ndarray,
    catalog_entries: list[tuple[dict, np.ndarray]],
    *,
    top_k: int = 3,
    expected: frozenset[str] = frozenset(),
) -> dict:
    """Rank local catalog tracks by transposition/tempo-invariant melody similarity and classify match tier."""
    if len(query_chroma) < 10 or not catalog_entries:
        return {"match_kind": "none", "best": None, "candidates": []}

    scored = []
    all_scores: list[tuple[str, float]] = []
    for meta, ref_chroma in catalog_entries:
        if meta.get("removed") or ref_chroma is None or len(ref_chroma) < 10:
            continue
        res = score_chroma_pair(query_chroma, ref_chroma)
        all_scores.append((song_key(meta["title"]), res["score"]))
        # Unrelated songs reach about 0.50 with contrast 0.10: below this it is not even a candidate.
        if res["aligned_sim"] >= 0.60 and res["contrast"] >= 0.12 and res["score"] >= 0.52:
            scored.append({
                "title": meta["title"],
                "artist": meta["artist"],
                "album": meta.get("album", ""),
                "cover": meta.get("cover", ""),
                "duration": meta.get("duration"),
                "source": "Поиск по мелодии (локально)",
                "catalog_verified": bool(meta.get("catalog_verified")),
                "score": res["score"],
                "aligned_sim": res["aligned_sim"],
                "contrast": res["contrast"],
                "transposition": res["transposition"],
                "tempo_ratio": res["tempo_ratio"],
                "confidence_score": round(min(0.95, max(0.35, res["score"])), 2),
            })

    if not scored:
        return {"match_kind": "none", "best": None, "candidates": []}

    scored.sort(key=lambda item: (item["score"], item["contrast"], item["aligned_sim"]), reverse=True)
    top = scored[:top_k]
    best = top[0]
    best_key = song_key(best["title"])
    # Other recordings of the same song are not rivals.
    rivals = [score for key, score in all_scores if key != best_key]
    margin = best["score"] - max(rivals) if rivals else 0.0

    clear_of_rivals = not rivals or margin >= 0.055 or best["score"] >= 0.78
    short = len(query_chroma) < MIN_COMPOSITION_FRAMES
    if not short and best_key in expected:
        # The tab title already names this song, so the sound only has to agree.
        confident_single = best["score"] >= NAMED_SONG_SCORE and best["contrast"] >= 0.13
    elif short or not rivals:
        # Too little sound, or nothing to compare against: the match has to be clear on its own.
        confident_single = is_strong_match(best) and clear_of_rivals
    else:
        confident_single = best["score"] >= 0.56 and best["contrast"] >= 0.13 and clear_of_rivals
    if confident_single:
        best_entry = {**best, "match_kind": "composition_unknown_version"}
        return {
            "match_kind": "composition_unknown_version",
            "best": best_entry,
            "candidates": top,
            "margin": round(margin, 4),
        }

    return {
        "match_kind": "ambiguous_candidates",
        "best": None,
        "candidates": top,
        "margin": round(margin, 4),
    }

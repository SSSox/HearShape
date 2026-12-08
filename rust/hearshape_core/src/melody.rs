//! Transposition- and tempo-invariant chroma subsequence alignment for cover and melody matching.
//!
//! Ports the hot outermost loop of `melody_matcher.score_chroma_pair` (9 tempo scales x 12
//! semitone shifts x diagonal screening + banded subsequence DTW + off-diagonal z-score contrast)
//! using zero per-row heap allocations and flat contiguous similarity matrices.

/// Default 9 tempo stretch scales matching `melody_matcher.TEMPO_SCALES`.
pub const DEFAULT_TEMPO_SCALES: [f32; 9] = [0.72, 0.80, 0.88, 0.94, 1.00, 1.06, 1.14, 1.24, 1.35];

const CHROMA_BINS: usize = 12;
const DTW_BAND: usize = 5;
const DTW_WIDTH: usize = 2 * DTW_BAND + 1;
const WARP_PENALTY: f32 = 0.032;

/// Alignment result for one `(query, reference)` chroma pair.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct MelodyScore {
    /// Final combined score in `[0.0, 1.0]`.
    pub score: f64,
    /// Mean aligned cosine similarity along the winning warped subsequence.
    pub aligned_sim: f64,
    /// Off-diagonal contrast (`max(0, aligned_sim - background_mean)`).
    pub contrast: f64,
    /// Signed semitone transposition in `[-5, +6]`.
    pub transposition: i32,
    /// Estimated tempo ratio (`round(1.0 / scale, 2)`).
    pub tempo_ratio: f64,
}

impl Default for MelodyScore {
    fn default() -> Self {
        Self {
            score: 0.0,
            aligned_sim: 0.0,
            contrast: 0.0,
            transposition: 0,
            tempo_ratio: 1.0,
        }
    }
}

#[inline]
fn clean_f32(v: f32) -> f32 {
    if v.is_finite() {
        v
    } else {
        0.0
    }
}

#[inline]
fn l2_norm_12(row: &[f32]) -> f32 {
    let mut sum = 0.0_f32;
    for &v in row.iter().take(CHROMA_BINS) {
        let c = clean_f32(v);
        sum += c * c;
    }
    sum.sqrt()
}

/// Compute positive temporal delta-chroma transitions (captures melodic/harmonic onset contour).
fn compute_delta_chroma(seq: &[f32], frames: usize, out: &mut Vec<f32>) {
    out.clear();
    out.resize(frames * CHROMA_BINS, 0.0_f32);
    if frames < 2 {
        return;
    }
    for t in 1..frames {
        let prev = &seq[(t - 1) * CHROMA_BINS..t * CHROMA_BINS];
        let curr = &seq[t * CHROMA_BINS..(t + 1) * CHROMA_BINS];
        let dst = &mut out[t * CHROMA_BINS..(t + 1) * CHROMA_BINS];
        let mut sq = 0.0_f32;
        for k in 0..CHROMA_BINS {
            let d = (clean_f32(curr[k]) - 0.65 * clean_f32(prev[k])).max(0.0);
            dst[k] = d;
            sq += d * d;
        }
        let norm = sq.sqrt();
        if norm > 1e-4 {
            let inv = 1.0 / norm.max(1e-6);
            for v in dst.iter_mut() {
                *v *= inv;
            }
        } else {
            dst.fill(0.0);
        }
    }
}

/// Linearly time-stretch a `(frames, 12)` chroma sequence by `scale` and re-normalize rows.
fn resample_chroma_time(seq: &[f32], frames: usize, scale: f32, out: &mut Vec<f32>) -> usize {
    out.clear();
    if (scale - 1.0).abs() < 1e-3 || frames < 4 {
        out.extend(seq[..frames * CHROMA_BINS].iter().map(|&v| clean_f32(v)));
        return frames;
    }
    // As NumPy does it: the scale as written (not its f32 approximation), halves round to even.
    let exact = (f64::from(scale) * 1e6).round() / 1e6;
    let new_len = (((frames as f64) * exact).round_ties_even() as usize).max(4);
    out.resize(new_len * CHROMA_BINS, 0.0_f32);
    let max_pos = (frames - 1) as f64;
    let denom = (new_len - 1).max(1) as f64;
    for i in 0..new_len {
        let pos = max_pos * (i as f64) / denom;
        let lo = pos.floor() as usize;
        let hi = (lo + 1).min(frames - 1);
        let w = (pos - (lo as f64)) as f32;
        let inv_w = 1.0 - w;
        let r_lo = &seq[lo * CHROMA_BINS..(lo + 1) * CHROMA_BINS];
        let r_hi = &seq[hi * CHROMA_BINS..(hi + 1) * CHROMA_BINS];
        let dst = &mut out[i * CHROMA_BINS..(i + 1) * CHROMA_BINS];
        let mut sq = 0.0_f32;
        for k in 0..CHROMA_BINS {
            let val = clean_f32(r_lo[k]) * inv_w + clean_f32(r_hi[k]) * w;
            dst[k] = val;
            sq += val * val;
        }
        let norm = sq.sqrt();
        if norm > 1e-4 {
            let inv = 1.0 / norm.max(1e-6);
            for v in dst.iter_mut() {
                *v *= inv;
            }
        } else {
            dst.fill(0.0);
        }
    }
    new_len
}

/// Compute local-warp subsequence alignment mean along diagonal `j = i + offset` within `+/- DTW_BAND`.
fn banded_subsequence_score(sim: &[f32], tq: usize, tr: usize, offset: isize) -> f32 {
    if tq < 4 || tr < 4 {
        return 0.0;
    }
    let i_start = (-offset).max(0) as usize;
    let i_end = (tq as isize).min((tr as isize) - offset).max(0) as usize;
    if i_end <= i_start {
        return 0.0;
    }
    let length = i_end - i_start;
    let min_len = ((tq as f64 * 0.55) as usize).max(8);
    if length < min_len {
        return 0.0;
    }

    let neg_inf = -1e9_f32;
    let mut prev = [neg_inf; DTW_WIDTH];
    let mut curr = [neg_inf; DTW_WIDTH];
    let band_i = DTW_BAND as isize;
    let tr_i = tr as isize;

    let j0 = (i_start as isize) + offset;
    let row0 = &sim[i_start * tr..(i_start + 1) * tr];
    for (b_idx, slot) in prev.iter_mut().enumerate() {
        let jj = j0 + (b_idx as isize) - band_i;
        if jj >= 0 && jj < tr_i {
            *slot = row0[jj as usize];
        }
    }

    for i in (i_start + 1)..i_end {
        let j_center = (i as isize) + offset;
        let sim_row = &sim[i * tr..(i + 1) * tr];
        curr.fill(neg_inf);
        for (b_idx, out_cell) in curr.iter_mut().enumerate() {
            let jj = j_center + (b_idx as isize) - band_i;
            if jj < 0 || jj >= tr_i {
                continue;
            }
            let mut best_prev = prev[b_idx];
            if b_idx > 0 {
                let cand = prev[b_idx - 1] - WARP_PENALTY;
                if cand > best_prev {
                    best_prev = cand;
                }
            }
            if b_idx + 1 < DTW_WIDTH {
                let cand = prev[b_idx + 1] - WARP_PENALTY;
                if cand > best_prev {
                    best_prev = cand;
                }
            }
            *out_cell = best_prev + sim_row[jj as usize];
        }
        std::mem::swap(&mut prev, &mut curr);
    }

    let best_total = prev.iter().copied().fold(neg_inf, f32::max);
    (best_total / (length as f32)).max(0.0)
}

#[inline]
fn round_decimals(val: f64, places: f64) -> f64 {
    (val * places).round() / places
}

/// Compare row-major `(tq, 12)` query chroma against `(tr, 12)` reference chroma across all
/// 12 semitone transpositions and the given `tempo_scales`.
///
/// Matches `melody_matcher.score_chroma_pair` numerically while avoiding per-diagonal and
/// per-row temporary allocations.
///
/// # Examples
/// ```
/// use hearshape_core::melody::{score_chroma_pair, DEFAULT_TEMPO_SCALES};
///
/// // Non-periodic 24-frame melody sequence transposed by +3 semitones should match near 1.0.
/// let melody = [0, 4, 7, 11, 9, 5, 2, 7, 0, 11, 7, 4, 0, 2, 5, 4, 0, 7, 11, 2, 9, 7, 5, 0];
/// let mut ref_seq = vec![0.0_f32; 24 * 12];
/// let mut query_seq = vec![0.0_f32; 24 * 12];
/// for (t, &pitch) in melody.iter().enumerate() {
///     ref_seq[t * 12 + pitch] = 1.0;
///     query_seq[t * 12 + ((pitch + 3) % 12)] = 1.0;
/// }
/// let res = score_chroma_pair(&query_seq, 24, &ref_seq, 24, &DEFAULT_TEMPO_SCALES);
/// assert!(res.aligned_sim > 0.95);
/// assert_eq!(res.transposition, -3);
/// ```
#[must_use]
pub fn score_chroma_pair(
    query_flat: &[f32],
    tq_in: usize,
    ref_flat: &[f32],
    tr: usize,
    tempo_scales: &[f32],
) -> MelodyScore {
    if tq_in < 10
        || tr < 10
        || query_flat.len() < tq_in * CHROMA_BINS
        || ref_flat.len() < tr * CHROMA_BINS
        || tempo_scales.is_empty()
    {
        return MelodyScore::default();
    }

    // Trim leading/trailing silent query frames (norm > 0.1)
    let mut first_active = None;
    let mut last_active = 0_usize;
    let mut active_count = 0_usize;
    for t in 0..tq_in {
        let row = &query_flat[t * CHROMA_BINS..(t + 1) * CHROMA_BINS];
        if l2_norm_12(row) > 0.1 {
            if first_active.is_none() {
                first_active = Some(t);
            }
            last_active = t;
            active_count += 1;
        }
    }
    if active_count < 10 {
        return MelodyScore::default();
    }
    let start_q = first_active.unwrap_or(0);
    let trim_len = last_active + 1 - start_q;
    if trim_len < 10 {
        return MelodyScore::default();
    }
    let q_trim = &query_flat[start_q * CHROMA_BINS..(last_active + 1) * CHROMA_BINS];

    let mut ref_delta = Vec::with_capacity(tr * CHROMA_BINS);
    compute_delta_chroma(ref_flat, tr, &mut ref_delta);

    let mut q_scaled = Vec::new();
    let mut q_delta = Vec::new();
    let mut sim = Vec::new();

    let mut best_combined = 0.0_f64;
    let mut best_aligned = 0.0_f64;
    let mut best_contrast = 0.0_f64;
    let mut best_shift = 0_i32;
    let mut best_tempo = 1.0_f64;

    for &scale in tempo_scales {
        if !scale.is_finite() || scale <= 0.1 {
            continue;
        }
        let tq = resample_chroma_time(q_trim, trim_len, scale, &mut q_scaled);
        if tq < 10 || tq > tr + ((tq as f64 * 0.35) as usize) {
            continue;
        }
        compute_delta_chroma(&q_scaled, tq, &mut q_delta);

        let min_overlap = ((tq as f64 * 0.65) as usize).max(10);
        let min_off = -((tq as isize) - (min_overlap as isize));
        let max_off = (tr as isize) - (min_overlap as isize);
        if min_off > max_off {
            continue;
        }

        let sim_len = tq * tr;
        sim.resize(sim_len, 0.0_f32);
        let inv_total = 1.0_f64 / (sim_len as f64);

        for shift in 0..CHROMA_BINS {
            // Compute sim = 0.64 * (roll(q_scaled, shift) @ ref^T) + 0.36 * (roll(q_delta, shift) @ ref_delta^T)
            // while accumulating background mean & variance in the same cache pass!
            let mut bg_sum = 0.0_f64;
            let mut bg_sq_sum = 0.0_f64;
            let mut q_rot = [0.0_f32; CHROMA_BINS];
            let mut qd_rot = [0.0_f32; CHROMA_BINS];

            for i in 0..tq {
                let qs_row = &q_scaled[i * CHROMA_BINS..(i + 1) * CHROMA_BINS];
                let qd_row = &q_delta[i * CHROMA_BINS..(i + 1) * CHROMA_BINS];
                for k in 0..CHROMA_BINS {
                    let src_k = (k + CHROMA_BINS - shift) % CHROMA_BINS;
                    q_rot[k] = qs_row[src_k];
                    qd_rot[k] = qd_row[src_k];
                }
                let sim_row = &mut sim[i * tr..(i + 1) * tr];
                for (j, out_cell) in sim_row.iter_mut().enumerate() {
                    let r_row = &ref_flat[j * CHROMA_BINS..(j + 1) * CHROMA_BINS];
                    let rd_row = &ref_delta[j * CHROMA_BINS..(j + 1) * CHROMA_BINS];
                    let mut dot_c = 0.0_f32;
                    let mut dot_d = 0.0_f32;
                    for k in 0..CHROMA_BINS {
                        dot_c += q_rot[k] * clean_f32(r_row[k]);
                        dot_d += qd_rot[k] * rd_row[k];
                    }
                    let val = 0.64 * dot_c + 0.36 * dot_d;
                    *out_cell = val;
                    let vf = f64::from(val);
                    bg_sum += vf;
                    bg_sq_sum += vf * vf;
                }
            }

            // Fast diagonal mean scan keeping top-3 candidate offsets
            let mut top_vals = [-1e9_f32; 3];
            let mut top_offs = [0_isize; 3];
            let mut top_len = 0_usize;

            for off in min_off..=max_off {
                let i0 = (-off).max(0) as usize;
                let i1 = (tq as isize).min((tr as isize) - off).max(0) as usize;
                if i1 <= i0 {
                    continue;
                }
                let length = i1 - i0;
                if length < min_overlap {
                    continue;
                }
                let mut sum_diag = 0.0_f32;
                let j_base = (i0 as isize + off) as usize;
                for step in 0..length {
                    sum_diag += sim[(i0 + step) * tr + (j_base + step)];
                }
                let mean_diag = sum_diag / (length as f32);
                if top_len < 3 {
                    top_vals[top_len] = mean_diag;
                    top_offs[top_len] = off;
                    top_len += 1;
                    // Keep top_vals[0..top_len] sorted descending
                    let mut idx = top_len - 1;
                    while idx > 0 && top_vals[idx] > top_vals[idx - 1] {
                        top_vals.swap(idx, idx - 1);
                        top_offs.swap(idx, idx - 1);
                        idx -= 1;
                    }
                } else if mean_diag > top_vals[2] {
                    top_vals[2] = mean_diag;
                    top_offs[2] = off;
                    let mut idx = 2;
                    while idx > 0 && top_vals[idx] > top_vals[idx - 1] {
                        top_vals.swap(idx, idx - 1);
                        top_offs.swap(idx, idx - 1);
                        idx -= 1;
                    }
                }
            }

            if top_len == 0 || top_vals[0] < 0.32 {
                continue;
            }

            let mut aligned = 0.0_f64;
            for &cand_off in top_offs.iter().take(top_len) {
                let sc_off = f64::from(banded_subsequence_score(&sim, tq, tr, cand_off));
                if sc_off > aligned {
                    aligned = sc_off;
                }
            }

            let bg = bg_sum * inv_total;
            let var = (bg_sq_sum * inv_total - bg * bg).max(0.0);
            let bg_std = var.sqrt();
            let contrast = (aligned - bg).max(0.0);
            let z_norm = ((contrast / bg_std.max(0.06)) / 4.2).clamp(0.0, 1.0);
            let signed_shift = if shift <= 6 {
                shift as i32
            } else {
                (shift as i32) - 12
            };
            let combined = 0.52 * aligned + 0.32 * (contrast * 2.15).min(1.0) + 0.16 * z_norm;
            if combined > best_combined {
                best_combined = combined;
                best_aligned = aligned;
                best_contrast = contrast;
                best_shift = signed_shift;
                best_tempo = round_decimals(1.0 / f64::from(scale), 100.0);
            }
        }
    }

    MelodyScore {
        score: round_decimals(best_combined, 10_000.0),
        aligned_sim: round_decimals(best_aligned, 10_000.0),
        contrast: round_decimals(best_contrast, 10_000.0),
        transposition: best_shift,
        tempo_ratio: best_tempo,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn exact_and_transposed_chroma_matches_with_correct_shift() {
        let melody = [
            0, 0, 4, 4, 7, 11, 9, 9, 5, 2, 7, 7, 0, 11, 7, 4,
            0, 2, 5, 5, 4, 0, 7, 11, 2, 9, 7, 5, 0, 0, 3, 7,
            10, 10, 8, 5, 3, 1, 8, 7, 3, 0, 5, 7, 11, 0, 4, 0,
        ];
        let len = melody.len();
        let mut ref_seq = vec![0.0_f32; len * 12];
        let mut q_seq = vec![0.0_f32; len * 12];
        for (t, &p) in melody.iter().enumerate() {
            ref_seq[t * 12 + p] = 1.0;
            // Query shifted up +4 semitones -> needs roll by -4 to align with ref
            q_seq[t * 12 + ((p + 4) % 12)] = 1.0;
        }
        let res = score_chroma_pair(&q_seq, len, &ref_seq, len, &DEFAULT_TEMPO_SCALES);
        assert!(res.score > 0.85, "expected high score, got {:?}", res);
        assert_eq!(res.transposition, -4);
        assert!((res.tempo_ratio - 1.0).abs() < 0.02);
    }

    #[test]
    fn short_or_silent_query_returns_zero() {
        let silent = vec![0.0_f32; 30 * 12];
        let res = score_chroma_pair(&silent, 30, &silent, 30, &DEFAULT_TEMPO_SCALES);
        assert_eq!(res.score, 0.0);
    }

    #[test]
    fn nan_and_inf_inputs_do_not_poison_score() {
        let mut q = vec![0.0_f32; 24 * 12];
        let mut r = vec![0.0_f32; 24 * 12];
        for t in 0..24 {
            q[t * 12 + (t % 7)] = if t == 3 { f32::NAN } else if t == 5 { f32::INFINITY } else { 1.0 };
            r[t * 12 + (t % 7)] = if t == 4 { f32::NEG_INFINITY } else { 1.0 };
        }
        let res = score_chroma_pair(&q, 24, &r, 24, &DEFAULT_TEMPO_SCALES);
        assert!(res.score.is_finite());
        assert!(res.aligned_sim.is_finite());
        assert!(res.contrast.is_finite());
    }
}

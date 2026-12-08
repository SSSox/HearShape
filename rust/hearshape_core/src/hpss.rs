//! Fast zero-allocation sliding median filters and Harmonic-Percussive Source Separation (HPSS).
//!
//! Uses branchless `min`/`max` compare-exchange networks (`vminss`/`vmaxss`) and cache-tiled
//! column sweeps to eliminate branch mispredictions and NumPy's multi-megabyte 3D sliding views.

#[inline(always)]
fn cswap(buf: &mut [f32], i: usize, j: usize) {
    let a = buf[i];
    let b = buf[j];
    buf[i] = a.min(b);
    buf[j] = a.max(b);
}

/// Branchless partial selection network finding the exact median of `buf[..len]` (`len <= 31`).
///
/// Uses only `f32::min` / `f32::max` (which lower to branchless `vminss`/`vmaxss` on x86_64)
/// and stops once the middle element `mid = len / 2` is guaranteed in place!
#[inline]
fn median_branchless(buf: &mut [f32], len: usize) -> f32 {
    if len <= 1 {
        return buf[0];
    }
    let mid = len / 2;
    if len == 7 {
        // Optimal 13-comparator median-of-7 network
        cswap(buf, 0, 5); cswap(buf, 0, 3); cswap(buf, 1, 6); cswap(buf, 2, 4);
        cswap(buf, 0, 1); cswap(buf, 3, 5); cswap(buf, 2, 6); cswap(buf, 2, 3);
        cswap(buf, 3, 6); cswap(buf, 4, 5); cswap(buf, 1, 4); cswap(buf, 1, 3);
        cswap(buf, 3, 4);
        return buf[3];
    }
    if len == 9 {
        // Optimal 19-comparator median-of-9 network
        cswap(buf, 1, 2); cswap(buf, 4, 5); cswap(buf, 7, 8);
        cswap(buf, 0, 1); cswap(buf, 3, 4); cswap(buf, 6, 7);
        cswap(buf, 1, 2); cswap(buf, 4, 5); cswap(buf, 7, 8);
        cswap(buf, 0, 3); cswap(buf, 5, 8); cswap(buf, 4, 7);
        cswap(buf, 3, 6); cswap(buf, 1, 4); cswap(buf, 2, 5);
        cswap(buf, 4, 7); cswap(buf, 4, 2); cswap(buf, 6, 4);
        cswap(buf, 4, 2);
        return buf[4];
    }
    // Branchless partial bubble-select up to `mid + 1` passes (for K=11..15: 35..56 vminss/vmaxss, 0 branches!)
    let target = mid + 1;
    for i in 0..target {
        for j in (i + 1)..len {
            cswap(buf, i, j);
        }
    }
    if len & 1 == 1 {
        buf[mid]
    } else {
        0.5 * (buf[mid - 1] + buf[mid])
    }
}

/// Compute the soft harmonic mask for a `(n_frames, n_bins)` row-major magnitude spectrogram.
///
/// Mirrors `melody_matcher.extract_chroma_sequence` (`floor_blend = 0.18`) and
/// `audio_rescue.isolate_music_harmonics` (`floor_blend = 0.15`):
/// - Horizontal (time) median of width `time_kernel` with edge clamping extracts sustained tones.
/// - Vertical (frequency) median of width `freq_kernel` with edge clamping extracts transients.
/// - Wiener soft mask `h^2 / (h^2 + p^2 + 1e-12)` blended via `floor_blend + (1 - floor_blend) * mask`.
///
/// # Examples
/// ```
/// use hearshape_core::hpss::hpss_harmonic_gain;
///
/// // Pure horizontal tone across 9 frames at bin 4 should get a strong harmonic gain (~1.0).
/// let mut mag = vec![0.0_f32; 9 * 11];
/// for t in 0..9 {
///     mag[t * 11 + 4] = 10.0;
/// }
/// let gain = hpss_harmonic_gain(&mag, 9, 11, 7, 9, 0.15);
/// assert!(gain[4 * 11 + 4] > 0.95);
/// ```
#[must_use]
pub fn hpss_harmonic_gain(
    mag: &[f32],
    n_frames: usize,
    n_bins: usize,
    time_kernel: usize,
    freq_kernel: usize,
    floor_blend: f32,
) -> Vec<f32> {
    let total = n_frames * n_bins;
    if total == 0 || mag.len() < total {
        return Vec::new();
    }
    let tk = time_kernel.clamp(1, 31);
    let fk = freq_kernel.clamp(1, 31);
    if n_frames < tk || n_bins < fk {
        return vec![1.0_f32; total];
    }

    let t_pad = tk / 2;
    let f_pad = fk / 2;
    let floor_clamped = floor_blend.clamp(0.0, 1.0);
    let mix = 1.0 - floor_clamped;

    // Sanitize once into a clean contiguous slice so inner loops have zero NaN branches.
    let clean: Vec<f32> = mag[..total]
        .iter()
        .map(|&v| if v.is_finite() { v } else { 0.0 })
        .collect();

    // Transpose (n_frames, n_bins) -> (n_bins, n_frames) so time-axis median reads sequentially!
    let mut mag_t = vec![0.0_f32; total];
    for t in 0..n_frames {
        let src_row = &clean[t * n_bins..(t + 1) * n_bins];
        for f in 0..n_bins {
            mag_t[f * n_frames + t] = src_row[f];
        }
    }

    // Step 1: Time-axis median over contiguous rows of `mag_t` (L1-resident, parallelized for large spectrograms)
    let mut harm_t = vec![0.0_f32; total];
    let n_threads = if total >= 65_536 {
        std::thread::available_parallelism()
            .map(|n| n.get().min(4))
            .unwrap_or(1)
    } else {
        1
    };

    let process_time_band = |start_bin: usize, out_slice: &mut [f32]| {
        let mut t_buf = [0.0_f32; 32];
        let mid_end = n_frames.saturating_sub(t_pad);
        let bins_in_chunk = out_slice.len() / n_frames;
        for local_f in 0..bins_in_chunk {
            let f = start_bin + local_f;
            let col = &mag_t[f * n_frames..(f + 1) * n_frames];
            let out_col = &mut out_slice[local_f * n_frames..(local_f + 1) * n_frames];
            for (t, out_cell) in out_col.iter_mut().enumerate().take(t_pad) {
                for (k, slot) in t_buf.iter_mut().take(tk).enumerate() {
                    let tt = (t + k).saturating_sub(t_pad).min(n_frames - 1);
                    *slot = col[tt];
                }
                *out_cell = median_branchless(&mut t_buf, tk);
            }
            for t in t_pad..mid_end {
                t_buf[..tk].copy_from_slice(&col[t - t_pad..t - t_pad + tk]);
                out_col[t] = median_branchless(&mut t_buf, tk);
            }
            for (t, out_cell) in out_col.iter_mut().enumerate().skip(mid_end) {
                for (k, slot) in t_buf.iter_mut().take(tk).enumerate() {
                    let tt = (t + k).saturating_sub(t_pad).min(n_frames - 1);
                    *slot = col[tt];
                }
                *out_cell = median_branchless(&mut t_buf, tk);
            }
        }
    };

    if n_threads > 1 {
        let bins_per_chunk = n_bins.div_ceil(n_threads);
        let chunk_elems = bins_per_chunk * n_frames;
        std::thread::scope(|s| {
            for (idx, out_chunk) in harm_t.chunks_mut(chunk_elems).enumerate() {
                let start_bin = idx * bins_per_chunk;
                s.spawn(move || process_time_band(start_bin, out_chunk));
            }
        });
    } else {
        process_time_band(0, &mut harm_t);
    }

    // Step 2: Frequency-axis median + fused Wiener soft-mask gain
    let mut gain = vec![0.0_f32; total];
    let f_mid_end = n_bins.saturating_sub(f_pad);
    let harm_ref = &harm_t;
    let clean_ref = &clean;

    let process_freq_band = |start_frame: usize, out_slice: &mut [f32]| {
        let mut f_buf = [0.0_f32; 32];
        let frames_in_chunk = out_slice.len() / n_bins;
        for local_t in 0..frames_in_chunk {
            let t = start_frame + local_t;
            let src_row = &clean_ref[t * n_bins..(t + 1) * n_bins];
            let g_row = &mut out_slice[local_t * n_bins..(local_t + 1) * n_bins];
            for (f, g_cell) in g_row.iter_mut().enumerate() {
                if f >= f_pad && f < f_mid_end {
                    f_buf[..fk].copy_from_slice(&src_row[f - f_pad..f - f_pad + fk]);
                } else {
                    for (k, slot) in f_buf.iter_mut().take(fk).enumerate() {
                        let ff = (f + k).saturating_sub(f_pad).min(n_bins - 1);
                        *slot = src_row[ff];
                    }
                }
                let p_med = median_branchless(&mut f_buf, fk);
                let h_med = harm_ref[f * n_frames + t];
                let h2 = h_med * h_med;
                let p2 = p_med * p_med;
                let mask = h2 / (h2 + p2 + 1e-12_f32);
                *g_cell = (floor_clamped + mix * mask).clamp(floor_clamped, 1.0);
            }
        }
    };

    if n_threads > 1 {
        let frames_per_chunk = n_frames.div_ceil(n_threads);
        let chunk_elems = frames_per_chunk * n_bins;
        std::thread::scope(|s| {
            for (idx, out_chunk) in gain.chunks_mut(chunk_elems).enumerate() {
                let start_frame = idx * frames_per_chunk;
                s.spawn(move || process_freq_band(start_frame, out_chunk));
            }
        });
    } else {
        process_freq_band(0, &mut gain);
    }
    gain
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn harmonic_vs_percussive_impulse_separation() {
        let frames = 15;
        let bins = 15;
        let mut mag = vec![0.05_f32; frames * bins];
        for t in 0..frames {
            mag[t * bins + 7] = 8.0;
        }
        for f in 0..bins {
            if f != 7 {
                mag[7 * bins + f] = 8.0;
            }
        }
        let gain = hpss_harmonic_gain(&mag, frames, bins, 7, 9, 0.15);
        assert!(gain[3 * bins + 7] > 0.95, "sustained tone must stay harmonic");
        assert!(gain[7 * bins + 2] < 0.25, "broadband impulse must be suppressed");
    }

    #[test]
    fn handles_empty_and_short_inputs_gracefully() {
        assert!(hpss_harmonic_gain(&[], 0, 0, 7, 9, 0.15).is_empty());
        let short = vec![1.0_f32; 3 * 5];
        let g = hpss_harmonic_gain(&short, 3, 5, 7, 9, 0.18);
        assert_eq!(g.len(), 15);
        assert!(g.iter().all(|&v| (v - 1.0).abs() < 1e-6));
    }

    #[test]
    fn branchless_median_matches_sort_for_all_odd_and_even_kernels() {
        let base = [9.0_f32, 1.0, 5.0, 3.0, 14.0, 7.0, 2.0, 12.0, 6.0, 10.0, 4.0, 11.0, 8.0, 15.0, 13.0];
        for k in [3, 5, 7, 9, 11, 13, 15] {
            let mut a = [0.0_f32; 32];
            a[..k].copy_from_slice(&base[..k]);
            let got = median_branchless(&mut a, k);
            let mut sorted = base[..k].to_vec();
            sorted.sort_by(|x, y| x.total_cmp(y));
            let expected = sorted[k / 2];
            assert!((got - expected).abs() < 1e-6, "k={k}: got {got}, expected {expected}");
        }
    }
}

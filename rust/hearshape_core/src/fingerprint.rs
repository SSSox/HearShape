//! Acoustic spectral-peak landmark extraction and waveform peak downsampling.
//!
//! Mirrors `local_catalog.fingerprints` (`RATE = 8000`, `FRAME = 1024`, `HOP = 256`, 4 log-spaced
//! bands) while reusing a single precomputed FFT plan and returning flat packed landmarks.

use std::sync::OnceLock;

use crate::fft::{hann_window, FftPlan};

fn fp_plan() -> &'static FftPlan {
    static PLAN: OnceLock<FftPlan> = OnceLock::new();
    PLAN.get_or_init(|| FftPlan::new(FP_FRAME))
}

fn fp_hann() -> &'static [f32] {
    static WIN: OnceLock<Vec<f32>> = OnceLock::new();
    WIN.get_or_init(|| hann_window(FP_FRAME))
}

#[inline]
fn extract_frame_peaks(mag_buf: &[f32]) -> (bool, [u16; 4]) {
    let mut max_val = 0.0_f32;
    for &m in mag_buf {
        if m > max_val {
            max_val = m;
        }
    }
    let mut peaks = [0_u16; 4];
    for (b_idx, &(lo, hi)) in FREQUENCY_BANDS.iter().enumerate() {
        let mut best_bin = lo;
        let mut best_mag = -1.0_f32;
        for (k, &m) in mag_buf[lo..hi].iter().enumerate() {
            if m > best_mag {
                best_mag = m;
                best_bin = lo + k;
            }
        }
        peaks[b_idx] = best_bin as u16;
    }
    (max_val > FP_MIN_MAG, peaks)
}

/// Canonical fingerprint sample rate in Hz.
pub const FP_RATE: usize = 8000;
/// FFT frame length for spectral landmarks.
pub const FP_FRAME: usize = 1024;
/// STFT hop length in samples.
pub const FP_HOP: usize = 256;
/// Peak-pair lookahead in STFT frames.
pub const FP_PAIR_DELTA: usize = 4;
/// Minimum peak magnitude for a frame to emit landmarks.
pub const FP_MIN_MAG: f32 = 1000.0;
/// Four frequency bands `(low_bin, high_bin)` matching `local_catalog.FREQUENCY_BANDS`.
pub const FREQUENCY_BANDS: [(usize, usize); 4] = [(16, 48), (48, 112), (112, 224), (224, 384)];

/// Single packed spectral landmark emitted for a frame.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PackedLandmark {
    /// Bit-packed `(band << 20) | (before << 10) | after`.
    pub packed: u32,
    /// Frame index in the 8 kHz STFT stream.
    pub frame: u32,
}

impl PackedLandmark {
    /// Pack `(band, before, after)` into a compact `u32` key.
    #[must_use]
    pub const fn pack(band: usize, before: usize, after: usize) -> u32 {
        ((band as u32) << 20) | ((before as u32) << 10) | (after as u32)
    }

    /// Unpack `(band, before, after)` from `packed`.
    #[must_use]
    pub const fn unpack(packed: u32) -> (usize, usize, usize) {
        let band = ((packed >> 20) & 0x3) as usize;
        let before = ((packed >> 10) & 0x3FF) as usize;
        let after = (packed & 0x3FF) as usize;
        (band, before, after)
    }
}

/// Extract spectral peak-pair landmarks matching `local_catalog.fingerprints(samples, rate)`.
///
/// # Examples
/// ```
/// use hearshape_core::fingerprint::{extract_fingerprints, PackedLandmark};
///
/// let sig: Vec<f32> = (0..16000)
///     .map(|i| 4000.0 * (2.0 * std::f32::consts::PI * 440.0 * (i as f32) / 8000.0).sin())
///     .collect();
/// let lms = extract_fingerprints(&sig, 8000);
/// assert!(!lms.is_empty());
/// let (band, before, after) = PackedLandmark::unpack(lms[0].packed);
/// assert!(band < 4 && before < 513 && after < 513);
/// ```
#[must_use]
pub fn extract_fingerprints(samples: &[f32], rate: usize) -> Vec<PackedLandmark> {
    if samples.is_empty() || rate == 0 {
        return Vec::new();
    }

    let resampled_buf: Vec<f32>;
    let work: &[f32] = if rate == FP_RATE {
        samples
    } else {
        let out_len = (samples.len() as u128 * FP_RATE as u128 / rate as u128) as usize;
        if out_len < FP_FRAME + FP_PAIR_DELTA * FP_HOP {
            return Vec::new();
        }
        let ratio = (rate as f64) / (FP_RATE as f64);
        let last_idx = samples.len() - 1;
        let mut out = Vec::with_capacity(out_len);
        for i in 0..out_len {
            let pos = (i as f64) * ratio;
            let left = (pos as usize).min(last_idx);
            let right = (left + 1).min(last_idx);
            let w = (pos - (left as f64)) as f32;
            let sl = if samples[left].is_finite() { samples[left] } else { 0.0 };
            let sr = if samples[right].is_finite() { samples[right] } else { 0.0 };
            out.push(sl * (1.0 - w) + sr * w);
        }
        resampled_buf = out;
        &resampled_buf
    };

    if work.len() < FP_FRAME + FP_PAIR_DELTA * FP_HOP {
        return Vec::new();
    }

    let n_frames = (work.len() - FP_FRAME) / FP_HOP + 1;
    if n_frames <= FP_PAIR_DELTA {
        return Vec::new();
    }

    let plan = fp_plan();
    let win = fp_hann();
    let bins = plan.bins();

    let mut frame_a = vec![0.0_f32; FP_FRAME];
    let mut frame_b = vec![0.0_f32; FP_FRAME];
    let mut mag_a = vec![0.0_f32; bins];
    let mut mag_b = vec![0.0_f32; bins];
    let mut work_re = vec![0.0_f32; FP_FRAME];
    let mut work_im = vec![0.0_f32; FP_FRAME];

    let mut frame_peaks = Vec::with_capacity(n_frames);
    let mut frame_active = Vec::with_capacity(n_frames);

    let mut f_idx = 0_usize;
    while f_idx + 1 < n_frames {
        let off_a = f_idx * FP_HOP;
        let off_b = (f_idx + 1) * FP_HOP;
        let slice_a = &work[off_a..off_a + FP_FRAME];
        let slice_b = &work[off_b..off_b + FP_FRAME];
        for i in 0..FP_FRAME {
            let sa = slice_a[i];
            let sb = slice_b[i];
            let w = win[i];
            frame_a[i] = if sa.is_finite() { sa } else { 0.0 } * w;
            frame_b[i] = if sb.is_finite() { sb } else { 0.0 } * w;
        }
        plan.rfft_pair_magnitude_with_scratch(&frame_a, &frame_b, &mut mag_a, &mut mag_b, &mut work_re, &mut work_im);
        let (act_a, peaks_a) = extract_frame_peaks(&mag_a);
        let (act_b, peaks_b) = extract_frame_peaks(&mag_b);
        frame_active.push(act_a);
        frame_peaks.push(peaks_a);
        frame_active.push(act_b);
        frame_peaks.push(peaks_b);
        f_idx += 2;
    }
    if f_idx < n_frames {
        let offset = f_idx * FP_HOP;
        let slice = &work[offset..offset + FP_FRAME];
        for i in 0..FP_FRAME {
            let s = slice[i];
            frame_a[i] = if s.is_finite() { s } else { 0.0 } * win[i];
        }
        plan.rfft_magnitude_with_scratch(&frame_a, &mut mag_a, &mut work_re, &mut work_im);
        let (act, peaks) = extract_frame_peaks(&mag_a);
        frame_active.push(act);
        frame_peaks.push(peaks);
    }

    let emit_frames = n_frames - FP_PAIR_DELTA;
    let mut out = Vec::with_capacity(emit_frames * 4);
    for f_idx in 0..emit_frames {
        if !frame_active[f_idx] {
            continue;
        }
        let p_before = frame_peaks[f_idx];
        let p_after = frame_peaks[f_idx + FP_PAIR_DELTA];
        for band in 0..4 {
            out.push(PackedLandmark {
                packed: PackedLandmark::pack(band, usize::from(p_before[band]), usize::from(p_after[band])),
                frame: f_idx as u32,
            });
        }
    }
    out
}

/// Downsample audio samples into `num_bars` normalized peak bars in `[0.0, 1.0]`.
#[must_use]
pub fn waveform_peaks(samples: &[f32], num_bars: usize) -> Vec<f32> {
    if samples.is_empty() || num_bars == 0 {
        return Vec::new();
    }
    let bars = num_bars.min(samples.len());
    let n = samples.len();
    let mut raw = Vec::with_capacity(bars);
    let mut vmax = 0.0_f32;
    let base = n / bars;
    let rem = n % bars;
    let mut cursor = 0_usize;
    for i in 0..bars {
        let chunk_len = base + usize::from(i < rem);
        let mut peak = 0.0_f32;
        for &s in &samples[cursor..cursor + chunk_len] {
            let a = s.abs();
            if a.is_finite() && a > peak {
                peak = a;
            }
        }
        cursor += chunk_len;
        if peak > vmax {
            vmax = peak;
        }
        raw.push(peak);
    }
    let scale = if vmax > 1e-4 { 1.0 / vmax } else { 1.0 };
    for v in &mut raw {
        *v = ((*v * scale) * 1000.0).round() / 1000.0;
    }
    raw
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::f32::consts::PI;

    #[test]
    fn pack_unpack_roundtrip() {
        let p = PackedLandmark::pack(3, 250, 381);
        assert_eq!(PackedLandmark::unpack(p), (3, 250, 381));
    }

    #[test]
    fn fingerprints_detect_dominant_tone_and_resample_from_16k() {
        let sig16: Vec<f32> = (0..32000)
            .map(|i| 5000.0 * (2.0 * PI * 625.0 * (i as f32) / 16000.0).sin())
            .collect();
        let lms = extract_fingerprints(&sig16, 16000);
        assert!(!lms.is_empty());
        // 625 Hz at 8000 Hz / 1024 FFT = bin 80 (inside band 1: 48..112)
        let band1: Vec<_> = lms
            .iter()
            .map(|lm| PackedLandmark::unpack(lm.packed))
            .filter(|&(b, _, _)| b == 1)
            .collect();
        assert!(!band1.is_empty());
        assert!(band1.iter().all(|&(_, before, after)| before == 80 && after == 80));
    }

    #[test]
    fn waveform_peaks_normalizes_to_unit_peak() {
        let sig = vec![0.0_f32, 10.0, -20.0, 5.0, 0.0, 40.0];
        let peaks = waveform_peaks(&sig, 3);
        assert_eq!(peaks.len(), 3);
        assert!((peaks[0] - 0.25).abs() < 1e-3);
        assert!((peaks[1] - 0.5).abs() < 1e-3);
        assert!((peaks[2] - 1.0).abs() < 1e-3);
    }

    #[test]
    fn non_finite_and_empty_inputs_are_safe() {
        assert!(extract_fingerprints(&[], 8000).is_empty());
        assert!(waveform_peaks(&[], 16).is_empty());
        let mut dirty = vec![f32::NAN; 4096];
        dirty[10] = f32::INFINITY;
        dirty[20] = f32::NEG_INFINITY;
        assert!(extract_fingerprints(&dirty, 8000).is_empty());
        let peaks = waveform_peaks(&dirty, 8);
        assert_eq!(peaks.len(), 8);
        assert!(peaks.iter().all(|v| v.is_finite() && *v == 0.0));
    }
}

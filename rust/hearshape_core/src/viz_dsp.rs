//! Real-time 30 Hz visualizer spectrum, band energy, centroid, chroma, and complexity kernel.
//!
//! Offloads the per-frame multi-channel windowed FFT, 48-bin log spectrum reduction, 5-band
//! loudness norms, spectral centroid, and 12-bin circular pitch chroma from `viz_audio.py`.

use crate::fft::FftPlan;

/// Fixed log-spaced visualizer spectrum bin count matching `viz_audio.SPECTRUM_BINS`.
pub const VIZ_SPECTRUM_BINS: usize = 48;

/// Computed per-frame spectral features for `VisualAudioAnalyzer.read`.
#[derive(Debug, Clone)]
pub struct VizSpectralResult {
    /// 48-bin log-spaced peak magnitudes.
    pub peak: [f32; VIZ_SPECTRUM_BINS],
    /// 5-band L2 norms: sub, bass, low_mids, mid, high.
    pub bands: [f32; 5],
    /// Combined sub+bass L2 norm for kick/low_body tracking.
    pub low_norm: f32,
    /// Normalized log spectral centroid in `[0, 1]`.
    pub centroid: f32,
    /// 12-bin pitch-class power vector.
    pub pitch: [f32; 12],
    /// Circular chroma projection in `[0, 1]`.
    pub chroma: f32,
    /// Tonality strength in `[0, 1]`.
    pub tonality: f32,
    /// Normalized spectral entropy complexity in `[0, 1]`.
    pub complexity: f32,
}

/// Reusable per-size FFT plan + scratch buffers for zero-allocation 30 Hz frames.
#[derive(Debug, Clone)]
pub struct VizScratch {
    plan: FftPlan,
    mag_sq_acc: Vec<f32>,
    frame_a: Vec<f32>,
    frame_b: Vec<f32>,
    work_re: Vec<f32>,
    work_im: Vec<f32>,
    mag_a: Vec<f32>,
    mag_b: Vec<f32>,
    mag: Vec<f32>,
}

impl VizScratch {
    /// Allocate reusable scratch state for transforms of length `fft_size`.
    #[must_use]
    pub fn new(fft_size: usize) -> Self {
        let plan = FftPlan::new(fft_size);
        let bins = plan.bins();
        Self {
            plan,
            mag_sq_acc: vec![0.0_f32; bins],
            frame_a: vec![0.0_f32; fft_size],
            frame_b: vec![0.0_f32; fft_size],
            work_re: vec![0.0_f32; fft_size],
            work_im: vec![0.0_f32; fft_size],
            mag_a: vec![0.0_f32; bins],
            mag_b: vec![0.0_f32; bins],
            mag: vec![0.0_f32; bins],
        }
    }
}

/// Compute one frame of visualizer spectral features using a reusable `VizScratch` (zero heap allocs).
///
/// Pairs stereo channels (`L`, `R`) into a single 2-for-1 complex FFT!
#[allow(clippy::too_many_arguments)]
#[must_use]
pub fn compute_viz_spectral_features_with_scratch(
    scratch: &mut VizScratch,
    samples: &[f32],
    channels: usize,
    window: &[f32],
    bins: &[u32],
    repeated: &[u8],
    centers: &[f32],
    freq: &[f32],
    band_edges: &[f32; 6],
    pitch_notes: &[i8],
    note_hues: &[f32; 12],
) -> VizSpectralResult {
    let n = scratch.plan.size();
    let n_bins = scratch.plan.bins();
    scratch.mag_sq_acc.fill(0.0);

    let eff_channels = channels.max(1);
    let mut ch = 0_usize;
    while ch + 1 < eff_channels {
        for (i, &w) in window.iter().enumerate().take(n) {
            let base = i * eff_channels;
            let sa = samples[base + ch];
            let sb = samples[base + ch + 1];
            scratch.frame_a[i] = if sa.is_finite() { sa } else { 0.0 } * w;
            scratch.frame_b[i] = if sb.is_finite() { sb } else { 0.0 } * w;
        }
        scratch.plan.rfft_pair_magnitude_with_scratch(
            &scratch.frame_a,
            &scratch.frame_b,
            &mut scratch.mag_a,
            &mut scratch.mag_b,
            &mut scratch.work_re,
            &mut scratch.work_im,
        );
        for k in 0..n_bins {
            let ma = scratch.mag_a[k];
            let mb = scratch.mag_b[k];
            scratch.mag_sq_acc[k] += ma * ma + mb * mb;
        }
        ch += 2;
    }
    if ch < eff_channels {
        for i in 0..n {
            let s = samples[i * eff_channels + ch];
            scratch.frame_a[i] = if s.is_finite() { s } else { 0.0 } * window[i];
        }
        scratch.plan.rfft_magnitude_with_scratch(
            &scratch.frame_a,
            &mut scratch.mag_a,
            &mut scratch.work_re,
            &mut scratch.work_im,
        );
        for k in 0..n_bins {
            let m = scratch.mag_a[k];
            scratch.mag_sq_acc[k] += m * m;
        }
    }

    let inv_ch = 1.0_f32 / (eff_channels as f32);
    let inv_scale = 1.0_f32 / ((n as f32) * 0.25_f32);
    let mag = &mut scratch.mag;
    mag[0] = 0.0;
    for (out_m, &acc) in mag[1..n_bins].iter_mut().zip(scratch.mag_sq_acc[1..n_bins].iter()) {
        *out_m = (acc * inv_ch).sqrt() * inv_scale;
    }

    // 48-bin log-spaced peak reduction + linear interpolation for repeated bin indices
    let mut peak = [0.0_f32; VIZ_SPECTRUM_BINS];
    let bin_end = (bins[VIZ_SPECTRUM_BINS] as usize + 1).min(n_bins);
    let df = if n_bins > 1 { freq[1] - freq[0] } else { 1.0 };
    for i in 0..VIZ_SPECTRUM_BINS {
        if repeated[i] != 0 {
            let cf = centers[i];
            let pos = if df > 0.0 {
                (cf / df).clamp(0.0, (n_bins - 1) as f32)
            } else {
                0.0
            };
            let lo = pos.floor() as usize;
            let hi = (lo + 1).min(n_bins - 1);
            let frac = pos - (lo as f32);
            peak[i] = mag[lo] * (1.0 - frac) + mag[hi] * frac;
        } else {
            let start = (bins[i] as usize).min(bin_end.saturating_sub(1));
            let next_start = if i + 1 < VIZ_SPECTRUM_BINS {
                bins[i + 1] as usize
            } else {
                bin_end
            };
            let end = next_start.max(start + 1).min(bin_end);
            let mut m = 0.0_f32;
            for &v in &mag[start..end] {
                if v > m {
                    m = v;
                }
            }
            peak[i] = m;
        }
    }

    // Single pass over FFT bins for 5-band L2 norms, centroid, low_norm, and 12-bin pitch chroma
    let mut band_sq = [0.0_f64; 5];
    let mut total_mag = 0.0_f64;
    let mut weighted_freq = 0.0_f64;
    let mut pitch_f64 = [0.0_f64; 12];

    for k in 1..n_bins {
        let m = f64::from(mag[k]);
        let f = freq[k];
        total_mag += m;
        weighted_freq += m * f64::from(f);
        let m2 = m * m;
        if f >= band_edges[0] && f < band_edges[5] {
            for b in 0..5 {
                if f >= band_edges[b] && f < band_edges[b + 1] {
                    band_sq[b] += m2;
                    break;
                }
            }
        }
        let note = pitch_notes[k];
        if (0..12).contains(&note) {
            pitch_f64[note as usize] += m2;
        }
    }

    let bands = [
        band_sq[0].sqrt() as f32,
        band_sq[1].sqrt() as f32,
        band_sq[2].sqrt() as f32,
        band_sq[3].sqrt() as f32,
        band_sq[4].sqrt() as f32,
    ];
    let low_norm = (band_sq[0] + band_sq[1]).sqrt() as f32;
    let centroid = ((((weighted_freq / (total_mag + 1e-9)) / 180.0).ln_1p()) / 3.5).clamp(0.0, 1.0) as f32;

    let mut pitch = [0.0_f32; 12];
    let mut weight = 1e-9_f64;
    let mut max_pitch = 0.0_f64;
    let mut hue_dot = 0.0_f64;
    for i in 0..12 {
        let p = pitch_f64[i];
        pitch[i] = p as f32;
        weight += p;
        if p > max_pitch {
            max_pitch = p;
        }
        hue_dot += p * f64::from(note_hues[i]);
    }
    let chroma = ((hue_dot / weight) * 0.5 + 0.5) as f32;
    let tonality = (((max_pitch / weight) - 0.12) * 1.4).clamp(0.0, 1.0) as f32;

    let peak_sum: f64 = peak.iter().map(|&v| f64::from(v)).sum::<f64>() + 1e-9;
    let mut entropy = 0.0_f64;
    for &v in &peak {
        let p = f64::from(v) / peak_sum;
        entropy -= p * (p + 1e-9).ln();
    }
    let complexity = (entropy / (VIZ_SPECTRUM_BINS as f64).ln()) as f32;

    VizSpectralResult {
        peak,
        bands,
        low_norm,
        centroid,
        pitch,
        chroma,
        tonality,
        complexity,
    }
}

/// Convenience wrapper allocating temporary scratch for single-frame calls and tests.
#[allow(clippy::too_many_arguments)]
#[must_use]
pub fn compute_viz_spectral_features(
    plan: &FftPlan,
    samples: &[f32],
    channels: usize,
    window: &[f32],
    bins: &[u32],
    repeated: &[u8],
    centers: &[f32],
    freq: &[f32],
    band_edges: &[f32; 6],
    pitch_notes: &[i8],
    note_hues: &[f32; 12],
) -> VizSpectralResult {
    let mut scratch = VizScratch::new(plan.size());
    compute_viz_spectral_features_with_scratch(
        &mut scratch,
        samples,
        channels,
        window,
        bins,
        repeated,
        centers,
        freq,
        band_edges,
        pitch_notes,
        note_hues,
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::fft::hann_window;
    use std::f32::consts::PI;

    #[test]
    fn viz_kernel_detects_sub_bass_and_tonal_peak() {
        let n = 4096;
        let rate = 48000.0_f32;
        let plan = FftPlan::new(n);
        let win = hann_window(n);
        let n_bins = plan.bins();
        let freq: Vec<f32> = (0..n_bins).map(|k| (k as f32) * rate / (n as f32)).collect();
        let mut bins = vec![0_u32; VIZ_SPECTRUM_BINS + 1];
        let mut centers = vec![0.0_f32; VIZ_SPECTRUM_BINS];
        let mut repeated = vec![0_u8; VIZ_SPECTRUM_BINS];
        let lo = 25.0_f32;
        let hi = 16000.0_f32;
        for i in 0..=VIZ_SPECTRUM_BINS {
            let e = lo * (hi / lo).powf((i as f32) / (VIZ_SPECTRUM_BINS as f32));
            let b = freq.partition_point(|&f| f < e).clamp(1, n_bins - 1);
            bins[i] = b as u32;
            if i < VIZ_SPECTRUM_BINS {
                let e_next = lo * (hi / lo).powf(((i + 1) as f32) / (VIZ_SPECTRUM_BINS as f32));
                centers[i] = (e * e_next).sqrt();
            }
        }
        for i in 0..VIZ_SPECTRUM_BINS {
            if bins[i + 1] <= bins[i] {
                repeated[i] = 1;
            }
        }
        let pitch_notes: Vec<i8> = freq
            .iter()
            .map(|&f| {
                if (65.0..3500.0).contains(&f) {
                    let midi = (69.0 + 12.0 * (f / 440.0).log2()).round() as i32;
                    midi.rem_euclid(12) as i8
                } else {
                    -1
                }
            })
            .collect();
        let mut note_hues = [0.0_f32; 12];
        for (i, h) in note_hues.iter_mut().enumerate() {
            *h = ((i as f32) * 2.0 * PI / 12.0).cos();
        }
        let samples: Vec<f32> = (0..n)
            .map(|i| 0.8 * (2.0 * PI * 440.0 * (i as f32) / rate).sin())
            .collect();
        let res = compute_viz_spectral_features(
            &plan,
            &samples,
            1,
            &win,
            &bins,
            &repeated,
            &centers,
            &freq,
            &[20.0, 60.0, 180.0, 420.0, 2500.0, 16000.0],
            &pitch_notes,
            &note_hues,
        );
        assert!(res.tonality > 0.7, "pure 440 Hz tone must have high tonality: {}", res.tonality);
        assert!(res.bands[3] > res.bands[0] * 10.0, "440 Hz energy belongs in mid band");
    }
}

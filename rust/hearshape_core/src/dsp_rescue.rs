//! Audio rescue DSP kernels: STFT/ISTFT overlap-add, HPSS harmonic isolation, phase-vocoder
//! time-stretching, and exponential dereverberation at 16 kHz.

use std::f64::consts::TAU;
use std::sync::OnceLock;

use crate::fft::{hann_window, FftPlan};
use crate::hpss::hpss_harmonic_gain;

fn rescue_plan() -> &'static FftPlan {
    static PLAN: OnceLock<FftPlan> = OnceLock::new();
    PLAN.get_or_init(|| FftPlan::new(RESCUE_NFFT))
}

fn rescue_hann() -> &'static [f32] {
    static WIN: OnceLock<Vec<f32>> = OnceLock::new();
    WIN.get_or_init(|| hann_window(RESCUE_NFFT))
}

/// Canonical rescue STFT frame size (matching `audio_rescue.N_FFT`).
pub const RESCUE_NFFT: usize = 1024;
/// Canonical rescue STFT hop size (matching `audio_rescue.HOP`).
pub const RESCUE_HOP: usize = 256;
/// One-sided bin count (`N_FFT / 2 + 1`).
pub const RESCUE_BINS: usize = RESCUE_NFFT / 2 + 1;

/// Reflect-pad a 1D slice by `pad` samples on both ends (matching `numpy.pad(..., mode="reflect")`).
fn reflect_pad(samples: &[f32], pad: usize) -> Vec<f32> {
    let n = samples.len();
    let mut out = Vec::with_capacity(n + 2 * pad);
    if n == 0 {
        out.resize(2 * pad, 0.0);
        return out;
    }
    if n == 1 {
        out.resize(1 + 2 * pad, samples[0]);
        return out;
    }
    let period = 2 * (n - 1);
    let reflect_idx = |raw: isize| -> usize {
        let m = raw.rem_euclid(period as isize) as usize;
        if m < n {
            m
        } else {
            period - m
        }
    };
    for i in 0..pad {
        let src = (pad - i) as isize;
        out.push(samples[reflect_idx(src)]);
    }
    out.extend_from_slice(samples);
    for i in 1..=pad {
        let src = (n - 1 + i) as isize;
        out.push(samples[reflect_idx(src)]);
    }
    out
}

/// Forward complex STFT returning flat row-major `(re, im, n_frames)` arrays.
///
/// Pairs consecutive real frames into a single complex FFT (2x fewer FFT calls).
fn stft_1024(samples: &[f32], plan: &FftPlan, win: &[f32]) -> (Vec<f32>, Vec<f32>, usize) {
    let pad = RESCUE_NFFT / 2;
    let padded = reflect_pad(samples, pad);
    let n_frames = if padded.len() >= RESCUE_NFFT {
        (padded.len() - RESCUE_NFFT) / RESCUE_HOP + 1
    } else {
        1
    };
    let mut spec_re = vec![0.0_f32; n_frames * RESCUE_BINS];
    let mut spec_im = vec![0.0_f32; n_frames * RESCUE_BINS];
    let mut frame_a = vec![0.0_f32; RESCUE_NFFT];
    let mut frame_b = vec![0.0_f32; RESCUE_NFFT];
    let mut work_re = vec![0.0_f32; RESCUE_NFFT];
    let mut work_im = vec![0.0_f32; RESCUE_NFFT];

    let mut f_idx = 0_usize;
    while f_idx + 1 < n_frames {
        let start_a = f_idx * RESCUE_HOP;
        let start_b = (f_idx + 1) * RESCUE_HOP;
        for i in 0..RESCUE_NFFT {
            let sa = padded.get(start_a + i).copied().unwrap_or(0.0);
            let sb = padded.get(start_b + i).copied().unwrap_or(0.0);
            let w = win[i];
            frame_a[i] = if sa.is_finite() { sa } else { 0.0 } * w;
            frame_b[i] = if sb.is_finite() { sb } else { 0.0 } * w;
        }
        let row_a = f_idx * RESCUE_BINS;
        let row_b = (f_idx + 1) * RESCUE_BINS;
        let (re_a_part, re_rest) = spec_re[row_a..].split_at_mut(RESCUE_BINS);
        let (im_a_part, im_rest) = spec_im[row_a..].split_at_mut(RESCUE_BINS);
        let _ = row_b;
        plan.rfft_pair_complex_with_scratch(
            &frame_a,
            &frame_b,
            re_a_part,
            im_a_part,
            &mut re_rest[..RESCUE_BINS],
            &mut im_rest[..RESCUE_BINS],
            &mut work_re,
            &mut work_im,
        );
        f_idx += 2;
    }
    if f_idx < n_frames {
        let start = f_idx * RESCUE_HOP;
        for i in 0..RESCUE_NFFT {
            let s = padded.get(start + i).copied().unwrap_or(0.0);
            frame_a[i] = if s.is_finite() { s } else { 0.0 } * win[i];
        }
        let row_s = f_idx * RESCUE_BINS;
        let row_e = row_s + RESCUE_BINS;
        plan.rfft_complex_with_scratch(
            &frame_a,
            &mut spec_re[row_s..row_e],
            &mut spec_im[row_s..row_e],
            &mut work_re,
            &mut work_im,
        );
    }
    (spec_re, spec_im, n_frames)
}

/// COLA-normalized overlap-add inverse STFT matching `audio_rescue._istft`.
///
/// Pairs consecutive frames into a single complex IFFT (2x fewer IFFT calls).
fn istft_1024(
    spec_re: &[f32],
    spec_im: &[f32],
    n_frames: usize,
    out_len: usize,
    plan: &FftPlan,
    win: &[f32],
) -> Vec<f32> {
    if n_frames == 0 || out_len == 0 {
        return Vec::new();
    }
    let pad = RESCUE_NFFT / 2;
    let total = (n_frames - 1) * RESCUE_HOP + RESCUE_NFFT;
    let mut out = vec![0.0_f32; total];
    let mut win_sum = vec![0.0_f32; total];
    let win_sq: Vec<f32> = win.iter().map(|&w| w * w).collect();

    let mut time_a = vec![0.0_f32; RESCUE_NFFT];
    let mut time_b = vec![0.0_f32; RESCUE_NFFT];
    let mut work_re = vec![0.0_f32; RESCUE_NFFT];
    let mut work_im = vec![0.0_f32; RESCUE_NFFT];

    let mut f_idx = 0_usize;
    while f_idx + 1 < n_frames {
        let row_a = f_idx * RESCUE_BINS;
        let row_b = (f_idx + 1) * RESCUE_BINS;
        plan.irfft_pair_real_with_scratch(
            &spec_re[row_a..row_a + RESCUE_BINS],
            &spec_im[row_a..row_a + RESCUE_BINS],
            &spec_re[row_b..row_b + RESCUE_BINS],
            &spec_im[row_b..row_b + RESCUE_BINS],
            &mut time_a,
            &mut time_b,
            &mut work_re,
            &mut work_im,
        );
        let start_a = f_idx * RESCUE_HOP;
        let start_b = (f_idx + 1) * RESCUE_HOP;
        for i in 0..RESCUE_NFFT {
            out[start_a + i] += time_a[i] * win[i];
            win_sum[start_a + i] += win_sq[i];
        }
        for i in 0..RESCUE_NFFT {
            out[start_b + i] += time_b[i] * win[i];
            win_sum[start_b + i] += win_sq[i];
        }
        f_idx += 2;
    }
    if f_idx < n_frames {
        let row_s = f_idx * RESCUE_BINS;
        let row_e = row_s + RESCUE_BINS;
        plan.irfft_real_with_scratch(
            &spec_re[row_s..row_e],
            &spec_im[row_s..row_e],
            &mut time_a,
            &mut work_re,
            &mut work_im,
        );
        let start = f_idx * RESCUE_HOP;
        for i in 0..RESCUE_NFFT {
            out[start + i] += time_a[i] * win[i];
            win_sum[start + i] += win_sq[i];
        }
    }

    for (val, &ws) in out.iter_mut().zip(win_sum.iter()) {
        if ws > 1e-6 {
            *val /= ws;
        }
    }

    if total >= pad + out_len {
        out[pad..pad + out_len].to_vec()
    } else {
        out[..out_len.min(total)].to_vec()
    }
}

/// Isolate sustained musical harmonics via fused STFT + Safe-Rust HPSS + COLA ISTFT.
///
/// Mirrors `audio_rescue.isolate_music_harmonics` on 16 kHz mono audio.
#[must_use]
pub fn isolate_music_harmonics_16k(
    samples: &[f32],
    time_kernel: usize,
    freq_kernel: usize,
) -> Vec<f32> {
    if samples.len() < RESCUE_NFFT * 2 {
        return samples.to_vec();
    }
    let plan = rescue_plan();
    let win = rescue_hann();
    let (mut spec_re, mut spec_im, n_frames) = stft_1024(samples, plan, win);
    if n_frames < time_kernel || RESCUE_BINS < freq_kernel {
        return samples.to_vec();
    }

    let mut mag = Vec::with_capacity(n_frames * RESCUE_BINS);
    for (&r, &im) in spec_re.iter().zip(spec_im.iter()) {
        mag.push((r * r + im * im).sqrt());
    }

    let gain = hpss_harmonic_gain(&mag, n_frames, RESCUE_BINS, time_kernel, freq_kernel, 0.15);
    for ((r, im), &g) in spec_re.iter_mut().zip(spec_im.iter_mut()).zip(gain.iter()) {
        *r *= g;
        *im *= g;
    }
    istft_1024(&spec_re, &spec_im, n_frames, samples.len(), plan, win)
}

/// Suppress late reverberation tails via fused STFT + exponential decay gate + COLA ISTFT.
///
/// Mirrors `audio_rescue.dereverb_audio` on 16 kHz mono audio.
#[must_use]
pub fn dereverb_16k(samples: &[f32], beta: f32, decay: f32, delay_frames: usize) -> Vec<f32> {
    if samples.len() < RESCUE_NFFT * 2 {
        return samples.to_vec();
    }
    let plan = rescue_plan();
    let win = rescue_hann();
    let (mut spec_re, mut spec_im, n_frames) = stft_1024(samples, plan, win);

    let mut mag = Vec::with_capacity(n_frames * RESCUE_BINS);
    for (&r, &im) in spec_re.iter().zip(spec_im.iter()) {
        mag.push((r * r + im * im).sqrt());
    }

    let mut running = vec![0.0_f32; RESCUE_BINS];
    let alpha = 1.0 - decay;
    for t in 0..n_frames {
        let row_s = t * RESCUE_BINS;
        if t >= delay_frames {
            let src_s = (t - delay_frames) * RESCUE_BINS;
            for f in 0..RESCUE_BINS {
                running[f] = decay * running[f] + alpha * mag[src_s + f];
                let m = mag[row_s + f];
                let g = ((m - beta * running[f]) / (m + 1e-12_f32)).max(0.14);
                spec_re[row_s + f] *= g;
                spec_im[row_s + f] *= g;
            }
        }
    }
    istft_1024(&spec_re, &spec_im, n_frames, samples.len(), plan, win)
}

/// STFT phase-vocoder time-stretch without altering pitch (`stretch_ratio > 1.0` -> longer).
///
/// Mirrors `audio_rescue._phase_vocoder_stretch` on 16 kHz mono audio.
#[must_use]
pub fn phase_vocoder_stretch_16k(samples: &[f32], stretch_ratio: f64) -> Vec<f32> {
    if samples.len() < RESCUE_NFFT * 2
        || !stretch_ratio.is_finite()
        || stretch_ratio <= 0.4
        || (stretch_ratio - 1.0).abs() < 1e-3
    {
        return samples.to_vec();
    }
    let plan = rescue_plan();
    let win = rescue_hann();
    let (spec_re, spec_im, n_frames) = stft_1024(samples, plan, win);
    if n_frames < 4 {
        return samples.to_vec();
    }

    let out_frames = (((n_frames as f64) * stretch_ratio).round() as usize).max(4);
    let mut mag = Vec::with_capacity(n_frames * RESCUE_BINS);
    let mut angle = Vec::with_capacity(n_frames * RESCUE_BINS);
    for (&r, &im) in spec_re.iter().zip(spec_im.iter()) {
        mag.push((r * r + im * im).sqrt());
        angle.push(f64::from(im).atan2(f64::from(r)));
    }

    let omega: Vec<f64> = (0..RESCUE_BINS)
        .map(|k| TAU * (RESCUE_HOP as f64) * (k as f64) / (RESCUE_NFFT as f64))
        .collect();
    let mut phase_acc = angle[..RESCUE_BINS].to_vec();

    let mut out_re = vec![0.0_f32; out_frames * RESCUE_BINS];
    let mut out_im = vec![0.0_f32; out_frames * RESCUE_BINS];
    let denom = (out_frames - 1).max(1) as f64;
    let max_t = (n_frames as f64) - 1.001;

    for idx in 0..out_frames {
        let t_pos = (max_t * (idx as f64) / denom).max(0.0);
        let i0 = t_pos.floor() as usize;
        let i1 = (i0 + 1).min(n_frames - 1);
        let frac = (t_pos - (i0 as f64)) as f32;
        let inv_frac = 1.0 - frac;

        let r0 = i0 * RESCUE_BINS;
        let r1 = i1 * RESCUE_BINS;
        let dst = idx * RESCUE_BINS;

        for k in 0..RESCUE_BINS {
            let cur_mag = mag[r0 + k] * inv_frac + mag[r1 + k] * frac;
            if idx > 0 {
                let mut dphi = angle[r1 + k] - angle[r0 + k] - omega[k];
                dphi -= TAU * (dphi / TAU).round();
                phase_acc[k] += omega[k] + dphi;
            }
            let (s, c) = phase_acc[k].sin_cos();
            out_re[dst + k] = cur_mag * (c as f32);
            out_im[dst + k] = cur_mag * (s as f32);
        }
    }

    let out_len = (((samples.len() as f64) * stretch_ratio).round() as usize).max(RESCUE_NFFT);
    istft_1024(&out_re, &out_im, out_frames, out_len, plan, win)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::f32::consts::PI;

    #[test]
    fn stft_istft_cola_roundtrip_is_accurate() {
        let plan = FftPlan::new(RESCUE_NFFT);
        let win = hann_window(RESCUE_NFFT);
        let sig: Vec<f32> = (0..8192)
            .map(|i| 3000.0 * (2.0 * PI * 440.0 * (i as f32) / 16000.0).sin())
            .collect();
        let (re, im, nf) = stft_1024(&sig, &plan, &win);
        let rec = istft_1024(&re, &im, nf, sig.len(), &plan, &win);
        assert_eq!(rec.len(), sig.len());
        let max_err = sig[512..7680]
            .iter()
            .zip(rec[512..7680].iter())
            .map(|(a, b)| (a - b).abs())
            .fold(0.0_f32, f32::max);
        assert!(max_err < 1.0, "COLA max error {max_err}");
    }

    #[test]
    fn phase_vocoder_changes_length_preserving_energy() {
        let sig: Vec<f32> = (0..16000)
            .map(|i| 4000.0 * (2.0 * PI * 330.0 * (i as f32) / 16000.0).sin())
            .collect();
        let stretched = phase_vocoder_stretch_16k(&sig, 1.12);
        assert_eq!(stretched.len(), (16000.0_f64 * 1.12).round() as usize);
        let rms = (stretched.iter().map(|&x| x * x).sum::<f32>() / (stretched.len() as f32)).sqrt();
        assert!(rms > 1500.0, "expected preserved signal energy, got {rms}");
    }

    #[test]
    fn non_finite_and_short_rescue_inputs_remain_finite() {
        let mut dirty = vec![0.0_f32; 4096];
        dirty[100] = f32::NAN;
        dirty[200] = f32::INFINITY;
        let out_h = isolate_music_harmonics_16k(&dirty, 9, 11);
        let out_d = dereverb_16k(&dirty, 0.52, 0.78, 3);
        let out_p = phase_vocoder_stretch_16k(&dirty, 1.10);
        assert!(out_h.iter().all(|v| v.is_finite()));
        assert!(out_d.iter().all(|v| v.is_finite()));
        assert!(out_p.iter().all(|v| v.is_finite()));
    }
}

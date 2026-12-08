//! Reusable iterative radix-2 Cooley-Tukey FFT/IFFT and Hann window utilities.
//!
//! Precomputes bit-reversal indices and stage twiddle tables once per size so hot STFT and
//! real-time visualizer loops perform zero per-frame trigonometric calls or heap allocations.

use std::f32::consts::PI;

/// Reusable plan for power-of-two FFT and inverse FFT transforms.
///
/// # Examples
/// ```
/// use hearshape_core::fft::FftPlan;
///
/// let plan = FftPlan::new(8);
/// let input = [1.0_f32, 0.0, -1.0, 0.0, 1.0, 0.0, -1.0, 0.0];
/// let mut re = vec![0.0_f32; 5];
/// let mut im = vec![0.0_f32; 5];
/// plan.rfft_complex(&input, &mut re, &mut im);
/// assert!((re[2] - 4.0).abs() < 1e-4);
/// ```
#[derive(Debug, Clone)]
pub struct FftPlan {
    size: usize,
    bit_rev: Vec<usize>,
    /// Stage twiddle tables `(cos, sin)` for forward transform (`-2*pi*k/m`).
    twiddle_cos: Vec<f32>,
    twiddle_sin: Vec<f32>,
}

impl FftPlan {
    /// Create a reusable radix-2 FFT plan for `size` (must be a power of two >= 2).
    ///
    /// # Panics
    /// Panics if `size < 2` or `size` is not a power of two.
    #[must_use]
    pub fn new(size: usize) -> Self {
        assert!(size >= 2 && size.is_power_of_two(), "FFT size must be a power of two >= 2");
        let bits = size.trailing_zeros();
        let mut bit_rev = vec![0_usize; size];
        for (i, slot) in bit_rev.iter_mut().enumerate() {
            *slot = i.reverse_bits() >> (usize::BITS - bits);
        }
        // Store half-size twiddle table exp(-i * 2*pi*k / size) for k in 0..size/2.
        let half = size / 2;
        let mut twiddle_cos = Vec::with_capacity(half);
        let mut twiddle_sin = Vec::with_capacity(half);
        let step = -2.0_f64 * std::f64::consts::PI / (size as f64);
        for k in 0..half {
            let angle = step * (k as f64);
            twiddle_cos.push(angle.cos() as f32);
            twiddle_sin.push(angle.sin() as f32);
        }
        Self {
            size,
            bit_rev,
            twiddle_cos,
            twiddle_sin,
        }
    }

    /// Return the transform length `N`.
    #[must_use]
    pub fn size(&self) -> usize {
        self.size
    }

    /// Return the real-FFT bin count `N / 2 + 1`.
    #[must_use]
    pub fn bins(&self) -> usize {
        self.size / 2 + 1
    }

    /// Execute in-place complex FFT (`inverse = false`) or unscaled inverse FFT (`inverse = true`).
    pub fn transform_in_place(&self, re: &mut [f32], im: &mut [f32], inverse: bool) {
        let n = self.size;
        debug_assert_eq!(re.len(), n);
        debug_assert_eq!(im.len(), n);

        // Bit-reversal permutation
        for (i, &j) in self.bit_rev.iter().enumerate().take(n) {
            if i < j {
                re.swap(i, j);
                im.swap(i, j);
            }
        }

        let sin_sign: f32 = if inverse { -1.0 } else { 1.0 };
        let mut half_len = 1_usize;
        while half_len < n {
            let step = half_len << 1;
            let tw_stride = n / step;
            let mut base = 0_usize;
            while base < n {
                for k in 0..half_len {
                    let tw_idx = k * tw_stride;
                    let wr = self.twiddle_cos[tw_idx];
                    let wi = self.twiddle_sin[tw_idx] * sin_sign;

                    let u_idx = base + k;
                    let v_idx = u_idx + half_len;

                    let vr = re[v_idx];
                    let vi = im[v_idx];
                    let tr = wr * vr - wi * vi;
                    let ti = wr * vi + wi * vr;

                    let ur = re[u_idx];
                    let ui = im[u_idx];
                    re[u_idx] = ur + tr;
                    im[u_idx] = ui + ti;
                    re[v_idx] = ur - tr;
                    im[v_idx] = ui - ti;
                }
                base += step;
            }
            half_len = step;
        }

        if inverse {
            let inv_n = 1.0_f32 / (n as f32);
            for (r, i) in re.iter_mut().zip(im.iter_mut()) {
                *r *= inv_n;
                *i *= inv_n;
            }
        }
    }

    /// Compute one-sided complex real-FFT (`bins = size/2 + 1`) using caller scratch buffers.
    pub fn rfft_complex_with_scratch(
        &self,
        input: &[f32],
        out_re: &mut [f32],
        out_im: &mut [f32],
        work_re: &mut [f32],
        work_im: &mut [f32],
    ) {
        let n = self.size;
        let copy_len = input.len().min(n);
        work_re[..copy_len].copy_from_slice(&input[..copy_len]);
        work_re[copy_len..n].fill(0.0);
        work_im[..n].fill(0.0);
        self.transform_in_place(work_re, work_im, false);
        let bins = self.bins();
        out_re[..bins].copy_from_slice(&work_re[..bins]);
        out_im[..bins].copy_from_slice(&work_im[..bins]);
    }

    /// Compute one-sided complex real-FFT (`bins = size/2 + 1`).
    pub fn rfft_complex(&self, input: &[f32], out_re: &mut [f32], out_im: &mut [f32]) {
        let mut work_re = vec![0.0_f32; self.size];
        let mut work_im = vec![0.0_f32; self.size];
        self.rfft_complex_with_scratch(input, out_re, out_im, &mut work_re, &mut work_im);
    }

    /// Compute one-sided magnitude spectrum `|rfft(input)|` using caller scratch buffers.
    pub fn rfft_magnitude_with_scratch(
        &self,
        input: &[f32],
        mag_out: &mut [f32],
        work_re: &mut [f32],
        work_im: &mut [f32],
    ) {
        let n = self.size;
        let copy_len = input.len().min(n);
        work_re[..copy_len].copy_from_slice(&input[..copy_len]);
        work_re[copy_len..n].fill(0.0);
        work_im[..n].fill(0.0);
        self.transform_in_place(work_re, work_im, false);
        let bins = self.bins();
        for k in 0..bins {
            let r = work_re[k];
            let im = work_im[k];
            mag_out[k] = (r * r + im * im).sqrt();
        }
    }

    /// Compute one-sided complex real-FFT for TWO real frames simultaneously in ONE complex FFT!
    ///
    /// Exploits Hermitian symmetry (`Z = x + i*y`): halves FFT cost for STFT and stereo frames.
    #[allow(clippy::too_many_arguments)]
    pub fn rfft_pair_complex_with_scratch(
        &self,
        input_a: &[f32],
        input_b: &[f32],
        out_a_re: &mut [f32],
        out_a_im: &mut [f32],
        out_b_re: &mut [f32],
        out_b_im: &mut [f32],
        work_re: &mut [f32],
        work_im: &mut [f32],
    ) {
        let n = self.size;
        let len_a = input_a.len().min(n);
        let len_b = input_b.len().min(n);
        work_re[..len_a].copy_from_slice(&input_a[..len_a]);
        work_re[len_a..n].fill(0.0);
        work_im[..len_b].copy_from_slice(&input_b[..len_b]);
        work_im[len_b..n].fill(0.0);
        self.transform_in_place(work_re, work_im, false);

        let half = n / 2;
        out_a_re[0] = work_re[0];
        out_a_im[0] = 0.0;
        out_b_re[0] = work_im[0];
        out_b_im[0] = 0.0;

        out_a_re[half] = work_re[half];
        out_a_im[half] = 0.0;
        out_b_re[half] = work_im[half];
        out_b_im[half] = 0.0;

        for k in 1..half {
            let nk = n - k;
            let zr = work_re[k];
            let zi = work_im[k];
            let zmr = work_re[nk];
            let zmi = work_im[nk];
            out_a_re[k] = 0.5 * (zr + zmr);
            out_a_im[k] = 0.5 * (zi - zmi);
            out_b_re[k] = 0.5 * (zi + zmi);
            out_b_im[k] = 0.5 * (zmr - zr);
        }
    }

    /// Compute one-sided magnitude spectra for TWO real frames simultaneously in ONE complex FFT.
    #[allow(clippy::too_many_arguments)]
    pub fn rfft_pair_magnitude_with_scratch(
        &self,
        input_a: &[f32],
        input_b: &[f32],
        mag_a_out: &mut [f32],
        mag_b_out: &mut [f32],
        work_re: &mut [f32],
        work_im: &mut [f32],
    ) {
        let n = self.size;
        let len_a = input_a.len().min(n);
        let len_b = input_b.len().min(n);
        work_re[..len_a].copy_from_slice(&input_a[..len_a]);
        work_re[len_a..n].fill(0.0);
        work_im[..len_b].copy_from_slice(&input_b[..len_b]);
        work_im[len_b..n].fill(0.0);
        self.transform_in_place(work_re, work_im, false);

        let half = n / 2;
        mag_a_out[0] = work_re[0].abs();
        mag_b_out[0] = work_im[0].abs();
        mag_a_out[half] = work_re[half].abs();
        mag_b_out[half] = work_im[half].abs();

        for k in 1..half {
            let nk = n - k;
            let zr = work_re[k];
            let zi = work_im[k];
            let zmr = work_re[nk];
            let zmi = work_im[nk];
            let ar = 0.5 * (zr + zmr);
            let ai = 0.5 * (zi - zmi);
            let br = 0.5 * (zi + zmi);
            let bi = 0.5 * (zmr - zr);
            mag_a_out[k] = (ar * ar + ai * ai).sqrt();
            mag_b_out[k] = (br * br + bi * bi).sqrt();
        }
    }

    /// Compute TWO inverse real-FFTs simultaneously in ONE complex IFFT (`Z = X + i*Y`).
    #[allow(clippy::too_many_arguments)]
    pub fn irfft_pair_real_with_scratch(
        &self,
        in_a_re: &[f32],
        in_a_im: &[f32],
        in_b_re: &[f32],
        in_b_im: &[f32],
        out_a_real: &mut [f32],
        out_b_real: &mut [f32],
        work_re: &mut [f32],
        work_im: &mut [f32],
    ) {
        let n = self.size;
        let half = n / 2;
        work_re[0] = in_a_re[0];
        work_im[0] = in_b_re[0];
        work_re[half] = in_a_re[half];
        work_im[half] = in_b_re[half];
        for k in 1..half {
            // Z[k] = A[k] + i*B[k] = (ar - bi) + i*(ai + br)
            // Z[N-k] = A*[k] + i*B*[k] = (ar + bi) + i*(-ai + br)
            let ar = in_a_re[k];
            let ai = in_a_im[k];
            let br = in_b_re[k];
            let bi = in_b_im[k];
            work_re[k] = ar - bi;
            work_im[k] = ai + br;
            work_re[n - k] = ar + bi;
            work_im[n - k] = br - ai;
        }
        self.transform_in_place(work_re, work_im, true);
        out_a_real[..n].copy_from_slice(&work_re[..n]);
        out_b_real[..n].copy_from_slice(&work_im[..n]);
    }

    /// Compute inverse real-FFT from one-sided Hermitian spectrum (`bins = size/2 + 1`).
    pub fn irfft_real_with_scratch(
        &self,
        in_re: &[f32],
        in_im: &[f32],
        out_real: &mut [f32],
        work_re: &mut [f32],
        work_im: &mut [f32],
    ) {
        let n = self.size;
        let bins = self.bins();
        work_re[..bins].copy_from_slice(&in_re[..bins]);
        work_im[..bins].copy_from_slice(&in_im[..bins]);
        // Conjugate-symmetric mirror for k in 1..n/2
        for k in 1..(n / 2) {
            work_re[n - k] = in_re[k];
            work_im[n - k] = -in_im[k];
        }
        self.transform_in_place(work_re, work_im, true);
        out_real[..n].copy_from_slice(&work_re[..n]);
    }
}

/// Generate a symmetric Hann window matching `numpy.hanning(size)` exactly.
#[must_use]
pub fn hann_window(size: usize) -> Vec<f32> {
    if size <= 1 {
        return vec![1.0_f32; size];
    }
    let denom = (size - 1) as f32;
    (0..size)
        .map(|i| 0.5 - 0.5 * (2.0 * PI * (i as f32) / denom).cos())
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn roundtrip_rfft_irfft_matches_input() {
        let n = 1024;
        let plan = FftPlan::new(n);
        let x: Vec<f32> = (0..n)
            .map(|i| {
                let t = (i as f32) / (n as f32);
                (2.0 * PI * 7.0 * t).sin() + 0.5 * (2.0 * PI * 23.0 * t).cos()
            })
            .collect();
        let mut re = vec![0.0_f32; plan.bins()];
        let mut im = vec![0.0_f32; plan.bins()];
        plan.rfft_complex(&x, &mut re, &mut im);

        let mut recovered = vec![0.0_f32; n];
        let mut wre = vec![0.0_f32; n];
        let mut wim = vec![0.0_f32; n];
        plan.irfft_real_with_scratch(&re, &im, &mut recovered, &mut wre, &mut wim);

        let max_err = x
            .iter()
            .zip(recovered.iter())
            .map(|(a, b)| (a - b).abs())
            .fold(0.0_f32, f32::max);
        assert!(max_err < 1e-4, "max roundtrip error {max_err}");
    }

    #[test]
    fn hann_window_endpoints_zero_center_one() {
        let w = hann_window(1024);
        assert!(w[0].abs() < 1e-6);
        assert!(w[1023].abs() < 1e-6);
        assert!((w[512] - 1.0).abs() < 1e-3);
    }
}

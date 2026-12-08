//! Thin, audited C-ABI FFI bridge exposing `hearshape_core` to Python `ctypes`.
//!
//! Every exported function validates pointers and lengths, wraps execution in `catch_unwind`
//! so Rust panics never unwind across the C ABI boundary, and writes outputs into caller-owned
//! buffers to avoid cross-allocator ownership hazards.

use std::cell::RefCell;
use std::collections::HashMap;
use std::panic::catch_unwind;
use std::slice;

use hearshape_core::dsp_rescue::{
    dereverb_16k, isolate_music_harmonics_16k, phase_vocoder_stretch_16k,
};
use hearshape_core::fingerprint::{extract_fingerprints, waveform_peaks};
use hearshape_core::hpss::hpss_harmonic_gain;
use hearshape_core::melody::{score_chroma_pair, DEFAULT_TEMPO_SCALES};
use hearshape_core::viz_dsp::{
    compute_viz_spectral_features_with_scratch, VizScratch, VIZ_SPECTRUM_BINS,
};

const ABI_VERSION: u32 = 1;
/// Upper bound for any buffer length taken from the caller: far above what the app ever sends.
const MAX_ELEMENTS: usize = 1 << 27;

thread_local! {
    static VIZ_SCRATCHES: RefCell<HashMap<usize, VizScratch>> = RefCell::new(HashMap::new());
}

/// ABI version check so Python immediately detects stale binaries.
#[no_mangle]
pub extern "C" fn hearshape_abi_version() -> u32 {
    ABI_VERSION
}

/// Output structure for `hearshape_score_chroma_pair`.
#[repr(C)]
pub struct CMelodyScore {
    pub score: f64,
    pub aligned_sim: f64,
    pub contrast: f64,
    pub transposition: i32,
    pub _pad: i32,
    pub tempo_ratio: f64,
}

/// Score a `(tq, 12)` query chroma against a `(tr, 12)` reference chroma.
///
/// Returns `0` on success, negative error code on invalid arguments or panic.
///
/// # Safety
/// Caller must provide valid non-null pointers to at least `tq * 12` floats for `query_ptr`,
/// `tr * 12` floats for `ref_ptr`, `n_scales` floats for `scales_ptr` (when non-null),
/// and a writable `CMelodyScore` at `out_ptr`.
#[no_mangle]
pub unsafe extern "C" fn hearshape_score_chroma_pair(
    query_ptr: *const f32,
    tq: usize,
    ref_ptr: *const f32,
    tr: usize,
    scales_ptr: *const f32,
    n_scales: usize,
    out_ptr: *mut CMelodyScore,
) -> i32 {
    if query_ptr.is_null() || ref_ptr.is_null() || out_ptr.is_null() {
        return -1;
    }
    let res = catch_unwind(|| {
        let q_len = tq.checked_mul(12).filter(|&n| n <= MAX_ELEMENTS).ok_or(-2)?;
        let r_len = tr.checked_mul(12).filter(|&n| n <= MAX_ELEMENTS).ok_or(-2)?;
        if n_scales > 64 {
            return Err(-2);
        }
        let q_slice = unsafe { slice::from_raw_parts(query_ptr, q_len) };
        let r_slice = unsafe { slice::from_raw_parts(ref_ptr, r_len) };
        let scales: &[f32] = if scales_ptr.is_null() || n_scales == 0 {
            &DEFAULT_TEMPO_SCALES
        } else {
            unsafe { slice::from_raw_parts(scales_ptr, n_scales) }
        };
        let scored = score_chroma_pair(q_slice, tq, r_slice, tr, scales);
        unsafe {
            *out_ptr = CMelodyScore {
                score: scored.score,
                aligned_sim: scored.aligned_sim,
                contrast: scored.contrast,
                transposition: scored.transposition,
                _pad: 0,
                tempo_ratio: scored.tempo_ratio,
            };
        }
        Ok::<(), i32>(())
    });
    match res {
        Ok(Ok(())) => 0,
        Ok(Err(code)) => code,
        Err(_) => -99,
    }
}

/// Compute HPSS harmonic gain mask for `(n_frames, n_bins)` row-major magnitude spectrogram.
///
/// # Safety
/// Caller must provide valid pointers to `n_frames * n_bins` readable floats at `mag_ptr`
/// and `n_frames * n_bins` writable floats at `out_ptr`.
#[no_mangle]
pub unsafe extern "C" fn hearshape_hpss_harmonic_gain(
    mag_ptr: *const f32,
    n_frames: usize,
    n_bins: usize,
    time_kernel: usize,
    freq_kernel: usize,
    floor_blend: f32,
    out_ptr: *mut f32,
) -> i32 {
    if mag_ptr.is_null() || out_ptr.is_null() {
        return -1;
    }
    let res = catch_unwind(|| {
        let total = n_frames
            .checked_mul(n_bins)
            .filter(|&n| n <= MAX_ELEMENTS)
            .ok_or(-2)?;
        let mag = unsafe { slice::from_raw_parts(mag_ptr, total) };
        let gain = hpss_harmonic_gain(mag, n_frames, n_bins, time_kernel, freq_kernel, floor_blend);
        if gain.len() != total {
            return Err(-3);
        }
        let out = unsafe { slice::from_raw_parts_mut(out_ptr, total) };
        out.copy_from_slice(&gain);
        Ok::<(), i32>(())
    });
    match res {
        Ok(Ok(())) => 0,
        Ok(Err(code)) => code,
        Err(_) => -99,
    }
}

/// Extract spectral landmarks into caller-provided `packed_out` and `frame_out` arrays.
///
/// Writes total landmark count into `*written_out`. If `capacity < count`, returns `-4`
/// while writing the required count into `*written_out` so the caller can resize and retry.
///
/// # Safety
/// Caller must provide valid pointers to `n_samples` floats at `samples_ptr`, a writable
/// `usize` at `written_out`, and (when non-null) `capacity` writable `u32` slots at
/// `packed_out` and `frame_out`.
#[no_mangle]
pub unsafe extern "C" fn hearshape_extract_fingerprints(
    samples_ptr: *const f32,
    n_samples: usize,
    rate: usize,
    packed_out: *mut u32,
    frame_out: *mut u32,
    capacity: usize,
    written_out: *mut usize,
) -> i32 {
    if samples_ptr.is_null() || written_out.is_null() {
        return -1;
    }
    if n_samples > MAX_ELEMENTS {
        return -2;
    }
    let res = catch_unwind(|| {
        let samples = unsafe { slice::from_raw_parts(samples_ptr, n_samples) };
        let lms = extract_fingerprints(samples, rate);
        let count = lms.len();
        unsafe {
            *written_out = count;
        }
        if count == 0 {
            return Ok::<(), i32>(());
        }
        if packed_out.is_null() || frame_out.is_null() || capacity < count {
            return Err(-4);
        }
        let p_dst = unsafe { slice::from_raw_parts_mut(packed_out, count) };
        let f_dst = unsafe { slice::from_raw_parts_mut(frame_out, count) };
        for (i, lm) in lms.iter().enumerate() {
            p_dst[i] = lm.packed;
            f_dst[i] = lm.frame;
        }
        Ok(())
    });
    match res {
        Ok(Ok(())) => 0,
        Ok(Err(code)) => code,
        Err(_) => -99,
    }
}

/// Isolate sustained musical harmonics at 16 kHz into caller-owned buffer of length `n_samples`.
///
/// # Safety
/// Caller must provide valid pointers to `n_samples` readable floats at `samples_ptr`
/// and `n_samples` writable floats at `out_ptr`.
#[no_mangle]
pub unsafe extern "C" fn hearshape_isolate_harmonics_16k(
    samples_ptr: *const f32,
    n_samples: usize,
    time_kernel: usize,
    freq_kernel: usize,
    out_ptr: *mut f32,
) -> i32 {
    if samples_ptr.is_null() || out_ptr.is_null() || n_samples == 0 {
        return -1;
    }
    let res = catch_unwind(|| {
        let samples = unsafe { slice::from_raw_parts(samples_ptr, n_samples) };
        let cleaned = isolate_music_harmonics_16k(samples, time_kernel, freq_kernel);
        let out = unsafe { slice::from_raw_parts_mut(out_ptr, n_samples) };
        let copy_n = cleaned.len().min(n_samples);
        out[..copy_n].copy_from_slice(&cleaned[..copy_n]);
        if copy_n < n_samples {
            out[copy_n..].fill(0.0);
        }
        Ok::<(), i32>(())
    });
    match res {
        Ok(Ok(())) => 0,
        Ok(Err(code)) => code,
        Err(_) => -99,
    }
}

/// Dereverb 16 kHz mono audio into caller-owned buffer of length `n_samples`.
///
/// # Safety
/// Caller must provide valid pointers to `n_samples` readable floats at `samples_ptr`
/// and `n_samples` writable floats at `out_ptr`.
#[no_mangle]
pub unsafe extern "C" fn hearshape_dereverb_16k(
    samples_ptr: *const f32,
    n_samples: usize,
    beta: f32,
    decay: f32,
    delay_frames: usize,
    out_ptr: *mut f32,
) -> i32 {
    if samples_ptr.is_null() || out_ptr.is_null() || n_samples == 0 {
        return -1;
    }
    let res = catch_unwind(|| {
        let samples = unsafe { slice::from_raw_parts(samples_ptr, n_samples) };
        let cleaned = dereverb_16k(samples, beta, decay, delay_frames);
        let out = unsafe { slice::from_raw_parts_mut(out_ptr, n_samples) };
        let copy_n = cleaned.len().min(n_samples);
        out[..copy_n].copy_from_slice(&cleaned[..copy_n]);
        if copy_n < n_samples {
            out[copy_n..].fill(0.0);
        }
        Ok::<(), i32>(())
    });
    match res {
        Ok(Ok(())) => 0,
        Ok(Err(code)) => code,
        Err(_) => -99,
    }
}

/// Phase-vocoder time-stretch 16 kHz mono audio into caller-owned buffer (`out_capacity`).
///
/// # Safety
/// Caller must provide valid pointers to `n_samples` readable floats at `samples_ptr`,
/// `out_capacity` writable floats at `out_ptr`, and a writable `usize` at `written_out`.
#[no_mangle]
pub unsafe extern "C" fn hearshape_phase_vocoder_stretch_16k(
    samples_ptr: *const f32,
    n_samples: usize,
    stretch_ratio: f64,
    out_ptr: *mut f32,
    out_capacity: usize,
    written_out: *mut usize,
) -> i32 {
    if samples_ptr.is_null() || out_ptr.is_null() || written_out.is_null() || n_samples == 0 {
        return -1;
    }
    if n_samples > MAX_ELEMENTS || out_capacity > MAX_ELEMENTS {
        return -2;
    }
    let res = catch_unwind(|| {
        let samples = unsafe { slice::from_raw_parts(samples_ptr, n_samples) };
        let stretched = phase_vocoder_stretch_16k(samples, stretch_ratio);
        let len = stretched.len();
        unsafe {
            *written_out = len;
        }
        if out_capacity < len {
            return Err(-4);
        }
        let out = unsafe { slice::from_raw_parts_mut(out_ptr, len) };
        out.copy_from_slice(&stretched);
        Ok::<(), i32>(())
    });
    match res {
        Ok(Ok(())) => 0,
        Ok(Err(code)) => code,
        Err(_) => -99,
    }
}

/// Compute normalized waveform peak bars in `[0, 1]`.
///
/// # Safety
/// Caller must provide valid pointers to `n_samples` readable floats at `samples_ptr`,
/// `num_bars` writable floats at `out_ptr`, and a writable `usize` at `written_out`.
#[no_mangle]
pub unsafe extern "C" fn hearshape_waveform_peaks(
    samples_ptr: *const f32,
    n_samples: usize,
    num_bars: usize,
    out_ptr: *mut f32,
    written_out: *mut usize,
) -> i32 {
    if samples_ptr.is_null() || out_ptr.is_null() || written_out.is_null() {
        return -1;
    }
    let res = catch_unwind(|| {
        let samples = unsafe { slice::from_raw_parts(samples_ptr, n_samples) };
        let peaks = waveform_peaks(samples, num_bars);
        let len = peaks.len();
        unsafe {
            *written_out = len;
        }
        if len > 0 {
            let out = unsafe { slice::from_raw_parts_mut(out_ptr, len) };
            out.copy_from_slice(&peaks);
        }
        Ok::<(), i32>(())
    });
    match res {
        Ok(Ok(())) => 0,
        Ok(Err(code)) => code,
        Err(_) => -99,
    }
}

/// Flat C output struct for `hearshape_viz_frame_fft`.
#[repr(C)]
pub struct CVizSpectralResult {
    pub peak: [f32; VIZ_SPECTRUM_BINS],
    pub bands: [f32; 5],
    pub pitch: [f32; 12],
    pub low_norm: f32,
    pub centroid: f32,
    pub chroma: f32,
    pub tonality: f32,
    pub complexity: f32,
}

/// Compute one real-time visualizer frame's FFT + 48-bin spectrum + bands + chroma + complexity.
///
/// # Safety
/// Caller must provide valid pointers with lengths matching `fft_size`, `channels`,
/// `fft_size / 2 + 1`, and `VIZ_SPECTRUM_BINS` (48) as documented on
/// `hearshape_core::viz_dsp::compute_viz_spectral_features`.
#[allow(clippy::too_many_arguments)]
#[no_mangle]
pub unsafe extern "C" fn hearshape_viz_frame_fft(
    samples_ptr: *const f32,
    fft_size: usize,
    channels: usize,
    window_ptr: *const f32,
    bins_ptr: *const u32,
    repeated_ptr: *const u8,
    centers_ptr: *const f32,
    freq_ptr: *const f32,
    band_edges_ptr: *const f32,
    pitch_notes_ptr: *const i8,
    note_hues_ptr: *const f32,
    out_ptr: *mut CVizSpectralResult,
) -> i32 {
    if samples_ptr.is_null()
        || window_ptr.is_null()
        || bins_ptr.is_null()
        || repeated_ptr.is_null()
        || centers_ptr.is_null()
        || freq_ptr.is_null()
        || band_edges_ptr.is_null()
        || pitch_notes_ptr.is_null()
        || note_hues_ptr.is_null()
        || out_ptr.is_null()
        || fft_size < 16
        || !fft_size.is_power_of_two()
        || channels == 0
    {
        return -1;
    }
    let res = catch_unwind(|| {
        let total_samples = fft_size.checked_mul(channels).ok_or(-2)?;
        let n_bins = fft_size / 2 + 1;
        let samples = unsafe { slice::from_raw_parts(samples_ptr, total_samples) };
        let window = unsafe { slice::from_raw_parts(window_ptr, fft_size) };
        let bins = unsafe { slice::from_raw_parts(bins_ptr, VIZ_SPECTRUM_BINS + 1) };
        let repeated = unsafe { slice::from_raw_parts(repeated_ptr, VIZ_SPECTRUM_BINS) };
        let centers = unsafe { slice::from_raw_parts(centers_ptr, VIZ_SPECTRUM_BINS) };
        let freq = unsafe { slice::from_raw_parts(freq_ptr, n_bins) };
        let edges_slice = unsafe { slice::from_raw_parts(band_edges_ptr, 6) };
        let pitch_notes = unsafe { slice::from_raw_parts(pitch_notes_ptr, n_bins) };
        let hues_slice = unsafe { slice::from_raw_parts(note_hues_ptr, 12) };

        let mut band_edges = [0.0_f32; 6];
        band_edges.copy_from_slice(edges_slice);
        let mut note_hues = [0.0_f32; 12];
        note_hues.copy_from_slice(hues_slice);

        let r = VIZ_SCRATCHES.with(|cell| {
            let mut map = cell.borrow_mut();
            let scratch = map.entry(fft_size).or_insert_with(|| VizScratch::new(fft_size));
            compute_viz_spectral_features_with_scratch(
                scratch,
                samples,
                channels,
                window,
                bins,
                repeated,
                centers,
                freq,
                &band_edges,
                pitch_notes,
                &note_hues,
            )
        });

        unsafe {
            *out_ptr = CVizSpectralResult {
                peak: r.peak,
                bands: r.bands,
                pitch: r.pitch,
                low_norm: r.low_norm,
                centroid: r.centroid,
                chroma: r.chroma,
                tonality: r.tonality,
                complexity: r.complexity,
            };
        }
        Ok::<(), i32>(())
    });
    match res {
        Ok(Ok(())) => 0,
        Ok(Err(code)) => code,
        Err(_) => -99,
    }
}

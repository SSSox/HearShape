//! Zero-dependency Safe Rust DSP, melody matching, HPSS, fingerprinting, and real-time audio kernels.
//!
//! Every module in this crate enforces `#![forbid(unsafe_code)]`, operates on flat contiguous
//! slices to maximize cache locality and LLVM auto-vectorization, and preserves numerical parity
//! with the reference Python implementations.

#![forbid(unsafe_code)]
#![warn(missing_docs)]

pub mod dsp_rescue;
pub mod fft;
pub mod fingerprint;
pub mod hpss;
pub mod melody;
pub mod viz_dsp;

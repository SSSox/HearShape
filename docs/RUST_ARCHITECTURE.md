# HearShape Native Rust DSP Architecture & Migration Review

Evidence-backed review of HearShape's CPU bottlenecks, the Safe Rust DSP acceleration layer (`rust/hearshape_core` + `rust/hearshape_ffi`), and the Python codebase refactoring.

---

## 1. Migration Review: What Moved to Rust vs. What Stayed in Python

A `cProfile` run across HearShape's realistic workload (audio scene analysis, cover/melody matching, audio rescue DSP, spectral landmark fingerprinting, and 30 Hz stereo visualizer frames — 4,653 ms total, 4,162,219 Python calls) isolated the exact compute-bound hotspots:

| Component / Module | Baseline Share | Decision | Rationale |
|---|---:|---|---|
| `melody_matcher.score_chroma_pair` & `_banded_subsequence_score` | **79.8%** (3,715 ms) | **Ported to Rust** (`hearshape_core::melody`) | 9 tempo scales × 12 shifts × diagonal screening + banded DTW loop; 305k `np.full` allocs and 128k `np.diagonal` calls eliminated via flat matrices and stack-allocated 11-wide DTW rows. |
| `audio_rescue.isolate_music_harmonics`, `dereverb_audio`, `_phase_vocoder_stretch` | **5.5%** (257 ms) | **Ported to Rust** (`hearshape_core::dsp_rescue`, `hpss`) | Repeated STFT/ISTFT + 2D median filters (`np.partition` over multi-MB sliding views) replaced by cached 2-for-1 real FFT/IFFT and branchless `min`/`max` median networks with scoped multi-threading for large spectrograms. |
| `viz_audio.VisualAudioAnalyzer.read` (30 Hz loop) | **3.9%** (180 ms) | **Ported to Rust** (`hearshape_core::viz_dsp`) | Runs continuously 30×/sec during playback. Stereo channels paired into a single 2-for-1 FFT using thread-local zero-allocation `VizScratch`, fused with 48-bin log spectrum reduction, 5-band L2 norms, centroid, pitch chroma, and spectral entropy. |
| `local_catalog.fingerprints` | **3.2%** (149 ms) | **Ported to Rust** (`hearshape_core::fingerprint`) | Paired-frame STFT peak-pair landmark extraction returning packed `u32` landmarks (`(band << 20) | (before << 10) | after`). |
| `melody_matcher.extract_chroma_sequence` (HPSS mask) | **3.1%** (145 ms) | **Ported to Rust** (`hearshape_core::hpss`) | Offloads the 7×9 spectrogram HPSS sliding median mask into the branchless Rust kernel. |
| `/api/melody/waveform` peak bars | < 1% | **Ported to Rust** (`hearshape_core::fingerprint::waveform_peaks`) | Single-pass normalized peak downsampling over the 30-second rolling buffer without `np.array_split` temporaries. |
| `app.py`, `visual_routes.py`, `melody_routes.py`, `session_store.py` | I/O-bound | **Kept in Python (Refactored)** | FastAPI HTTP/WebSocket routing, JSON serialization, and asyncio orchestration; refactored from a 6,736-line monolith into focused modules + standalone `static/index.html`, `app.css`, `app.js`. |
| `recognition.py`, `shazam_client.py`, `cloud_engines.py`, `whisper_worker.py`, `online_melody.py`, `enrichment.py` | Network I/O | **Kept in Python (Refactored)** | Async HTTP clients (`aiohttp`), Shazam anti-429 governor, AudD/ACRCloud/LRCLIB/Deezer/iTunes APIs; decomposed into focused modules. |
| `capture.py`, `audio_origin.py`, `media_session.py`, `media_decoder.py`, `widget_host.py`, `desktop_window.py` | Win32 / COM / WASAPI | **Kept in Python** | Direct Windows COM/WASAPI/SMTC/Media Foundation/WebView2 bindings — already native OS calls, zero benefit from duplicating COM wrappers in Rust. |
| `audio_classifier.py` (YAMNet ONNX) | Native C++ runtime | **Kept in Python** | Neural inference already runs in native `onnxruntime`. |

---

## 2. Crate & FFI Architecture

```
HearShape/
├── native/
│   └── hearshape_native.dll         # Stripped release build (~258 KB, LTO fat, 0 external deps)
├── native_dsp.py                   # Reversible ctypes bridge + ABI version check + env disable switches
└── rust/
    ├── Cargo.toml                  # Workspace (opt-level=3, lto="fat", codegen-units=1, strip="symbols")
    ├── build_native.ps1            # Auto-discovers MSVC/Windows SDK, runs tests, clippy, portable x86-64 build
    ├── launcher/                   # Native HearShape.exe launcher (Windows 10/11, zero external deps)
    ├── installer/                  # Native HearShape-Setup.exe installer embedding clean release ZIP
    ├── hearshape_core/              # #![forbid(unsafe_code)] — 100% Safe Rust, 0 third-party crates
    │   └── src/
    │       ├── lib.rs              # Crate root (#![forbid(unsafe_code)], #![warn(missing_docs)])
    │       ├── fft.rs              # Reusable radix-2 Cooley-Tukey FftPlan + 2-for-1 real FFT/IFFT
    │       ├── hpss.rs             # Branchless min/max median networks + scoped multi-threaded HPSS
    │       ├── melody.rs           # Transposition/tempo-invariant chroma alignment & stack-row DTW
    │       ├── fingerprint.rs      # 4-band spectral landmark extractor + waveform peak bars
    │       ├── dsp_rescue.rs       # 16 kHz STFT/ISTFT HPSS, dereverb, and phase-vocoder stretch
    │       └── viz_dsp.rs          # Zero-alloc thread-local 30 Hz visualizer spectral kernel
    └── hearshape_ffi/               # Thin audited C-ABI cdylib exposing 8 functions + ABI check
        └── src/lib.rs              # Pointer validation, catch_unwind guard, caller-owned buffers
```

### Safety & Reversibility Guarantees
- **Zero `unsafe` in DSP core:** `hearshape_core` enforces `#![forbid(unsafe_code)]` at compile time.
- **Panic-safe FFI boundary:** every `extern "C"` entrypoint in `hearshape_ffi` validates null pointers and overflowed sizes, wraps execution inside `std::panic::catch_unwind`, and writes exclusively into caller-owned NumPy buffers (no cross-allocator `free`).
- **Sanitized numeric boundary:** non-finite inputs (`NaN`, `+Inf`, `-Inf`) and empty/short slices are sanitized to finite values and never poison downstream scoring.
- **Instant rollback:** set `HEARSHAPE_DISABLE_RUST=1` or `FAST_ANYTHING_DISABLE=1` (or call `native_dsp.set_native_enabled(False)`) to bypass `hearshape_native.dll` and fall back to the pure-Python/NumPy reference implementations without code changes.

---

## 3. Measured A/B Benchmarks (Python/NumPy vs. Safe Rust)

Measured on Windows x64 (median of 5 runs after warmup, comparing `HEARSHAPE_DISABLE_RUST=1` against the release `hearshape_native.dll` built with `lto = "fat"`, `codegen-units = 1`, `-C target-cpu=native`):

| Kernel / Workload | Python / NumPy | Safe Rust | Speedup |
|---|---:|---:|---:|
| `melody.score_chroma_pair` (60×92 frames, 9 tempos × 12 shifts) | 177.47 ms | **3.67 ms** | **48.30×** |
| `audio_rescue.isolate_music_harmonics` (8 s @ 16 kHz) | 103.11 ms | **24.61 ms** | **4.19×** |
| `melody.extract_chroma_sequence` (12 s @ 16 kHz) | 23.41 ms | **6.30 ms** | **3.71×** |
| `audio_rescue._phase_vocoder_stretch` (8 s @ 16 kHz, 1.12×) | 28.00 ms | **14.34 ms** | **1.95×** |
| `local_catalog.fingerprints` (12 s @ 16 kHz) | 4.23 ms | **2.32 ms** | **1.82×** |
| `audio_rescue.dereverb_audio` (8 s @ 16 kHz) | 9.81 ms | **5.51 ms** | **1.78×** |
| `viz_audio.VisualAudioAnalyzer.read` × 300 stereo frames (48 kHz) | 95.42 ms | **85.89 ms** | **1.11×** (`0.29 ms/frame`) |
| `waveform_peaks` (30 s @ 48 kHz → 140 bars) | 1.36 ms | **1.22 ms** | **1.12×** |
| **End-to-end `benchmark.py` — Cover / Melody Eval** | **2,919.9 ms** | **267.1 ms** | **10.93×** |
| **End-to-end `benchmark.py` — Visualizer Reactivity** | **150.2 ms** | **132.1 ms** | **1.14×** |

### Differential Parity Verification (`test_rust_parity.py`)
- `score_chroma_pair`: exact `transposition` and `tempo_ratio` match; `score`, `aligned_sim`, `contrast` within `≤ 0.002`.
- `extract_chroma_sequence` (HPSS): max absolute chroma drift `< 1e-4`.
- `fingerprints` (8 / 16 / 44.1 kHz): `> 98%` exact landmark set overlap and 100% identical catalog recognition.
- `audio_rescue` (`isolate_music_harmonics`, `dereverb_audio`, `_phase_vocoder_stretch`): exact length match and cosine similarity `> 0.998`.
- `VisualAudioAnalyzer.read`: 35 consecutive stereo 48 kHz frames match within `≤ 0.005` across all bands, spectral metrics, and 48-bin spectrum.
- Adversarial edge cases (`NaN`, `±Inf`, empty, silent) verified finite and crash-free across all kernels.

---

## 4. Python Codebase Refactoring Summary

Alongside the native DSP acceleration, HearShape's two largest Python monoliths were decomposed into focused modules while keeping 100% of public imports, FastAPI routes, CSP headers, and tests unchanged:

- **`app.py` (6,736 → 1,243 lines, −81.5%):**
  - Inline 4,218-line `HTML_PAGE` extracted into real standalone `static/index.html` (476 L), `static/app.css` (1,092 L), and `static/app.js` (2,652 L, verified with `node --check`), composed losslessly by `web_ui.py` (58 L).
  - Session state, `RollingAudioBuffer`, origin validation, preferences persistence, privacy redaction, and history helpers extracted into `session_store.py` (372 L).
  - Visualizer/OBS/widget/LRC routes extracted into `visual_routes.py` (280 L).
  - File upload, retroactive scan, waveform/preview, and cover/melody routes extracted into `melody_routes.py` (385 L).
- **`recognition.py` (2,369 → 1,664 lines, −29.8%):**
  - Shazam round-robin multi-host HTTP client, sliding-window governor, and proxy rotation extracted into `shazam_client.py` (225 L).
  - Song normalization, ambient classifier, and `RecognitionOutcome` extracted into `track_models.py` (124 L).
  - Resident `faster-whisper` worker and Python discovery extracted into `whisper_worker.py` (186 L).
  - AudD, ACRCloud, AcoustID, and AudioTag API adapters extracted into `cloud_engines.py` (255 L).

---

## 5. Building & Verifying the Native Library

```powershell
# Run Rust unit tests (16), doc tests (4), strict clippy (-D warnings), and build portable x86-64 native/hearshape_native.dll (0 AVX-512)
powershell -ExecutionPolicy Bypass -File .\rust\build_native.ps1

# Optional: opt into host-specific CPU instructions for local benchmarking (-C target-cpu=native)
powershell -ExecutionPolicy Bypass -File .\rust\build_native.ps1 -NativeCpu

# Build self-signed HearShape.exe launcher and HearShape-v0.1.0-Setup.exe installer
powershell -ExecutionPolicy Bypass -File .\build_exe_and_installer.ps1

# Run A/B parity suite
.\.venv\Scripts\python.exe -m unittest test_rust_parity.py -v

# Disable Rust at runtime for troubleshooting or A/B comparison
$env:HEARSHAPE_DISABLE_RUST = '1'
```

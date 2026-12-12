# Third-Party Notices & Licensing

HearShape itself is licensed under the [MIT License](LICENSE).
The project interacts with or depends on the following third-party software, models, and platform runtimes. Each component remains subject to its own license terms.

---

## Required Python Dependencies (`requirements.txt`)

| Package | License | Usage in HearShape |
|---|---|---|
| `fastapi` | MIT | Local HTTP and WebSocket API server |
| `starlette` | BSD-3-Clause | ASGI routing and WebSocket transport |
| `uvicorn` | BSD-3-Clause | Local ASGI server (`127.0.0.1:8000`) |
| `numpy` | BSD-3-Clause | Audio signal processing, FFT, DSP fallbacks |
| `aiohttp` | Apache-2.0 | Asynchronous HTTP client for optional cloud engines and metadata enrichment |
| `websockets` | BSD-3-Clause | WebSocket protocol implementation |
| `PyAudioWPatch` | Apache-2.0 (bundles PortAudio, MIT) | Windows WASAPI loopback and microphone audio capture |
| `shazamio` / `shazamio-core` | MIT | Audio fingerprint generation and unofficial Shazam client (see the warning below) |

> **`shazamio` is an unofficial Shazam client.** Shazam and Apple do not endorse or support it. Online recognition through it can stop working without notice, and using it may break Shazam's terms of service. The MIT license of the package does not grant any right to use the Shazam service. Local-Only Mode does not contact Shazam.

### Packages pulled in by the required dependencies

Versions are pinned in `requirements-lock.txt`. Licenses are as declared in each package's metadata.

| Package | License |
|---|---|
| `aiohappyeyeballs` | PSF-2.0 |
| `aiohttp-retry` | MIT |
| `aiosignal` | Apache-2.0 |
| `annotated-doc` | MIT |
| `annotated-types` | MIT |
| `anyio` | MIT |
| `attrs` | MIT |
| `click` | BSD-3-Clause |
| `frozenlist` | Apache-2.0 |
| `h11` | MIT |
| `idna` | BSD-3-Clause |
| `multidict` | Apache-2.0 |
| `opentelemetry-api` | Apache-2.0 |
| `propcache` | Apache-2.0 |
| `pydantic` / `pydantic-core` | MIT |
| `typing-extensions` | PSF-2.0 |
| `typing-inspection` | MIT |
| `yarl` | Apache-2.0 |

The dependencies of the optional packages below are not listed here.

---

## Bundled Python Runtime

The installer and the portable ZIP include the official CPython embeddable package for Windows (x64) from python.org in the `python` folder, under the [PSF License Agreement](https://docs.python.org/3/license.html) (`python/LICENSE.txt`). The packages listed above are installed into `python/Lib/site-packages`, each with its licence file in its `*.dist-info` folder, together with `pip` (MIT). The source repository does not contain this folder.

## Optional Local Models & Runtimes

| Component | License | Notes |
|---|---|---|
| **YAMNet ONNX & AudioSet Class Map (`yamnet.onnx`, `yamnet_class_map.csv`)** | Model: Apache-2.0 (Google). AudioSet ontology: CC BY-SA 4.0 | Optional 521-class sound event classifier. Not bundled in the Git repository; downloaded on demand when `onnxruntime` is available and verified against pinned SHA-256 checksums before loading. Sources are listed below. |
| `onnxruntime` | MIT | Optional local ONNX inference runtime for YAMNet |
| `faster-whisper` / CTranslate2 / Whisper weights | MIT | Optional local multilingual speech-to-lyrics recognition for vocal cover matching |
| **NVIDIA cuBLAS** (`cublas64_12.dll`, `cublasLt64_12.dll`) | NVIDIA proprietary licence, saved next to the files as `models/cuda/NVIDIA-License.txt` | Optional graphics card acceleration for Whisper. Not bundled; downloaded from the `nvidia-cublas-cu12` package on PyPI only when you ask for it in Settings |
| **FFmpeg / PyAV** | LGPL / GPL (FFmpeg), BSD-3-Clause (PyAV) | Optional external decoder for `.ogg` / `.opus` uploads; not bundled. Standard formats (`WAV`, `MP3`, `M4A`, `AAC`, `FLAC`, `WMA`, `MP4`) use Windows Media Foundation natively. |

### Where YAMNet comes from

- **Original model:** YAMNet by Google, published in [`tensorflow/models`, `research/audioset/yamnet`](https://github.com/tensorflow/models/tree/master/research/audioset/yamnet) and as [`google/yamnet` on Kaggle](https://www.kaggle.com/models/google/yamnet).
- **ONNX file:** HearShape downloads a third-party conversion from [`mydubber-org/yamnet-onnx`](https://huggingface.co/mydubber-org/yamnet-onnx), with [`audiomagic/yamnet-onnx`](https://huggingface.co/audiomagic/yamnet-onnx) as a second address. Both pages declare Apache-2.0 and describe a `tf2onnx` conversion of `google/yamnet` version 1. They are not run by Google or by HearShape and may disappear.
- **Class map:** `yamnet_class_map.csv` from a pinned commit of `tensorflow/models`. The class names come from the [AudioSet ontology](https://research.google.com/audioset/download.html), which Google publishes under CC BY-SA 4.0.

---

## Native Rust DSP Core (`rust/`)

- `rust/hearshape_core` and `rust/hearshape_ffi` have **zero third-party crate dependencies** and rely solely on the Rust standard library (dual-licensed Apache-2.0 / MIT).
- `native/hearshape_native.dll` is built from `rust/` during CI and release packaging with portable x86-64 baseline instructions (`-C target-cpu=x86-64`, no AVX-512) and is not committed as a binary blob in Git.

---

## Platform, Provenance & Visual References

- **Windows WASAPI, SMTC, Windows Media Foundation, and Microsoft Edge WebView2 Runtime**: system components provided by Microsoft Windows 10/11.
- **Visual rendering studies**: HearShape's shader materials, and presets are original code. Architecture studies referenced [Butterchurn](https://github.com/jberg/butterchurn) (MIT), [projectM](https://github.com/projectM-visualizer/projectm) (LGPL; separate preset packs are not bundled), and [Three.js EffectComposer](https://threejs.org/docs/pages/EffectComposer.html) (MIT).
- **Origin**: HearShape started as a fork of [SongSnap](https://github.com/wjddusrb03/SongSnap) by [wjddusrb03](https://github.com/wjddusrb03), a real-time song recognizer for Windows released under the MIT License. Small parts of the original `app.py`, `start.bat` and page markup remain, so its copyright notice (`Copyright (c) 2026 wjddusrb03`) is kept in [LICENSE](LICENSE) next to HearShape's own. Everything added since, including the recognition pipeline, visualizer shaders, Rust DSP crates, WebView2 host, OBS studio, local collections and the `docs/index.html` landing page, is HearShape's work under the same license.
- **External recognition & metadata services**: Online engines (`Shazam` via `shazamio`, optional `AudD`, `ACRCloud`, `AcoustID`, `AudioTag`, `iTunes Search`, `Deezer`, `LRCLIB`) are external third-party services governed by their own Terms of Service. Users supply their own keys for paid/registered engines, and any local cache (`history_archive.json`, `collections.json`, fingerprint cache) stays strictly on the user's machine and can be cleared at any time. Track metadata and album artwork returned by these services belong to their respective owners; neither HearShape's nor SongSnap's license covers them.
- **HearShape name and logo**: the MIT License covers the software and documentation. It does not grant permission to use the HearShape name or logo to present a fork or another product as the official HearShape.
- **Trademarks**: HearShape is an independent project and is not affiliated with or endorsed by Shazam Entertainment Ltd., Apple Inc., Deezer, OBS Project, Microsoft, or any other third-party service.

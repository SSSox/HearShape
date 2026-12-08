# Security Policy

## Supported Scope (`v0.1.0`)

HearShape is a single-user local desktop application for Windows 10/11.
The local server binds exclusively to `127.0.0.1:8000` (loopback interface) and is not intended to be exposed to a LAN or the public internet.

## Trust Boundaries & Controls

1. **Loopback-Only Binding & Host/Origin Validation**
   - HTTP and WebSocket servers bind to `127.0.0.1:8000`.
   - Mutating `POST` endpoints validate both `Host` (`127.0.0.1:8000` / `localhost:8000`) and strict same-origin `Origin` headers to prevent cross-site request forgery (CSRF) from untrusted web pages.
   - `POST /api/browser-tab` accepts only local same-origin requests and the HearShape Browser Companion: its fixed id in Chromium browsers, and in Firefox, where ids are random, one extension at a time. Another Firefox extension could take that place while the companion is silent; it can only change the audio source label.
2. **UI-Session-Bound Audio Waveform & Preview WAV Protection**
   - Loading `GET /` issues a per-session random pair stored in an `HttpOnly; SameSite=Strict` cookie (`hearshape_ui_sid`) and a page-scoped `<meta name="hearshape-ui-token">` value.
   - Both `GET /api/melody/waveform` and `GET /api/melody/preview.wav` require BOTH the `hearshape_ui_sid` cookie and the matching `X-HearShape-Token` request header (verified via constant-time comparison; tokens are never passed in URL query strings or waveform JSON responses), and each pinned `snapshot_id` is accessible only to the UI session that created it.
   - *Trust boundary note:* This blocks unauthenticated local requests, cross-origin web pages, and accidental URL/history leakage. Any other local process running under the same Windows user account with full access to your browser or filesystem remains inside the same OS trust boundary.
3. **Upload, Duration, Concurrency & CSV Export Protections**
   - File upload endpoints (`/api/recognize-file`, `/api/recognize-melody`) read request bodies incrementally and abort immediately with `HTTP 413` if a payload exceeds 20 MB.
   - Concurrent heavy searches are capped at 2 (`HTTP 429`) **before** decoding begins, and slots are released only once background worker threads actually finish.
   - Original audio duration is checked before truncation: files exceeding 10 minutes are rejected explicitly (`HTTP 400`).
   - `GET /api/history/export.csv` neutralizes spreadsheet formula triggers (`=`, `+`, `-`, `@`, `\t`, `\r`) with a leading quote while preserving UTF-8 BOM and international characters.
4. **OBS Overlay & Strict Offline / Cover-Off CSP Isolation**
   - The public `/overlay` page and `/ws/viz?overlay=1` feed transmit only bounded audio visualization metrics and catalog-verified track fields.
   - Raw browser URLs, window titles, API credentials, logs, and administrative controls are never sent to `/overlay`.
   - When Local-Only Mode (`offline_mode=True` or `HEARSHAPE_OFFLINE=1`) or `online_covers=False` is active, external cover art URLs are stripped from API/WebSocket payloads and both `/` and `/overlay` enforce `img-src 'self' data: blob:` in Content-Security-Policy.
5. **Model Integrity Verification (SHA-256) & Opt-In Downloads**
   - Optional YAMNet ONNX weights (`yamnet.onnx`) and class map (`yamnet_class_map.csv`) are opt-in (never downloaded automatically on first run without explicit user confirmation or `HEARSHAPE_AUTO_DOWNLOAD_MODELS=1`) and are verified against pinned SHA-256 digests both before atomic installation on download and before loading into ONNX Runtime.
6. **Sanitized Exports, Theme Import Guards & Memory-Safe Native DSP**
   - `GET /api/debug/report` scrubs API keys, tokens, URLs, and user home paths before exporting diagnostic JSON.
   - `GET /api/visual/export-bundle` excludes private device bindings and credentials; `POST /api/visual/import-bundle` validates schemas, supports pre-import preview (`preview_only`), and rejects silent replacement of existing themes with `HTTP 409 Conflict` until explicit user confirmation.
   - All DSP kernels in `rust/hearshape_core` use `#![forbid(unsafe_code)]`. The thin FFI boundary in `rust/hearshape_ffi` validates ABI version, null pointers, and buffer lengths, catches unwind panics before crossing FFI, and falls back cleanly to NumPy if the DLL is missing, outdated, incompatible with host architecture, or disabled (`HEARSHAPE_DISABLE_RUST=1`).
7. **Self-Signed Windows Binaries**
   - `build_exe_and_installer.ps1` builds and signs `HearShape.exe` and `HearShape-v0.1.0-Setup.exe` with a local self-signed RSA-2048 / SHA-256 Authenticode certificate (`CN=HearShape Self-Signed (SSSox)`), exports only the public `.cer` and `.sha256` digests, and never commits private keys (`.pfx`/`.p12`/`.key` are blocked via `.gitignore`). Always verify `.sha256` checksums before running the installer.

## Reporting a Vulnerability

If you discover a security or privacy issue in HearShape:

1. **Do not** open a public issue containing exploit details or exposed keys.
2. Report it through GitHub private vulnerability reporting: open the [**Security** tab](https://github.com/SSSox/HearShape/security) of the repository and choose **Report a vulnerability**.
3. If that button is not there, open an issue that only asks for a private contact channel, without any details.
4. In the private report, include reproduction steps, the affected endpoint or file, and expected vs. actual behavior.

If you suspect a third-party API key (AudD, ACRCloud, AcoustID, AudioTag) was accidentally committed or leaked locally, revoke and rotate the key with the respective provider immediately.

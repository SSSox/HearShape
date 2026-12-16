# Privacy Notice

HearShape runs local-first. Here is what stays on your PC, what can leave your PC when online recognition is enabled, and how Privacy Mode differs from Local-Only Mode.

## 1. What Stays Local on Your PC

- **Audio capture & visualizer telemetry**: WASAPI loopback/microphone capture, 30-second rolling PCM buffer (RAM only), FFT analysis, acoustic scene DSP, optional local YAMNet ONNX inference, optional local `faster-whisper` transcription, and WebGL rendering run locally on your machine.
- **Local storage files** (inside the local cache directory `.hearshape_cache/` or `logs/`, all excluded from Git via `.gitignore`):
  - `app_prefs.json`: saved Privacy Mode, Local-Only Mode, persistent history preference, interface language (`app_lang`), UI mode (`standard`/`pro`), first-run wizard completion (`setup_completed`), granular online flags (`online_covers`, `online_lyrics`, `online_previews`), model download opt-in (`allow_model_downloads`), and optional local library folder (`library_dir`).
  - `collections.json`: purely local user-curated track collections (zero cloud sync).
  - `visualizer.json`: sphere, widget, and OBS overlay settings (including `overlay.viewerLang`) and saved themes.
  - `widget_state.json`: last desktop widget window coordinates and monitor bounds.
  - `history_archive.json`: created only if you enable **Keep history across restarts** (`Сохранять историю между запусками`). You can delete it at any time via **Delete saved archive** (`POST /api/history/clear` with `scope: "archive"`), regardless of whether archiving is currently toggled on or off.
  - `logs/`: diagnostic session logs. When Privacy Mode is enabled, external URLs, domains, and sensitive titles are redacted from logs and the Web UI.

## 2. What Can Leave Your PC (When Online Mode Is Enabled)

When **Local-Only Mode is OFF**, HearShape sends short audio fingerprints/clips or query strings to external services strictly to identify songs and enrich metadata:

| Feature / Engine | Data Sent | When |
|---|---|---|
| **Shazam (default online engine)** | Acoustic fingerprint hashes derived from short audio segments | Automatic live recognition, manual scan, retroactive scan, file/melody search |
| **Optional Backup Engines** (AudD, ACRCloud, AcoustID, AudioTag) | Audio clip or fingerprint, only if you configure your own API credentials | Fallback on miss/rate-limit or melody search |
| **Metadata / Cover / Preview Matching** (iTunes Search, Deezer, LRCLIB) | Track title, artist, transcribed lyric query, or, while looking for a cover, the words of the playing tab or player title (no raw microphone/system audio) | Controlled independently via **External cover art** (`online_covers`), **Online lyrics & LRC** (`online_lyrics`), and **Studio preview verification** (`online_previews`); all disabled in Local-Only mode |
| **Python package download** (`HearShape.exe` / installer) | Standard package requests to pypi.org (no user audio or app data) | Never for a fresh install from the installer or the portable ZIP while the bundled `python` folder is intact. An install updated from 0.2.0 or older keeps its `.venv` and may refresh it after a dependency change. In a source checkout started with `HearShape.exe`: first launch, and a later launch after an update changed the dependency list or the local environment is damaged. A Local-Only choice saved in the app does not stop it; starting with `--offline` or `HEARSHAPE_OFFLINE=1` skips the update step |
| **Optional YAMNet Model Download** | Standard HTTPS GET to HuggingFace / GitHub mirrors (no user audio) | Strictly **opt-in**: never downloads automatically on first run or in Local-Only mode; starts only after user confirms in Settings (`POST /api/models/yamnet`) or explicitly sets `HEARSHAPE_AUTO_DOWNLOAD_MODELS=1` (SHA-256 verified and cancellable) |
| **Optional graphics card library** (NVIDIA cuBLAS) | Standard HTTPS GET to files.pythonhosted.org (no user audio or app data) | Strictly **opt-in**: starts only from the button in Settings (`POST /api/models/gpu`), never on its own; blocked in Local-Only mode; SHA-256 verified and cancellable |
| **Widget and fullscreen windows** (Microsoft Edge or WebView2) | Nothing from HearShape. These windows show a local page (`127.0.0.1`) in a browser profile of their own, kept in the HearShape cache folder | Whenever such a window is open. HearShape starts the browser with component downloads, background requests, sync and reliability reports switched off. The browser is Microsoft's program and may still contact Microsoft under its own rules, in Local-Only mode too |

## 3. Privacy Mode vs. Local-Only Mode

- **Privacy Mode (`Режим приватности`)**:
  - Automatically blocks cloud audio uploads when human speech or voice-call applications (e.g. Discord, Telegram, Zoom, Teams) are detected across live recognition, manual scan, retroactive buffer scan, file uploads, and per-clip melody search.
  - Redacts external URLs, domains, and window titles from the UI, OBS feed, CSV exports, saved history, and logs. Turning it on also removes them from the saved history archive and from log files written before, and clears the in-app diagnostic log.
  - **Limitation**: Automated speech classification (YAMNet ONNX + Acoustic DSP) is a best-effort filter, not a guarantee against all speech leakage (quiet background voices or heavily filtered speech can still be missed).
- **Local-Only Mode (`Recognize locally only` / `HEARSHAPE_OFFLINE=1`)**:
  - Enforces a **hard block** on all external cloud recognition requests, online metadata/preview queries, automatic YAMNet model downloads, and remote cover-art fetches (both the main UI and OBS `/overlay` strip external `http(s)` cover URLs and serve a strict `img-src 'self' data: blob:` CSP, rendering local placeholders instead).
  - Recognition operates strictly against your local fingerprint/melody catalog (`HEARSHAPE_LIBRARY` and local cache) plus local Acoustic DSP / already-installed local models.
- **Environment variable precedence:** Explicitly setting `HEARSHAPE_OFFLINE=1` or `HEARSHAPE_PRIVACY=1` acts as a mandatory floor that overrides any previously saved `false` value in `app_prefs.json` and locks the corresponding UI toggle with an `(ENV)` indicator.
- **Granular online controls & sanitized exports:** Available directly in **Standard** mode alongside local library management and voluntary YAMNet downloads. Even when online recognition is enabled, disabling `online_covers` strips remote artwork URLs and activates `img-src 'self' data: blob:` CSP; both **selective settings exports** (`GET /api/settings/export`, `POST /api/settings/import`) and theme/material bundle exports (`/api/visual/export-bundle`) exclude device IDs, API keys, and private tokens; diagnostic report exports (`GET /api/debug/report`) automatically redact API keys, tokens, URLs, and user home paths.
- When not forced by environment variables, privacy and offline preferences are persisted in `app_prefs.json` across restarts and shown as status badges in the app header.

## 4. Optional Browser Companion Extension (`browser_extension/`)

- Requests minimal Manifest V3 permissions: `tabs` and host permission strictly for `http://127.0.0.1:8000/*`.
- Has **no** content scripts, reads **no** page DOM or cookies, and contacts **no** remote servers.
- Reports only the currently audible HTTP(S) tab's browser name, title, and sanitized URL (the fragment `#hash` and every query parameter whose name contains `token`, `auth`, `key`, `secret`, `pass`, `session`, `sid`, `sig`, `code`, `cookie`, `jwt`, `credential`, `otp`, `nonce`, `state` or `ticket` are stripped before transmission to `127.0.0.1:8000/api/browser-tab`; HearShape strips the same parameters again on arrival).
- Before sending, the extension checks that port 8000 answers as HearShape. This keeps reports away from an unrelated program on that port, but it is not authentication: another program on your PC that imitates the answer would receive them.

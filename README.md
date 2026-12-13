<p align="center">
  <img src="docs/assets/hearshape-logo.png" alt="HearShape logo" width="112">
</p>

<h1 align="center">HearShape</h1>

<p align="center">
  Music recognition, live sound scene and audio-reactive 3D visuals for Windows.
</p>

<p align="center">
  <a href="https://github.com/SSSox/HearShape/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/SSSox/HearShape?label=release"></a>
  <a href="https://github.com/SSSox/HearShape/releases"><img alt="Downloads" src="https://img.shields.io/github/downloads/SSSox/HearShape/total?label=downloads"></a>
  <a href="https://github.com/SSSox/HearShape/stargazers"><img alt="Stars" src="https://img.shields.io/github/stars/SSSox/HearShape?style=flat&label=stars"></a>
  <a href="https://github.com/SSSox/HearShape/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/SSSox/HearShape/actions/workflows/ci.yml/badge.svg"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/github/license/SSSox/HearShape"></a>
  <a href="https://ko-fi.com/sssox"><img alt="Support on Ko-fi" src="https://img.shields.io/badge/Ko--fi-support%20the%20author-ff5e5b?logo=kofi&logoColor=white"></a>
</p>

<p align="center">
  <a href="https://github.com/SSSox/HearShape/releases/latest"><b>Download</b></a> ·
  <a href="https://sssox.github.io/HearShape/">Website</a> ·
  <a href="https://sssox.github.io/HearShape/#trailer">Trailer</a> ·
  <a href="README.ru.md">Русский</a> ·
  <a href="docs/QUICKSTART.ko.md">한국어</a> ·
  <a href="docs/QUICKSTART.ja.md">日本語</a> ·
  <a href="docs/QUICKSTART.zh-Hans.md">简体中文</a>
</p>

HearShape listens to what your computer is playing and names the track, including covers, instrumentals, slowed + reverb, sped-up and noisy recordings. It also shows which sounds are in the mix (rain, speech, vinyl noise), which app is playing them, and drives a 3D visualizer that runs in the main window, a transparent desktop widget, a live wallpaper and an OBS Browser Source. Everything runs on your PC; a Local only mode keeps all audio and metadata off the network.

<p align="center">
  <img src="docs/assets/hearshape-recognition.gif" alt="HearShape naming a track from system audio" width="820">
</p>

<p align="center">
  <a href="https://sssox.github.io/HearShape/#trailer"><img src="docs/assets/trailer/hearshape-trailer-poster.jpg" alt="Watch the HearShape trailer" width="820"></a><br>
  <sub>Watch the 71-second trailer on the website.</sub>
</p>

## Screenshots

| Scene | Sphere |
|---|---|
| ![Recognition and sound scene](docs/assets/screenshots/scene.png) | ![Audio-reactive 3D sphere](docs/assets/screenshots/sphere.png) |

| OBS layout studio | Cover and melody search |
|---|---|
| ![OBS layout studio](docs/assets/screenshots/obs-studio.png) | ![Cover and melody search](docs/assets/screenshots/melody.png) |

| Desktop overlay | Setup wizard |
|---|---|
| ![OBS overlay settings](docs/assets/screenshots/overlay.png) | ![First-run setup wizard](docs/assets/screenshots/wizard.png) |

## Install

HearShape runs on Windows 10 and 11 (x64). The installer and the portable ZIP carry their own Python with every required package, so there is nothing else to install.

1. Download `HearShape-v0.2.1-Setup.exe` from the [latest release](https://github.com/SSSox/HearShape/releases/latest).
2. Compare the file's SHA-256 with the `.sha256` file next to it.
3. Run the installer. The binaries are signed with a self-signed certificate, so Windows SmartScreen shows an unknown publisher warning: choose **More info → Run anyway** after checking the checksum.
4. Start HearShape. The setup wizard opens at `http://127.0.0.1:8000`. No internet is needed for this.

Portable version, nothing to install:

1. Download the file that ends in `-portable.zip` from the same release page.
2. Right-click it and choose **Extract All**. HearShape does not run from inside the ZIP.
3. Open the extracted folder and double-click `HearShape.exe`, the only file at the top. SmartScreen asks once, as above.
4. HearShape opens in your browser. The black console window is HearShape itself: keep it open while you use the app and close it to quit.

The `app` folder next to `HearShape.exe` holds the program and your settings. To move the portable copy, move the whole folder.

To run from source instead, with [Python 3.11 or newer](https://www.python.org/downloads/windows/) installed:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --require-hashes -r requirements-lock.txt
.\start.bat
```

`requirements.txt` lists the direct dependencies. `requirements-lock.txt` pins them together with everything they pull in, with SHA-256 hashes. Dependency installation was checked on Python 3.11, 3.12, 3.13 and 3.14.

## Using it

- Press `R` or click **Identify** to scan right now.
- **Last 15s** names a song from the rolling audio buffer without replacing the live track card.
- Drag and drop an audio file, or click **File**, to identify a recording.
- The **Scene**, **Sphere** and **Overlay** tabs hold recognition, the visualizer and the OBS, widget and wallpaper tools. Settings has **Audio & Privacy** and **Diagnostics**.
- The setup wizard and the interface are available in Russian, English, Korean, Japanese and Simplified Chinese. **Standard** mode shows the everyday controls; **Professional** adds the particle editor, fine render tuning, LRC sync and exact layout coordinates. Switching modes hides or shows controls and keeps every stored value.

## Known limitations

- Shazam access is unofficial. Online recognition uses [`shazamio`](https://github.com/shazamio/ShazamIO), a client that is not endorsed by Shazam or Apple. It can stop working without notice, and using it may break Shazam's terms of service. Local only mode does not contact Shazam.
- The release binaries are self-signed. There is no commercial code-signing certificate yet, so SmartScreen warns about an unknown publisher.
- Windows on ARM64 and 32-bit x86 are expected to work through the NumPy fallback but have not been tested on that hardware.
- A cover is usually found only when the tab or player title names the song. See [Covers](#covers-and-the-next-song).
- Privacy Mode detects speech automatically and can miss it. For a strict guarantee that no audio, metadata or cover art request leaves the PC, turn on **Recognize locally only** or set `HEARSHAPE_OFFLINE=1`. Details are in [PRIVACY.md](PRIVACY.md).
- `benchmark.py` runs synthetic regression scenarios. Its numbers do not describe accuracy on real music.

## Required and optional components

| Component | Required? | Without it |
|---|---|---|
| Windows 10/11, Python 3.11+ with the packages of `requirements-lock.txt` | Required. The installer and the portable ZIP bring both in their `python` folder | n/a |
| Rust DSP library (`native/hearshape_native.dll`, x86-64 baseline, no AVX-512) | Optional, built from `rust/` in CI and release packaging | NumPy fallback (`HEARSHAPE_DISABLE_RUST=1` forces it) |
| Microsoft Edge WebView2 Runtime | Optional, preinstalled on Windows 11 | Desktop widget opens in a frameless Edge `--app` window |
| YAMNet ONNX (`onnxruntime` + `models/yamnet.onnx`) | Optional, downloaded only when you ask in Settings, or with `HEARSHAPE_AUTO_DOWNLOAD_MODELS=1` | Built-in NumPy acoustic classifier |
| FFmpeg or PyAV | Optional, for `.ogg` and `.opus` uploads | Windows Media Foundation decodes WAV, MP3, M4A, AAC, FLAC, WMA and MP4 |
| `faster-whisper` | Optional, reads sung lyrics for cover search | Lyrics matching is skipped |
| API keys for AudD, ACRCloud, AcoustID, AudioTag | Optional, in `.env` or Settings | Shazam, the local catalog and Deezer/iTunes preview matching |
| Browser companion (`browser_extension/`) | Optional, reports the exact URL of a background tab | Windows audio sessions and SMTC name the source |

## How it works

HearShape sorts what it hears into three tiers and keeps them stable over time:

```
Live audio scene
├── Main source
│   ├── Title · Artist · Album · Cover art · Confidence
│   ├── Origin (for example Mozilla Firefox, https://www.youtube.com/watch?v=...)
│   └── Detected modifications (Slowed 0.87× · −2.4 st · Reverb · Lo-fi · Bass boost · 8D)
├── Accompanying sounds
│   ├── Rain         · Constant background    [████░░]
│   ├── Ambient      · Background sound layer [███░░░]
│   └── Vinyl noise  · Periodic effect        [██░░░░]
└── Independent sources
    └── Human speech · Discord · Voice channel [████░░]
```

The setup wizard has two steps. The first asks for the language and whether to recognize music online or in Local only mode; until you answer, nothing is sent anywhere. The second checks that HearShape hears the computer. Everything else starts with defaults you can change in Settings, and optional models are downloaded only when you ask for them.

### Sound events

- Two classifiers (`audio_classifier.py`, `audio_ontology.py`, `model_manager.py`). YAMNet ONNX covers 521 AudioSet classes and runs locally through `onnxruntime`, in process or in a persistent worker (about 18 ms per window). The built-in NumPy classifier (under 12 ms) needs no model files and detects music, rain, ambient pads, vinyl crackle, thunder, wind, speech and notification chimes offline.
- The ontology folds overlapping raw events (`Rain`, `Raindrop`, `Rain on surface`, and Shazam ambient hits such as "Summer Rain") into one group. Smoothing, hysteresis and a cooldown keep layers from flickering.

### Sound and effect analysis (`effect_detector.py`)

Production choices are reported separately from edits, so an atmospheric track is not labelled as a remix.

- Track sound characteristics: `Atmospheric`, `Reverb (Hall/Room)`, `Wide Stereo`, `Warm / Soft Highs`, `Bright / Energetic`.
- Confirmed by the fingerprint speed search: the exact speed ratio and pitch shift, for example `Slowed 0.87× / −2.4 st`, `Sped-Up 1.18× / +2.9 st`, `Nightcore 1.27× / +4.1 st`.
- Suspected from the spectrum and labelled as needing a comparison with the original: `Low-pass / Lo-fi`, `Bass Boost` (shown only for an extreme boost), `8D Audio` and `Distortion`.
- Spectral centroid and 85% rolloff are computed on the same 60–7500 Hz spectrum, next to BPM (64–172) and 16 normalized spectrum bars.

### Where the sound comes from (`audio_origin.py`, `browser_extension/`)

- HearShape reads every active Windows audio session (`IAudioSessionManager2` with live peak meters) and ignores its own process and system audio hosts.
- The playing media tab (YouTube, Yandex Music, VK, SoundCloud, Spotify and others) stays pinned as the source when you switch to another tab or window.
- Main playback is kept apart from other apps sounding at the same time, such as Discord, Telegram, games and Windows notifications.
- The optional Manifest V3 extension for Firefox and Chromium reports the exact URL and title of the audible tab, even when the browser is minimized.

### Recognition (`recognition.py`, `audio_rescue.py`, `melody_matcher.py`, `online_melody.py`)

- Stable track card. Windows grow from 3.5 s to 6 s to 12 s. Quiet bridges, short dips and temporary Shazam cooldowns do not clear the current track, and a real track change updates it at once. A 45 s heartbeat re-checks the track without redrawing the card.
- Pause and Local only. **Pause** closes the WASAPI stream and stops buffering until you resume. **Recognize locally only** disables every cloud engine, independently of Privacy Mode.
- Audio rescue. Stereo width, noise floor, reverb, centroid and speech modulation decide which repairs to try: noise shield, EQ and de-boom, backing-track extraction for vocal covers, slowed + reverb (down to 0.60×), sped-up and nightcore (up to 1.50×), pitch shifts of ±1 to ±3 semitones, rain and wind, and voice-over.
- Cover, instrumental and melody search (**Cover / Melody**). It combines local fingerprints, ACRCloud and AudD humming search, repeated Shazam passes over repaired audio, local `faster-whisper` with LRCLIB lyrics (CJK, Russian, English), 36-bin chroma matching that tolerates detuning, transposition and tempos from 0.64× to 1.44×, and melody comparison with 30 s Deezer and iTunes previews.
- Native decoding (`media_decoder.py`). WAV, MP3, M4A, AAC, FLAC, WMA and MP4 are decoded through Windows Media Foundation, without `ffmpeg`.
- Rate limits. Shazam requests go through a per-host token bucket across two hosts, with heartbeat checks deferred first. Whisper with LRCLIB, AudD, ACRCloud, AcoustID, AudioTag and optional HTTP proxies serve as fallbacks.
- History. A 30-second ring buffer backs **Last 15s**. History has live search, clipboard copy, UTF-8 CSV export and an optional persistent archive.
- Corrections. You can hide a sound in the list or in the sphere, for this session or always, tell HearShape a match is wrong, and reset the learned cache.

### Covers and the next song

When Shazam finds nothing, HearShape takes the song name from the tab or player title and confirms it by the sung words (local Whisper compared with the LRCLIB text) or by the melody of 30 s previews, using at least 18 s of the track. Without a title that names the song, a cover is rarely found. A cover that was confirmed once is remembered and named from the first window the next time.

If nothing confirms the track after a pause, HearShape compares the sung words with the published lyrics and clears the screen after two mismatches. This needs the local Whisper model and online lyrics; without them only a changed tab or player title clears it early.

### Interface

- **Sphere**: 19 procedural WebGL materials, a MilkDrop-style hybrid engine and a 2D fallback. A red **HIDE / SHOW** button pauses the preview without affecting OBS or the widget. Six effect test presets (Kick, Bass, Guitar, Glitch, Drop, Dense mix) are silent by default. Professional mode has a six-layer particle editor (Sparks, Dust, Waves, Trail, Orbit, Flashes) with 26 parameters.
- Number fields can be scrubbed: hold the left button and drag vertically (`Shift` is 5×, `Alt` is 0.2×).
- Selective settings export and import lets you pick sections (`visual`, `effects`, `overlay`, `themes`, `presets`, `widget`, `app_prefs`, `collections`). API keys and tokens are never included.
- **Scene**: a one-line engine health summary, a 60 FPS mini spectrum, per-sound diagnostic panels and a structured history.
- **Privacy Mode** blocks cloud uploads when speech or a voice call is detected, on every recognition path, and removes URLs, domains and window titles from the interface and logs.

## Visualizer

- One FFT and beat tracker feed everything. Measured onsets drive accents, short and long envelopes estimate builds, peaks and releases, and a rolling history finds returning phrases.
- Auto mode evolves a five-stop palette in OKLab. Short accents drift through it while slower parts follow the arrangement.
- **Motion** follows the system preference by default. The reduced setting slows animation, softens light accents and caps rendering at 30 FPS. **Light accent intensity** limits beat-driven light separately.
- **React to the sound scene** uses classifier confidence for singing and background textures. The OBS feed receives bounded values without source metadata.

### Materials and particles

- Lighting is composed in a half-float render target where the GPU supports it, with a scaled RGBA8 path elsewhere. The final pass applies selective bloom, tone mapping and dithering to premultiplied alpha.
- Liquid Glass and Prismatic use ray-space refraction, thin-film color and procedural caustics. Liquid Metal uses a warped distance field and a procedural studio reflection. Nebula and Plasma integrate light through sampled volumes. Sakura Bloom approximates transmission and subsurface scattering.
- A low-resolution GPU advection pass carries dye and velocity. Musical trails use a separate decaying feedback buffer whose length follows the reverb estimate.
- The 16 particle fields run as GPU instances when available. Instrument cues use confident YAMNet classes for piano, guitar and synthesizer; kick, snare, hi-hat, stereo balance and echo have spectral or envelope cues.
- The musical VJ has Genre, Mood, Energy, Journey, Cinematic, Beat Sync, Shuffle, Favorites, Hybrid and Manual modes. Calm disables fast accents.
- Rendering studies used [projectM](https://github.com/projectM-visualizer/projectm), [Butterchurn](https://github.com/jberg/butterchurn) and [Three.js EffectComposer](https://threejs.org/docs/pages/EffectComposer.html). The material programs and presets in HearShape are original.

## OBS, desktop widget and wallpaper

1. Open **Overlay → OBS** and enable the overlay. **Preview** and **Layout editor** open the studio: element list and locks on the left, a zoomable canvas in the middle (25–200%, `Ctrl` + wheel), position, size, scale and text formatting on the right.
2. Edits stay in a draft until you apply them to OBS, so a live stream does not change while you adjust the layout.
3. In OBS, add a **Browser Source** with the copied URL (`http://127.0.0.1:8000/overlay`, or `http://127.0.0.1:8000/overlay?theme=<name>` for a saved theme) and the width and height shown in HearShape. Transparency and bloom keep the alpha channel.
4. Pick a preset (**Sphere & track**, **Sphere only**, **Text only**, **Pause screen**) or a full layout, then adjust placement, typography, palette, frame rate and Auto Hide. The source keeps working when the HearShape tab is closed, as long as the local server runs.
5. For music only, route your player to a dedicated non-default WASAPI output and select it both as HearShape's audio source and as the overlay's music output.
6. For the desktop widget, open **Overlay → Windows & Wallpaper**. The frameless transparent widget (`widget_host.py`) can stay **Always on top**, has two variants (**Sphere only**, **Sphere & track**), resizes from any edge (140–1280 px), and has its own layout editor. **Restore control** brings back a click-through widget.
7. For a live wallpaper, paste the copied Wallpaper Mode URL into **Add Wallpaper → Enter URL** in [Lively Wallpaper](https://github.com/lively-community/lively/wiki/Getting-Started). It is a separate 30 FPS surface.

The overlay receives live audio features and catalog-verified track information. Unverified browser titles and raw source metadata stay in the main app. Settings, themes and presets are stored locally as `visualizer.json` in the HearShape cache directory.

- The main sphere, OBS overlay, preview and widget share one server-side visual state (`visual_state.py`). OBS can follow the sphere or use its own style.
- Every impulse (rings, contours, echo, hi-hat shimmer, glitch tear, vocal ribbon, instrument waves) can be switched off or tuned in **Sphere → Impulses, waves & rings**.
- Timestamped LRC lyrics can be imported. A catalog match with the same title and artist uses the Windows media position or the recognition offset, with a manual sync correction.

## Optional extras

### Browser companion extension

- Firefox: open `about:debugging#/runtime/this-firefox`, choose **Load Temporary Add-on…** and select `browser_extension/manifest.json`.
- Chrome, Edge, Brave, Opera, Yandex: open `chrome://extensions`, enable **Developer mode**, choose **Load unpacked** and select `browser_extension/`.

HearShape accepts reports only from this extension. Chromium browsers give it a fixed id. Firefox assigns its own id, so HearShape follows one Firefox extension at a time; another one is accepted after the current one has been silent for a minute.

### Python packages

Run these in the HearShape folder (`%LOCALAPPDATA%\HearShape` after the installer), then restart HearShape. The installer and the portable ZIP keep Python in the `python` folder; in a source checkout write `.\.venv\Scripts\python.exe` in place of `.\python\python.exe`. These packages are not covered by `requirements-lock.txt`.

```powershell
# YAMNet sound classification
.\python\python.exe -m pip install onnxruntime

# .ogg / .opus uploads (an ffmpeg.exe on PATH also works)
.\python\python.exe -m pip install av

# Lyrics recognition for vocal covers: the package, then the model once
.\python\python.exe -m pip install faster-whisper
.\python\python.exe -c "from faster_whisper import WhisperModel; WhisperModel('small', device='cpu', compute_type='int8')"
```

HearShape never downloads a Whisper model itself. It uses one that is already in the Hugging Face cache (`small`, then `base`, then `tiny`; `HEARSHAPE_WHISPER_MODEL` overrides the order). The last command above fills that cache.

On a computer with an NVIDIA graphics card, Settings has a *Lyrics recognition for covers* row. *Speed up on the graphics card* downloads NVIDIA's cuBLAS library once (550 MB from pypi.org under the NVIDIA licence, SHA-256 verified) into `models/cuda/`. It takes 0.8 GB on disk and about 0.5 GB of video memory. The same row switches back to the processor.

### YAMNet

HearShape never downloads model files on first run or in Local only mode. To turn YAMNet on, install `onnxruntime`, restart HearShape and switch off Local only mode. Then download `models/yamnet.onnx` and `models/yamnet_class_map.csv` (about 15 MB, SHA-256 verified, cancellable) from Settings, or set `HEARSHAPE_AUTO_DOWNLOAD_MODELS=1`.

If both download mirrors are unreachable, put the two files into `models/` yourself (or the folder named in `HEARSHAPE_MODELS_DIR`). HearShape uses them when their SHA-256 matches the values in `model_manager.py`.

## Troubleshooting

- Port 8000 is in use. If HearShape is already running, a second start opens it in the browser. If another program holds the port, HearShape says so and exits; find that program with `netstat -ano | findstr :8000`.
- `HearShape.exe` in a source checkout fails while installing packages. Without the bundled `python` folder the launcher creates `.venv` and downloads the packages on first launch: check the connection, proxy or firewall (pypi.org must be reachable) and start again.
- No sound is captured. Check that the default Windows playback device is enabled and unmuted, then pick the active output in **Audio source** on the Scene tab.
- Testing offline. Start with `$env:HEARSHAPE_OFFLINE = '1'; .\start.bat`. This overrides any saved online preference, shows `Local only (ENV)` in the header and blocks cloud engines, model downloads and cover art requests.

## Configuration

Set these as environment variables or in `.env` (see `.env.example`).

```powershell
$env:HEARSHAPE_MODE = 'auto'                    # 'auto' or 'audio_only'
$env:HEARSHAPE_RESCUE = 'auto'                  # 'auto', 'slowed', 'spedup', 'noisy', or 'off'
$env:HEARSHAPE_PRIVACY = '0'                    # '1' turns Privacy Mode on at startup
$env:HEARSHAPE_AUTO_DOWNLOAD_MODELS = '0'       # '1' fetches YAMNet ONNX when online
$env:HEARSHAPE_SMTC = 'auto'                    # 'auto' or 'off'
$env:HEARSHAPE_ORIGIN = 'auto'                  # 'auto' or 'off'
$env:HEARSHAPE_CACHE = '1'                      # '0' disables the learning cache
$env:HEARSHAPE_LIBRARY = 'C:\Music'             # local reference library folder
$env:HEARSHAPE_OFFLINE = '1'                    # local catalog and DSP only
$env:HEARSHAPE_DISABLE_RUST = '1'               # use the NumPy fallback
$env:HEARSHAPE_DEBUG = '1'                      # verbose console logs
$env:HEARSHAPE_TIMING = '1'                     # per-window timing logs
$env:HEARSHAPE_LYRICS = 'auto'                  # 'auto' (faster-whisper + LRCLIB) or 'off'

# Backup engines and proxies (also in Settings)
$env:HEARSHAPE_SHAZAM_PROXIES = 'http://proxy1:8080,http://proxy2:8080'
$env:HEARSHAPE_AUDD_TOKEN = '<AudD API token>'
$env:HEARSHAPE_ACRCLOUD_HOST = 'identify-eu-west-1.acrcloud.com'
$env:HEARSHAPE_ACRCLOUD_KEY = '<ACRCloud access key>'
$env:HEARSHAPE_ACRCLOUD_SECRET = '<ACRCloud access secret>'
$env:HEARSHAPE_ACOUSTID_KEY = '<AcoustID API key>'
$env:HEARSHAPE_AUDIOTAG_KEY = '<AudioTag API key>'
```

## Project structure

| Path | Contents |
|---|---|
| `app.py`, `session_store.py`, `visual_routes.py`, `melody_routes.py`, `web_ui.py` | FastAPI server, rolling PCM buffer, preferences and history, visual and melody routes, static UI loader |
| `recognition.py`, `shazam_client.py`, `cloud_engines.py`, `track_models.py`, `whisper_worker.py` | Recognition pipeline, rate-limited Shazam client, AudD/ACRCloud/AcoustID/AudioTag adapters, track normalization, Whisper worker |
| `audio_rescue.py`, `audio_analysis.py`, `capture.py`, `media_decoder.py` | DSP repairs, PCM decoding and resampling, WASAPI loopback and microphone capture, Media Foundation decoder |
| `melody_matcher.py`, `online_melody.py`, `enrichment.py`, `local_catalog.py` | Chroma cover matcher, online cover search, iTunes/Deezer/LRCLIB metadata and lyrics, landmark catalog with a learning cache |
| `audio_classifier.py`, `audio_ontology.py`, `model_manager.py`, `effect_detector.py`, `scene_graph.py` | Sound event classifiers, taxonomy, YAMNet model handling, effect analysis, scene tracker |
| `audio_origin.py`, `media_session.py`, `browser_extension/` | Windows audio session inspector, SMTC watcher, browser companion |
| `visual_state.py`, `visual_settings.py`, `visual_lyrics.py`, `viz_audio.py`, `viz_structure.py` | Shared visual state, stored visual config, LRC sync, FFT and beat tracking, section envelopes |
| `widget_host.py`, `desktop_window.py` | Transparent WebView2 widget host and desktop window |
| `static/` | Web interface: visualizer, shaders, materials, OBS and widget studios, five-language strings |
| `native_dsp.py`, `rust/`, `native/` | Rust DSP core, C-ABI bridge, launcher and installer; see [docs/RUST_ARCHITECTURE.md](docs/RUST_ARCHITECTURE.md) |
| `legacy_names.py` | Reads settings, cache and environment variables written under the project's earlier name |
| `logging_setup.py`, `benchmark.py` | Session logs, synthetic benchmark |
| `tests/` | Python, Rust parity and Node.js test suites (left out of the release ZIP) |

## Building and testing

```powershell
# Rust tests, clippy and native/hearshape_native.dll
powershell -ExecutionPolicy Bypass -File .\rust\build_native.ps1

# Python tests
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v

# JavaScript tests
node --test tests/test_visual_engine.cjs tests/test_i18n_phrases.cjs tests/test_melody_handles.cjs

# Synthetic benchmark
$env:PYTHONUTF8 = '1'; .\.venv\Scripts\python.exe benchmark.py

# Release ZIP, HearShape.exe and the Setup installer
powershell -ExecutionPolicy Bypass -File .\build_release_zip.ps1
powershell -ExecutionPolicy Bypass -File .\build_exe_and_installer.ps1
```

`build_exe_and_installer.ps1` writes `dist/HearShape.exe`, `dist/HearShape-v0.2.1-portable.zip` and `dist/HearShape-v0.2.1-Setup.exe` with SHA-256 checksums. It signs them with a local self-signed certificate (`CN=HearShape Self-Signed (SSSox)`) and exports only the public `.cer`. Before packing, it calls `build_python_runtime.ps1`, which downloads the official embeddable Python, checks its SHA-256 and installs `requirements-lock.txt` with hashes into the `python` folder of the ZIP and the installer.

The version number lives in the `VERSION` file. The build scripts, launcher and installer read it, and `tests/test_version.py` checks the documents against it.

### Measuring recognition on your own recordings

From a source checkout (`benchmark.py` is not in the release ZIP):

```powershell
.\.venv\Scripts\python.exe benchmark.py --dataset C:\path\to\recordings
```

The folder holds the audio files and a `manifest.json`. A `null` title marks a recording that should not be recognized:

```json
[{"file": "a.wav", "title": "...", "artist": "..."}, {"file": "talk.wav", "title": null}]
```

Add `--offline` to use only the local library in `HEARSHAPE_LIBRARY`.

## Roadmap

- HearShape Studio

## Contributing and support

Bug reports and pull requests are welcome; start with [CONTRIBUTING.md](CONTRIBUTING.md). Report vulnerabilities privately as described in [SECURITY.md](SECURITY.md).

If HearShape is useful to you, you can support its author on [Ko-fi](https://ko-fi.com/sssox).

## Acknowledgements

HearShape was inspired by and started from [SongSnap](https://github.com/wjddusrb03/SongSnap), a real-time song recognizer for Windows by [wjddusrb03](https://github.com/wjddusrb03). Thank you for creating it and releasing it under the MIT License.

## License

[MIT](LICENSE), with the SongSnap copyright notice kept alongside HearShape's. Third-party dependency and model licenses are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). HearShape is independent of Shazam Entertainment Ltd. and Apple Inc.

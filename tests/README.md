# Tests

Files are named after the behaviour they check, not after the review or release that added them. To find the check for a feature, look for the file below; to add one, put it in the file that already covers that behaviour.

Run everything from the repository root:

```powershell
python -m unittest discover -s tests -p "test_*.py"
node --test "tests/*.cjs"
```

The Python tests write settings and caches. Point `HEARSHAPE_CACHE_DIR` and `HEARSHAPE_LIBRARY` at an empty folder first, so they do not touch your own profile.

## Recognition

| File | What it checks |
|---|---|
| `test_recognition_flow.py` | The path of one window of sound from capture to the shown track |
| `test_recognizer_rules.py` | Live rules: speed, re-checks, quality gates, media-session titles, quotas, doubted titles |
| `test_search_pacing.py` | How often the recognizer asks when nothing names the sound |
| `test_track_switch.py` | Switching tracks and the effect chips |
| `test_cover_recognition.py` | Covers heard live: melody gate, titles, Shazam budget, stale lookups |
| `test_cover_memory.py` | Remembering a cover and finding where it starts |
| `test_live_cover_set.py` | A measurement on real cover recordings; runs only when asked, because it downloads previews |
| `test_melody_matcher.py` | Matching a melody regardless of key and tempo |
| `test_melody_search.py` | Melody search from the buffer: access, labels, bookkeeping |
| `test_file_lookup.py` | Looking up a sound file |
| `test_online_lookups.py` | Shazam rate limits, cover lookups, the media-session check |
| `test_sound_labels.py` | Classifier labels as the screen names them |
| `test_audio_rescue_length.py`, `test_rust_parity.py` | Python and the native library give the same result |
| `test_hearshape_full.py` | The wide end-to-end suite: DSP, cache, media session, failover between engines, audio scenes |

## Data and settings

| File | What it checks |
|---|---|
| `test_first_run_setup.py`, `test_wizard_first_step.cjs` | First-run setup and its first step |
| `test_settings_import.py` | Saving settings, importing a settings bundle |
| `test_collections.py` | Collections of tracks |
| `test_history_archive.py` | The saved history |
| `test_library_catalog.py`, `test_library_status.py` | The local library and the cache of learned tracks |
| `test_previous_install.py`, `test_legacy_names.py` | Taking over from an older SongSnap install |
| `test_privacy_offline.py`, `test_quiet_browser.py` | Privacy and local-only mode |

## Server, models and extension

| File | What it checks |
|---|---|
| `test_app_contracts.py` | Routes, uploads, exports, themes and the checks on documents and UI files |
| `test_server_limits.py` | Request size limits and the log buffer |
| `test_restart_recovery.py` | Crashes and restarts of helper processes, the recognizer and devices |
| `test_model_downloads.py`, `test_gpu_pack.py` | Model and GPU pack downloads |
| `test_browser_companion.py`, `test_extension_hello.cjs` | The browser extension's link to the app |
| `test_version.py`, `test_app_icon.py` | The version number is the same in every document; the app icon files |

## Interface

| File | What it checks |
|---|---|
| `test_ui_state.cjs`, `test_ui_interactions.cjs`, `test_ui_method_calls.cjs` | Main-screen states, small interactions, calls to methods that exist |
| `test_panel_labels.py`, `test_i18n_phrases.cjs` | Labels and translations |
| `test_visualization.py`, `test_visual_engine.cjs`, `test_visual_rebase.cjs`, `test_melody_handles.cjs` | The visualizer and its controls |

`app_case.py` is not a test: it holds the base classes for tests that call the app's routes in process.

# Contributing to HearShape

HearShape (`v0.2.0`) is a Windows 10/11 desktop app. Bug reports, fixes and translations are welcome.

## Local Development Setup (Windows 10/11)

1. Install **Python 3.11+** (CI runs the Python tests on 3.11, 3.12, 3.13 and 3.14) and **Node.js 20+** (for JS syntax and visual engine tests).
2. Create a virtual environment and install dependencies:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install --require-hashes -r requirements-lock.txt
   ```
   After changing `requirements.txt`, regenerate the lock with [uv](https://docs.astral.sh/uv/) and commit both files:
   ```powershell
   uv pip compile requirements.txt --universal --generate-hashes --python-version 3.11 -o requirements-lock.txt
   ```
3. Optional: copy `.env.example` to `.env` if you want to configure custom options. **Never commit `.env` or real API keys.**
4. Optional (only when modifying `rust/`): install the Rust toolchain (`rustup` + MSVC build tools) and rebuild the portable native DLL:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\rust\build_native.ps1
   ```
   By default this builds a portable x86-64 baseline DLL (`-C target-cpu=x86-64`, no host-only AVX-512 instructions).

## Verification Checklist Before Opening a PR

Run all checks from the repository root:

```powershell
# 1. Python syntax check
.\.venv\Scripts\python.exe -m py_compile app.py capture.py session_store.py visual_routes.py visual_settings.py melody_routes.py model_manager.py native_dsp.py recognition.py online_melody.py web_ui.py

# 2. Full Python unit, integration, hardening & Rust A/B parity test suite
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v

# 3. JavaScript syntax & visual engine / i18n tests
node --check static/i18n.js
node --check static/wizard.js
node --check static/app.js
node --check static/overlay.js
node --check static/visual-controls.js
node --test tests/test_visual_engine.cjs tests/test_i18n_phrases.cjs tests/test_melody_handles.cjs

# 4. Optional: Rust unit tests, doc tests & strict clippy (if modifying rust/)
powershell -ExecutionPolicy Bypass -File .\rust\build_native.ps1

# 5. Reproducible synthetic benchmark & release packaging
$env:PYTHONUTF8 = '1'; .\.venv\Scripts\python.exe benchmark.py
powershell -ExecutionPolicy Bypass -File .\build_release_zip.ps1
powershell -ExecutionPolicy Bypass -File .\build_exe_and_installer.ps1
```

## Guidelines

- **Privacy & Security First**: Keep the server bound strictly to `127.0.0.1:8000`, preserve Host/Origin checks on mutating routes, never send sensitive data to `/overlay`, and respect both Privacy Mode and Local-Only Mode.
- **Graceful Degradation**: Optional components (YAMNet ONNX, `faster-whisper`, FFmpeg, WebView2, native Rust DLL, cloud API keys) must never be hard requirements for starting HearShape.
- **Zero Secrets in Git**: Confirm `git diff` contains no API tokens, local caches, audio files, or personal paths before committing.
- **Tests by behaviour**: name a test file after what it checks, not after the review or release that prompted it. `tests/README.md` lists what each file covers.
- **One version number**: it lives in `VERSION`. When you change it, update the documents too; `tests/test_version.py` lists whatever disagrees.
- **Focused Changes**: Keep pull requests scoped and include regression tests for bug fixes.

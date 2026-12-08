## What changed and why


## How it was tested

- [ ] `python -m unittest discover -s tests -p "test_*.py"`
- [ ] `node --test tests/test_visual_engine.cjs tests/test_i18n_phrases.cjs tests/test_melody_handles.cjs` (if `static/` changed)
- [ ] `rust\build_native.ps1` (if `rust/` changed)

## Checklist

- [ ] A bug fix comes with a regression test
- [ ] The diff has no API keys, caches, audio files or personal paths
- [ ] Documents were updated if behavior, commands or settings changed

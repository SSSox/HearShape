# HearShape Browser Companion

Optional lightweight extension that reports the **exact URL and title of the currently audible browser tab** directly to local HearShape (`http://127.0.0.1:8000/api/browser-tab`), even when the browser is minimized or audio plays from a background tab.

- **100% Local**: Only contacts `http://127.0.0.1:8000` on your own machine.
- **Zero tracking**: Never reads page content, cookies, or non-audible tabs.
- **Respects Privacy Mode**: Ignored automatically when Privacy Mode is enabled in HearShape settings.
- **Only this extension is accepted**: Chromium browsers give it a fixed id (from the `key` field in `manifest.json`). Firefox assigns its own id, so HearShape follows one Firefox extension at a time; another one is accepted after the current one has been silent for a minute.

## Install in Mozilla Firefox
1. Open `about:debugging#/runtime/this-firefox`
2. Click **Load Temporary Add-on…**
3. Select `browser_extension/manifest.json`

## Install in Google Chrome / Edge / Brave / Opera / Yandex Browser
1. Open `chrome://extensions` (or `edge://extensions`)
2. Enable **Developer mode**
3. Click **Load unpacked**
4. Select the `browser_extension` folder

// First-run wizard: two steps, the recognition mode is asked before anything can be saved.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const STATIC = path.join(__dirname, '..', 'static');

function loadWizard({ pickFolder, libraryIndex } = {}) {
  const requests = [];
  const sb = {
    document: {
      activeElement: null,
      documentElement: { lang: 'ru', dataset: {} },
      body: { appendChild() {}, classList: { add() {}, remove() {}, contains: () => false } },
      createElement: () => ({
        innerHTML: '', hidden: false, attrs: {},
        setAttribute(k, v) { this.attrs[k] = String(v); },
        addEventListener() {}, querySelector: () => null, querySelectorAll: () => [], contains: () => false,
      }),
      getElementById: () => null, querySelector: () => null, querySelectorAll: () => [], dispatchEvent() {},
    },
    localStorage: { getItem: () => null, setItem() {} },
    matchMedia: () => ({ matches: false }),
    setTimeout: () => 0, clearTimeout() {},
    fetch: async (url, opts = {}) => {
      const body = opts.body ? JSON.parse(opts.body) : null;
      requests.push({ url, body });
      if (url === '/api/devices') {
        return { ok: true, status: 200, json: async () => ({ devices: [
          { id: 'default', kind: 'loopback' },
          { id: '7', name: 'Headset Mic', kind: 'microphone' },
        ] }) };
      }
      if (url === '/api/library/pick-folder' && pickFolder) return pickFolder();
      if (url === '/api/library/index' && libraryIndex) return libraryIndex();
      return { ok: true, status: 200, json: async () => body || {} };
    },
    Math, Number, Object, Array, String, Boolean, JSON, Map, Set, Promise,
  };
  sb.window = sb;
  for (const file of ['i18n.js', 'wizard.js']) {
    vm.runInNewContext(fs.readFileSync(path.join(STATIC, file), 'utf8'), sb);
  }
  sb.HearShapeI18n.setLang('en', { silent: true });
  const wiz = sb.HearShapeWizard;
  wiz.syncFromState({ setup_completed: false, app_lang: 'en', offline_mode: true, device: 'default' }, [], null);
  return { wiz, requests };
}

const html = (wiz) => wiz.el.innerHTML;
const nextButton = (wiz) => html(wiz).match(/<button[^>]*id="wizNextBtn"[^>]*>/)[0];
const pressedModes = (wiz) => [...html(wiz).matchAll(/class="wiz-card active" data-wiz-offline="(\d)" aria-pressed="true"/g)].map((m) => m[1]);

test('a fresh profile opens the wizard with two steps', () => {
  const { wiz } = loadWizard();
  assert.equal(wiz.isOpen, true);
  assert.equal(wiz.maxStep, 2);
  assert.match(html(wiz), /Step 1 of 2/);
});

test('nothing is preselected and Next says what it waits for', () => {
  const { wiz } = loadWizard();
  assert.deepEqual(pressedModes(wiz), []);
  assert.match(nextButton(wiz), / disabled/);
  assert.match(html(wiz), /id="wizNextHint"[^>]*>Choose how to recognize music</);
  assert.doesNotMatch(html(wiz), /Back</, 'the first step has nothing to go back to');
});

test('choosing online offers the speech filter, choosing local asks for a music folder', () => {
  const { wiz } = loadWizard();
  wiz.modeChosen = true;
  wiz.draft.offline_mode = false;
  wiz.render();
  assert.deepEqual(pressedModes(wiz), ['0']);
  assert.doesNotMatch(nextButton(wiz), / disabled/);
  assert.doesNotMatch(html(wiz), /wizNextHint/);
  assert.match(html(wiz), /id="wizPrivacyCheck"/);
  assert.doesNotMatch(html(wiz), /wizLibraryPickBtn/);

  wiz.draft.offline_mode = true;
  wiz.render();
  assert.deepEqual(pressedModes(wiz), ['1']);
  assert.match(html(wiz), /without it this mode recognizes no songs/);
  assert.match(html(wiz), /id="wizLibraryPickBtn"/);
  assert.doesNotMatch(html(wiz), /wizPrivacyCheck/);

  wiz.draft.library_dir = 'C:/Music';
  wiz.render();
  assert.doesNotMatch(html(wiz), /without it this mode recognizes no songs/, 'the warning goes once a folder is given');
});

test('local only forced by the environment needs no answer', () => {
  const { wiz } = loadWizard();
  wiz.snapshot.offline_forced_by_env = true;
  wiz.render();
  assert.doesNotMatch(nextButton(wiz), / disabled/);
  assert.match(html(wiz), /data-wiz-offline="0" aria-pressed="false" disabled/);
});

test('the sound step listens to the computer by default and lists microphones by name', async () => {
  const { wiz } = loadWizard();
  await wiz.fetchDiagnostics();
  wiz.modeChosen = true;
  wiz.step = 2;
  wiz.render();
  const page = html(wiz);
  assert.match(page, /Sound check/);
  assert.match(page, /<option value="default" selected>Computer sound/);
  assert.match(page, /<option value="7" >Microphone: Headset Mic<\/option>/);
  assert.match(page, /id="wizSignalFill"/);
  assert.match(page, /id="wizDoneBtn"/);
  assert.doesNotMatch(page, /wizNextBtn/);
});

test('finishing saves the chosen mode, source and speech filter and leaves the settings level alone', async () => {
  const { wiz, requests } = loadWizard();
  wiz.modeChosen = true;
  wiz.draft.offline_mode = false;
  wiz.draft.privacy_mode = true;
  wiz.draft.device = '7';
  await wiz.applyAndFinish('open_app');
  const saved = requests.find((r) => r.url === '/api/config' && 'offline_mode' in (r.body || {}));
  assert.equal(saved.body.offline_mode, false);
  assert.equal(saved.body.privacy_mode, true);
  assert.equal(saved.body.device, '7');
  assert.equal('ui_mode' in saved.body, false);
  assert.ok(requests.some((r) => r.body?.setup_completed === true));
  assert.equal(wiz.isOpen, false);
});

test('without a system folder dialog the local step offers a path field', async () => {
  const { wiz } = loadWizard({ pickFolder: () => ({ ok: false, status: 501, json: async () => ({ supported: false }) }) });
  wiz.modeChosen = true;
  wiz.draft.offline_mode = true;
  wiz.render();
  let pickHandler;
  wiz.el.querySelector = (sel) => (sel === '#wizLibraryPickBtn'
    ? { addEventListener: (_e, fn) => { pickHandler = fn; } } : null);
  wiz.bindEvents();
  await pickHandler();
  assert.match(html(wiz), /id="wizLibraryInput"/);
  assert.match(html(wiz), /Enter the path manually/);
});

test('a folder the server refused leaves the music warning in place', async () => {
  const { wiz } = loadWizard({ libraryIndex: () => ({ ok: false, status: 400, json: async () => ({ message: 'Folder not found' }) }) });
  wiz.modeChosen = true;
  wiz.draft.offline_mode = true;
  await wiz.triggerLibraryIndex('C:/Nope');
  assert.equal(wiz.draft.library_dir, '');
  assert.match(html(wiz), /without it this mode recognizes no songs/);
  assert.match(html(wiz), /Folder not found/);
});

test('running the wizard again before the visual settings arrive leaves them alone', async () => {
  const { wiz, requests } = loadWizard();
  wiz.close({ cancelled: true });
  wiz.syncFromState({ setup_completed: true, app_lang: 'en', offline_mode: false, device: 'default' }, [], null);
  wiz.open(1);
  await wiz.applyAndFinish('open_app');
  assert.equal(requests.some((r) => r.url === '/api/visual'), false, 'an unknown profile and FPS must not be overwritten with defaults');
  assert.ok(requests.some((r) => r.body?.setup_completed === true));
});

test('the first run still settles the visualizer on its defaults', async () => {
  const { wiz, requests } = loadWizard();
  wiz.modeChosen = true;
  await wiz.applyAndFinish('open_app');
  const vis = requests.find((r) => r.url === '/api/visual');
  assert.deepEqual(JSON.parse(JSON.stringify(vis.body.visual_patch)), { profile: 'auto', fps: 60 });
});

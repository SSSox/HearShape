// Small interactions on the main screen: keys, drag and drop, previews, drafts; each test drives the shipped function.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const read = (name) => fs.readFileSync(path.join(__dirname, '..', 'static', name), 'utf8').replace(/\r\n/g, '\n');
const app = read('app.js');
const slice = (source, from, to) => {
  const start = source.indexOf(from);
  assert.notEqual(start, -1, from);
  return source.slice(start, source.indexOf(to, start));
};
const tick = () => new Promise((resolve) => setImmediate(resolve));

test('pressing preview twice while it loads never leaves a second player running', async () => {
  const playing = new Set();
  const pending = [];
  class Audio {
    play() { playing.add(this); return Promise.resolve(); }
    pause() { playing.delete(this); }
  }
  const button = {};
  const code = `let melodyPreviewAudio = null, melodyPreviewObjectUrl = '', melodyPreviewStopAt = 0, melodyPreviewRaf = 0;
    const melodyBufSnapshotId = 'snap', selectedMelodyFile = null, uiSessionToken = '';
    ${slice(app, '  function stopMelodyPreview()', '  function getActiveMelodyWaveState()')}
    ${slice(app, '  async function toggleMelodySlicePreview()', '  function ')}
    return toggleMelodySlicePreview;`;
  const toggle = new Function('byId', 'getActiveMelodyWaveState', 'drawMelodyWaveform', 'setActionFeedback',
    'loadBufferWaveform', 'fetch', 'Audio', 'URL', 'requestAnimationFrame', 'cancelAnimationFrame', code)(
    () => button, () => ({ isFile: false, dur: 10, startSec: 0, endSec: 10 }), () => {}, () => {}, async () => {},
    () => new Promise((resolve) => pending.push(resolve)), Audio,
    { createObjectURL: () => 'blob:x', revokeObjectURL() {} }, () => 1, () => {});
  const reply = { ok: true, blob: async () => ({}) };

  toggle(); // load
  toggle(); // stop before it arrived
  toggle(); // load again
  pending.forEach((resolve) => resolve(reply));
  for (let i = 0; i < 5; i += 1) await tick();
  assert.equal(playing.size, 1);
  toggle();
  assert.equal(playing.size, 0);
});

test('the sensitivity slider is not overwritten by server state while dragged', () => {
  const slider = { value: '40', dataset: { dragging: '1' } };
  const number = { value: '40' };
  const body = slice(app, "      const slider = byId('sensitivitySlider');", '      syncSceneStdBar();');
  const sync = new Function('byId', 'document', 'pct', body);
  const byId = (id) => (id === 'sensitivitySlider' ? slider : number);
  sync(byId, {}, 65);
  assert.deepEqual([slider.value, number.value], ['40', '40']);
  delete slider.dataset.dragging;
  sync(byId, {}, 65);
  assert.deepEqual([slider.value, number.value], ['65', '65']);
});

test('adaptive contrast leaves colours it cannot parse as they are', () => {
  const readable = new Function(`${slice(read('overlay-layout.js'), '  function readable(', '  class OverlayLayout')}\nreturn readable;`)();
  for (const color of ['red', '#abc', 'rgb(1, 2, 3)', 'hsl(10 20% 30%)']) assert.equal(readable(color, true), color);
  assert.match(readable('#000000', true), /^rgb\(\d+ \d+ \d+\)$/);
});

test('a theme copy or a closed preview leaves no unseen draft behind', () => {
  global.window = global.window || {};
  global.location = global.location || { origin: 'http://127.0.0.1:8000', search: '' };
  require('../static/visual-presets.js');
  require('../static/visual-controls.js');
  const Controls = global.window.HearShapeVisualControls;
  const controls = Object.create(Controls.prototype);
  Object.assign(controls, { obsDraft: { mode: 'orb' }, obsDraftDirty: false, obsDraftThemeName: 'A', obsPublishError: 'x' });
  controls.dropCleanDraft();
  assert.deepEqual([controls.obsDraft, controls.obsDraftThemeName, controls.obsPublishError], [null, '', '']);
  Object.assign(controls, { obsDraft: { mode: 'orb' }, obsDraftDirty: true });
  controls.dropCleanDraft();
  assert.notEqual(controls.obsDraft, null);
});

test('R starts recognition only as a plain key press outside fields and the wizard', () => {
  const body = { classList: { contains: (name) => name === 'wizard-open' && body.wizard } };
  const isHotkey = new Function('document', `${slice(app, '  function isIdentifyHotkey(e)', '  document.addEventListener')}
    return isIdentifyHotkey;`)({ body });
  const page = { closest: () => null };
  const field = { closest: () => ({}) };
  assert.equal(isHotkey({ key: 'r', target: page }), true);
  assert.equal(isHotkey({ key: 'К', target: page }), true);
  assert.equal(isHotkey({ key: 'r', ctrlKey: true, target: page }), false, 'Ctrl+R reloads the page');
  assert.equal(isHotkey({ key: 'r', repeat: true, target: page }), false, 'a held key');
  assert.equal(isHotkey({ key: 'r', target: field }), false, 'typing in a field');
  body.wizard = true;
  assert.equal(isHotkey({ key: 'r', target: page }), false, 'the setup wizard is open');
});

test('a file dropped beside the drop zone is not opened by the browser', () => {
  const block = new Function(`${slice(app, '  function blockStrayFileDrop(e)', '  window.addEventListener')}
    return blockStrayFileDrop;`)();
  const drop = (types, target) => {
    const event = { dataTransfer: { types }, target, prevented: false, preventDefault() { this.prevented = true; } };
    block(event);
    return event.prevented;
  };
  assert.equal(drop(['Files'], { closest: () => null }), true);
  assert.equal(drop(['text/plain'], { closest: () => null }), false, 'dragged text keeps working');
  assert.equal(drop(['Files'], { closest: () => ({}) }), false, 'a file input takes the file itself');
});

test('settings that failed to save are sent again instead of being dropped', async () => {
  const controls = read('visual-controls.js');
  const timers = [];
  const posted = [];
  let online = false;
  const fetch = async (url, options) => {
    if (!options) return { ok: true, json: async () => ({}) };
    if (!online) throw new Error('offline');
    posted.push(JSON.parse(options.body));
    return { ok: true, json: async () => ({ visual: { fps: 30 } }) };
  };
  const save = new Function('fetch', 'setTimeout', 'clearTimeout', 'rebase', 'SAVE_RETRY_MS', 'SAVE_RETRY_LIMIT',
    `return { ${slice(controls, '    async save() {', '\n  }\n')} }.save;`)(
    fetch, (fn) => { timers.push(fn); return timers.length; }, () => {}, (a, b, c) => c, 3000, 5);
  const self = {
    save, pending: { visual: { fps: 30 } }, version: 1, synced: null, config: {}, saving: false,
    visualizer: { syncVisualState() {} }, refresh() {}, apply() {}, setStatusText() {},
  };
  await self.save();
  assert.deepEqual(self.pending, { visual: { fps: 30 } }, 'the failed group is still waiting');
  assert.equal(timers.length, 1, 'one delayed retry, not a tight loop');
  online = true;
  await timers[0]();
  assert.deepEqual(posted, [{ visual: { fps: 30 } }]);
  assert.deepEqual(self.pending, {});
});

test('the setup wizard cannot be dismissed while it is saving', () => {
  const wizard = read('wizard.js');
  const close = new Function('document', 'fetch',
    `return { ${slice(wizard, '    close({ cancelled = false } = {}) {', '    async applyAndFinish')} }.close;`)(
    { body: { classList: { remove() {} } } }, async () => ({}));
  const self = { close, isOpen: true, saving: true, el: { hidden: false } };
  self.close({ cancelled: true });
  assert.equal(self.isOpen, true);
  self.saving = false;
  self.close({ cancelled: true });
  assert.equal(self.isOpen, false);
});

test('overlay keys: Escape in a field does not close the widget, the Russian layout toggles editing', () => {
  const overlay = read('overlay.js');
  const keys = new Function(`${slice(overlay, '  function inField(event)', '  function toggleEditOnKey')}
    return { inField, isEditHotkey };`)();
  const page = { closest: () => null };
  const field = { closest: () => ({}) };
  assert.equal(keys.isEditHotkey({ key: 'у', target: page }), true);
  assert.equal(keys.isEditHotkey({ key: 'e', target: field }), false);
  assert.equal(keys.isEditHotkey({ key: 'e', ctrlKey: true, target: page }), false);
  assert.match(overlay, /event\.key==='Escape'\)\{\s*if\(inField\(event\)\)\{event\.target\.blur\(\);return;\}/);
  assert.equal((overlay.match(/addEventListener\('keydown',toggleEditOnKey\)/g) || []).length, 2);
});

test('Escape leaves the settings page but not while a field, a list or the wizard uses the key', () => {
  const state = { open: true, wizard: false };
  const document = { body: { classList: { contains: () => state.wizard } } };
  const byId = () => ({ classList: { contains: () => state.open } });
  const isEscape = new Function('document', 'byId', `${slice(app, '  function isSettingsEscape(e)', '  document.addEventListener')}
    return isSettingsEscape;`)(document, byId);
  const page = { closest: () => null };
  assert.equal(isEscape({ key: 'Escape', target: page }), true);
  assert.equal(isEscape({ key: 'Escape', target: { closest: () => ({}) } }), false, 'a select closes its own list');
  assert.equal(isEscape({ key: 'Escape', target: page, defaultPrevented: true }), false);
  assert.equal(isEscape({ key: 'a', target: page }), false);
  state.wizard = true;
  assert.equal(isEscape({ key: 'Escape', target: page }), false);
  state.wizard = false; state.open = false;
  assert.equal(isEscape({ key: 'Escape', target: page }), false);
});

test('a history row is not a button, because it holds a checkbox and a button', () => {
  assert.match(app, /const mainRow = element\('div', 'history-main-row'\);\s*mainRow\.setAttribute\('role', 'button'\);\s*mainRow\.tabIndex = 0;/);
  assert.doesNotMatch(app, /element\('button', 'history-main-row'\)/);
});

test('a history row is redrawn when the interface language changes', () => {
  const line = app.split('\n').find((l) => l.includes('const rowSig = '));
  assert.ok(line, 'rowSig line');
  const sigFor = (lang) => new Function('window', 'song', 'prefs', `${line.trim()} return rowSig;`)(
    { HearShapeI18n: { getLang: () => lang } }, { title: 'Song', lookup_kind: 'retroactive' }, {});
  assert.notEqual(sigFor('ru'), sigFor('en'));
});

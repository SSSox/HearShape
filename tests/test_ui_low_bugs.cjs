// Small interface defects from the bug review: each test drives the shipped function.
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

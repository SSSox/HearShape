const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');

const source = fs.readFileSync(path.join(__dirname, '..', 'static', 'app.js'), 'utf8').replace(/\r\n/g, '\n');
const start = source.indexOf('function setupMelodyWaveformDrag');
const body = source.slice(start, source.indexOf('\n  setupMelodyWaveformDrag();', start));

const element = () => {
  const listeners = {};
  return {
    addEventListener: (type, fn) => { listeners[type] = fn; },
    fire: (type, event) => listeners[type]?.({ preventDefault() {}, pointerId: 1, ...event }),
    getBoundingClientRect: () => ({ left: 100, width: 300 }),
    setPointerCapture() {},
  };
};

function setup() {
  const nodes = { melodyWaveCanvas: element(), melodyStartHandle: element(), melodyEndHandle: element() };
  const sInp = { value: '0' }, eInp = { value: '30' };
  const state = () => ({ dur: 30, startSec: Number(sInp.value), endSec: Number(eInp.value), sInp, eInp });
  new Function('byId', 'getActiveMelodyWaveState', 'setMelodyRangeError', 'drawMelodyWaveform', `${body}\nsetupMelodyWaveformDrag();`)(
    id => nodes[id], state, () => {}, () => {});
  return { ...nodes, sInp, eInp };
}

test('dragging the start handle with the pointer moves the start of the selection', () => {
  const ui = setup();
  ui.melodyStartHandle.fire('pointerdown', { clientX: 100 });
  ui.melodyWaveCanvas.fire('pointermove', { clientX: 200 });
  assert.strictEqual(ui.sInp.value, '10');
  assert.strictEqual(ui.eInp.value, '30');
});

test('dragging the end handle moves the end and releasing stops the drag', () => {
  const ui = setup();
  ui.melodyEndHandle.fire('pointerdown', { clientX: 400 });
  ui.melodyWaveCanvas.fire('pointermove', { clientX: 300 });
  ui.melodyWaveCanvas.fire('pointerup', {});
  ui.melodyWaveCanvas.fire('pointermove', { clientX: 150 });
  assert.strictEqual(ui.eInp.value, '20');
  assert.strictEqual(ui.sInp.value, '0');
});

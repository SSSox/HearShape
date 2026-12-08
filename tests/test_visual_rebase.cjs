'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');

global.window = {};
global.location = { search: '', origin: 'http://127.0.0.1:8000', host: '127.0.0.1:8000' };
require('../static/visual-presets.js');
require('../static/visual-controls.js');
const Controls = global.window.HearShapeVisualControls;

test('a panel edit keeps changes made in another editor meanwhile', () => {
  const base = { fps: 60, x: 1, placements: { orb: 1, track: 2 } };
  const fresh = { fps: 60, x: 500, placements: { orb: 9, track: 2 } };
  const next = { fps: 30, x: 1, placements: { orb: 1, track: 3 } };
  assert.deepEqual(Controls.rebase(fresh, base, next), { fps: 30, x: 500, placements: { orb: 9, track: 3 } });
});

test('clearing a nested map or removing a key is still a change', () => {
  const base = { itemBoxes: { orb: 1 }, extra: true };
  assert.deepEqual(Controls.rebase(base, base, { itemBoxes: {} }), { itemBoxes: {} });
});

test('saving sends the rebased group', async () => {
  const panel = Object.create(Controls.prototype);
  const sent = [];
  panel.config = { overlay: { fps: 60, x: 1 } };
  panel.config.overlay.fps = 30;
  Object.assign(panel, { saving: false, pending: { overlay: { ...panel.config.overlay } }, version: 1, refresh() {}, apply() {} });
  global.fetch = async (_url, options) => {
    if (options.method !== 'POST') return { ok: true, json: async () => ({ overlay: { fps: 60, x: 500 } }) };
    sent.push(JSON.parse(options.body));
    return { ok: true, json: async () => ({ overlay: { fps: 30, x: 500 } }) };
  };
  await panel.save();
  assert.deepEqual(sent, [{ overlay: { fps: 30, x: 500 } }]);
});

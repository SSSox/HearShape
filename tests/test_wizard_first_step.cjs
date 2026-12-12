// First-run wizard, step 1: the recognition mode is asked before a quick start is possible.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const wizard = fs.readFileSync(path.join(__dirname, '..', 'static', 'wizard.js'), 'utf8').replace(/\r\n/g, '\n');
const from = wizard.indexOf('    renderStepBody() {');
const to = wizard.indexOf('      if (this.step === 2) {', from);
assert.ok(from !== -1 && to !== -1);
const body = wizard.slice(from + '    renderStepBody() {'.length, to);
const renderStepOne = new Function('escHtml', 'i18n', `return function () {${body}};`)((text) => String(text), () => null);

const nextSource = wizard.match(/\n    canGoNext\(\) \{([\s\S]*?)\n    \}\n/)[1];
const canGoNext = (state) => new Function(nextSource).call({ step: 1, saving: false, modeChosen: false, snapshot: {}, ...state });

test('Next waits for the recognition mode on step 1 only', () => {
  assert.match(wizard, /id="wizNextBtn" \$\{this\.canGoNext\(\) \? '' : 'disabled'\}/);
  assert.equal(canGoNext({}), false);
  assert.equal(canGoNext({ modeChosen: true }), true);
  assert.equal(canGoNext({ snapshot: { offline_forced_by_env: true } }), true);
  assert.equal(canGoNext({ step: 2 }), true);
  assert.equal(canGoNext({ modeChosen: true, saving: true }), false);
});

const page = (extra = {}) => renderStepOne.call({
  step: 1, saving: false, modeChosen: false, snapshot: {},
  draft: { app_lang: 'en', ui_mode: 'standard', offline_mode: true, library_dir: '' },
  t: (key) => key,
  ...extra,
});
const startButton = (html) => html.match(/<button[^>]*id="wizStartNowBtn"[^>]*>/)[0];
const activeCards = (html) => [...html.matchAll(/class="wiz-card active" data-wiz-offline="(\d)"/g)].map((m) => m[1]);

test('nothing is preselected and a quick start waits for the answer', () => {
  const html = page();
  assert.deepEqual(activeCards(html), []);
  assert.match(startButton(html), / disabled/);
  assert.match(html, /wizard\.start_now_pick/);
  assert.doesNotMatch(html, /wizard\.start_now_warn/);
});

test('online recognition allows a quick start without the empty-library warning', () => {
  const html = page({ modeChosen: true, draft: { app_lang: 'en', ui_mode: 'standard', offline_mode: false, library_dir: '' } });
  assert.deepEqual(activeCards(html), ['0']);
  assert.doesNotMatch(startButton(html), / disabled/);
  assert.match(html, /wizard\.step4\.online_title<\/small>/);
  assert.doesNotMatch(html, /wizard\.start_now_warn/);
});

test('local only warns when there is no music of one\'s own', () => {
  const chosen = { modeChosen: true };
  assert.match(page(chosen), /wizard\.start_now_warn/);
  assert.deepEqual(activeCards(page(chosen)), ['1']);
  const withLibrary = page({ ...chosen, draft: { app_lang: 'en', ui_mode: 'standard', offline_mode: true, library_dir: 'C:/Music' } });
  assert.doesNotMatch(withLibrary, /wizard\.start_now_warn/);
});

test('a quick start saves the mode that was picked', () => {
  assert.match(wizard, /ui_mode: 'standard',\n\s+offline_mode: Boolean\(this\.draft\.offline_mode\),/);
});

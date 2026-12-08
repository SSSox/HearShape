// Main-screen states: what the user is told while no track is confirmed.
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');

const source = fs.readFileSync(path.join(__dirname, '..', 'static', 'app.js'), 'utf8').replace(/\r\n/g, '\n');
const i18n = require('../static/i18n.js');

const start = source.indexOf('  function needsCatalogHint(');
const body = source.slice(start, source.indexOf('  function renderTrackHint(', start));
const { needsCatalogHint, searchView } = new Function('tr', `${body}\nreturn { needsCatalogHint, searchView };`)(
  (key) => i18n.t(key, null, 'ru'));

const empty = { offline_mode: true, setup_completed: true, library_status: { indexed: 0 } };

test('the catalog hint shows only while local-only mode meets an empty catalog', () => {
  assert.equal(needsCatalogHint(empty), true);
  assert.equal(needsCatalogHint({ ...empty, current: { title: 'From Windows' } }), false);
  assert.equal(needsCatalogHint({ ...empty, offline_mode: false }), false);
  assert.equal(needsCatalogHint({ ...empty, library_status: { indexed: 3 } }), false);
  assert.equal(needsCatalogHint({ ...empty, library_status: { indexed: 0, indexing: true } }), false);
  // Unfinished setup keeps the server local whatever the stored switch says.
  assert.equal(needsCatalogHint({ ...empty, offline_mode: false, setup_completed: false }), true);
  assert.equal(needsCatalogHint({ offline_mode: true }), false);
  assert.equal(needsCatalogHint(null), false);
});

test('not found and no network are explained, other states keep the usual title', () => {
  assert.equal(searchView({ search_state: 'not_found' }).title, 'Трек не найден');
  assert.match(searchView({ search_state: 'not_found', offline_mode: true }).desc, /Только локально/);
  assert.equal(searchView({ search_state: 'network' }).title, 'Нет связи с Shazam');
  for (const data of [{}, null, { search_state: '' }, { search_state: 'searching' }, { search_state: 'unknown' }]) {
    assert.equal(searchView(data).title, '');
    assert.equal(searchView(data).hint, '');
  }
});

test('a confirmed track or speech is never replaced by a search message', () => {
  const song = { title: 'A', artist: 'B' };
  assert.equal(searchView({ search_state: 'network', current: song }).title, '');
  assert.equal(searchView({ current: song, hint: { title: 'Other' } }).hint, '');
  assert.equal(searchView({ search_state: 'not_found', scene: { dominant: { type: 'speech' } } }).title, '');
});

test('a preliminary hint is shown as given and tolerates missing parts', () => {
  assert.equal(searchView({ hint: { artist: 'Кино', title: 'Звезда', source: 'Spotify' } }).hint, 'Кино — Звезда · Spotify');
  assert.equal(searchView({ hint: { title: ' Звезда ' } }).hint, 'Звезда');
  assert.equal(searchView({ hint: { artist: 'Кино' } }).hint, '');
  assert.equal(searchView({ hint: null }).hint, '');
});

test('a short quiet moment does not raise the no-signal warning', () => {
  const from = source.indexOf('  const QUIET_AFTER_MS');
  const code = source.slice(from, source.indexOf('  function updateAudioSourceDiagnostics(', from));
  const { noteSignalFrame, heardRecently } = new Function(`${code}
return { noteSignalFrame, heardRecently };`)();
  assert.equal(heardRecently(10000), false);
  noteSignalFrame({ rms: 0.2, silent: false }, 10000);
  noteSignalFrame({ rms: 0.0, silent: true }, 11000);
  assert.equal(heardRecently(11000), true);
  assert.equal(heardRecently(14500), false);
});

test('every new interface string exists in each language and only Russian uses Cyrillic', () => {
  const keys = Object.keys(i18n.DICT.ru).filter((key) => /^(main\.empty|search|overlay\.standalone|orb\.preview|wizard\.start_now)\./.test(key));
  assert.ok(keys.length >= 18);
  for (const lang of i18n.LOCALES) {
    for (const key of keys) {
      assert.ok(i18n.DICT[lang][key], `${lang} ${key}`);
      if (lang !== 'ru') assert.doesNotMatch(i18n.DICT[lang][key], /[а-яё]/i, `${lang} ${key}`);
    }
  }
});

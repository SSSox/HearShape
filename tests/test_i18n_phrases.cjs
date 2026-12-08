const test = require('node:test');
const assert = require('node:assert');
const { translate } = require('../static/i18n-phrases.js');

test('Russian source text is shown in English', () => {
  assert.strictEqual(translate('Общий масштаб'), 'Overall scale');
  assert.strictEqual(translate('Гроза / Гром'), 'Thunderstorm');
});

test('values inside a sentence survive translation', () => {
  assert.strictEqual(translate('Участок: 1.5 с – 4.0 с (из 20.0 с)'), 'Selection: 1.5 s – 4.0 s (of 20.0 s)');
  assert.strictEqual(translate('Добавлено в подборку «Night drive»'), 'Added to «Night drive»');
});

test('text without Cyrillic is untouched and translating twice changes nothing', () => {
  assert.strictEqual(translate('Calculated Grace'), 'Calculated Grace');
  const once = translate('Сверка окон: Стиль Aurora · Палитра Авто · v1 · Окна синхронны со Сферой');
  assert.strictEqual(translate(once), once);
  assert.doesNotMatch(once, /[а-яё]/i);
});

test('a bracket inside a value does not shift the numbers around it', () => {
  const line = translate('[ДО] Ведущий сигнал: Малый барабан (короткая кромка) (44%) · Бочка 10% · Бас 20% · до 60 FPS');
  assert.strictEqual(line, '[BEFORE] Lead signal: Snare (short edge) (44%) · Kick 10% · Bass 20% · up to 60 FPS');
});

test('warnings joined with a dot are each translated', () => {
  const line = translate('«Отключить вспышки» сдерживает яркие искры и световые всплески · Включено «Соло слоя»: показывается только «Искры»');
  assert.doesNotMatch(line, /[а-яё]/i);
});

test('names stay as written while the sentence around them is translated', () => {
  const keep = (name) => `\u2063${name}\u2063`;
  assert.strictEqual(translate(`Найдено: ${keep('Zivert')} — ${keep('Ветер')}`), `Found: ${keep('Zivert')} — ${keep('Ветер')}`);
  assert.strictEqual(translate('Найдено: Кино — Звезда').startsWith('Found: '), true);
  assert.strictEqual(translate('Добавлено в подборку «Мой пресет»'), 'Added to «Мой пресет»');
});

test('browser settings from the previous name are copied only once', () => {
  const store = new Map([['songsnap_obs_draft_v1', 'draft']]);
  const localStorage = new Proxy({
    getItem: (key) => (store.has(key) ? store.get(key) : null),
    setItem: (key, value) => store.set(key, String(value)),
  }, { ownKeys: () => [...store.keys()], getOwnPropertyDescriptor: () => ({ enumerable: true, configurable: true }) });
  const source = require('node:fs').readFileSync(require('node:path').join(__dirname, '..', 'static', 'i18n.js'), 'utf8');
  const load = () => require('node:vm').runInNewContext(source, { window: {}, localStorage });
  load();
  assert.strictEqual(store.get('hearshape_obs_draft_v1'), 'draft');
  store.delete('hearshape_obs_draft_v1');
  load();
  assert.strictEqual(store.has('hearshape_obs_draft_v1'), false);
});

test('named placeholders are filled in', () => {
  const { translate } = require('../static/i18n-phrases.js');
  assert.equal(translate('Итог: Плавно · до 60 FPS'), 'Effective: Smooth · up to 60 FPS');
  assert.equal(translate('Шаг 2 из 4'), 'Step 2 of 4');
});

test('track names in the lyrics card are not translated', () => {
  const line = translate('Сейчас играет другой трек (⁣Сплин⁣ — ⁣Тишина⁣)');
  assert.match(line, /Сплин.*Тишина/);
  assert.doesNotMatch(line, /Silence|Сейчас играет/);
});

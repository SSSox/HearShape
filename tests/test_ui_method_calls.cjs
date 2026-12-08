// A call to a method that does not exist throws at click time and silently drops the change.
const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const path = require('node:path');

const read = name => fs.readFileSync(path.join(__dirname, '..', 'static', name), 'utf8');

test('every VisualControls method that is called exists', () => {
  const source = read('visual-controls.js');
  // Class members sit at four spaces of indentation.
  const known = new Set([...source.matchAll(/^    (?:(?:async|static|get|set)\s+)?(\w+)\(.*\{/gm)].map(match => match[1]));
  for (const [, name] of source.matchAll(/this\.(\w+)\s*=[^=]/g)) known.add(name);
  const called = [
    ...source.matchAll(/\bthis\.(\w+)\(/g),
    ...read('app.js').matchAll(/\bvisualControls\??\.(\w+)\(/g),
  ].map(match => match[1]);
  assert.deepEqual([...new Set(called.filter(name => !known.has(name)))], []);
});

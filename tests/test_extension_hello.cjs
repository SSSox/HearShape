// The browser extension sends tab addresses only to a server that answers as HearShape.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '..', 'browser_extension', 'background.js'), 'utf8');

async function run(helloReply) {
  const posts = [];
  const listener = { addListener() {} };
  const sandbox = {
    URL, Date, JSON, Promise, String, Number, Boolean, Array,
    navigator: { userAgent: 'Chrome' },
    setInterval() {},
    chrome: {
      tabs: {
        query: async () => [{ url: 'https://example.com/watch?v=1', title: 'Private tab', active: true }],
        onUpdated: listener, onActivated: listener, onRemoved: listener,
      },
    },
    fetch: async (url, options = {}) => {
      if (options.method === 'POST') { posts.push(url); return { ok: true }; }
      return helloReply();
    },
  };
  vm.runInNewContext(source, sandbox);
  for (let i = 0; i < 20; i += 1) await new Promise((resolve) => setImmediate(resolve));
  return posts;
}

test('a tab is reported to HearShape', async () => {
  const posts = await run(async () => ({ ok: true, json: async () => ({ app: 'HearShape' }) }));
  assert.deepEqual(posts, ['http://127.0.0.1:8000/api/browser-tab']);
});

test('a tab is not reported to another program on the same port', async () => {
  assert.deepEqual(await run(async () => ({ ok: true, json: async () => ({ detail: 'Not Found' }) })), []);
  assert.deepEqual(await run(async () => ({ ok: false, json: async () => ({}) })), []);
  assert.deepEqual(await run(async () => { throw new Error('refused'); }), []);
});

test('login and session parameters are dropped from the reported address', async () => {
  const sent = [];
  const listener = { addListener() {} };
  const sandbox = {
    URL, Date, JSON, Promise, String, Number, Boolean, Array,
    navigator: { userAgent: 'Chrome' },
    setInterval() {},
    chrome: {
      tabs: {
        query: async () => [{ url: 'https://example.com/watch?v=abc&id_token=1&sessionid=2&access-token=3&t=42#x', title: 'Tab', active: true }],
        onUpdated: listener, onActivated: listener, onRemoved: listener,
      },
    },
    fetch: async (url, options = {}) => {
      if (options.method === 'POST') { sent.push(JSON.parse(options.body).url); return { ok: true }; }
      return { ok: true, json: async () => ({ app: 'HearShape' }) };
    },
  };
  vm.runInNewContext(source, sandbox);
  for (let i = 0; i < 20; i += 1) await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(sent, ['https://example.com/watch?v=abc&t=42']);
});

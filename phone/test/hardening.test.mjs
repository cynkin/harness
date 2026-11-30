// The security review's phone-side fixes: pair link rules, weak password settings and salt pinning,
// grant (no proof kept), laptop epoch / c, the app lock, the artifact page cleaner, the CSP.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, statSync, mkdtempSync } from 'node:fs';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { relayOk, createTransport, newKeys, boxKey, seal, open, b64, unb64, utf8, text, parsePairLink, pair } from '../../cuse/app/ui/transport.js';
import { createLock } from '../web-extra/lock.js';
import { phoneSafeHtml } from '../web-extra/safe-page.js';
import { build, CSP } from '../build-web.mjs';

const until = async (fn, n = 300) => { for (let i = 0; i < n; i++) { if (await fn()) return; await new Promise((r) => setTimeout(r, 2)); } throw new Error('timed out'); };

class FakeSocket {
  constructor(url) { this.url = url; this.sent = []; this.closed = false; }
  send(s) { this.sent.push(s); }
  close() { this.closed = true; this.onclose && this.onclose(); }
  open() { this.onopen && this.onopen(); }
  recv(obj) { this.onmessage && this.onmessage({ data: typeof obj === 'string' ? obj : JSON.stringify(obj) }); }
}

async function setup({ store = new Map(), askPassword, toast } = {}) {
  const phone = await newKeys();
  const pc = await newKeys();
  const key = await boxKey(phone.priv, pc.pub);
  const kv = { get: async (k) => store.get(k), set: async (k, v) => { store.set(k, v); }, del: async (k) => { store.delete(k); } };
  const socks = [];
  const t = createTransport({
    pairing: { relay: 'https://r.example', room: 'room1', pc: b64(pc.pub), device: 'dev1', keys: phone },
    store: kv, socket: (u) => { const s = new FakeSocket(u); socks.push(s); return s; }, askPassword, toast, retry: [5, 20],
  });
  let pcn = 0;
  const h = {
    t, socks, store,
    get sock() { return socks[socks.length - 1]; },
    goUp() { h.sock.open(); h.sock.recv({ t: 'pc', on: true }); },
    sentMsgs(s = h.sock) { return s.sent.map((x) => JSON.parse(text(open(key, unb64(JSON.parse(x).box))))); },
    pcSend(msg, n) { h.sock.recv({ t: 'msg', box: b64(seal(key, JSON.stringify({ n: n ?? ++pcn, ...msg }))) }); },
    resetPcN() { pcn = 0; },
  };
  h.goUp();
  return h;
}

// ------------------------------------------------------------------ M5
test('parsePairLink: https relays, and http only for 127.0.0.1, localhost and 10.0.2.2 with a port', async () => {
  const k = b64(new Uint8Array(32));
  const link = (r) => 'cuse://pair#' + b64(utf8(JSON.stringify({ v: 2, r, m: 'roomX', k, p: 'tok', c: 'ABCDE12345' })));
  for (const r of ['https://relay.example', 'https://relay.example/', 'http://127.0.0.1:8787', 'http://localhost:8787', 'http://10.0.2.2:8787']) assert.ok(parsePairLink(link(r)), r);
  for (const r of ['http://relay.example', 'http://relay.example:8787', 'http://127.0.0.1', 'http://localhost', 'http://10.0.2.3:8787', 'http://127.0.0.1.evil.com:80', 'http://localhost:80@evil.com', 'https://u:p@relay.example', 'ftp://relay.example', 'ws://127.0.0.1:1', 'https://', 'relay.example']) assert.equal(parsePairLink(link(r)), null, r);
  assert.equal(relayOk('http://10.0.2.2:1'), true);
  await assert.rejects(pair({ r: 'http://evil.example:80', m: 'm', k, p: 't', c: 'c' }, { store: new Map(), socket: () => { throw new Error('opened'); } }), /not a cuse pairing link/);
});

test('weak password settings are refused: few iterations, a short salt', async () => {
  const toasts = [];
  let asked = 0;
  const h = await setup({ toast: (t) => toasts.push(t), askPassword: async () => { asked++; return { password: 'x' }; } });
  for (const data of [
    { need: 'password', salt: b64(new Uint8Array(16).fill(1)), iterations: 599999 },
    { need: 'password', salt: b64(new Uint8Array(15).fill(1)), iterations: 600000 },
    { need: 'password', salt: '', iterations: 600000 },
  ]) {
    const before = h.sentMsgs().length;
    const p = h.t.api('POST', '/api/policy', {});
    p.catch(() => {});
    await until(() => h.sentMsgs().length === before + 1);
    h.pcSend({ k: 'res', id: h.sentMsgs().at(-1).id, status: 428, data });
    await assert.rejects(p, /weak password settings; not sent/);
    assert.equal(h.sentMsgs().length, before + 1);   // no proof was sent
  }
  assert.equal(asked, 0);
  assert.equal(toasts.filter((t) => /weak password settings; not sent/.test(t)).length, 3);
  h.t.close();
});

test('the first salt is pinned with the pairing; a different salt later is refused', async () => {
  const salt1 = b64(new Uint8Array(16).fill(1)), salt2 = b64(new Uint8Array(16).fill(2));
  let asked = 0;
  const h = await setup({ askPassword: async () => { asked++; return { password: 'pw' }; } });
  const first = h.t.api('POST', '/api/policy', {});
  await until(() => h.sentMsgs().length === 1);
  h.pcSend({ k: 'res', id: h.sentMsgs()[0].id, status: 428, data: { need: 'password', salt: salt1, iterations: 600000 } });
  await until(() => h.sentMsgs().length === 2);
  assert.equal(h.store.get('pairing').salt, salt1);   // stored with the pairing
  h.pcSend({ k: 'res', id: h.sentMsgs()[1].id, status: 200, data: {} });
  await first;
  const again = h.t.api('POST', '/api/rules', {});
  again.catch(() => {});
  await until(() => h.sentMsgs().length === 3);
  h.pcSend({ k: 'res', id: h.sentMsgs()[2].id, status: 428, data: { need: 'password', salt: salt2, iterations: 600000 } });
  await assert.rejects(again, /weak password settings; not sent/);
  assert.equal(asked, 1);
  assert.equal(h.sentMsgs().length, 3);
  h.t.close();
});

// ------------------------------------------------------------------ L1
test('a laptop epoch: the first message sets it, a message with another e is refused', async () => {
  const h = await setup();
  const seen = [];
  h.t.openStream((m) => seen.push(m), () => {});
  await until(() => h.sentMsgs().some((m) => m.k === 'sub'));
  const c = h.sentMsgs().find((m) => m.k === 'sub').c;
  assert.ok(typeof c === 'string' && c.length >= 8);
  h.pcSend({ k: 'events', list: [{ a: 1 }], e: 'E1', c });
  h.pcSend({ k: 'events', list: [{ a: 2 }], e: 'E2', c });          // another connection's epoch
  h.pcSend({ k: 'events', list: [{ a: 3 }], c });                   // no e after one was set
  h.pcSend({ k: 'events', list: [{ a: 4 }], e: 'E1', c });
  await until(() => seen.length >= 2);
  await new Promise((r) => setTimeout(r, 30));
  assert.deepEqual(seen, [{ a: 1 }, { a: 4 }]);
  // a new relay connection takes the first message's e again, and a fresh c
  h.sock.close();
  await until(() => h.socks.length === 2);
  h.goUp(); h.resetPcN();
  await until(() => h.sentMsgs(h.sock).some((m) => m.k === 'sub'));
  const c2 = h.sentMsgs(h.sock).find((m) => m.k === 'sub').c;
  assert.notEqual(c2, c);
  h.pcSend({ k: 'events', list: [{ a: 9 }], e: 'E7', c: c2 });
  await until(() => seen.length === 3);
  h.t.close();
});

test('events and frames whose c is not the current one are dropped; no e and c at all is accepted', async () => {
  const h = await setup();
  const seen = [];
  h.t.openStream((m) => seen.push(m), () => {});
  await until(() => h.sentMsgs().some((m) => m.k === 'sub'));
  const c = h.sentMsgs().find((m) => m.k === 'sub').c;
  h.pcSend({ k: 'events', list: [{ a: 1 }], e: 'E', c: 'old' });     // a stale subscription
  h.pcSend({ k: 'events', list: [{ a: 2 }], e: 'E', c });
  await until(() => seen.length >= 1);
  const res = await h.t.fetchStream('/api/sessions/s1/pane/frames');
  const fm = h.sentMsgs().at(-1);
  assert.equal(fm.k, 'frames');
  assert.ok(fm.c && fm.c !== c);                                      // frames has its own c
  h.pcSend({ k: 'frame', sid: 's1', seq: 1, w: 1, h: 1, jpeg: 'AAAA', e: 'E', c });          // the sub's c: dropped
  h.pcSend({ k: 'frame', sid: 's1', seq: 2, w: 1, h: 1, jpeg: 'QUJD', e: 'E', c: fm.c });
  const { value } = await res.body.getReader().read();
  assert.match(text(value), /"seq":2/);
  assert.deepEqual(seen, [{ a: 2 }]);
  h.t.close();
  // an older laptop sends neither e nor c
  const h2 = await setup();
  const seen2 = [];
  h2.t.openStream((m) => seen2.push(m), () => {});
  await until(() => h2.sentMsgs().some((m) => m.k === 'sub'));
  h2.pcSend({ k: 'events', list: [{ a: 1 }] });
  h2.pcSend({ k: 'events', list: [{ a: 2 }] });
  await until(() => seen2.length === 2);
  h2.t.close();
});

// ------------------------------------------------------------------ M6b
function lockSetup({ screenLock = true, fails = 0 } = {}) {
  const calls = { auth: [], show: 0, hide: 0, retry: 0 };
  let left = fails, clock = 1000;
  const auth = {
    checkBiometry: async () => ({ isAvailable: false, deviceIsSecure: screenLock }),
    authenticate: async (o) => { calls.auth.push(o); if (left-- > 0) throw new Error('cancelled'); },
  };
  const cover = { show() { calls.show++; }, hide() { calls.hide++; }, retry: async () => { calls.retry++; } };
  const lock = createLock({ auth, cover, now: () => clock });
  return { lock, calls, tick: (ms) => { clock += ms; } };
}

test('the app lock asks for the screen lock (PIN allowed) when the app opens, and covers until passed', async () => {
  const { lock, calls } = lockSetup();
  await lock.unlock();
  assert.equal(calls.auth.length, 1);
  assert.equal(calls.auth[0].allowDeviceCredential, true);
  assert.deepEqual([calls.show, calls.hide, lock.locked], [1, 1, false]);
});

test('a failed or cancelled unlock keeps the cover and asks again', async () => {
  const { lock, calls } = lockSetup({ fails: 2 });
  await lock.unlock();
  assert.equal(calls.auth.length, 3);
  assert.equal(calls.retry, 2);
  assert.equal(calls.hide, 1);
});

test('coming back after more than 5 minutes asks again; a short stay away does not', async () => {
  const { lock, calls, tick } = lockSetup();
  lock.onState(false); tick(4 * 60 * 1000); assert.equal(lock.onState(true), null);
  assert.equal(calls.auth.length, 0);
  lock.onState(false); tick(5 * 60 * 1000 + 1);
  await lock.onState(true);
  assert.equal(calls.auth.length, 1);
});

test('a phone with no screen lock at all is not asked (nothing to ask)', async () => {
  const { lock, calls } = lockSetup({ screenLock: false });
  await lock.unlock();
  assert.equal(calls.auth.length, 0);
  assert.equal(calls.hide, 1);
});

// ------------------------------------------------------------------ L5
test('the phone page cleaner removes meta refresh and base, keeps the rest', () => {
  const html = '<html><head><meta http-equiv="refresh" content="0;url=https://evil.example"><META HTTP-EQUIV=Refresh CONTENT="1"><base href="https://evil.example/"><meta charset="utf-8" data-x="a>b"><title>T</title></head><body><p>Hi</p><script>1</script></body></html>';
  const out = phoneSafeHtml(html);
  assert.ok(!/refresh/i.test(out) && !/<base/i.test(out), out);
  assert.ok(out.includes('<title>T</title>') && out.includes('<p>Hi</p>') && out.includes('charset="utf-8"'));
  assert.ok(!/<meta[^>]*refresh/i.test(phoneSafeHtml('<meta content="x>y" http-equiv="refresh">')));
});

// ------------------------------------------------------------------ L6
test('the build puts the CSP in the head, drops inline handlers, and the app has no inline script or eval', () => {
  const out = join(mkdtempSync(join(tmpdir(), 'cuse-www-')), 'www');
  build({ out });
  const html = readFileSync(join(out, 'index.html'), 'utf8');
  const meta = `<meta http-equiv="Content-Security-Policy" content="${CSP}">`;
  assert.ok(html.includes(meta));
  assert.ok(html.indexOf(meta) < html.indexOf('<link rel="stylesheet"') && html.indexOf(meta) < html.indexOf('<script'));
  assert.equal(CSP, "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self' https: wss: ws://127.0.0.1:* ws://localhost:* ws://10.0.2.2:*; frame-src 'self' blob: about:; object-src 'none'; base-uri 'none'");
  assert.ok(!/\son[a-z]+=/i.test(html), 'an inline event handler is left');
  assert.ok(!/<script(?![^>]*\ssrc=)[^>]*>/i.test(html), 'an inline script is left');
  const scan = (dir) => { for (const n of readdirSync(dir)) {
    const p = join(dir, n);
    if (statSync(p).isDirectory()) { if (n !== 'vendor') scan(p); continue; }
    if (!n.endsWith('.js')) continue;
    const src = readFileSync(p, 'utf8').replace(/\/\/.*$/gm, '');
    assert.ok(!/\beval\s*\(|new Function\s*\(|setTimeout\(\s*['"`]|setInterval\(\s*['"`]|javascript:/.test(src), `${p} uses eval or a string timer`);
  } };
  scan(out);
});

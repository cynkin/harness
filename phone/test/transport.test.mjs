import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createTransport, newKeys, boxKey, seal, open, b64, unb64, utf8, text, phoneHash, PART, parsePairLink, pair } from '../../cuse/app/ui/transport.js';

const vec = JSON.parse(readFileSync(new URL('./vector.json', import.meta.url), 'utf8'));

const PKCS8 = Uint8Array.from([0x30, 0x2e, 0x02, 0x01, 0x00, 0x30, 0x05, 0x06, 0x03, 0x2b, 0x65, 0x6e, 0x04, 0x22, 0x04, 0x20]);
const until = async (fn, n = 300) => { for (let i = 0; i < n; i++) { if (await fn()) return; await new Promise((r) => setTimeout(r, 2)); } throw new Error('timed out'); };

class FakeSocket {
  constructor(url) { this.url = url; this.sent = []; this.closed = false; }
  send(s) { this.sent.push(s); }
  close() { this.closed = true; this.onclose && this.onclose(); }
  open() { this.onopen && this.onopen(); }
  recv(obj) { this.onmessage && this.onmessage({ data: typeof obj === 'string' ? obj : JSON.stringify(obj) }); }
}

async function setup({ store = new Map(), askPassword, toast, onUnpaired, up = true } = {}) {
  const phone = await newKeys();
  const pc = await newKeys();
  const key = await boxKey(phone.priv, pc.pub);
  const kv = { get: async (k) => store.get(k), set: async (k, v) => { store.set(k, v); }, del: async (k) => { store.delete(k); } };
  const socks = [];
  const t = createTransport({
    pairing: { relay: 'https://r.example', room: 'room1', pc: b64(pc.pub), device: 'dev1', keys: phone },
    store: kv, socket: (u) => { const s = new FakeSocket(u); socks.push(s); return s; },
    askPassword, toast, onUnpaired, retry: [5, 20],
  });
  let pcn = 0;
  const h = {
    t, socks, store, key, kv, phone, pc,
    get sock() { return socks[socks.length - 1]; },
    goUp() { h.sock.open(); h.sock.recv({ t: 'pc', on: true }); },
    sentMsgs(s = h.sock) { return s.sent.map((x) => JSON.parse(text(open(key, unb64(JSON.parse(x).box))))); },
    pcSend(msg, n) { h.sock.recv({ t: 'msg', box: b64(seal(key, JSON.stringify({ n: n ?? ++pcn, ...msg }))) }); },
    resetPcN() { pcn = 0; },
  };
  if (up) h.goUp();
  return h;
}

test('the box opens a vector sealed by the Python side, and seals the same bytes', async () => {
  const key = unb64(vec.key);
  assert.equal(text(open(key, unb64(vec.box))), vec.plain);
  assert.equal(b64(seal(key, vec.plain, unb64(vec.nonce))), vec.box);
  // the key agreement: phone secret x PC public (and the reverse) gives the vector's key
  const priv = await crypto.subtle.importKey('pkcs8', Uint8Array.from([...PKCS8, ...unb64(vec.phone_secret)]), { name: 'X25519' }, false, ['deriveBits']);
  assert.equal(b64(await boxKey(priv, unb64(vec.pc_public))), vec.key);
  const priv2 = await crypto.subtle.importKey('pkcs8', Uint8Array.from([...PKCS8, ...unb64(vec.pc_secret)]), { name: 'X25519' }, false, ['deriveBits']);
  assert.equal(b64(await boxKey(priv2, unb64(vec.phone_public))), vec.key);
  assert.throws(() => open(key, unb64(vec.box).map((b, i) => (i === 30 ? b ^ 1 : b))));
});

test('connects as role=phone with the device id', async () => {
  const h = await setup();
  assert.equal(h.socks[0].url, 'wss://r.example/room/room1?role=phone&device=dev1');
  h.t.close();
});

test('n is stored and keeps rising across restarts', async () => {
  const store = new Map();
  const h = await setup({ store });
  const p1 = h.t.request('GET', '/api/state?x=1');
  await until(() => h.sentMsgs().length === 1);
  const m1 = h.sentMsgs()[0];
  assert.equal(m1.k, 'req'); assert.equal(m1.path, '/api/state'); assert.equal(m1.query, 'x=1'); assert.equal(m1.n, 1);
  h.pcSend({ k: 'res', id: m1.id, status: 200, data: { ok: 1 } });
  assert.deepEqual((await p1).data, { ok: 1 });
  assert.equal(store.get('n'), 1);
  h.t.close();
  const h2 = await setup({ store });
  const p2 = h2.t.request('GET', '/api/x');
  await until(() => h2.sentMsgs().length === 1);
  assert.equal(h2.sentMsgs()[0].n, 2);
  assert.equal(store.get('n'), 2);
  h2.pcSend({ k: 'res', id: h2.sentMsgs()[0].id, status: 200, data: null });
  await p2;
  h2.t.close();
});

test('a PC message whose n is not above the last is refused', async () => {
  const h = await setup();
  const seen = [];
  h.t.openStream((m) => seen.push(m), () => {});
  await until(() => h.sentMsgs().some((m) => m.k === 'sub'));
  h.pcSend({ k: 'events', list: [{ a: 1 }] }, 5);
  h.pcSend({ k: 'events', list: [{ a: 2 }] }, 5);      // replay
  h.pcSend({ k: 'events', list: [{ a: 3 }] }, 4);      // older
  h.pcSend({ k: 'events', list: [{ a: 4 }, { a: 5 }] }, 6);
  await until(() => seen.length >= 3);
  await new Promise((r) => setTimeout(r, 30));
  assert.deepEqual(seen, [{ a: 1 }, { a: 4 }, { a: 5 }]);
  // a new connection starts the count again
  h.sock.close();
  await until(() => h.socks.length === 2);
  h.goUp(); h.resetPcN();
  h.pcSend({ k: 'events', list: [{ a: 9 }] }, 1);
  await until(() => seen.length === 4);
  h.t.close();
});

test('a garbled or foreign box is dropped', async () => {
  const h = await setup();
  const seen = [];
  h.t.openStream((m) => seen.push(m), () => {});
  h.sock.recv({ t: 'msg', box: b64(seal(new Uint8Array(32).fill(1), JSON.stringify({ n: 1, k: 'events', list: [1] }))) });
  h.sock.recv('not json');
  await new Promise((r) => setTimeout(r, 30));
  assert.deepEqual(seen, []);
  h.t.close();
});

test('res_part pieces are joined, in any order, into the raw body', async () => {
  const h = await setup();
  const p = h.t.request('GET', '/api/artifacts/s/page.html');
  await until(() => h.sentMsgs().length === 1);
  const id = h.sentMsgs()[0].id;
  h.pcSend({ k: 'res_part', id, i: 2, of: 3, raw: b64(utf8('world')) });
  h.pcSend({ k: 'res_part', id, i: 0, of: 3, raw: b64(utf8('hello ')) });
  h.pcSend({ k: 'res', id, status: 200, type: 'text/html' });
  h.pcSend({ k: 'res_part', id, i: 1, of: 3, raw: b64(utf8('big ')) });
  const r = await p;
  assert.equal(text(r.raw), 'hello big world');
  assert.equal(r.type, 'text/html');
  h.t.close();
});

test('fetchStream of a raw path gives a Response with the bytes', async () => {
  const h = await setup();
  const p = h.t.fetchStream('/api/artifacts/s/p.html');
  await until(() => h.sentMsgs().length === 1);
  h.pcSend({ k: 'res', id: h.sentMsgs()[0].id, status: 200, raw: b64(utf8('<p>hi</p>')), type: 'text/html' });
  const res = await p;
  assert.equal(res.ok, true);
  assert.equal(await res.text(), '<p>hi</p>');
  h.t.close();
});

test('a large body goes as 48 KB parts, then the req with body_parts', async () => {
  const h = await setup();
  const body = { data: 'x'.repeat(PART * 2 + 1000) };
  const want = JSON.stringify(body);
  const p = h.t.request('POST', '/api/upload', body);
  await until(() => h.sentMsgs().some((m) => m.k === 'req'));
  const msgs = h.sentMsgs();
  const parts = msgs.filter((m) => m.k === 'part');
  const req = msgs.find((m) => m.k === 'req');
  assert.equal(parts.length, 3);
  assert.equal(req.body_parts, 3);
  assert.equal(req.body, undefined);
  assert.ok(parts.every((x, i) => x.id === req.id && x.i === i && x.of === 3 && unb64(x.data).length <= PART));
  assert.ok(msgs.indexOf(req) > msgs.indexOf(parts[2]));
  assert.equal(parts.map((x) => text(unb64(x.data))).join(''), want);
  assert.deepEqual(msgs.map((m) => m.n), msgs.map((_, i) => i + 1));
  assert.ok(h.sock.sent.every((s) => s.length < 96 * 1024));   // the relay's frame limit
  h.pcSend({ k: 'res', id: req.id, status: 200, data: {} });
  await p;
  h.t.close();
});

test('428 opens the password sheet, retries with the proof (grant:true to remember) and keeps no proof', async () => {
  const asked = [];
  const salt = b64(new Uint8Array(16).fill(7));
  const h = await setup({ askPassword: async (info) => { asked.push(info); return { password: 'hunter2', remember: true }; } });
  const p = h.t.api('POST', '/api/policy', { a: 1 });
  await until(() => h.sentMsgs().length === 1);
  const first = h.sentMsgs()[0];
  assert.equal(first.proof, undefined);
  h.pcSend({ k: 'res', id: first.id, status: 428, data: { error: 'need password', need: 'password', salt, iterations: 600000 } });
  await until(() => h.sentMsgs().length === 2);
  const second = h.sentMsgs()[1];
  const proof = b64(await phoneHash('hunter2', salt, 600000));
  assert.equal(second.proof, proof);
  assert.notEqual(second.id, first.id);
  assert.deepEqual(second.body, { a: 1 });
  assert.deepEqual(asked, [{ salt, iterations: 600000, error: '' }]);
  h.pcSend({ k: 'res', id: second.id, status: 200, data: { saved: true } });
  assert.deepEqual(await p, { saved: true });
  assert.equal(second.grant, true);                 // "remember for 5 minutes" goes to the laptop with the proof
  // the phone keeps no proof: the next request carries none (the laptop's grant makes it unneeded)
  const p2 = h.t.api('POST', '/api/rules', {});
  await until(() => h.sentMsgs().length === 3);
  assert.equal(h.sentMsgs()[2].proof, undefined);
  assert.equal(h.sentMsgs()[2].grant, undefined);
  h.pcSend({ k: 'res', id: h.sentMsgs()[2].id, status: 200, data: {} });
  await p2;
  assert.equal(asked.length, 1);
  h.t.close();
});

test('without "remember" the proof is not kept', async () => {
  const salt = b64(new Uint8Array(16).fill(2));
  let asked = 0;
  const h = await setup({ askPassword: async () => { asked++; return { password: 'pw', remember: false }; } });
  const p = h.t.api('POST', '/api/policy', {});
  await until(() => h.sentMsgs().length === 1);
  h.pcSend({ k: 'res', id: h.sentMsgs()[0].id, status: 428, data: { need: 'password', salt, iterations: 600000 } });
  await until(() => h.sentMsgs().length === 2);
  h.pcSend({ k: 'res', id: h.sentMsgs()[1].id, status: 200, data: {} });
  await p;
  const p2 = h.t.api('POST', '/api/rules', {});
  await until(() => h.sentMsgs().length === 3);
  assert.equal(h.sentMsgs()[2].proof, undefined);
  h.pcSend({ k: 'res', id: h.sentMsgs()[2].id, status: 200, data: {} });
  await p2;
  assert.equal(asked, 1);
  h.t.close();
});

test('a wrong password asks again with the error; cancelling throws 428', async () => {
  const salt = b64(new Uint8Array(16).fill(1));
  const answers = [{ password: 'bad', remember: false }, null];
  const asked = [];
  const h = await setup({ askPassword: async (i) => { asked.push(i.error); return answers.shift(); } });
  const p = h.t.api('PUT', '/api/keys', {});
  p.catch(() => {});
  await until(() => h.sentMsgs().length === 1);
  h.pcSend({ k: 'res', id: h.sentMsgs()[0].id, status: 428, data: { need: 'password', salt, iterations: 600000 } });
  await until(() => h.sentMsgs().length === 2);
  h.pcSend({ k: 'res', id: h.sentMsgs()[1].id, status: 428, data: { error: 'wrong password', need: 'password', salt, iterations: 600000 } });
  await assert.rejects(p, (e) => e.status === 428);
  assert.deepEqual(asked, ['', 'Wrong password']);
  h.t.close();
});

test('403 where=laptop toasts "Only at the laptop"; 423 explains the lock', async () => {
  const toasts = [];
  const h = await setup({ toast: (t, k) => toasts.push([t, k]) });
  const a = h.t.api('POST', '/api/reveal', {});
  a.catch(() => {});
  await until(() => h.sentMsgs().length === 1);
  h.pcSend({ k: 'res', id: h.sentMsgs()[0].id, status: 403, data: { error: 'laptop only', where: 'laptop' } });
  await assert.rejects(a, (e) => e.status === 403);
  const b = h.t.api('POST', '/api/policy', {});
  b.catch(() => {});
  await until(() => h.sentMsgs().length === 2);
  h.pcSend({ k: 'res', id: h.sentMsgs()[1].id, status: 423, data: { need: 'password', locked: true } });
  await assert.rejects(b, (e) => e.status === 423 && /laptop/.test(e.message));
  assert.equal(toasts[0][0], 'Only at the laptop');
  assert.match(toasts[1][0], /turned on again at the laptop/);
  h.t.close();
});

test('bye unpaired forgets the pairing', async () => {
  let gone = 0;
  const h = await setup({ onUnpaired: () => { gone++; } });
  h.store.set('pairing', { x: 1 });
  h.pcSend({ k: 'bye', why: 'unpaired' });
  await until(() => gone === 1);
  assert.equal(h.store.has('pairing'), false);
  assert.equal(h.store.has('n'), false);
});

test('the stream subscribes, and subscribes again after a reconnect', async () => {
  const h = await setup();
  const states = [];
  h.t.openStream(() => {}, (s, was) => states.push([s, !!was]));
  await until(() => states.length === 1);
  assert.deepEqual(states[0], ['open', false]);
  assert.equal(h.sentMsgs().filter((m) => m.k === 'sub').length, 1);
  h.sock.close();
  assert.deepEqual(states[1], ['lost', false]);
  await until(() => h.socks.length === 2);
  h.goUp(); h.resetPcN();
  await until(() => states.length === 3);
  assert.deepEqual(states[2], ['open', true]);
  assert.equal(h.sentMsgs(h.sock).filter((m) => m.k === 'sub').length, 1);
  // the laptop going offline shows as lost, and back as open
  h.sock.recv({ t: 'pc', on: false });
  assert.equal(states.at(-1)[0], 'lost');
  h.sock.recv({ t: 'pc', on: true });
  await until(() => states.at(-1)[0] === 'open');
  h.t.close();
});

test('pane frames come out as an SSE body and stop on abort', async () => {
  const h = await setup();
  const ctl = new AbortController();
  const res = await h.t.fetchStream('/api/sessions/s%201/pane/frames', ctl.signal);
  assert.equal(h.sentMsgs().at(-1).k, 'frames');
  assert.equal(h.sentMsgs().at(-1).sid, 's 1');
  h.pcSend({ k: 'frame', sid: 's 1', seq: 3, w: 10, h: 20, jpeg: 'QUJD' });
  const rd = res.body.getReader();
  const { value } = await rd.read();
  assert.equal(text(value), 'data: {"seq":3,"w":10,"h":20,"jpeg":"QUJD"}\n\n');
  ctl.abort();
  await until(() => h.sentMsgs().some((m) => m.k === 'frames_stop'));
  h.t.close();
});

test('pairing: reads the link, sends pair with the code, polls paired, stores the record', async () => {
  const pcKeys = await newKeys();
  const link = 'cuse://pair#' + b64(utf8(JSON.stringify({ v: 2, r: 'https://relay.example', m: 'roomX', k: b64(pcKeys.pub), p: 'tok', c: 'ABCDE12345' })));
  assert.equal(parsePairLink(link).m, 'roomX');
  assert.equal(parsePairLink('https://x/#nope'), null);
  assert.equal(parsePairLink(b64(utf8('{"v":1}'))), null);
  const store = new Map();
  const kv = { set: async (k, v) => { store.set(k, v); } };
  let sock, fp;
  const done = pair(link, { store: kv, socket: (u) => { sock = new FakeSocket(u); return sock; }, name: 'Pixel 8', onFingerprint: (t) => { fp = t; }, poll: 10 });
  await until(() => sock && fp);
  assert.match(fp, /^[0-9A-F]{4}( [0-9A-F]{4}){3}$/);
  assert.equal(sock.url, 'wss://relay.example/room/roomX?role=pair&pair=tok');
  sock.open();
  await until(() => sock.sent.length >= 2);
  const first = JSON.parse(sock.sent[0]);
  const key = await boxKey(pcKeys.priv, unb64(first.key));
  const m = JSON.parse(text(open(key, unb64(first.box))));
  assert.deepEqual([m.k, m.code, m.name, m.n], ['pair', 'ABCDE12345', 'Pixel 8', 1]);
  assert.equal(JSON.parse(text(open(key, unb64(JSON.parse(sock.sent[1]).box)))).k, 'paired');
  sock.recv({ t: 'msg', box: b64(seal(key, JSON.stringify({ n: 1, k: 'paired', state: 'waiting' }))) });
  sock.recv({ t: 'msg', box: b64(seal(key, JSON.stringify({ n: 2, k: 'paired', state: 'paired', device: 'dev9', level: 'full' }))) });
  const rec = await done;
  assert.equal(rec.device, 'dev9');
  assert.equal(store.get('pairing').room, 'roomX');
  assert.ok(store.get('n') >= 2);
});

// The phone's way to the laptop (phone-app.md section 8): the desktop UI's calls go through one
// WebSocket to the owner's relay, every message sealed end to end (X25519 + XSalsa20-Poly1305,
// libsodium's crypto_box, as mobile/crypto.js and cuse/app/seal.py). The relay sees opaque boxes.
//
// api.js hands api(), openStream() and fetchStream() to `globalThis.CUSE_TRANSPORT` when it is set.
// Nothing here touches the page: the pieces that do (IndexedDB, WebSocket, the password sheet, toasts)
// are passed in, so the tests drive it with a fake socket and a Map.
import { hsalsa, xsalsa20poly1305 } from './vendor/noble-ciphers/salsa.js';

export const PART = 48 * 1024;
const SIGMA = new Uint32Array([0x61707865, 0x3320646e, 0x79622d32, 0x6b206574]);

export class TransportError extends Error {
  constructor(message, status = 0, data = null) { super(message); this.status = status; this.data = data; }
}

// ---------------------------------------------------------------- crypto (WebCrypto + noble)
export const utf8 = (s) => new TextEncoder().encode(s);
export const text = (b) => new TextDecoder().decode(b);

export function b64(bytes) {
  let s = '';
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}
export function unb64(value) {
  const t = String(value || '').replace(/=+$/, '').replace(/-/g, '+').replace(/_/g, '/');
  const s = atob(t + '='.repeat((4 - (t.length % 4)) % 4));
  return Uint8Array.from(s, (c) => c.charCodeAt(0));
}
const words = (b) => new Uint32Array(b.buffer.slice(b.byteOffset, b.byteOffset + b.length));
const subtle = () => globalThis.crypto.subtle;

/** A fresh device key: the private half is non-extractable (it can be used, never read). */
export async function newKeys() {
  const pair = await subtle().generateKey({ name: 'X25519' }, false, ['deriveBits']);
  const pub = new Uint8Array(await subtle().exportKey('raw', pair.publicKey));
  return { priv: pair.privateKey, pub };
}

/** crypto_box_beforenm: the key both sides share. */
export async function boxKey(priv, peer) {
  const pub = await subtle().importKey('raw', peer, { name: 'X25519' }, true, []);
  const shared = new Uint8Array(await subtle().deriveBits({ name: 'X25519', public: pub }, priv, 256));
  if (shared.every((b) => b === 0)) throw new Error('bad key');
  const out = new Uint32Array(8);
  hsalsa(SIGMA, words(shared), new Uint32Array(4), out);
  shared.fill(0);
  return new Uint8Array(out.buffer);
}

/** nonce (24) || tag (16) || ciphertext */
export function seal(key, plain, nonce) {
  nonce = nonce || globalThis.crypto.getRandomValues(new Uint8Array(24));
  const body = xsalsa20poly1305(key, nonce).encrypt(typeof plain === 'string' ? utf8(plain) : plain);
  const out = new Uint8Array(24 + body.length);
  out.set(nonce, 0);
  out.set(body, 24);
  return out;
}
export function open(key, box) {
  if (box.length < 40) throw new Error('does not open');
  return xsalsa20poly1305(key, box.subarray(0, 24)).decrypt(box.subarray(24));
}

/** The phone password's proof H: PBKDF2-SHA256 of the NFC password with the laptop's salt. */
export async function phoneHash(password, saltB64, iterations) {
  const k = await subtle().importKey('raw', utf8(String(password).normalize('NFC')), 'PBKDF2', false, ['deriveBits']);
  const bits = await subtle().deriveBits({ name: 'PBKDF2', hash: 'SHA-256', salt: unb64(saltB64), iterations }, k, 256);
  return new Uint8Array(bits);
}

/** The key as the person compares it (devices.fingerprint at the laptop). */
export async function fingerprint(pub) {
  const label = utf8('cuse-device:');
  const data = new Uint8Array(label.length + pub.length);
  data.set(label, 0); data.set(pub, label.length);
  const hex = Array.from(new Uint8Array(await subtle().digest('SHA-256', data)), (b) => b.toString(16).padStart(2, '0')).join('').slice(0, 16).toUpperCase();
  return hex.match(/.{4}/g).join(' ');
}

// ---------------------------------------------------------------- storage (IndexedDB)
/** {get(key), set(key, value), del(key)} over IndexedDB. Keys can be CryptoKeys (structured clone). */
export function idbStore(name = 'cuse-phone') {
  let dbp = null;
  const db = () => dbp || (dbp = new Promise((res, rej) => {
    const r = indexedDB.open(name, 1);
    r.onupgradeneeded = () => r.result.createObjectStore('kv');
    r.onsuccess = () => res(r.result);
    r.onerror = () => rej(r.error);
  }));
  const run = async (mode, fn) => {
    const d = await db();
    return new Promise((res, rej) => {
      const tx = d.transaction('kv', mode);
      const req = fn(tx.objectStore('kv'));
      tx.oncomplete = () => res(req && req.result);
      tx.onerror = tx.onabort = () => rej(tx.error);
    });
  };
  return {
    get: (k) => run('readonly', (s) => s.get(k)),
    set: (k, v) => run('readwrite', (s) => s.put(v, k)),
    del: (k) => run('readwrite', (s) => s.delete(k)),
  };
}

export const relayUrl = (relay, room, query) => `${String(relay).replace(/\/+$/, '').replace(/^http/, 'ws')}/room/${room}?${query}`;

const MIN_ITERATIONS = 600000, MIN_SALT = 16;
const cap = (s) => (s ? s.charAt(0).toUpperCase() + s.slice(1) : s);

// ---------------------------------------------------------------- the transport
/**
 * opts: {
 *   pairing {relay, room, pc, device, keys:{priv,pub}}, store, socket(url) -> WebSocket-like,
 *   askPassword({salt, iterations, error}) -> Promise<{password, remember}|null>,
 *   toast(text, kind), onPc(on), onUnpaired(), now(), retry: [minMs, maxMs]
 * }
 */
export function createTransport(opts) {
  const { pairing, store } = opts;
  const now = opts.now || (() => Date.now());
  const toast = opts.toast || (() => {});
  const [retryMin, retryMax] = opts.retry || [1000, 15000];
  let key = null;                    // the shared box key
  let ws = null, open_ = false, pcOn = false, pcKnown = false, closed = false;
  let delay = retryMin, retryTimer = null, lastPcN = 0, n = null;
  let sendChain = Promise.resolve();
  const pending = new Map();         // id -> request state
  const upWaiters = new Set();
  let stream = null;                 // {onMessage, onState, lost}
  const frames = new Map();          // sid -> controller
  let epoch, epochSeen = false;      // the laptop's per-connection epoch ("e"), taken from the first message
  let subC = null;                   // the "c" of the current event subscription
  let askChain = Promise.resolve();
  let idc = 0;

  const up = () => open_ && pcOn;
  const newC = () => b64(globalThis.crypto.getRandomValues(new Uint8Array(12)));
  const newId = () => `${now().toString(36)}${(++idc).toString(36)}${Math.random().toString(36).slice(2, 6)}`;

  async function loadKey() {
    if (!key) key = await boxKey(pairing.keys.priv, unb64(pairing.pc));
    return key;
  }
  async function loadN() {
    if (n === null) n = Number(await store.get('n')) || 0;
    return n;
  }

  /** Send one message in the box: n above the last for this device's whole life, kept before sending. */
  function send(msg) {
    const run = sendChain.then(async () => {
      if (!open_) throw new TransportError('Not connected to the relay.', 0);
      const k = await loadKey();
      await loadN();
      n += 1;
      await store.set('n', n);
      const box = seal(k, JSON.stringify({ n, t: Math.floor(now() / 1000), ...msg }));
      ws.send(JSON.stringify({ t: 'msg', box: b64(box) }));
    });
    sendChain = run.catch(() => {});
    return run;
  }

  function setUp() {
    for (const w of [...upWaiters]) if (up()) { upWaiters.delete(w); w(); }
  }
  function waitUp(ms = 20000) {
    if (up()) return Promise.resolve();
    return new Promise((res, rej) => {
      const t = setTimeout(() => { upWaiters.delete(w); rej(new TransportError(open_ ? 'The laptop is offline. Turn it on and open cuse.' : 'No connection to the relay.', 0)); }, ms);
      const w = () => { clearTimeout(t); res(); };
      upWaiters.add(w);
    });
  }

  function connect() {
    if (closed) return;
    clearTimeout(retryTimer);
    const sock = opts.socket(relayUrl(pairing.relay, pairing.room, `role=phone&device=${encodeURIComponent(pairing.device)}`));
    ws = sock;
    lastPcN = 0; pcKnown = false; epoch = undefined; epochSeen = false; subC = null;
    sock.onopen = () => { if (ws !== sock) return; open_ = true; delay = retryMin; };
    sock.onmessage = (ev) => { if (ws === sock) onFrame(typeof ev.data === 'string' ? ev.data : text(new Uint8Array(ev.data))).catch(() => {}); };
    sock.onerror = () => {};
    sock.onclose = () => {
      if (ws !== sock) return;
      open_ = false; pcOn = false; ws = null;
      for (const [id, p] of pending) { pending.delete(id); p.reject(new TransportError('The connection dropped. Try again.', 0)); }
      streamState('lost');
      opts.onPc && opts.onPc(false, 'relay');
      if (closed) return;
      retryTimer = setTimeout(connect, delay);
      delay = Math.min(delay * 2, retryMax);
    };
  }

  function streamState(state) {
    if (!stream) return;
    if (state === 'lost') {
      if (stream.open !== false) { stream.open = false; stream.lost = true; stream.onState('lost'); }
    }
  }
  async function streamUp() {
    if (!stream) return;
    subC = newC();
    try { await send({ k: 'sub', c: subC }); } catch { return; }
    const was = !!stream.lost;
    stream.lost = false; stream.open = true;
    stream.onState('open', was);
    for (const [sid, ctl] of frames) { ctl.c = newC(); send({ k: 'frames', sid, c: ctl.c }).catch(() => {}); }
  }

  async function onFrame(raw) {
    let m;
    try { m = JSON.parse(raw); } catch { return; }
    if (m.t === 'pc') {
      const was = up();
      // The laptop came (back) on the relay: it starts a new epoch with n from 1, so this phone
      // takes the next epoch fresh. A replayed old stream is still dropped: streamUp() below
      // subscribes again with a new "c", and replies are matched by their request ids.
      if (m.on && !pcOn) { lastPcN = 0; epoch = undefined; epochSeen = false; }
      pcOn = !!m.on; pcKnown = true;
      opts.onPc && opts.onPc(pcOn, 'pc');
      if (up() && !was) { setUp(); streamUp(); }
      else if (!up() && was) streamState('lost');
      return;
    }
    if (m.t !== 'msg' || typeof m.box !== 'string') return;
    let msg;
    try { msg = JSON.parse(text(open(await loadKey(), unb64(m.box)))); } catch { return; }
    if (!msg || !Number.isInteger(msg.n) || msg.n <= lastPcN) return;   // a replay, or out of order
    // The laptop's epoch: the first message of this connection sets it; any other is refused.
    // A laptop that sends no "e" at all (an older one) is taken as before.
    if (!epochSeen) { epoch = msg.e; epochSeen = true; }
    else if (msg.e !== epoch) return;
    lastPcN = msg.n;
    handle(msg);
  }

  function handle(msg) {
    switch (msg.k) {
      case 'res': {
        const p = pending.get(msg.id);
        if (!p) return;
        p.res = msg; settle(msg.id);
        break;
      }
      case 'res_part': {
        const p = pending.get(msg.id);
        if (!p || !Number.isInteger(msg.i) || !Number.isInteger(msg.of) || msg.of < 1 || msg.of > 1000) return;
        p.of = msg.of; p.parts[msg.i] = msg.raw;
        settle(msg.id);
        break;
      }
      case 'events':
        if (msg.c !== undefined && msg.c !== subC) break;        // not the current subscription
        if (stream && Array.isArray(msg.list)) for (const it of msg.list) { try { stream.onMessage(it); } catch (e) { console.error(e); } }
        break;
      case 'frame': {
        const c = frames.get(msg.sid);
        if (c && (msg.c === undefined || msg.c === c.c)) c.push(msg);
        break;
      }
      case 'bye':
        if (msg.why === 'unpaired') { forget().then(() => opts.onUnpaired && opts.onUnpaired()); }
        else { toast(msg.why === 'locked' ? 'This phone is locked out. Turn it on again at the laptop.' : 'The laptop ended this session.', 'error'); }
        break;
      default: break;
    }
  }

  function settle(id) {
    const p = pending.get(id);
    if (!p || !p.res) return;
    const r = p.res;
    const hasParts = p.of && Object.keys(p.parts).length >= p.of;
    if (!('data' in r) && !('raw' in r) && !hasParts) return;
    pending.delete(id);
    let raw = null;
    if (typeof r.raw === 'string') raw = unb64(r.raw);
    else if (hasParts) {
      const list = [];
      for (let i = 0; i < p.of; i++) list.push(unb64(p.parts[i] || ''));
      raw = new Uint8Array(list.reduce((a, b) => a + b.length, 0));
      let at = 0;
      for (const b of list) { raw.set(b, at); at += b.length; }
    }
    let data = 'data' in r ? r.data : null;
    if (raw && !('data' in r) && /^application\/json/i.test(r.type || '')) {
      // A JSON reply over 48 KB comes in pieces like a raw one (phone_router): read it as JSON.
      try { data = JSON.parse(text(raw)); raw = null; } catch { /* left as raw */ }
    }
    p.resolve({ status: r.status, data, raw, type: r.type || '' });
  }

  async function forget() {
    closed = true;
    clearTimeout(retryTimer);
    try { ws && ws.close(); } catch { /* gone */ }
    await store.del('pairing').catch(() => {});
    await store.del('n').catch(() => {});
  }

  // One request on the wire; resolves {status, data, raw, type}.
  async function call(method, path, body, proof, grant) {
    await waitUp();
    const id = newId();
    const q = path.indexOf('?');
    const req = { k: 'req', id, method, path: q < 0 ? path : path.slice(0, q) };
    if (q >= 0 && q < path.length - 1) req.query = path.slice(q + 1);
    if (proof) { req.proof = proof; if (grant) req.grant = true; }
    const done = new Promise((resolve, reject) => {
      const t = setTimeout(() => { pending.delete(id); reject(new TransportError('The laptop did not answer in time.', 0)); }, 120000);
      pending.set(id, { parts: {}, of: 0, res: null, resolve: (v) => { clearTimeout(t); resolve(v); }, reject: (e) => { clearTimeout(t); reject(e); } });
    });
    done.catch(() => {});
    try {
      if (body !== undefined) {
        const bytes = utf8(JSON.stringify(body));
        if (bytes.length > PART) {
          const of = Math.ceil(bytes.length / PART);
          for (let i = 0; i < of; i++) await send({ k: 'part', id, i, of, data: b64(bytes.subarray(i * PART, (i + 1) * PART)) });
          req.body_parts = of;
        } else req.body = body;
      }
      await send(req);
    } catch (e) { pending.delete(id); throw e; }
    return done;
  }

  // The laptop's password settings must be strong, and the same ones every time for this pairing.
  const WEAK = 'The laptop asked for weak password settings; not sent.';
  async function checkSettings(info) {
    let saltBytes = 0;
    try { saltBytes = unb64(info && info.salt).length; } catch { saltBytes = 0; }
    const it = info && info.iterations;
    if (!Number.isInteger(it) || it < MIN_ITERATIONS || saltBytes < MIN_SALT || (pairing.salt && pairing.salt !== info.salt)) {
      toast(WEAK, 'error');
      throw new TransportError(WEAK, 428, info);
    }
    if (!pairing.salt) {
      pairing.salt = info.salt;                       // the first salt seen is kept with the pairing
      try { await store.set('pairing', { ...pairing }); } catch { /* kept in memory for now */ }
    }
  }

  // The proof is computed for one request and not kept: nothing here holds H after it is sent.
  function askProof(info, error) {
    const run = askChain.then(async () => {
      await checkSettings(info);
      if (!opts.askPassword) return null;
      const got = await opts.askPassword({ salt: info.salt, iterations: info.iterations, error });
      if (!got || !got.password) return null;
      return { proof: b64(await phoneHash(got.password, info.salt, info.iterations)), grant: !!got.remember };
    });
    askChain = run.catch(() => {});
    return run;
  }

  /** The request: {status, data} or raw. A 428 opens the password sheet and retries with the proof;
   *  "remember for 5 minutes" sends grant:true with it, and the laptop keeps the grant, not the phone. */
  async function request(method, path, body) {
    let proof = null, grant = false, error = '';
    for (let attempt = 0; attempt < 6; attempt++) {
      const res = await call(method, path, body, proof, grant);
      const sentProof = !!proof;
      proof = null; grant = false;
      // 428: a password is needed; 403 with wrong:true: the one sent was not right (the router
      // counts it; five lock it). Both ask again, with the reason.
      const wrong = res.status === 403 && res.data && res.data.need === 'password' && res.data.wrong;
      if ((res.status === 428 && res.data && res.data.need === 'password') || wrong) {
        error = sentProof ? cap(res.data.error || 'That password is not right.') : '';
        const next = await askProof(res.data, error);
        if (!next) throw new TransportError('The phone password is needed for this.', 428, res.data);
        proof = next.proof; grant = next.grant;
        continue;
      }
      return res;
    }
    throw new TransportError('The phone password was not accepted.', 428);
  }

  const failure = (res) => {
    const d = res.data || {};
    if (res.status === 403 && d.where === 'laptop') {
      toast('Only at the laptop', 'error');
      return new TransportError('Only at the laptop.', 403, d);
    }
    if (res.status === 423) {
      const msg = 'This is locked for this phone until it is turned on again at the laptop.';
      toast(msg, 'error');
      return new TransportError(msg, 423, d);
    }
    const msg = d.error || d.detail || 'request failed';
    return new TransportError(cap(String(msg)), res.status, d);
  };

  async function api(method, path, body) {
    const res = await request(method, path, body);
    if (res.status < 200 || res.status >= 300) throw failure(res);
    return res.data;
  }

  /** The desktop's openStream: events.list items go to onMessage; re-subscribes after a reconnect. */
  function openStream(onMessage, onState) {
    stream = { onMessage, onState, lost: false, open: null };
    if (up()) streamUp(); else queueMicrotask(() => { if (stream && stream.open === null) { stream.open = false; stream.lost = true; onState('lost'); } });
    return {
      retryNow() {
        clearTimeout(retryTimer); delay = retryMin;
        if (ws) { try { ws.close(); } catch { /* ignore */ } }
        else connect();
      },
    };
  }

  /** The desktop's fetchStream: pane frames as an SSE-shaped body; anything else as a raw GET. */
  async function fetchStream(path, signal) {
    const m = /^\/api\/sessions\/([^/]+)\/pane\/frames/.exec(path);
    if (!m) {
      const res = await request('GET', path);
      const body = res.raw || (res.data == null ? '' : JSON.stringify(res.data));
      return new Response(body, { status: res.status, headers: { 'Content-Type': res.type || 'application/json' } });
    }
    const sid = decodeURIComponent(m[1]);
    await waitUp();
    let ctl;
    const body = new ReadableStream({
      start(c) {
        ctl = { push(f) { try { c.enqueue(utf8(`data: ${JSON.stringify({ seq: f.seq, w: f.w, h: f.h, jpeg: f.jpeg })}\n\n`)); } catch { /* closed */ } },
          end() { try { c.close(); } catch { /* closed */ } } };
      },
      cancel() { stop(); },
    });
    const stop = () => { if (frames.get(sid) === ctl) { frames.delete(sid); send({ k: 'frames_stop', sid }).catch(() => {}); } ctl.end(); };
    ctl.c = newC();
    frames.set(sid, ctl);
    if (signal) signal.aborted ? stop() : signal.addEventListener('abort', stop, { once: true });
    await send({ k: 'frames', sid, c: ctl.c });
    return new Response(body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } });
  }

  connect();
  return {
    request, api, openStream, fetchStream,
    hasToken: () => true,
    get online() { return up(); },
    get connected() { return open_; },
    get lastN() { return n; },
    close() { closed = true; clearTimeout(retryTimer); try { ws && ws.close(); } catch { /* ignore */ } },
    forget,
  };
}

// ---------------------------------------------------------------- pairing (8.3)
/** https relays only; plain http only for a development laptop or the Android emulator, with a port. */
export function relayOk(value) {
  let u;
  try { u = new URL(String(value)); } catch { return false; }
  if (u.username || u.password) return false;
  if (u.protocol === 'https:') return !!u.hostname;
  return u.protocol === 'http:' && ['127.0.0.1', 'localhost', '10.0.2.2'].includes(u.hostname) && /^\d+$/.test(u.port);
}

/** `cuse://pair#<base64url JSON>` (or just the part after #) -> {r, m, k, p, c} or null. */
export function parsePairLink(link) {
  const s = String(link || '').trim();
  const i = s.indexOf('#');
  const part = i >= 0 ? s.slice(i + 1) : s;
  if (!/^[A-Za-z0-9_\-=]{20,}$/.test(part)) return null;
  try {
    const p = JSON.parse(text(unb64(part)));
    if (!p || p.v !== 2) return null;
    for (const f of ['r', 'm', 'k', 'p', 'c']) if (typeof p[f] !== 'string' || !p[f]) return null;
    if (!relayOk(p.r)) return null;
    return p;
  } catch { return null; }
}

export function deviceName() {
  try {
    const m = globalThis.navigator?.userAgentData?.model;
    if (m) return String(m).slice(0, 40);
    const ua = String(globalThis.navigator?.userAgent || '');
    const a = /Android[^;]*;\s*([^;)]+?)(?:\s+Build|[;)])/.exec(ua);
    if (a && a[1] && a[1] !== 'K') return a[1].trim().slice(0, 40);
  } catch { /* fall through */ }
  return 'Phone';
}

/**
 * Pair with a link. Calls onFingerprint(text) once the phone's key is known (the person types its
 * first four characters at the laptop), polls `paired` every 2 s, then stores the pairing.
 * Resolves the stored pairing; rejects when the laptop refuses or the link dies.
 */
export async function pair(link, { store, socket, name, onFingerprint, onState, poll = 2000, timeout = 5 * 60 * 1000 }) {
  const p = typeof link === 'string' ? parsePairLink(link) : link;
  if (!p || !relayOk(p.r)) throw new TransportError('That is not a cuse pairing link.', 0);
  const keys = await newKeys();
  if (onFingerprint) onFingerprint(await fingerprint(keys.pub));
  const k = await boxKey(keys.priv, unb64(p.k));
  let n = 0, lastPcN = 0;
  const sock = socket(relayUrl(p.r, p.m, `role=pair&pair=${encodeURIComponent(p.p)}`));
  return new Promise((resolve, reject) => {
    let timer = null, ended = false;
    const end = (fn, v) => { if (ended) return; ended = true; clearInterval(timer); clearTimeout(killer); try { sock.close(); } catch { /* ignore */ } fn(v); };
    const killer = setTimeout(() => end(reject, new TransportError('Pairing timed out. Start again at the laptop.', 0)), timeout);
    const put = (msg, withKey) => {
      n += 1;
      const box = seal(k, JSON.stringify({ n, t: Math.floor(Date.now() / 1000), ...msg }));
      sock.send(JSON.stringify({ t: 'msg', box: b64(box), ...(withKey ? { key: b64(keys.pub) } : {}) }));
    };
    sock.onopen = () => {
      put({ k: 'pair', code: p.c, name: name || deviceName() }, true);
      if (onState) onState('waiting');
      timer = setInterval(() => { try { put({ k: 'paired' }, true); } catch { /* retry */ } }, poll);
    };
    sock.onerror = () => {};
    sock.onclose = () => end(reject, new TransportError('The connection to the relay closed.', 0));
    sock.onmessage = (ev) => {
      let m;
      try { m = JSON.parse(ev.data); } catch { return; }
      if (m.t !== 'msg' || typeof m.box !== 'string') return;
      let msg;
      try { msg = JSON.parse(text(open(k, unb64(m.box)))); } catch { return; }
      if (!msg || !Number.isInteger(msg.n) || msg.n <= lastPcN) return;
      lastPcN = msg.n;
      if (msg.k === 'bye') return end(reject, new TransportError('The laptop refused this pairing.', 0));
      if (msg.k !== 'paired') return;
      if (msg.state === 'paired' && msg.device) {
        const rec = { relay: p.r, room: p.m, pc: p.k, device: msg.device, level: msg.level || null, keys };
        Promise.all([store.set('pairing', rec), store.set('n', n)]).then(() => end(resolve, rec), (e) => end(reject, e));
      } else if (msg.state && msg.state !== 'waiting') end(reject, new TransportError('The laptop declined this pairing.', 0));
      else if (onState) onState('waiting');
    };
  });
}

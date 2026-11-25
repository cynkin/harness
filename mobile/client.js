// Talking to the PC: every body is sealed (crypto.js), the operation is inside it, and the reply
// must name this request's nonce. A PC that does not know this phone closes the connection with
// no answer at all, which shows here as Closed. Paths are relative to the page (`base` './'), so the
// app also works under a path that tailscale serve maps.
//
// The PC takes a message only if its time is later than the last one it took from this phone, so
// calls go one at a time, each with a time above the last; a call other than a wait first ends the
// wait under way (the PC ends its side too), and the poll loop starts a new one.
import { b64, boxKey, open, seal, text, unb64 } from './crypto.js';

export class Closed extends Error {}
export class Refused extends Error {}
export class Aborted extends Error {}

async function post(base, path, headers, body, signal) {
  let res;
  try {
    res = await fetch(base + path, { method: 'POST', headers: { 'Content-Type': 'application/octet-stream', ...headers }, body, cache: 'no-store', signal });
  } catch (e) {
    if (signal && signal.aborted) throw new Aborted('ended for a newer call');
    throw new Closed('No answer from the PC. It may be off, or this phone is no longer paired.');
  }
  if (!res.ok) throw new Closed(`The PC answered ${res.status}.`);
  return new Uint8Array(await res.arrayBuffer());
}

function reply(key, box, sent) {
  let msg;
  try { msg = JSON.parse(text(open(key, box))); } catch { throw new Closed('A reply that does not open.'); }
  if (!msg || msg.re !== b64(sent.subarray(0, 24))) throw new Closed('A reply that is not for this request.');
  return msg;
}

// The pairing link the PC shows: https://pc/#pair=<base64 of {v, k, c}>. Also takes the bare part.
export function readPairing(link) {
  const s = String(link || '').trim();
  const m = s.match(/#pair=([A-Za-z0-9_\-]+)/) || s.match(/^([A-Za-z0-9_\-]{20,})$/);
  if (!m) return null;
  try {
    const p = JSON.parse(text(unb64(m[1])));
    return p && p.v === 1 && typeof p.k === 'string' && typeof p.c === 'string' ? p : null;
  } catch { return null; }
}

// Claim a pairing code: the PC then asks its person to confirm this phone.
export async function claim(base, pcKey, code, name, keys) {
  const key = await boxKey(keys.priv, unb64(pcKey));
  const box = seal(key, JSON.stringify({ op: 'pair', code, name, t: Date.now() }));
  const msg = reply(key, await post(base, 'r/pair', { 'X-Cuse-Key': b64(keys.pub) }, box), box);
  if (!msg.ok) throw new Refused(msg.error || 'Refused.');
  return { device: msg.data.device, fingerprint: msg.data.fingerprint, key };
}

const LAST = 'cuse-remote-last-t';
function lastTime() { try { return Number(localStorage.getItem(LAST)) || 0; } catch { return 0; } }
function keepTime(t) { try { localStorage.setItem(LAST, String(t)); } catch { /* memory only */ } }

export class Remote {
  constructor(base, device, key) {
    this.base = base; this.device = device; this.key = key;
    this.lastT = lastTime();
    this.chain = Promise.resolve();
    this.waiting = null;          // the wait under way
    this.queued = 0;              // calls other than waits waiting their turn
  }

  call(op, args = {}) {
    if (op !== 'wait') {
      this.queued += 1;
      if (this.waiting) this.waiting.abort();
    }
    const run = this.chain.then(() => this.send(op, args));
    this.chain = run.catch(() => {});
    return run;
  }

  async send(op, args) {
    let ctrl = null;
    if (op === 'wait') {
      if (this.queued > 0) throw new Aborted('a newer call goes first');
      ctrl = this.waiting = new AbortController();
    } else {
      this.queued -= 1;
    }
    this.lastT = Math.max(Date.now(), this.lastT + 1);
    keepTime(this.lastT);
    const box = seal(this.key, JSON.stringify({ op, args, t: this.lastT }));
    try {
      const msg = reply(this.key, await post(this.base, 'r/api', { 'X-Cuse-Device': this.device }, box, ctrl && ctrl.signal), box);
      if (!msg.ok) throw new Refused(msg.error || 'Refused.');
      return msg.data;
    } finally {
      if (ctrl && this.waiting === ctrl) this.waiting = null;
    }
  }
}

// Room: one per laptop. WebSocket Hibernation API; per-socket state lives in the socket attachment.
//
// Storage keys, and nothing else: "owner" (base64 public key), "devices" (array of hashes),
// "pairing" (object: hash -> expiry ms).

import { DurableObject } from "cloudflare:workers";

const MAX_FRAME = 96 * 1024;
const RATE = 30; // frames per second
const BURST = 60;
const MAX_DROPS = 100;
const MAX_LIST = 64;
const PAIRING_TTL_MS = 150_000;
const AUTH_TIMEOUT_MS = 10_000; // a pc socket must sign in within this
const MAX_UNAUTH = 4; // unauthenticated pc sockets per room
const enc = new TextEncoder();

function b64ToBytes(s) {
  const bin = atob(s);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

function bytesToB64(bytes) {
  let s = "";
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s);
}

function b64url(bytes) {
  return bytesToB64(bytes).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

async function sha256(bytes) {
  return new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
}

async function hashId(s) {
  return b64url(await sha256(enc.encode(s)));
}

function safeClose(ws, code, reason) {
  try {
    ws.close(code, reason);
  } catch {
    /* already closed */
  }
}

function safeSend(ws, obj) {
  try {
    ws.send(typeof obj === "string" ? obj : JSON.stringify(obj));
    return true;
  } catch {
    return false;
  }
}

export class Room extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.buckets = new WeakMap(); // ws -> {tokens, last, drops}; resets if the object hibernates
    this.ctx.setWebSocketAutoResponse(new WebSocketRequestResponsePair("ping", "pong"));
  }

  get ttl() {
    const n = Number.parseInt(this.env.PAIRING_TTL_MS ?? "", 10);
    return n > 0 ? n : PAIRING_TTL_MS;
  }

  get authTimeout() {
    const n = Number.parseInt(this.env.AUTH_TIMEOUT_MS ?? "", 10);
    return n > 0 ? n : AUTH_TIMEOUT_MS;
  }

  // pc sockets that have not signed in (oldest first)
  unauthPcs() {
    return this.ctx
      .getWebSockets()
      .filter((w) => {
        if (w.readyState > 1) return false;
        const a = this.att(w);
        return a.role === "pc" && !a.authed && !a.replaced;
      })
      .sort((x, y) => (this.att(x).since || 0) - (this.att(y).since || 0));
  }

  // close the pc sockets that waited too long to sign in
  reapUnauth() {
    const now = Date.now();
    for (const w of this.unauthPcs()) {
      if (now - (this.att(w).since || 0) >= this.authTimeout) {
        console.log("close 4003 auth timeout");
        safeClose(w, 4003, "auth timeout");
      }
    }
  }

  att(ws) {
    return ws.deserializeAttachment() || {};
  }

  live(role) {
    return this.ctx.getWebSockets().filter((w) => {
      if (w.readyState > 1) return false;
      const a = this.att(w);
      return a.role === role && (role !== "pc" || a.authed);
    });
  }

  pcSocket(except) {
    return this.live("pc").find((w) => w !== except) || null;
  }

  // ---- connect ------------------------------------------------------------------------------

  async fetch(request) {
    const url = new URL(request.url);
    const m = /^\/room\/([^/]+)$/.exec(url.pathname);
    const role = url.searchParams.get("role");
    if (!m || (role !== "pc" && role !== "phone" && role !== "pair")) {
      return new Response(null, { status: 404 });
    }
    if ((request.headers.get("Upgrade") || "").toLowerCase() !== "websocket") {
      return new Response(null, { status: 404 });
    }
    const room = m[1];
    if (this.env.OWNER_ROOM && room !== this.env.OWNER_ROOM) return new Response(null, { status: 404 });
    if (role === "pc") {
      // at most MAX_UNAUTH sockets waiting to sign in: make room by closing the oldest
      this.reapUnauth();
      const waiting = this.unauthPcs();
      while (waiting.length >= MAX_UNAUTH) {
        console.log("close 4008 too many unauthenticated");
        safeClose(waiting.shift(), 4008, "too many");
      }
    }
    const pair = new WebSocketPair();
    const [client, server] = Object.values(pair);
    this.ctx.acceptWebSocket(server);

    if (role === "pc") {
      const nonce = bytesToB64(crypto.getRandomValues(new Uint8Array(32)));
      server.serializeAttachment({ role: "pc", authed: false, nonce, room, since: Date.now() });
      safeSend(server, { t: "challenge", n: nonce });
      await this.reschedule();
    } else {
      const id = role === "phone" ? url.searchParams.get("device") : url.searchParams.get("pair");
      const h = await hashId(id);
      const owner = await this.ctx.storage.get("owner");
      let allowed = false;
      if (owner) {
        if (role === "phone") {
          allowed = ((await this.ctx.storage.get("devices")) || []).includes(h);
        } else {
          const exp = ((await this.ctx.storage.get("pairing")) || {})[h];
          allowed = typeof exp === "number" && exp > Date.now();
        }
      }
      if (!allowed) {
        server.serializeAttachment({ role, id, h, rejected: true });
        console.log("close 4003 connect");
        safeClose(server, 4003, "not allowed");
        return new Response(null, { status: 101, webSocket: client });
      }
      const sockId = role === "pair" ? "pair:" + id : id;
      server.serializeAttachment({ role, id: sockId, h });
      const pc = this.pcSocket();
      safeSend(server, { t: "pc", on: !!pc });
      if (pc) safeSend(pc, { t: "phone", from: sockId, on: true });
    }
    return new Response(null, { status: 101, webSocket: client });
  }

  // ---- frames -------------------------------------------------------------------------------

  take(ws) {
    const now = Date.now();
    let b = this.buckets.get(ws);
    if (!b) {
      b = { tokens: BURST, last: now, drops: 0 };
      this.buckets.set(ws, b);
    }
    b.tokens = Math.min(BURST, b.tokens + ((now - b.last) / 1000) * RATE);
    b.last = now;
    if (b.tokens >= 1) {
      b.tokens -= 1;
      return true;
    }
    b.drops += 1;
    if (b.drops >= MAX_DROPS) {
      console.log("close 4008 rate");
      safeClose(ws, 4008, "rate");
    }
    return false;
  }

  async webSocketMessage(ws, message) {
    const a = this.att(ws);
    if (a.rejected) return;
    const size = typeof message === "string" ? (message.length * 3 > MAX_FRAME ? enc.encode(message).length : message.length) : message.byteLength;
    if (size > MAX_FRAME) {
      console.log("close 1009 size");
      safeClose(ws, 1009, "too big");
      return;
    }
    if (!this.take(ws)) return;
    if (typeof message !== "string") return;
    let msg;
    try {
      msg = JSON.parse(message);
    } catch {
      return;
    }
    if (!msg || typeof msg !== "object" || typeof msg.t !== "string") return;

    if (a.role === "pc") {
      if (!a.authed) {
        if (Date.now() - (a.since || 0) >= this.authTimeout) {
          console.log("close 4003 auth timeout");
          safeClose(ws, 4003, "auth timeout");
          return;
        }
        if (msg.t === "auth") await this.pcAuth(ws, a, msg);
        return;
      }
      if (msg.t === "devices") await this.setDevices(msg.ids);
      else if (msg.t === "pairing") await this.setPairing(msg.ids);
      else if (msg.t === "msg") this.pcToPhone(msg);
      return;
    }
    if (msg.t === "msg" && typeof msg.box === "string") {
      const pc = this.pcSocket();
      if (!pc) return;
      const out = { t: "msg", from: a.id, box: msg.box };
      if (a.role === "pair" && typeof msg.key === "string") out.key = msg.key;
      safeSend(pc, out);
    }
  }

  pcToPhone(msg) {
    if (typeof msg.to !== "string" || typeof msg.box !== "string") return;
    const role = msg.to.startsWith("pair:") ? "pair" : "phone";
    const frame = JSON.stringify({ t: "msg", box: msg.box });
    for (const w of this.live(role)) {
      if (this.att(w).id === msg.to) safeSend(w, frame);
    }
  }

  // ---- PC sign-in ---------------------------------------------------------------------------

  async pcAuth(ws, a, msg) {
    const fail = (why) => {
      console.log("close 4003 auth " + why);
      safeClose(ws, 4003, "refused");
    };
    if (this.env.OWNER_ROOM && a.room !== this.env.OWNER_ROOM) return fail("not this relay's room");
    if (typeof msg.key !== "string" || typeof msg.sig !== "string") return fail("shape");
    let keyBytes;
    let sig;
    try {
      keyBytes = b64ToBytes(msg.key);
      sig = b64ToBytes(msg.sig);
    } catch {
      return fail("b64");
    }
    if (keyBytes.length !== 32 || sig.length !== 64) return fail("len");
    if (b64url(await sha256(keyBytes)).slice(0, 32) !== a.room) return fail("room");
    let ok = false;
    try {
      const key = await crypto.subtle.importKey("raw", keyBytes, { name: "Ed25519" }, false, ["verify"]);
      ok = await crypto.subtle.verify({ name: "Ed25519" }, key, sig, enc.encode("cuse-relay-v1:" + a.room + ":" + a.nonce));
    } catch {
      ok = false;
    }
    if (!ok) return fail("sig");

    const owner = await this.ctx.storage.get("owner");
    if (owner && owner !== msg.key) return fail("owner");
    if (ws.readyState > 1) return;
    if (!owner) {
      const reg = this.env.REGISTRY.get(this.env.REGISTRY.idFromName("registry"));
      const r = await reg.fetch("https://registry/claim?room=" + encodeURIComponent(a.room));
      if (!r.ok) return fail("rooms");
      await this.ctx.storage.put("owner", msg.key);
    }

    // a new signed-in PC replaces the old one
    for (const old of this.live("pc")) {
      if (old !== ws) {
        console.log("close 4001 replaced");
        safeClose(old, 4001, "replaced");
        // mark it so its close handler does not announce "pc off"
        old.serializeAttachment({ ...this.att(old), authed: false, replaced: true });
      }
    }
    ws.serializeAttachment({ ...a, authed: true, nonce: undefined, since: undefined });
    safeSend(ws, { t: "ok" });
    for (const p of [...this.live("phone"), ...this.live("pair")]) {
      safeSend(p, { t: "pc", on: true });
      safeSend(ws, { t: "phone", from: this.att(p).id, on: true });
    }
  }

  // ---- lists --------------------------------------------------------------------------------

  cleanIds(ids) {
    if (!Array.isArray(ids)) return null;
    const out = [];
    for (const x of ids) {
      if (typeof x === "string" && x.length > 0 && x.length <= 64 && !out.includes(x)) out.push(x);
    }
    return out.slice(0, MAX_LIST);
  }

  async setDevices(ids) {
    const list = this.cleanIds(ids);
    if (!list) return;
    await this.ctx.storage.put("devices", list);
    for (const w of this.live("phone")) {
      if (!list.includes(this.att(w).h)) {
        console.log("close 4003 removed");
        safeClose(w, 4003, "removed");
        this.announceGone(w);
      }
    }
  }

  async setPairing(ids) {
    const list = this.cleanIds(ids);
    if (!list) return;
    const old = (await this.ctx.storage.get("pairing")) || {};
    const now = Date.now();
    const next = {};
    for (const h of list) {
      next[h] = typeof old[h] === "number" && old[h] > now ? old[h] : now + this.ttl;
    }
    await this.ctx.storage.put("pairing", next);
    for (const w of this.live("pair")) {
      if (!(this.att(w).h in next)) {
        console.log("close 4003 removed");
        safeClose(w, 4003, "removed");
        this.announceGone(w);
      }
    }
    await this.reschedule(next);
  }

  // One alarm serves both jobs: the next pairing expiry and the next unauthenticated pc timeout.
  async reschedule(map) {
    const pairing = map || (await this.ctx.storage.get("pairing")) || {};
    const times = Object.values(pairing).map((t) => t + 50);
    for (const w of this.unauthPcs()) times.push((this.att(w).since || 0) + this.authTimeout + 50);
    if (times.length) await this.ctx.storage.setAlarm(Math.max(Math.min(...times), Date.now() + 1));
    else await this.ctx.storage.deleteAlarm();
  }

  async alarm() {
    const now = Date.now();
    const old = (await this.ctx.storage.get("pairing")) || {};
    const next = {};
    for (const [h, exp] of Object.entries(old)) if (exp > now) next[h] = exp;
    await this.ctx.storage.put("pairing", next);
    for (const w of this.live("pair")) {
      if (!(this.att(w).h in next)) {
        console.log("close 4003 expired");
        safeClose(w, 4003, "expired");
        this.announceGone(w);
      }
    }
    this.reapUnauth();
    await this.reschedule(next);
  }

  // ---- close --------------------------------------------------------------------------------

  announceGone(ws) {
    const a = this.att(ws);
    if (a.gone) return;
    ws.serializeAttachment({ ...a, gone: true });
    const pc = this.pcSocket();
    if (pc && (a.role === "phone" || a.role === "pair")) {
      const still = [...this.live(a.role)].some((w) => w !== ws && this.att(w).id === a.id && !this.att(w).gone);
      if (!still) safeSend(pc, { t: "phone", from: a.id, on: false });
    }
  }

  async webSocketClose(ws, code) {
    console.log("closed " + code);
    this.gone(ws);
  }

  async webSocketError(ws) {
    console.log("socket error");
    this.gone(ws);
  }

  gone(ws) {
    const a = this.att(ws);
    if (a.rejected) return;
    if (a.role === "pc") {
      if (!a.authed || a.replaced) return;
      if (!this.pcSocket(ws)) {
        for (const p of [...this.live("phone"), ...this.live("pair")]) safeSend(p, { t: "pc", on: false });
      }
      return;
    }
    this.announceGone(ws);
  }
}

import { SELF, env, runInDurableObject } from "cloudflare:test";
import { beforeEach, describe, expect, it } from "vitest";

const enc = new TextEncoder();

function b64(bytes) {
  let s = "";
  for (const b of new Uint8Array(bytes)) s += String.fromCharCode(b);
  return btoa(s);
}
function b64url(bytes) {
  return b64(bytes).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}
async function hid(s) {
  return b64url(await crypto.subtle.digest("SHA-256", enc.encode(s)));
}

async function makePc() {
  const kp = await crypto.subtle.generateKey("Ed25519", true, ["sign", "verify"]);
  const raw = new Uint8Array(await crypto.subtle.exportKey("raw", kp.publicKey));
  const room = b64url(await crypto.subtle.digest("SHA-256", raw)).slice(0, 32);
  return { kp, key: b64(raw), room };
}

class Client {
  constructor(ws) {
    this.ws = ws;
    this.msgs = [];
    this.waiters = [];
    this.code = null;
    this.closed = new Promise((res) => {
      ws.addEventListener("close", (e) => {
        this.code = e.code;
        res(e.code);
      });
    });
    ws.addEventListener("message", (e) => {
      const m = typeof e.data === "string" ? e.data : "";
      let v = m;
      try {
        v = JSON.parse(m);
      } catch {
        /* plain text such as pong */
      }
      this.msgs.push(v);
      this.waiters.forEach((w) => w());
    });
    ws.accept();
  }
  send(o) {
    this.ws.send(typeof o === "string" ? o : JSON.stringify(o));
  }
  async next(pred = () => true, ms = 3000) {
    const end = Date.now() + ms;
    for (;;) {
      const i = this.msgs.findIndex(pred);
      if (i >= 0) return this.msgs.splice(i, 1)[0];
      const left = end - Date.now();
      if (left <= 0) throw new Error("timeout waiting for message; have " + JSON.stringify(this.msgs));
      await new Promise((res) => {
        const t = setTimeout(res, left);
        this.waiters.push(() => {
          clearTimeout(t);
          res();
        });
      });
    }
  }
  async none(pred, ms = 300) {
    await new Promise((r) => setTimeout(r, ms));
    expect(this.msgs.filter(pred)).toEqual([]);
  }
  async waitClose(ms = 3000) {
    return Promise.race([this.closed, new Promise((_, rej) => setTimeout(() => rej(new Error("not closed")), ms))]);
  }
}

async function connect(room, query) {
  const res = await SELF.fetch(`https://relay.test/room/${room}?${query}`, { headers: { Upgrade: "websocket" } });
  expect(res.status).toBe(101);
  return new Client(res.webSocket);
}

async function signIn(pc, { sigKey = pc.kp.privateKey, key = pc.key } = {}) {
  const c = await connect(pc.room, "role=pc");
  const ch = await c.next((m) => m.t === "challenge");
  const sig = await crypto.subtle.sign("Ed25519", sigKey, enc.encode(`cuse-relay-v1:${pc.room}:${ch.n}`));
  c.send({ t: "auth", key, sig: b64(sig) });
  return c;
}

async function signedInPc(pc) {
  const c = await signIn(pc);
  await c.next((m) => m.t === "ok");
  return c;
}

const roomStub = (room) => env.ROOM.get(env.ROOM.idFromName(room));

async function storageKeys(room) {
  return runInDurableObject(roomStub(room), async (_i, state) => [...(await state.storage.list()).keys()].sort());
}

beforeEach(async () => {
  await runInDurableObject(env.REGISTRY.get(env.REGISTRY.idFromName("registry")), (_i, state) => state.storage.deleteAll());
});

describe("routing", () => {
  it("answers anything else with an empty 404", async () => {
    for (const path of ["/", "/room", "/room/short?role=pc", "/other", "/room/" + "a".repeat(32) + "?role=bogus"]) {
      const r = await SELF.fetch("https://relay.test" + path, { headers: { Upgrade: "websocket" } });
      expect(r.status).toBe(404);
      expect(await r.text()).toBe("");
    }
    // no upgrade header
    const r = await SELF.fetch("https://relay.test/room/" + "a".repeat(32) + "?role=pc");
    expect(r.status).toBe(404);
    expect(await r.text()).toBe("");
    // phone without device
    const r2 = await SELF.fetch("https://relay.test/room/" + "a".repeat(32) + "?role=phone", { headers: { Upgrade: "websocket" } });
    expect(r2.status).toBe(404);
  });
});

describe("pc sign-in", () => {
  it("accepts the right key and sends nothing but a challenge before ok", async () => {
    const pc = await makePc();
    const c = await connect(pc.room, "role=pc");
    const ch = await c.next((m) => m.t === "challenge");
    expect(ch.n.length).toBeGreaterThan(30);
    // before ok, other frames are ignored (no storage written)
    c.send({ t: "devices", ids: ["x"] });
    await new Promise((r) => setTimeout(r, 100));
    expect(await storageKeys(pc.room)).toEqual([]);
    const sig = await crypto.subtle.sign("Ed25519", pc.kp.privateKey, enc.encode(`cuse-relay-v1:${pc.room}:${ch.n}`));
    c.send({ t: "auth", key: pc.key, sig: b64(sig) });
    await c.next((m) => m.t === "ok");
    expect(await storageKeys(pc.room)).toEqual(["owner"]);
    c.ws.close();
  });

  it("refuses a bad signature and a key that does not match the room", async () => {
    const pc = await makePc();
    const other = await makePc();
    const c1 = await signIn(pc, { sigKey: other.kp.privateKey });
    expect(await c1.waitClose()).toBe(4003);
    const c2 = await signIn(pc, { sigKey: other.kp.privateKey, key: other.key });
    expect(await c2.waitClose()).toBe(4003);
    expect(await storageKeys(pc.room)).toEqual([]);
  });

  it("keeps the first owner key: a room id cannot be taken by a second key", async () => {
    const pc = await makePc();
    const c = await signedInPc(pc);
    // a different key cannot even claim this room id (hash mismatch)
    const other = await makePc();
    const bad = await signIn({ ...pc, kp: other.kp, key: other.key });
    expect(await bad.waitClose()).toBe(4003);
    // the stored owner is the first key, and a mismatching stored owner would be refused too
    await runInDurableObject(roomStub(pc.room), async (_i, state) => {
      expect(await state.storage.get("owner")).toBe(pc.key);
      await state.storage.put("owner", other.key);
    });
    const again = await signIn(pc);
    expect(await again.waitClose()).toBe(4003);
    c.ws.close();
  });

  it("refuses a new owner when MAX_ROOMS is reached", async () => {
    const pcs = [await makePc(), await makePc(), await makePc(), await makePc()];
    for (const pc of pcs.slice(0, 3)) {
      const c = await signedInPc(pc);
      c.ws.close();
    }
    const c4 = await signIn(pcs[3]);
    expect(await c4.waitClose()).toBe(4003);
    // an existing owner still gets in
    const c1 = await signedInPc(pcs[0]);
    c1.ws.close();
  });

  it("replaces the old PC socket with 4001", async () => {
    const pc = await makePc();
    const a = await signedInPc(pc);
    const b = await signedInPc(pc);
    expect(await a.waitClose()).toBe(4001);
    b.ws.close();
  });
});

describe("phones", () => {
  it("closes a phone that is not listed, or any phone before a PC owner exists, with 4003", async () => {
    const pc = await makePc();
    const early = await connect(pc.room, "role=phone&device=d1");
    expect(await early.waitClose()).toBe(4003);
    const c = await signedInPc(pc);
    const stranger = await connect(pc.room, "role=phone&device=d1");
    expect(await stranger.waitClose()).toBe(4003);
    c.ws.close();
  });

  it("passes messages both ways with presence", async () => {
    const pc = await makePc();
    const c = await signedInPc(pc);
    c.send({ t: "devices", ids: [await hid("d1")] });
    await new Promise((r) => setTimeout(r, 100));

    const p = await connect(pc.room, "role=phone&device=d1");
    expect(await p.next((m) => m.t === "pc")).toEqual({ t: "pc", on: true });
    expect(await c.next((m) => m.t === "phone")).toEqual({ t: "phone", from: "d1", on: true });

    p.send({ t: "msg", box: "QUJD", key: "ignored" });
    expect(await c.next((m) => m.t === "msg")).toEqual({ t: "msg", from: "d1", box: "QUJD" });
    c.send({ t: "msg", to: "d1", box: "REVG" });
    expect(await p.next((m) => m.t === "msg")).toEqual({ t: "msg", box: "REVG" });

    // ping answered by the hibernation auto-response
    p.send("ping");
    expect(await p.next((m) => m === "pong")).toBe("pong");

    // the PC going away tells the phone; a replacement tells it back
    c.ws.close();
    expect(await p.next((m) => m.t === "pc")).toEqual({ t: "pc", on: false });
    const c2 = await signedInPc(pc);
    expect(await p.next((m) => m.t === "pc")).toEqual({ t: "pc", on: true });
    expect(await c2.next((m) => m.t === "phone" && m.on)).toMatchObject({ from: "d1" });

    p.ws.close();
    expect(await c2.next((m) => m.t === "phone" && !m.on)).toEqual({ t: "phone", from: "d1", on: false });
    c2.ws.close();
  });

  it("does not announce pc off when a PC is replaced", async () => {
    const pc = await makePc();
    const a = await signedInPc(pc);
    a.send({ t: "devices", ids: [await hid("d1")] });
    await new Promise((r) => setTimeout(r, 100));
    const p = await connect(pc.room, "role=phone&device=d1");
    await p.next((m) => m.t === "pc");
    const b = await signedInPc(pc);
    await a.waitClose();
    await p.none((m) => m.t === "pc" && m.on === false);
    b.ws.close();
  });

  it("closes a device's open sockets at once when its id is removed", async () => {
    const pc = await makePc();
    const c = await signedInPc(pc);
    c.send({ t: "devices", ids: [await hid("d1"), await hid("d2")] });
    await new Promise((r) => setTimeout(r, 100));
    const p1 = await connect(pc.room, "role=phone&device=d1");
    const p2 = await connect(pc.room, "role=phone&device=d2");
    await p1.next((m) => m.t === "pc");
    await p2.next((m) => m.t === "pc");
    c.send({ t: "devices", ids: [await hid("d2")] });
    expect(await p1.waitClose()).toBe(4003);
    expect(p2.code).toBeNull();
    // and it cannot come back
    const again = await connect(pc.room, "role=phone&device=d1");
    expect(await again.waitClose()).toBe(4003);
    c.ws.close();
    p2.ws.close();
  });
});

describe("pairing", () => {
  it("passes the key with the box, replies by pair id, and expires", async () => {
    const pc = await makePc();
    const c = await signedInPc(pc);
    c.send({ t: "pairing", ids: [await hid("tok")] });
    await new Promise((r) => setTimeout(r, 100));

    const bad = await connect(pc.room, "role=pair&pair=wrong");
    expect(await bad.waitClose()).toBe(4003);

    const p = await connect(pc.room, "role=pair&pair=tok");
    await p.next((m) => m.t === "pc");
    await c.next((m) => m.t === "phone" && m.from === "pair:tok" && m.on);
    p.send({ t: "msg", box: "Ym94", key: "UEs=" });
    expect(await c.next((m) => m.t === "msg")).toEqual({ t: "msg", from: "pair:tok", box: "Ym94", key: "UEs=" });
    c.send({ t: "msg", to: "pair:tok", box: "cmVwbHk=" });
    expect(await p.next((m) => m.t === "msg")).toEqual({ t: "msg", box: "cmVwbHk=" });

    // PAIRING_TTL_MS is 1500 in the test config: the open pair socket is closed, new ones refused
    expect(await p.waitClose(5000)).toBe(4003);
    const late = await connect(pc.room, "role=pair&pair=tok");
    expect(await late.waitClose()).toBe(4003);
    expect((await runInDurableObject(roomStub(pc.room), (_i, s) => s.storage.get("pairing")))).toEqual({});
    c.ws.close();
  });

  it("drops a pairing socket when the PC withdraws the token", async () => {
    const pc = await makePc();
    const c = await signedInPc(pc);
    c.send({ t: "pairing", ids: [await hid("tok2")] });
    await new Promise((r) => setTimeout(r, 100));
    const p = await connect(pc.room, "role=pair&pair=tok2");
    await p.next((m) => m.t === "pc");
    c.send({ t: "pairing", ids: [] });
    expect(await p.waitClose()).toBe(4003);
    c.ws.close();
  });
});

describe("limits", () => {
  it("drops frames over the rate and closes with 4008 after 100 drops", async () => {
    const pc = await makePc();
    const c = await signedInPc(pc);
    c.send({ t: "devices", ids: [await hid("d1")] });
    await new Promise((r) => setTimeout(r, 100));
    const p = await connect(pc.room, "role=phone&device=d1");
    await p.next((m) => m.t === "pc");
    for (let i = 0; i < 100; i++) p.send({ t: "msg", box: "x" + i });
    await new Promise((r) => setTimeout(r, 300));
    let got = 0;
    while (c.msgs.some((m) => m.t === "msg")) {
      await c.next((m) => m.t === "msg");
      got++;
    }
    expect(got).toBeGreaterThanOrEqual(55);
    expect(got).toBeLessThan(80); // burst of 60 plus a little refill, the rest dropped
    for (let i = 0; i < 300; i++) p.send({ t: "msg", box: "y" + i });
    expect(await p.waitClose()).toBe(4008);
    c.ws.close();
  });

  it("closes a frame over 96 KB with 1009", async () => {
    const pc = await makePc();
    const c = await signedInPc(pc);
    c.send({ t: "devices", ids: [await hid("d1")] });
    await new Promise((r) => setTimeout(r, 100));
    const p = await connect(pc.room, "role=phone&device=d1");
    await p.next((m) => m.t === "pc");
    // exactly at the cap still passes
    const head = JSON.stringify({ t: "msg", box: "" }).length;
    p.send({ t: "msg", box: "a".repeat(96 * 1024 - head) });
    expect((await c.next((m) => m.t === "msg")).box.length).toBe(96 * 1024 - head);
    p.send({ t: "msg", box: "a".repeat(96 * 1024) });
    expect(await p.waitClose()).toBe(1009);
    c.ws.close();
  });
});

describe("unauthenticated pc sockets", () => {
  it("closes a pc socket that has not signed in within the timeout (alarm)", async () => {
    const pc = await makePc();
    const c = await connect(pc.room, "role=pc");
    await c.next((m) => m.t === "challenge");
    expect(await c.waitClose(5000)).toBe(4003);
  });

  it("closes a late sign-in on the message too, even before the alarm fires", async () => {
    const pc = await makePc();
    await runInDurableObject(roomStub(pc.room), (i) => {
      i.env.AUTH_TIMEOUT_MS = "20";
    });
    try {
      const c = await connect(pc.room, "role=pc");
      const ch = await c.next((m) => m.t === "challenge");
      await new Promise((r) => setTimeout(r, 60));
      const sig = await crypto.subtle.sign("Ed25519", pc.kp.privateKey, enc.encode(`cuse-relay-v1:${pc.room}:${ch.n}`));
      c.send({ t: "auth", key: pc.key, sig: b64(sig) });
      expect(await c.waitClose()).toBe(4003);
    } finally {
      await runInDurableObject(roomStub(pc.room), (i) => {
        i.env.AUTH_TIMEOUT_MS = "1500";
      });
    }
  });

  it("keeps at most 4 unauthenticated pc sockets per room: the oldest is closed with 4008", async () => {
    const pc = await makePc();
    const socks = [];
    for (let i = 0; i < 5; i++) {
      const c = await connect(pc.room, "role=pc");
      await c.next((m) => m.t === "challenge");
      socks.push(c);
      await new Promise((r) => setTimeout(r, 5));
    }
    expect(await socks[0].waitClose()).toBe(4008);
    await new Promise((r) => setTimeout(r, 100));
    expect(socks.slice(1).map((c) => c.code)).toEqual([null, null, null, null]);
    for (const c of socks.slice(1)) c.ws.close();
  });
});

describe("OWNER_ROOM", () => {
  const setOwnerRoom = async (room, value) => {
    await runInDurableObject(env.REGISTRY.get(env.REGISTRY.idFromName("registry")), (i) => {
      if (value === undefined) delete i.env.OWNER_ROOM;
      else i.env.OWNER_ROOM = value;
    });
    await runInDurableObject(roomStub(room), (i) => {
      if (value === undefined) delete i.env.OWNER_ROOM;
      else i.env.OWNER_ROOM = value;
    });
  };

  it("lets only the named room be claimed", async () => {
    const mine = await makePc();
    const other = await makePc();
    await setOwnerRoom(mine.room, mine.room);
    await setOwnerRoom(other.room, mine.room);
    try {
      const reg = env.REGISTRY.get(env.REGISTRY.idFromName("registry"));
      expect((await reg.fetch("https://registry/claim?room=" + other.room)).status).toBe(403);
      expect((await reg.fetch("https://registry/claim?room=" + mine.room)).status).toBe(200);
      const c = await signedInPc(mine);
      c.ws.close();
    } finally {
      await setOwnerRoom(mine.room, undefined);
      await setOwnerRoom(other.room, undefined);
    }
  });

  it("refuses a sign-in from another room at the room itself", async () => {
    const mine = await makePc();
    const other = await makePc();
    await setOwnerRoom(other.room, mine.room);
    try {
      const res = await roomStub(other.room).fetch(`https://relay.test/room/${other.room}?role=pc`, { headers: { Upgrade: "websocket" } });
      expect(res.status).toBe(404);
    } finally {
      await setOwnerRoom(other.room, undefined);
    }
  });
});

describe("storage", () => {
  it("holds nothing but the owner key and the lists after a session", async () => {
    const pc = await makePc();
    const c = await signedInPc(pc);
    c.send({ t: "devices", ids: [await hid("d1")] });
    c.send({ t: "pairing", ids: [await hid("tok3")] });
    await new Promise((r) => setTimeout(r, 100));
    const p = await connect(pc.room, "role=phone&device=d1");
    await p.next((m) => m.t === "pc");
    p.send({ t: "msg", box: "SECRET-BOX-CONTENT" });
    await c.next((m) => m.t === "msg");
    c.send({ t: "msg", to: "d1", box: "SECRET-REPLY" });
    await p.next((m) => m.t === "msg");
    p.ws.close();
    c.ws.close();
    await new Promise((r) => setTimeout(r, 100));

    expect(await storageKeys(pc.room)).toEqual(["devices", "owner", "pairing"]);
    const all = await runInDurableObject(roomStub(pc.room), async (_i, s) => JSON.stringify([...(await s.storage.list()).entries()]));
    expect(all).not.toContain("SECRET");
    const reg = await runInDurableObject(env.REGISTRY.get(env.REGISTRY.idFromName("registry")), async (_i, s) => [...(await s.storage.list()).keys()]);
    expect(reg).toEqual(["rooms"]);
  });
});

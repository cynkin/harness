// cuse relay: passes sealed frames between a laptop ("pc") and its paired phones.
// Contract: docs/designs/phone-app.md section 8.1. No dependencies.
//
// The relay never opens a box. It keeps only: the room's owner public key, the list of allowed
// device-id hashes, and the list of pairing-token hashes with their expiry. It logs only counts
// and close codes, never frame content.

export { Room } from "./room.js";
export { Registry } from "./registry.js";

const ROOM_RE = /^[A-Za-z0-9_-]{32}$/;
const MAX_ID = 128;

function notFound() {
  return new Response(null, { status: 404 });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const m = /^\/room\/([^/]+)$/.exec(url.pathname);
    if (request.method !== "GET" || !m || !ROOM_RE.test(m[1])) return notFound();
    if ((request.headers.get("Upgrade") || "").toLowerCase() !== "websocket") return notFound();

    const role = url.searchParams.get("role");
    if (role === "phone") {
      const d = url.searchParams.get("device");
      if (!d || d.length > MAX_ID) return notFound();
    } else if (role === "pair") {
      const p = url.searchParams.get("pair");
      if (!p || p.length > MAX_ID) return notFound();
    } else if (role !== "pc") {
      return notFound();
    }

    const stub = env.ROOM.get(env.ROOM.idFromName(m[1]));
    return stub.fetch(request);
  },
};

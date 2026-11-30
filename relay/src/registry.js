// Registry: one object, named "registry". Counts the owner keys (room ids) this relay serves,
// up to env.MAX_ROOMS (default 3), so a leaked address cannot be used as someone else's relay.

import { DurableObject } from "cloudflare:workers";

export class Registry extends DurableObject {
  async fetch(request) {
    const url = new URL(request.url);
    if (url.pathname !== "/claim") return new Response(null, { status: 404 });
    const room = url.searchParams.get("room") || "";
    const max = Number.parseInt(this.env.MAX_ROOMS ?? "3", 10) || 3;
    // Optional: once the owner sets OWNER_ROOM (the room id shown in cuse Settings), no other room can be claimed.
    if (this.env.OWNER_ROOM && room !== this.env.OWNER_ROOM) return new Response("not this relay's room", { status: 403 });
    const rooms = (await this.ctx.storage.get("rooms")) || [];
    if (rooms.includes(room)) return new Response("ok");
    if (rooms.length >= max) return new Response("full", { status: 403 });
    rooms.push(room);
    await this.ctx.storage.put("rooms", rooms);
    return new Response("ok");
  }
}

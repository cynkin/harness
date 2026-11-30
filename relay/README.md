# cuse relay

A small Cloudflare Worker that lets the cuse phone app talk to cuse on your laptop without
Tailscale or a tunnel. The laptop and the phone both connect *out* to this relay, and the relay
passes messages between them. It is yours: you deploy it once to your own Cloudflare account.

The protocol is in `docs/designs/phone-app.md`, section 8.1.

## What the relay can and cannot see

It can see:

- That a laptop and some phones are connected, when, and how many messages pass (counts only).
- The size and timing of each message.
- Short fingerprints (hashes) of the paired device ids, and the laptop's public key. These are
  all it stores, plus a 150-second list of one-time pairing codes (also hashes).

It cannot see:

- What any message says. Every message is sealed on the laptop or phone before it is sent, and
  only the other end can open it. The relay passes the sealed bytes on and never opens them.
- Your tasks, files, screens, passwords or keys. It cannot read, change or invent a message: a
  message it altered would fail to open at the other end and be thrown away.

Its logs hold only counts and connection close codes, never message content.

It also protects itself: only the laptop that first signed in to a room can use that room,
phones that are not on the laptop's list are refused, removing a phone at the laptop cuts it off
at once, there is a rate limit and a 96 KB size limit per message, and the relay serves at most
`MAX_ROOMS` laptops (3 by default; change `MAX_ROOMS` in `wrangler.toml`) so a leaked address
cannot be used by strangers. A laptop connection that has not signed in within 10 seconds is
closed, and a room keeps at most 4 such connections (the oldest is closed with 4008).

## Lock the relay to your laptop (OWNER_ROOM)

Until your laptop has signed in once, anyone who knows the relay address could take one of the
`MAX_ROOMS` slots. To close that: after the first deploy, open cuse **Settings › Devices › Phone
app**, copy the **room id** it shows, put it in `relay/wrangler.toml` under `[vars]`:

```
OWNER_ROOM = "<your room id>"
```

and run `npx wrangler deploy` again. From then on only that room id can be claimed or used, and
every other room is refused. (Leave it out and the relay behaves as before.)

## Cost

It runs on Cloudflare's **free plan** (Workers Free), which supports Durable Objects with SQLite
storage. The relay uses WebSocket hibernation, so it costs nothing while idle. One person's
use fits well inside the free limits. No card is needed.

## Deploy (once, by you)

You need a free Cloudflare account and Node.js.

```
cd relay
npm install
npx wrangler login
npx wrangler deploy
```

`wrangler login` opens your browser so you can sign in to Cloudflare; the login is yours and
cuse never sees it. When `wrangler deploy` finishes it prints an address like
`https://cuse-relay.<your-name>.workers.dev`. Copy it, and paste it into cuse under
**Settings › Devices › Phone app**.

## Tests

```
cd relay
npm install
npm test
```

The tests run the Worker locally in the real Workers runtime (no Cloudflare account needed).

## Notes

- `ping` (plain text) on a socket is answered with `pong` without waking the object.
- Close codes: 4001 replaced by a newer laptop connection, 4003 not allowed or removed or
  expired, 4008 too many frames too fast, 1009 frame too large.
- Close code 4008 is also used when a room has more than 4 laptop connections waiting to sign in.
- Pairing codes live 150 seconds; for tests this can be shortened with the `PAIRING_TTL_MS` var.

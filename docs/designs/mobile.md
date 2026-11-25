# The phone app: remote control (16 Nov 2026)

Designed now, built last. The owner watches and steers cuse on his PC from his phone: see runs
live, answer approvals, send a note, stop, start a goal.

This replaces item 6 of `docs/designs/next-features.md` (ntfy and Telegram stay as optional
plain notifications).

## Decisions

- **A web app first (PWA), installable from the browser.** No store, no fee, one codebase
  (plain HTML, CSS, ES modules, like the desktop UI, reusing its `api.js`, `summary.js` and
  transcript rendering). Later it is wrapped with Capacitor into an Android APK for the
  download page; iOS stays a PWA (a store account costs money every year).
- **The PC never opens a port to the internet.** Two ways to reach it, the person picks one:
  1. **Tailscale** (the owner already uses it): the remote listener binds only to the
     tailnet address, and `tailscale serve` gives it HTTPS. Nothing else is needed.
  2. **A relay** for people without a tailnet: the PC keeps one outbound WebSocket to a small
     relay (a Cloudflare Worker with a Durable Object, free tier); the phone connects to the
     same relay. The relay only passes sealed messages; it holds no keys and stores nothing.
- **End-to-end sealed.** At pairing the PC and the phone exchange X25519 public keys; every
  message is sealed with a key derived from them (libsodium `crypto_box`). Over Tailscale this
  is a second layer; over the relay it is what keeps the relay blind.
- **Pairing is done at the PC.** Settings, Devices, "Pair a phone" shows a QR code holding the
  address, the PC's public key and a one-time code good for two minutes. The phone scans it,
  sends its own public key and a name; the PC shows "Pair with Pixel 8?" and the person
  confirms on the PC. A device can be removed at any time; removal takes effect at once.

## What a phone may do

Per device, set at pairing and editable in Settings:

| Level | Allows |
|---|---|
| **Watch** | sessions list, live transcript, plan, outcome |
| **Answer** (default) | Watch, plus answer approvals and questions, send a note, pause, stop |
| **Start** | Answer, plus start a goal, resume, follow up |

Rules that no level changes:

- Approvals of kind `purchase`, `credentials`, `secret`, `account` and `system` can only be
  answered at the PC, unless the person turns on "allow from phone" per kind, at the PC.
- "Always allow" cannot be given from the phone: once or this run only.
- A goal started from the phone runs in `ask` mode, never `goal`, and is marked "from phone" in
  the log. Settings, keys, rules, hooks and MCP servers cannot be read or changed remotely.
- Every remote action is logged with the device name. Five failed unseals from one device
  shut it out for a minute, doubling each time to at most an hour (changed 25 Nov, see below).
- The phone never receives keys, file contents beyond what the transcript shows, or screenshots
  unless "send screenshots" is on for that device.

## Screens

1. **Runs:** the list by day with status dots; pull to refresh; a bar at the top when something
   waits for an answer.
2. **A run:** the transcript as on the desktop, one line per step; the plan as a collapsible
   strip; a composer for a note; Pause and Stop.
3. **An approval:** a full-screen card: what, why, the two answers allowed remotely and "No".
   Arrives as a push notification (Web Push from the PC through the relay or directly; with
   Tailscale only, the PWA polls while open and an optional ntfy topic wakes the phone).
4. **New goal** (Start level): text, working folder from the recent list, tool sets.
5. **Devices and connection:** status, last seen, unpair.

Same look as the desktop app's themes; thumb-reachable controls; works offline to show the
last state it saw.

## Server side

- `cuse/app/remote.py`: a second listener, off by default, with its own router that exposes
  only: sessions list, events, stream, answer request, message, pause, stop, start (by level).
  It never serves the desktop routes. All bodies are sealed; the device id is in a header.
- `cuse/app/devices.py`: paired devices (`devices.dat`, DPAPI): id, name, public key, level,
  per-kind switches, last seen.
- `cuse/app/relay_client.py` and `relay/worker.js` (the Cloudflare Worker), only for way 2.
- `mobile/`: the PWA (manifest, service worker, the screens). Served by the remote listener.

## Order of building

1. Remote listener with pairing and the Watch level over Tailscale; the PWA's Runs and Run screens.
2. Answer level: approvals, notes, pause, stop.
3. Start level.
4. The relay and Web Push.
5. The Capacitor wrap and an APK.

## Done when

- Paired over Tailscale, the phone shows a live run and answers an approval; the run carries on.
- A request with a wrong or missing device key gets nothing, not even an error body.
- A purchase approval cannot be answered from the phone; "always allow" is not offered.
- Unpairing at the PC cuts a connected phone off within five seconds.
- With the relay: the Worker's logs and storage hold no readable content (checked by reading
  what it receives).
- A security review of `remote.py` by a second builder before it ships.

## As built: steps 1 and 2 with the phone password (25 Nov 2026)

Files: `cuse/app/seal.py`, `cuse/app/devices.py`, `cuse/app/remote.py`, the Devices routes in
`cuse/app/server.py`, Settings › Devices in `cuse/app/ui/views/settings.js`, and `mobile/`.
Tests: `tests/harness/test_remote.py`.

- **Sealing.** libsodium's `crypto_box_easy` byte for byte (X25519, HSalsa20, XSalsa20-Poly1305).
  PyNaCl is used when installed (`pip install cuse[remote]`); without it X25519 and Poly1305 come
  from `cryptography` and only the Salsa20 core is in `seal.py`, checked against NaCl's published
  key and the vendored `@noble/ciphers` 1.3.0 that the phone uses (`mobile/vendor/`). The phone
  uses WebCrypto for X25519 (a non-extractable key in IndexedDB) and PBKDF2, so the PWA needs a
  secure context: `tailscale serve` in front of a listener on 127.0.0.1.
- **Where it listens.** Off by default. Only 127.0.0.1, or an address in 100.64.0.0/10 that sits
  on the adapter named Tailscale (that range is also carrier NAT). Never 0.0.0.0, a LAN address or
  IPv6. An organization's `remote = false` lock keeps it off. Settings live in `devices.dat`.
- **A dedicated https port.** Give the remote listener its own port on the tailnet, apart from
  anything else `tailscale serve` shares on 443:
  `tailscale serve --bg --https=8443 http://127.0.0.1:47615`, then set "Address the phone opens"
  to `https://<pc>.<tailnet>.ts.net:8443` (check the flags with `tailscale serve --help`; they have
  changed between versions). The listener stays on 127.0.0.1; the phone app needs this https.
- **Pairing.** Settings › Devices › Pair a phone: a QR of `https://<address>/#pair=<base64 of
  {v, k: PC key, c: code}>` (a fragment, so the code never reaches a server log). The code is
  ten characters, one use, two minutes; five wrong claims cancel every code. The phone shows a
  fingerprint of its key and the PC shows the same before the person confirms.
- **Requests.** `POST /r/pair` (X-Cuse-Key) and `POST /r/api` (X-Cuse-Device); the operation is
  inside the box with a time (two minutes either way) and is taken once (the box nonce is
  remembered). Anything wrong gets a closed connection with no status line. The reply carries
  the request's nonce. Operations: hello, sessions, events, wait (a 25 s long poll), and at the
  Answer level answer, message, pause, stop. Start's operations are in step 3 below.
- **Risky approvals.** purchase, credentials, secret, account and system, and any kind ranked
  above one of them in `gate.SEVERITY` (a decision names only its most severe kind, so a delete
  may hide a purchase), are answered yes only with the phone password and only for kinds whose
  switch is on for that device (all on at pairing). "No" is always taken; "always" never.
- **Phone password.** Set at the PC. The phone sends H = PBKDF2-SHA256(password, salt, 600k),
  sealed; the PC keeps Argon2id(H, salt2) (argon2-cffi or `cryptography`; PBKDF2 600k if neither).
  Five wrong proofs turn risky answers off for that phone until "Turn risky answers on again".
- **After the second builder's review (25 Nov).** The phone shows its own fingerprint before it
  claims a code, and the person types its first four characters at the PC (the PC never shows
  it); three wrong tries cancel the pairing. A second claim of a code makes that pairing
  contested: neither phone is paired, the PC says so, and the phone that failed is told to
  decline any pairing the PC then asks about. The QR is shown with a Copy button; the link text is
  hidden unless asked for. Notes from a phone are the person's (`from_phone` user events) but are
  left out of `gate.person_texts`, so they never name a site, place or file. A risky yes from the
  phone is "once" only; from_content, private_read and outside_read need the password too.
  Arguments of secret, goal_secret and credentials approvals are hidden on the phone. Each
  message's time must be later than the last one taken from that device (kept in devices.dat), so
  the phone sends one call at a time and a newer call ends its wait. Bodies are capped (2 KB for
  pairing, 32 KB otherwise), only `application/octet-stream` and the listener's own Origin are
  taken, at most 8 connections are handled at once, and a malformed request gets no page. Five
  boxes that do not open shut a device out for a minute, doubling to at most an hour (anyone who
  learns a device id could cause it, so it is not permanent). Five wrong phone passwords still
  turn risky answers off until the PC turns them on (reach.md).
- **Log.** `<home>/runs/remote-log.jsonl`: every phone action that changes something (and
  connects, refusals, boxes that did not open, locks) with the device's name, and every change at
  the PC. Reads (sessions, events, waits) are not logged.

## As built: step 3, the Start level (25 Nov 2026)

Files: `cuse/app/remote.py` (operations and `start_goal`), `cuse/app/runs.py` (`phone=True` on
start, resume and follow-up), one line each in `cuse/loop.py` and `cuse/gate.py`, Settings ›
Devices, `mobile/app.js`, and `cuse/app/channels/telegram.py` (its `/goal` now calls the same
`remote.start_goal`). Tests: `tests/harness/test_remote_start.py`, one more in `test_telegram.py`.

- **Operations at the start level:** `start_options` (the folder names by index, the PC's tool
  sets), `start {goal, folder, folder_name, toolsets}`, `resume {session}`, `follow_up {session,
  text}`. Any other field in these (a path, `mode`, a tick, `plan`, `profile`, `driver`,
  `browser`, `effort`) refuses the whole request, and the refusal is logged. Below the start level
  each is refused and logged.
- **One start function for the phone and Telegram** (`remote.start_goal`): the folder is an index
  into `start_folders` (the default folder, then the PC's workspaces that exist) and must come with
  the name the phone was shown, so a list that changed in between is refused; tool sets must all be
  in the PC's own `toolsets`; then `Runs.start(..., phone=True)`, which takes only the folder and
  tool sets. Telegram's `/goal` uses it with the default folder.
- **Ask mode.** Every launch from a phone (start, resume, follow-up) runs in `ask` mode, or the
  settings' own mode when that is stricter (`plan`). Resume and follow-up keep the PC's other
  choices but drop the sign-in, administrator and bot-check ticks for that launch; `app.json` is
  not changed, so the PC's own resume still has them.
- **from_phone.** A phone's goal has `from_phone: true` in its start event (and `app.json`, so a
  retry or fork of it keeps the mark); a phone's follow-up has it in its `user` event. The gate's
  `person_texts` leaves both out, as it already left out a phone's notes: words from a phone never
  name a site, place or file. The remote log has `from_phone: true` on start, resume and follow-up.
- **Plan mode is not switched off from a phone.** A follow-up to a run whose last turn ended in a
  plan runs in plan mode again (read tools only), so the phone can ask for changes; Approve is at
  the PC.
- **Settings › Devices** offers Watch, Answer and Start, at pairing and per device.
- **PWA:** a New goal screen (text, the folder list, tool set chips, all on by default) from the
  Runs screen at the start level; on a run that is not going, Follow up and Resume (no Resume on a
  plan).

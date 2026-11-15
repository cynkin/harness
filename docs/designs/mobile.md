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
  lock it until re-paired.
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

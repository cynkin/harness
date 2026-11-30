# The phone app: the whole desktop app on Android (1 Dec 2026)

The owner wants an installable Android app that works like the Claude Code app: everything that can
be done in the desktop app can be done from the phone. The agent still runs on the laptop only; the
phone is a screen and a keyboard for it. Play Store later, if wanted; sideloaded APK first.

This builds on `mobile.md` (sealing, pairing, devices, the phone password) and replaces its
Tailscale and tunnel ways in (`reach.md` 1, 1b) for this app. The owner's decisions of 1 Dec:

- **Full, with guards:** a new device level, **Full**, above Watch, Answer and Start. Every desktop
  screen and action, settings included. Secret values never reach the phone, and the riskiest
  changes need the phone password (section 4).
- **No Tailscale, no tunnel: the owner's own small relay.** Like the Claude app, laptop and phone
  both connect *out* to a server in the middle that passes messages. The middle is a Cloudflare
  Worker on the owner's free Cloudflare account, deployed once with one command. Every message is
  sealed end to end, so the relay cannot read or change any of them.

## 1. The pieces

```
 phone app (Capacitor, Android)            Cloudflare (owner's account)          laptop
 ┌────────────────────────────┐   wss    ┌──────────────────────────┐   wss   ┌────────────────────┐
 │ desktop UI, phone layout   │ ───────► │ Worker + 1 Durable Object│ ◄────── │ cuse app server     │
 │ relay transport (api.js)   │  sealed  │ per laptop ("room"):     │ sealed  │ relay client        │
 │ keys in Android Keystore   │  frames  │ passes frames, stores    │ frames  │ phone router: same  │
 └────────────────────────────┘          │ nothing readable         │         │ routes as desktop   │
                                         └──────────────────────────┘         └────────────────────┘
```

- `relay/` (new): the Worker and its Durable Object, `wrangler.toml`, and a README with the one
  deploy command. No dependencies beyond the Workers runtime.
- `cuse/app/relay_client.py` (new): one outbound WebSocket from the laptop to its room, kept open
  while "Phone app" is on, reconnecting with a growing delay. Off by default.
- `cuse/app/phone_router.py` (new, crucial file): opens each sealed request, checks the device and
  its level, looks the route up in the route table (section 3), runs it through the **same handler
  the desktop uses**, cleans the reply (section 4) and seals it back.
- `phone/` (new): the Capacitor Android project. Its web part is the desktop UI
  (`cuse/app/ui`), copied in at build time, with a phone stylesheet and a relay transport in place
  of `fetch`. One UI codebase: a feature added to the desktop appears on the phone at the next APK
  build.
- `mobile/` (the PWA) stays for now; it is removed, with the tunnel code, once this app works and the
  owner agrees (memory: ask before removing the tunnel).

## 2. The relay

- **Rooms.** One Durable Object per laptop. The room id is a hash of the laptop's relay key (an
  Ed25519 key made at first use, kept in `devices.dat` with DPAPI).
- **Who may hold a room.** The laptop signs the relay's challenge with its key. The first key to
  claim a room id owns it; nobody else can sit in the laptop's place.
- **Who may knock.** The laptop gives its room the list of paired device ids (hashes only). The
  room drops connections from any other id before passing anything on. The real check is still the
  seal: a frame the laptop cannot open is dropped and counted (`mobile.md`'s lock-out rules).
- **What passes through.** Opaque frames `{to, from, box}`, 64 KB each at most, and a per-room rate
  limit. Nothing is written to storage except the room's owner key and the device-id list. Logs
  carry no frame content.
- **Cost.** Workers Free with SQLite-backed Durable Objects and WebSocket hibernation: one person's
  use fits well inside the free limits. The Worker refuses rooms beyond a small number per account
  so a leaked URL cannot be used as someone else's relay.
- **Deploy.** `cd relay; npx wrangler login; npx wrangler deploy`, done by the owner once (the
  login is theirs). The address it prints goes into Settings › Devices › Phone app. cuse never
  deploys anything itself.

## 3. The phone router: every desktop route, classified

The desktop server has one route table (98 routes, `server.py @route`). The phone router uses the
same handlers, but every route must be in exactly one class, or the phone gets "not available":

| Class | Meaning | Examples |
|---|---|---|
| **open** | Allowed at the Full level as on the desktop | state, sessions, events, start, stop, pause, message, follow-up, resume, plan approve, tasks, changes, undo, rewind, checkpoint, artifacts, files of a session, context, compact, the browser pane (look, take over, input, hand back), harness views and runs, skills, memory, profiles, workspaces, doctor, commands, processes |
| **password** | Allowed with a fresh phone-password proof | API keys (set or delete), saved sign-ins (add or delete), policy, trust, rules and permissions, limits, hooks, MCP servers, plugins, Telegram channel; starting or resuming with the **sign-ins** or **administrator** tick or in `goal` mode; answering an approval with "always" |
| **laptop** | Never from the phone; the screen says "only at the laptop" | the native folder picker and "show in Explorer" (the phone gets a folder list instead), app update install, devices and pairing (a phone never pairs another phone or raises its own level), the phone password itself |

- A test fails when a desktop route has no class, so a new desktop feature is decided on, never
  silently open.
- Approvals keep `mobile.md`'s rules for risky kinds (purchase, credentials, secret, account,
  system): yes needs the phone password; "always" is now possible from the phone, with the password.
- Everything a phone does that changes something is in `remote-log.jsonl` with the device's name,
  as now. A run started from the phone keeps `from_phone`, so the gate never takes a site, place
  or file from the phone's words (`gate.person_texts`); the Full level does not change that.
- The event stream: the phone subscribes; the laptop pushes the same messages `/api/stream` sends,
  sealed, at most a few per second per session (deltas are joined). Browser-pane frames go as JPEG
  at 2 frames a second while that screen is open.
- Attachments (photos, files from the phone) go up in sealed 48 KB pieces, 20 MB at most.

## 4. Guards

- **Secret values never leave the laptop.** Replies pass a cleaner: any field named like a key,
  token, password or secret is replaced with "saved" or "not set", and every known key value is
  masked in text (the same masking the shell output uses, `known_keys`). Keys and passwords can be
  *set* from the phone (password class) but never read back.
- **The phone password** (`mobile.md`): asked when a password-class action is first used; the proof
  is good for that action, or for 5 minutes if the owner ticks "for 5 minutes" on the phone. Five
  wrong passwords turn password actions off for that phone until re-enabled at the laptop.
- **Losing the phone.** Unpairing at the laptop cuts it off within five seconds (the room drops
  its id and the laptop forgets its key). The app's own key is in the Android Keystore,
  non-exportable, behind the phone's screen lock.
- `phone_router.py`, `relay_client.py` and the Worker get a second builder's security review
  before the first APK is installed.

## 5. The app

- **Look:** the Claude Code app's shape. A drawer of runs by day, with a bar on top when something
  waits for an answer; the run as a conversation with the composer at the bottom; approvals and
  questions as bottom sheets; new task as a sheet with the same options as the desktop form;
  Settings as a list of pages. The desktop themes.
- **Built from the desktop UI.** The views (`views/*.js`) are reused; `app.css` gets a phone layout
  (one column, thumb-height controls, no hover-only controls). Where a desktop view cannot fit a
  phone it gets a phone variant beside it, not a second app.
- **Connection.** One WebSocket to the relay, opened when the app is in front. An optional "Stay
  connected" switch runs an Android foreground service so approvals arrive as notifications while
  the app is closed. Google's push service (FCM) only if the Play Store version wants it later.
- **Pairing.** Laptop: Settings › Devices › Pair the phone app shows a QR (relay address, room id,
  the laptop's sealing key, a one-time code). Phone: scan, see its fingerprint, the owner types the
  first four characters at the laptop (`mobile.md`). The level is chosen there; Full is offered.
- **App updates.** The laptop knows the APK it built. When the phone's app is older, the app offers
  the new APK, sent from the laptop sealed; Android asks the owner to install it.

## 6. Building it

- **Tools needed on this PC:** the Android SDK command-line tools, platform and build tools (about
  1.5 GB, downloaded from Google with the owner's yes), and a JDK 21 if Gradle refuses the JDK 22
  that is here. Node is here. Capacitor, pinned.
- **Signing:** a debug-signed APK for sideloading first. A release keystore before any Play Store
  upload; its password is typed by the owner in their own terminal, as with the installers.
- **Who builds:** design here; Sonnet builders code each step; the lead reviews every diff;
  `phone_router.py`, `relay_client.py` and the Worker at high effort with the second review.

## 7. Order

1. The Worker and `relay_client.py`, tested against the real Worker run locally (`wrangler dev`)
   and against a fake relay in the tests.
2. `phone_router.py`: the route classes, the cleaner, the password class, the stream; tests that
   every route is classified and no secret value comes back from any route.
3. The relay transport in the UI and the phone layout; tried in a phone-sized browser first.
4. The Capacitor project and a debug APK; installed on the owner's phone.
5. "Stay connected" and notifications; app updates from the laptop.
6. With the owner's yes: remove the tunnel, and the PWA once nothing needs it.

## Done when

- From mobile data, with no Tailscale and no tunnel, the phone starts a goal with plan first,
  approves the plan, answers an approval, watches the browser pane and takes it over, and opens the
  artifact the run made.
- Every desktop route is classified; a new unclassified route fails a test.
- No route returns a secret value to the phone (a test sets keys and saved sign-ins and checks every
  reply).
- Changing an API key or starting with the administrator tick needs the phone password.
- The relay's storage and logs hold no readable content (checked by reading what it receives).
- Unpairing cuts the phone off within five seconds.
- The second builder's security review is done and its findings fixed.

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

## 8. Wire protocol (the contract every piece builds to)

### 8.1 Relay frames (JSON text WebSocket frames, 96 KB at most)

Connect: `wss://<relay>/room/<room>?role=pc`, `?role=phone&device=<did>` or `?role=pair&pair=<token>`.

- **Room id** = base64url (no padding) of SHA-256 of the laptop's Ed25519 relay public key, first
  32 characters.
- **PC sign-in.** The relay sends `{"t":"challenge","n":<b64 32 random bytes>}`. The PC answers
  `{"t":"auth","key":<b64 Ed25519 public>,"sig":<b64 signature of "cuse-relay-v1:"+room+":"+n>}`.
  The key must hash to the room id; the first key that signs in owns the room (kept in the room's
  storage), and a later sign-in must be the same key. Then `{"t":"ok"}`. Nothing else is taken from
  a PC socket before `ok`. A new signed-in PC socket replaces the old one.
- **Rooms per relay:** at most `MAX_ROOMS` (env, default 3) owner keys, kept in one registry object.
- **Allowed devices.** PC → relay `{"t":"devices","ids":[h…]}` and `{"t":"pairing","ids":[h…]}`
  where h = base64url SHA-256 of the device id or the pairing token. Kept in room storage
  (pairing ids drop after 150 s). A phone or pair socket whose hash is not on the list is closed
  with 4003 before anything passes. Removing an id closes its open sockets at once.
- **Messages.** phone → relay `{"t":"msg","box":b64}` (a pair socket adds `"key":<b64 phone X25519
  public>`); relay → PC `{"t":"msg","from":<did or "pair:"+token>,"box":…,"key"?:…}`.
  PC → relay `{"t":"msg","to":<did or "pair:"+token>,"box":…}`; relay → phone `{"t":"msg","box":…}`.
- **Presence.** relay → PC `{"t":"phone","from":…,"on":true|false}`; relay → phone
  `{"t":"pc","on":true|false}` on connect and whenever it changes.
- **Limits.** 30 frames a second per socket (bursts to 60); over: the frame is dropped, and after
  100 drops the socket is closed with 4008. Frames over 96 KB: closed with 1009.
- `ping` → `pong` as the hibernation auto-response. The relay keeps no frame content anywhere and
  logs only counts and close codes.

### 8.2 Inside the box

`box` = `seal.seal(key, json)` with key = crypto_box key of the PC's sealing key (devices.dat, the
existing one) and the phone's X25519 key, exactly as `mobile.md` 25 Nov. JSON inside:

- **Phone → PC:** `{"n":<int>,"t":<unix s>,"k":<kind>,…}`. `n` increases by at least 1 with every
  message from that device, for the device's whole life (the phone stores it); the PC refuses any
  `n` not above the last it took (kept in devices.dat) and any `t` more than 120 s away.
  Kinds:
  - `req`: `{"id","method","path","query"?,"body"?,"proof"?}` — a desktop API call.
  - `sub` / `unsub`: the event stream on / off.
  - `frames` `{"sid"}` / `frames_stop`: the browser pane's frames.
  - `part` `{"id","i","of","data":b64}`: pieces of a large request body (attachments), 48 KB each,
    put together before the `req` with the same id (which then has `"body_parts":of`).
  - `pair` `{"code","name"}`: on a pair socket only.
  - `paired`: is my pairing confirmed at the PC yet?
- **PC → phone:** `{"n":<int>,"k":…}`, `n` increasing within one relay connection (the phone
  refuses one not above the last).
  - `res` `{"id","status","data"}`; a raw reply (an artifact, a file) is `{"id","status","raw":b64,
    "type"}`, split into `res_part` `{"id","i","of","raw"}` pieces when over 48 KB.
  - `events` `{"list":[…]}`: what `/api/stream` sends, cleaned (section 4), joined over 150 ms.
  - `frame` `{"sid","seq","w","h","jpeg"}`, at most 2 a second, newest only.
  - `paired` `{"state":"waiting"|"paired","device"?,"level"?}`.
  - `bye` `{"why"}`: unpaired or locked; the phone forgets the pairing on "unpaired".

### 8.3 Pairing over the relay

1. Laptop: Settings › Devices › Pair the phone app → `devices.start_pairing()` plus a random
   pairing token; the relay is told the token's hash. QR / link:
   `cuse://pair#<base64url JSON {"v":2,"r":<relay https url>,"m":<room>,"k":<PC sealing public>,
   "p":<pairing token>,"c":<code>}>`.
2. Phone: makes its X25519 key, connects as `role=pair`, sends `pair` sealed with
   box_key(phone secret, PC public) and its public key beside the box. The PC opens it with the
   existing `devices.claim(...)`; the phone shows its fingerprint; the owner types its first four
   characters at the laptop (`devices.confirm`), choosing the level (Full offered).
3. The PC adds the device id to the relay's list, sends `paired` with the device id, drops the
   pairing token. The phone reconnects as `role=phone&device=<did>`.

### 8.4 Files

| File | Owner |
|---|---|
| `relay/` (Worker, Durable Objects, tests, README) | relay builder |
| `cuse/app/relay_client.py`, `cuse/app/devices.py` (Full level, `n`, relay key, relay settings), Settings › Devices "Phone app" part of `settings.js`, the `/api/devices/app*` routes | laptop builder |
| `cuse/app/phone_router.py`, the route `pattern` kept in `server.Routes` | router builder |
| `cuse/app/ui/transport.js`, the transport switch in `api.js`, `phone/web-extra/` (pairing screen, `phone.css`), `phone/build-web.mjs` | phone UI builder |
| `phone/` Capacitor project | lead, after the above |

Interface between laptop and router: `phone_router.Router(app, devices)`, with
`router.handle(did, rec, msg, send)` for one opened message (`send(dict)` seals and sends to that
device) and `router.closed(did)` when its socket goes; it subscribes and unsubscribes the hub itself.

## As built (1 Dec 2026)

Files: `relay/` (Worker, `Room` and `Registry` Durable Objects, 15 vitest tests), `cuse/app/relay_client.py`,
`cuse/app/phone_router.py`, `cuse/app/devices.py` (level `full`, the Ed25519 relay key, `room_id`, app
settings, `accept_counter`, app pairings), `server.Routes.match_full`, `/api/devices/app*`, Settings ›
Devices › Phone app, `cuse/app/ui/transport.js` (+ a switch in `api.js`), `phone/` (web-extra, build-web,
Capacitor project, `build-apk.ps1`). Tests: `test_phone_router.py` (40), `test_relay_client.py` (17) with
`tests/harness/fake_relay.py`, `phone/test/` (18), `relay/test/` (15).

Changes from the plan above:
- **Capacitor 8.6.3**, not 9: Capacitor 9's CLI needs Node 24 and this PC has Node 22. Android minimum
  is 8.0 (API 26; the QR scanner needs it, and the box needs a WebView with X25519 anyway); target 36.
  `phone/build-apk.ps1` needs the Android SDK and a JDK 21 (`%LOCALAPPDATA%\cuse-build\jdk-21*`).
- **The phone's key** is a non-extractable WebCrypto X25519 key in the app's WebView storage (as the
  PWA), not the Android Keystore; Android backup is off (`allowBackup="false"`) so it is never copied
  off the phone.
- **Route classes:** 101 routes: 68 open, 13 password, 16 laptop, 4 conditional (start, resume, follow-up:
  password with the sign-ins or administrator tick or `goal` mode, also when the run being continued had
  them; answering a request: "always", or a yes to a kind `remote.needs_password` names). A route with no
  class is laptop-only, and a test fails until it is classified. Any `PUT /api/settings` needs the
  password (a harmless subset can be opened later).
- **Replies over 48 KB**, JSON too, come as a `res` header plus `res_part` pieces; base64 everywhere is
  url-safe without padding (the relay's sign-in uses standard base64, as `atob` reads it).
- **Answers that need the password:** a yes from the phone to an approval of a kind ranked above a risky
  one (a delete, say) asks for the phone password, as `mobile.md` rules for the Start level. A wrong
  password asks again with the reason; five lock it until the laptop turns it on again.
- **Bye reasons:** `unpaired` (the phone forgets the pairing), `locked`, `level`, `refused`, `declined`.
- **The relay:** until the laptop has claimed its room, anyone who knows the relay address could take
  the `MAX_ROOMS` slots (they read nothing; the fix is to redeploy). `relay/.npmrc` sets
  `legacy-peer-deps` (npm crashed without it).

Tried live on 1 Dec (all on this PC: `wrangler dev --local` running the real Worker, the cuse app with
the real home, the phone app's web part in a 375×812 browser tab): the laptop signed in to the Worker;
pairing by link, fingerprint typed at the laptop, level Full; a goal started from the phone ran on the
laptop and streamed back (`from_phone` in its start event and app.json; the start in remote-log.jsonl);
reload kept the pairing; a protected change (limits) asked for the password, a wrong one was refused,
logged and asked again, the right one went through; laptop-only routes refused; none of the laptop's
API keys in 14 settings and state replies (checked by hash); a delete approval answered from the phone
(with the password) and the run finished; the run's side panels and the file preview opened full
screen; unpairing at the laptop put the phone back on its pairing screen in 3.1 s. Phone layout fixes
made from that try: the new-task bar's Start button pushed off screen, the side panels beside the
conversation, the run list drawer cut to half height and its buttons over the titles, the title bar's
task-list button hidden, half-width drawers.

Not tried yet: the APK on a real phone; the Worker deployed on Cloudflare; QR scanning and the
`cuse://` deep link (they need the device); the browser pane's live frames over the relay; "Stay
connected" and notifications, and APK updates from the laptop (section 7, steps 5 and 6, not built).

### After the second builder's security review (1 Dec)

Two high, seven medium and seven low findings, all fixed (tests: `test_phone_review.py`, 31;
`phone/test/hardening.test.mjs`; four more relay tests):
- **Starting again from a prompt** of a run that had the administrator or sign-ins tick or goal mode
  needs the password. **Goal mode and the ticks are judged on the effective settings** (a profile or
  the default mode), and `Runs` itself refuses them from a Full phone unless the router checked a
  proof for that request (`guard_full_phone`, `PROOF_CHECKED`), so no route can skip it.
- **Secret approvals** have their arguments hidden as on the Start level; **notes and task messages
  from the phone** are `from_phone`; the **file route** refuses credential files (more names on the
  desktop too, the gate's credential checks on the phone); a **working folder or a new workspace**
  outside the known ones needs the password.
- **"Remember for 5 minutes" is a grant held by the laptop** (in memory, 300 s, ended by a wrong
  password, unpairing, a level change, a lock, a changed password or the phone going offline); the
  phone keeps no proof after the request that used it, refuses weak password settings
  (< 600 000 iterations, < 16-byte salt) and pins the first salt.
- **Command lines** (MCP servers, hooks) and every string on the phone path have secret flags,
  `NAME=value` assignments, URL query values and `user:pass@` masked.
- **Replays by the relay:** every laptop message carries an epoch (`e`, new per relay connection),
  and each stream a phone nonce (`c`); the pairing counter moves only after a claim by that key.
- **Pairing links only fill the box** and show the relay's host; pairing starts on a tap; relays must
  be https (127.0.0.1, localhost, 10.0.2.2 for development).
- **The phone:** an app lock (fingerprint or the phone's PIN) when the app opens and after 5 minutes
  away (`@aparajita/capacitor-biometric-auth` 10.0.0); no backup and no device-to-device copy of its
  data (`dataExtractionRules`); a Content-Security-Policy; agent pages shown without scripts.
- **The relay:** an unsigned laptop socket is closed after 10 s, at most 4 per room; `OWNER_ROOM`
  locks the relay to one room (Settings › Devices › Phone app shows the room id).
- Section 4's "Android Keystore" is not used: the phone's key is a non-extractable WebCrypto key in
  the app's own storage, protected by the app lock and the no-backup rules.

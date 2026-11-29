# Reach: phone, a messaging channel, self-paced runs, an SDK

This is item 8 of `claude-code-adoption.md`. It builds on `mobile.md` (16 Nov), which stays the
contract for the phone app, and adds the owner's decisions of 24 Nov (`hermes-adoption-decisions`).
Everything here is off by default and set at the PC.

## 1. The phone remote (`mobile.md`), with one change

- **Build:** `mobile.md`'s order steps 1 to 3: the remote listener over Tailscale, pairing by QR,
  the Watch, Answer and Start levels, and the PWA screens.
- **The change, a phone password for risky approvals:**
  - `mobile.md` keeps purchase, credentials, secret, account and system approvals at the PC.
  - The owner decided they may be answered from the phone with a **phone password**, set at the
    PC (Settings › Devices) and never sent in clear.
  - The phone sends a proof: the PBKDF2 or Argon2 hash of the password, sealed in the message.
    The PC checks it against its stored verifier.
  - Five wrong tries lock risky answers from that device until the owner re-enables them at the
    PC.
  - Without a password set, these kinds stay PC-only, as `mobile.md` says.
- **What stays as `mobile.md` says:**
  - "always allow" is never offered on the phone;
  - goals from the phone run in `ask` mode;
  - settings, keys, rules and hooks are never reachable remotely.
- **Crucial files:**
  - `cuse/app/remote.py` and `devices.py` are crucial files. They are built at high effort, and
    the lead reviews every diff;
  - `mobile.md`'s "Done when" includes a second builder's security review.

## 1b. Reaching the phone without Tailscale: a Cloudflare tunnel (29 Nov 2026)

The owner wants the phone to work from anywhere without Tailscale. The listener still binds only to
127.0.0.1; `cloudflared`, started by cuse as its own child process, carries
`https://<name>` to it. Nothing else changes: every `/r/` body is still a crypto_box, pairing still
needs the PC's key from the QR fragment and the four-character check typed at the PC, risky answers
still need the phone password.

Settings › Devices › "Reach the phone through": **Tailscale** (as before) or **Cloudflare tunnel**,
which has two kinds:
- **Quick** (no account): `cloudflared tunnel --no-autoupdate --url http://127.0.0.1:<port>`; the
  `https://*.trycloudflare.com` address is read from its output (30 s at most) and becomes the
  phone address. The address is new at each start, and the phone app's keys belong to its address,
  so a phone must be **paired again after each restart**. The page says so.
- **Named** (the owner's Cloudflare account and domain, stable address): the tunnel token and the
  hostname set in Cloudflare (`cuse.example.com`). The token goes to cloudflared in its environment
  (`TUNNEL_TOKEN`), never on the command line; it is kept in `devices.dat` (DPAPI) and never
  returned to the UI (only "a token is saved").

Rules:
- Tunnel on forces bind 127.0.0.1; the phone address is the tunnel's, and the listener's Origin
  check takes it.
- cuse finds `cloudflared.exe` on PATH or in WinGet's links folder; it never downloads it. Missing:
  the page shows `winget install Cloudflare.cloudflared`.
- cuse stops only the cloudflared it started (by its process object), when remote access goes off,
  the tunnel setting changes, or the app exits. If cloudflared exits on its own, the error shows on
  the page and the listener stays on 127.0.0.1.
- Honest limit, written on the page: Cloudflare ends the TLS, so it sees the phone app's page and
  script as served (never the sealed messages). With a quick tunnel the address is public and random;
  with either, the guards above are what keep others out.

Done when: quick and named tunnels start and stop with remote access; the phone address in the QR
is the tunnel's; the token never leaves devices.dat except into cloudflared's environment; a sealed
`/r/api` round trip works through a real quick tunnel; tests cover parse, start failure, stop by
process, settings validation and Origin.

## 2. One messaging channel: Telegram

- **The channel:** a bot the owner creates (BotFather). Its token is in the vault, and it talks
  only to the owner's Telegram user id, set at the PC.
  - Messages from any other id are dropped unanswered.
  - It uses long polling outbound (`getUpdates`); no webhook and no open port.
- **It does:**
  - sends a run's end (status, answer up to 3,500 characters);
  - sends a question or approval, with inline buttons for the answers the phone level allows;
  - takes `/goal <text>` (Start level only, `ask` mode) and `/stop`;
  - a reply to a question message is the answer.
- **Never:**
  - risky kinds: Telegram is not end-to-end sealed, so purchase, credentials, secret, account and
    system approvals are refused there, even with the phone password, and say "answer at the
    PC or in the phone app";
  - secrets, screenshots or file contents beyond the answer text.
- **Files:**
  - new `cuse/app/channels/telegram.py`;
  - `cuse/approve.py` (a channel answerer beside the app's). That is a crucial file, and the lead
    reviews it.

### As built (25 Nov 2026)

- Files: `cuse/app/channels/__init__.py`, `cuse/app/channels/telegram.py`, the Channels routes in
  `cuse/app/server.py` (`GET /api/channels`, `PUT /api/channels/telegram`,
  `POST /api/channels/telegram/test`), Settings › Channels. Tests: `tests/harness/test_telegram.py`,
  against a local fake of the Bot API. `approve.py` is not changed: answers go through the app's
  own open requests (`approver.Requests`), as the phone's do.
- The token and the settings (owner id, level, on) are in `<home>/channels.dat` (DPAPI). The token
  is write-only; errors name the kind of failure only, with the token scrubbed.
- At each start the backlog is skipped (`getUpdates` offset -1), so nothing sent while it was off
  runs. Updates from another user, or another chat, are dropped unanswered and logged without
  content.
- Level (default answer): watch only sends; answer adds buttons, replies to questions, notes
  (`from_phone`) and `/stop` (the run replied to, or the latest going); start adds `/goal`, in
  `ask` mode. Buttons are "Allow once" and "No" only; a risky kind (`remote.needs_password`) gets
  "No" only. A button is a random token mapped here, good once and only under its own message;
  the answer is checked again against the open request.
- An org lock `remote = false` keeps it off. Every action is in `runs/remote-log.jsonl` with
  `"by": "telegram"`.

## 3. Self-paced runs (`schedule_next`)

- A scheduled run may call `schedule_next(when, goal)` once, to set its own next run: "in 2
  hours", or a time.
  - It goes through `cuse/schedule.py` beside Task Scheduler entries.
  - The new entry carries the same permissions as the run that set it, never more.
  - A chain stops after 24 self-set runs, or by the global pause switch (Hermes batch).
- Files: `cuse/schedule.py`, a new tool in `cuse/tools/tasks.py`.

## 4. A small SDK

- `cuse.sdk.run(goal, workdir=..., mode="ask", on_event=callback) -> Outcome`. It is a thin,
  documented wrapper over `loop.run` with the app's approver or a callback approver.
- `cuse.sdk.device()` gives the `cuse.mcp_device` tools in-process.
- File: new `cuse/sdk.py` and `docs/sdk.md`.

## Order of building

1. The phone remote: steps 1 and 2 (Watch and Answer), with the phone password.
2. Telegram.
3. The phone Start level.
4. `schedule_next`.
5. The SDK.

The relay, Web Push and the APK stay later, as in `mobile.md`.

## Done when

- `mobile.md`'s "Done when" holds.
- A risky approval from the phone succeeds with the right password and fails with a wrong one.
  Five failures lock it.
- Telegram:
  - a message from another user id gets no reply;
  - a risky approval is refused there;
  - an end-of-run message arrives.

  It is tested against a local fake of the Bot API, plus one live run by the owner with his
  own bot.
- `schedule_next` keeps the permissions and stops at 24.
- Tests, status and handoff are updated, and the work is pushed.

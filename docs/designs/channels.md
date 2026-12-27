# More channels through one adapter interface (7 Dec 2026)

From `internal notes` §5, gap 6 (Hermes `gateway/platforms`: one adapter per platform).
Read as a reference only.

## What there is

`cuse/app/channels/` holds one channel, Telegram (`reach.md`, section 2): 700 lines whose most
part is safety (owner id only, levels, buttons as one-use tokens, risky kinds never allowed,
masked arguments, no token anywhere). `channels/__init__.py` knows only Telegram, and the server
has routes named for it.

## What this adds

1. **One interface.** A channel is a class with `status()`, `start()`, `stop()` and `test()`,
   and a `store` whose `settings()["on"]` says whether it starts with the app. `channels.KINDS`
   maps a name to its class; `channels.get(app, name)` makes it once, in the app's attribute of
   that name (`app.telegram`, `app.push`); `start_if_on`, `stop` and the app's shutdown go over
   all of them. `GET /api/channels` lists every channel's status. Each channel has its own
   `PUT /api/channels/<name>` and `POST /api/channels/<name>/test`, password-guarded from the
   phone as Telegram's are. Telegram's routes and behaviour are unchanged.
   `channels.dat` holds one section per channel; a save reads the file again and rewrites only
   its own section, so two channels never undo each other's settings.
2. **A second channel: push** (`channels/push.py`), the ntfy protocol (a POST of plain text to
   `<server>/<topic>`, with `Title`, `Priority` and `Tags` headers; ntfy.sh or the person's own
   server). **Watch only, outbound only:** it tells, it never takes an answer, so none of the
   approval rules can be weakened through it.
   - What it sends: "A run needs you" with the kind (approval, question) and the decision kind,
     and "Run done / stopped / ..." when a run ends. **Never** the arguments of a request, a
     question's text or a run's answer, unless the person ticks "Include the goal" (then the
     goal, cut to 120 characters, is added). An ntfy topic is readable by anyone who guesses it,
     so the default says nothing a stranger could use.
   - The topic is a secret (it is the address): kept in `channels.dat` with DPAPI as the
     Telegram token is, write-only through the API, scrubbed from errors. A topic must be 16 or
     more characters of `[A-Za-z0-9_-]` so it cannot be guessed; the server URL must be https
     (http only for localhost, for tests and a server on this PC).
   - Off by default; refused when the organization's `remote = false` lock is on, as Telegram.
   - Every send is logged to `runs/remote-log.jsonl` with `"by": "push"`, without content.
3. **Settings > Channels** shows a Push card under Telegram: on, server, topic (write-only),
   include the goal, Test.

## Not in this step

Discord, Slack and e-mail with answers need what Telegram has (an owner check per platform, one-
use buttons, risky kinds refused) for each one; they are recorded in `internal notes` as the next
step of this design. With the interface they are each one file and one Settings card.

## Done when

- Tests (`tests/harness/test_channels_push.py`) with a local HTTP server standing in for ntfy:
  a request and a run's end each arrive with the right title and no arguments, question or
  answer; with "include the goal" the goal is there, cut; the topic never appears in `status()`,
  an error or the log; a short topic, an http server that is not localhost and the org lock are
  refused; `GET /api/channels` lists both; the generic PUT works for both; Telegram's tests pass
  unchanged.
- Live: the app with the push channel pointed at a local ntfy-compatible server, one real run
  that asks an approval and ends; both notices arrive.

## Step 2: Discord, Slack and e-mail notices (open issue 61, 7 Dec 2026)

Three more channels on the same interface, **watch only and outbound only**, as push is. None
takes an answer: an answer from Slack or Discord needs an app made in the person's workspace and
a per-platform owner check, which is open issue 61's remainder. No channel starts a run or
carries an instruction (`internal notes`, "Deliberately not building").

- **Channels.** `discord` (a Discord channel webhook URL; POST JSON `content`, with
  `allowed_mentions` empty so nothing pings), `slack` (a Slack incoming-webhook URL; POST JSON
  `text`, with `& < >` escaped as Slack asks), `email` (SMTP: host, port, `starttls`, `ssl` or,
  only for a server on this PC, `none`; user; from; up to five to-addresses).
  Files `cuse/app/channels/notify.py` (the shared part), `discord.py`, `slack.py`, `mail.py`.
- **What they send.** The same words as push, three kinds: "a run needs you" (the request kind and
  decision kind), "run <status>" at a run's end, and "an action was refused" when the gate denies
  a call outright (the tool's name and the decision kind; at most one such notice per run a
  minute, the rest counted into the next). Never a request's arguments, a question's text, a
  refusal's reason or a run's answer; the goal (first 120 characters) only with "Include the goal".
- **Secrets.** A webhook URL is the address and a password for it, so it is a secret, as the SMTP
  password is. Both are kept in `channels.dat` (DPAPI, one section per channel, already a harness
  secret the gate refuses to a run) and are set **only from a real terminal**:
  `cuse channel secret discord|slack|email` asks for it hidden and refuses when stdin or stdout
  is not a terminal (a run's shell never is). `cuse channel forget <name>` removes it and turns
  the channel off. The API and the app never take, return or log a secret; `status()` says only
  whether one is set; errors name the failure kind (an exception's class, an HTTP status, an SMTP
  code), never the URL or a server's reply text. A channel reads its section from the file again
  before each send, so a secret set in the terminal works without restarting the app.
- **Checks.** A webhook URL is https (http only for 127.0.0.1, localhost or ::1, for tests), with
  no user, password or fragment. E-mail addresses are one `@` with no spaces, commas or line
  breaks (no header injection); `none` security only to a server on this PC.
- **Settings and routes.** `PUT /api/channels/<name>` takes the non-secret settings
  (`on`, `goal`; e-mail also `host`, `port`, `security`, `user`, `sender`, `to`) and
  `POST /api/channels/<name>/test` sends a test notice; both password-guarded from the phone,
  as push's. Settings > Channels shows one card each: on, include the goal, the e-mail fields,
  whether the secret is set (with the command to set it), Test.
- **Off by default**; refused when the organization's `remote = false` lock is on. Every send is
  logged to `runs/remote-log.jsonl` with `"by": "<name>"`, without content.
- Runs in the terminal (no app) send no notices, as with push: the channels live in the app.

### Done when (step 2)

- `tests/harness/test_channels_notify.py`, with a local HTTP server standing in for Discord and
  Slack and a local SMTP server for e-mail: a request, a refusal and a run's end arrive in each
  platform's shape without arguments, question, reason or answer; the goal only when ticked, cut;
  a refusal burst sends one notice a minute; the secret never appears in `status()`,
  `GET /api/channels`, an error, the log or the session files; a bad URL, an http URL that is not
  local, a bad address, `none` to an outside server and the org lock are refused; the CLI refuses
  without a terminal; Discord's body asks for no mentions; Slack's text is escaped; push and
  Telegram tests pass unchanged; every new route has a phone class.
- Live: the app with all three pointed at local stand-ins, one real run (deepseek-flash) that
  asks an approval, has a call refused and ends; every notice arrives at each stand-in.

### As built (step 2, 7 Dec)

- `cuse/app/channels/notify.py` (the shared `Notice` and `NoticeStore`), `discord.py`, `slack.py`,
  `mail.py`; `KINDS` has `discord`, `slack`, `email`; six routes in `server.py`, each `password`
  in `phone_router.py`; `cuse channel list | secret <name> | forget <name>` in `cli.py`;
  Settings > Channels has a card each (`noticeCard` in `views/settings.js`).
- A refusal notice is sent for an `approval` event whose verdict is `deny` (the gate refused
  outright). An ask the person or nobody answered "no" sends none: the person either answered it
  or got the "a run needs you" notice for it.
- Words in a notice (kinds, the tool's name, the status) pass `_word`: letters, digits, `_ . -`,
  at most 40 characters.
- The store's section is read from `channels.dat` before each send and each `status()`, so a
  secret the terminal set reaches the running app. Without DPAPI (not Windows) the CLI keeps
  nothing and says so.
- Live (7 Dec, deepseek-flash): the app with all three channels at local stand-ins (an HTTP server
  for both webhooks, a plain SMTP server on 127.0.0.1) and two real runs in ask mode; each
  approval's "a run needs you" (`approval (outside_read)`, `approval (unasked_change)`) and each
  run's end arrived at all three, in each platform's shape, with no argument, path or answer and
  no webhook address in a body. An outright refusal could not be drawn from a real run without
  asking it for a credential path (the gate asked rather than refused the delete), so the refusal
  notice is checked through the real pump in `test_channels_notify.py`, not live.
- Not built: answers from Discord or Slack (an app in the person's workspace, an owner check per
  platform; issue 61's remainder), OAuth for mail, secrets on Linux.

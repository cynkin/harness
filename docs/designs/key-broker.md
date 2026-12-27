# Key broker: no process the run can reach holds a key (8 Dec 2026)

Status: **approved 8 Dec 2026: the owner accepted all seven recommendations (end of file). Built
as is in 0aee859. The owner's two later answers (8 Dec)
are in sections 1 and 4, and the first-run address step is in section 3.**

This is part (iv), option B, of `docs/designs/key-lock.md`. The owner asked that no run can reach a key. Parts (i)-(iii) of the key lock stop every direct way to reach a key, and
every way that goes through settings. The broker closes the rest. The owner chose B over A, which would force every command into the sandbox.

## The rule that shapes everything

**The keys live in a separate Windows service, under an account that is not the owner's.** No
process running as the owner ever holds a key: not the app, not a run, not a nested cuse. cuse
asks the service to make each keyed request. The service sends a key only to that key's own
address, and only on the paths cuse uses. It never returns a key, in any answer.

Everything else follows from that rule:
- Code the run starts can at most ask the service to make a model call. That spends money, but
  it does not leak the key.
- Saving a key, tying a key to an address or deleting a key changes what the service does. Each
  needs a Windows administrator token, which means the owner clicks the UAC prompt. A process
  running as the owner cannot click that prompt (`bridge.md` section 4, and the gate's hard deny).
- The service's code and files are writable only by administrators. Otherwise same-user code
  could replace the code and run with the service's rights.

## Where things stand

- **Keys at rest:**
  - `cuse/app/store.py` keeps keys in `<home>/keys.dat`, encrypted with DPAPI in current-user
    scope;
  - `.env` is loaded by `cuse/config.py` (`load_dotenv`);
  - `keylock.hold()` moves the keys out of `os.environ` into `keylock._HELD`, inside the
    process.
- **Where a key is sent:**
  - `cuse/llm.py` `Model._post`: every model call, streaming or not. It uses
    `_key_and_source()`, then `keylock.check(...)`, then the locked request (no proxy, certifi
    roots, no redirects).
  - `cuse/tools/media.py` `_call`: the media API, using the same check.
  - `cuse/mcp.py` around line 503: an approved remote MCP server's `key` entry, sent to that
    server's pinned address.
- **Where a key is read without being sent:**
  - `cuse/app/server.py` `_scrub` (line 2019) and `cuse/live_output.py` line 56 read keys to
    hide them in output;
  - `store.provider_has_key`, `cuse/tui/commands.py` line 160 and `cuse/cli.py` `key allow`
    only ask whether a key exists.
- **Ties:**
  - `<home>/key-ties.json`, through `store.tie`, `untie` and `tied_origin`;
  - `keylock.tie_on_save`.
  - Writing the file is hard-denied by the gate. Anything running as the owner could still
    write it outside the gate.
- **Elevation precedent:** `cuse/elevated.py` starts a helper with ShellExecute "runas". It uses
  a named pipe with a random name, checks the client's process id, does a key handshake, writes
  an admin-only chained log, and builds the pipe's DACL in `user_pipe_security`. The broker
  reuses these patterns. It is not the same thing: the helper lives for one session and runs
  from `sys.executable`, which in development is the user-writable venv. A service that lasts
  cannot work that way.

## 1. The service

- **Account.** A Windows service, `cuse-keys`, running as its virtual account
  `NT SERVICE\cuse-keys`. Question 1 asks the owner to choose between this and SYSTEM. A
  virtual account has no password, cannot sign in, and has none of SYSTEM's rights. A bug in the
  broker then gives away only the keys, not the machine.
- **Code.**
  - Install puts the code into `%ProgramFiles%\cuse-keys\`: an embeddable CPython, the
    `cuse_keys` package (below), `requests`, `certifi`, `urllib3`, `idna` and
    `charset_normalizer`.
  - **Where the Python and the libraries come from (the owner, 8 Dec).**
    The elevated step downloads python.org's embeddable zip for Windows x64 and the five
    libraries' `py3-none-any` wheels from PyPI. It holds each download in memory, and checks its
    sha256 against a value pinned in `cuse/keys_install.py` (`EMBED`, `WHEELS`), with the
    expected size as a cap. Only a match is unpacked into `python\` and `python\site-packages\`.
    Nothing is copied from the owner's Python folder or the venv, and no RECORD file is
    trusted. The `python314._pth` file is written by install, naming only `python314.zip`, `.`
    and `site-packages`, so the service's Python ignores `PYTHONPATH` and the user's site folder.
    A cuse update that changes the pinned versions needs a reinstall (question 2).
  - **What is still trusted at install time.** The pinned hashes and `cuse_keys` come from the
    checkout, and the elevated step runs from the venv's Python. Same-user code that changed the
    checkout or the venv before the owner clicks UAC can still change what is installed; `git
    status` shows such a change in the checkout. B closes the planted-library and planted-Python
    route, and the owner's Python folder is no longer read at all. It cannot protect an install
    from a checkout that is already changed. Without network access, install stops and changes
    nothing.
  - The folder's ACL gives Administrators and SYSTEM full control and everyone else read and
    execute.
  - The service never imports from the repo or the venv, and never reads a file the owner can
    write.
  - Updating it is a reinstall, which needs a UAC click (question 2).
- **Package.** `cuse_keys/` is a new top-level package with a small surface: it does not import
  `cuse`.
  - `service.py`: the service loop, using a plain
    `ctypes` ServiceMain;
  - `vault.py`: the keys and ties;
  - `wire.py`: the frames;
  - `send.py`: the locked request.
- **Data.**
  - `%ProgramData%\cuse-keys\vault.dat` is readable and writable only by
    `NT SERVICE\cuse-keys` and Administrators. It holds `{provider: {key, origins: [..],
    paths: [..]}}`. It is encrypted with DPAPI under the service account, so a copy taken from
    an administrator backup is useless elsewhere.
  - `%ProgramData%\cuse-keys\log.jsonl` records each change and each refusal as a hash chain,
    the same as `elevated.chain`. It never stores a key or a request body.
- **Limits.** The broker's limits are in `%ProgramData%\cuse-keys\limits.json`, which only
  administrators can write. Install writes the values from cuse's `[limits] keys.*`, held to
  the catalogue's floor and ceiling, as `elevated.passed_limits` does. The broker never reads
  cuse's settings file, because a run can change that file.
  - `keys.max_body_mb`: 32;
  - `keys.timeout_seconds`: 600;
  - `keys.max_streams`: 16;
  - `keys.idle_frame_seconds`: 120.

## 2. The pipe and its frames

- **The pipe.**
  - The name is `\\.\pipe\cuse-keys`. It is fixed, so clients can find it.
  - Its DACL gives read and write to the owner's SID and to Administrators. Install records the
    owner's SID.
  - It uses `PIPE_REJECT_REMOTE_CLIENTS`.
- **Squatting.** If the service is stopped, same-user code could create the pipe name itself and
  read what clients send. So before sending anything, the client calls
  `GetNamedPipeServerProcessId`, opens that process's token and checks that its user is
  `NT SERVICE\cuse-keys`, or SYSTEM under question 1. If not, it sends nothing and fails with
  "the key service is not the real one".
- **Frames.** Each frame is a 4-byte length followed by one JSON object, with binary data in
  base64. The service handles one request per connection and uses a thread per connection, up
  to `keys.max_streams`.

| Request | Who may | Answer |
|---|---|---|
| `{"do":"has","provider":P}` | the owner's SID | `{"key":bool,"origins":[..]}`, never the key |
| `{"do":"list"}` | the owner's SID | provider names that have a key, with their origins |
| `{"do":"call","provider":P,"url":U,"method":"POST"\|"GET","headers":{..},"json"\|"body_b64"\|"multipart":..,"stream":bool}` | the owner's SID | `{"status","headers"}`, then `{"chunk_b64"}` frames, then `{"end":true}` or `{"error":..}` |
| `{"do":"set","provider":P,"key":K,"origin":O}` | an elevated client | `{"ok":true}` |
| `{"do":"allow","provider":P,"origin":O}` | an elevated client | `{"ok":true}` |
| `{"do":"delete","provider":P}` | an elevated client | `{"ok":true}` |

- **Elevated** means the service calls `ImpersonateNamedPipeClient` and checks that the client's
  token has the Administrators group enabled. This is the human step: only a process the owner
  started through UAC passes.
  - On a PC where UAC is set to "never notify", that step is silent. Install reads
    `ConsentPromptBehaviorAdmin` and `EnableLUA`. If either is off, it tells the owner that the
    human step is gone and asks whether to install anyway. It never refuses on its own.
- **`call` checks, in order:**
  1. The provider has a key.
  2. The origin of `U` is one of its origins.
  3. The path of `U` is on its path list.
  4. No `Authorization`, `Cookie` or `Proxy-*` header is passed in. The service adds
     `Authorization: Bearer <key>` itself. Only the headers in `send.ALLOWED_HEADERS` pass (Jev's picture switch since version 2).
  5. The body is under `keys.max_body_mb`.
  - Any failure answers `{"error": "..."}`, in the same words `keylock.KeyLocked` uses today,
    and is logged.
- **The request.** It uses no proxy, certifi's roots and no redirects, as `Model._post` does
  today.
- **The answer.** The service streams the response body back unchanged, but first replaces any
  run of the key's bytes with `[key]`. It also drops response headers that echo the request.
- **Path lists.** These are the paths cuse uses. Install fills them per provider kind, and they
  stay data in the vault, not code:
  - `openai`-style: `/chat/completions`, `/v1/chat/completions` and `/models`, plus
    `media.py`'s paths for a provider that has media;
  - `ollama`: `/api/chat` and `/api/tags`.

  They close one hole: with an admin key, some providers let any client make new keys over the
  API. `cuse key allow <provider> --path /x` adds a path, which needs a UAC click.

## 3. The client side in cuse

- **`cuse/keybroker.py` (new)** is the only module that talks to the pipe. It provides:
  - `available()`;
  - `has(provider)`;
  - `call(provider, url, method, *, json=None, body=None, files=None, stream=False, timeout)`,
    which returns a small object shaped like a `requests.Response` (`status_code`, `ok`,
    `text`, `json()`, `iter_lines()`, `headers`), so that `Model._post`, `_stream` and
    `media._call` change little;
  - `set`, `allow` and `delete`. These relaunch cuse elevated with ShellExecute "runas" (the
    pattern in `elevated.py`) to send the one frame, so the owner gets one UAC prompt per
    change.
- **`Model._post`** changes as follows when the broker is installed:
  - when `_key_and_source()` finds no local key and `keybroker.has(provider)` is true, it calls
    `keybroker.call(...)`. The retry, status and error handling stay as they are; `keylock.check`
    is replaced by the broker's own check;
  - when the broker is not installed, everything stays as today, with parts (i)-(iii) only;
  - when the broker is installed but does not answer, the call fails with "the key service is
    not running (services.msc, cuse-keys)". The chain moves on. There is no local key to fall
    back on.
- **`media._call`** goes through `keybroker.call` in the same way.
- **`_scrub` and `live_output`** have no key to scrub when the broker holds it. They keep the
  regex for `Bearer` and `sk-` text.
- **`provider_has_key` and `tui/commands.py`** ask `keybroker.has`.
- **The Keys page, first run and `cuse key`** call `keybroker.set`. The owner sees a UAC prompt
  when saving (question 3).
- **First run shows the address before the key is asked for.** Before the hidden prompt, the
  flow prints the address each provider's key would go to, from cuse.toml where it names one.
  An address that is not that provider's built-in one is marked. After the key is pasted and
  its provider known, a key whose address is not the built-in one is neither checked nor
  saved until the owner answers "Send this key to <address>? Only say yes if you set this
  address yourself. [y/N]". This matters with or without the service, because the check call
  itself sends the key, and a run could have pointed cuse.toml at its own server.
  - A URL that two parsers could read differently never counts as the built-in address. That
    covers a control, space or backslash character (the service's own rule), any non-ASCII
    character, a user name or password, and a host or scheme that urllib3, which requests sends
    with, reads differently from urlsplit. Example: `https://evil.example\@api.deepseek.com`.
    Such a URL is shown escaped to ASCII, so no ESC sequence can redraw the line, together with
    the host requests will connect to, IDNA-encoded (`xn--...`). An IPv6 host keeps its
    brackets.
- **A key found only in the environment.** The owner may set, for example, `DEEPSEEK_API_KEY` in
  their own shell, outside `.env`. Such a key is not protected, and it still works as today,
  through parts (i)-(iii). The status line says once per start: "DEEPSEEK_API_KEY comes from the
  environment, not the key service: a run's code could read it" (question 6).

## 4. Install and migration (`cuse keys install`)

The command is terminal only, like `key allow`. This holds even in full auto (the owner, 8 Dec). The owner's general rule is that only full auto
sends y on its own. Here no y is sent for him at all: the plan's y/N is the only place he sees
which address each key will be tied to, and UAC shows only "Python". A run, full auto included,
that needs the service gets the gate's refusal ("the person runs it in their own terminal")
and tells the owner to run `cuse keys install` himself. The one exception is YOLO (the owner, 9
Dec; `yolo-mode.md`): the install he types answers its own plan and local-address y, and a run
is still refused.

It runs as follows:
1. It shows what it will do:
   - copy to `%ProgramFiles%\cuse-keys`;
   - make the service;
   - move N stored keys;
   - remove M lines from `.env`.

   It names providers and variable names only, never values. It asks y/N.

   **A key tied to a local or plain-http address (the owner, 8 Dec).** An
   origin is local when its scheme is `http`, or its host is `localhost`, a `*.localhost` name,
   a loopback, private (10/8, 172.16/12, 192.168/16, fc00::/7), shared (100.64/10) or
   link-local address, or a bare name with no dot. A name is also looked up at install, and it is
   local when any address it resolves to is (`localtest.me`, `127.0.0.1.nip.io`). A name that
   does not resolve (offline, or a VPN-only name) counts as local, so it is asked about rather
   than guessed. Names are judged only at install and at `cuse key allow`, never at send time.
   If the
   elevated step's lookup differs from the one the owner saw, the digests differ and install
   stops.
   - Install refuses from a compiled build (Nuitka, PyInstaller). Such a build has no
     `cuse_keys` source files to copy, and a service copied from it would not start. Install from
     a source checkout. Such a key goes to whatever answers on that port, so a run's code can
   take the port while the proxy is down and catch the key. The plan lists these keys apart, and
   after the main y/N install asks a second question naming each one and its address: "Move
   these too? [y/N]". On no, they are not moved and stay where they are (listed as "not
   moved"). On no, the plan sent on is the shown plan less those keys. The files are not read
   again, so a tie or `.env` change made while the owner reads is never moved unseen. The answer
   is part of the plan's digest, and the elevated step re-plans and refuses on any difference. `cuse key set` and `cuse key allow` ask the same separate question before tying a
   key to a local address through the service.
2. It relaunches itself elevated: one UAC prompt. The elevated step:
   - copies the files and sets the ACLs;
   - runs `sc create cuse-keys obj= "NT SERVICE\cuse-keys" start= auto`;
   - creates `%ProgramData%\cuse-keys` with its ACL;
   - starts the service.

   **An update never leaves the PC without a service (25 Dec, issue 143).** The new files are
   unpacked into `python.new` while the old service runs. Then the service is stopped, `python`
   becomes `python.old` and `python.new` becomes `python`; files still in use are waited for, up to
   20 s. If any step fails before the new version answers, the old folder comes back and is started,
   and the message says whether it runs. `python.old` exists only until the new version has
   answered, so one found at the start of an install is the good one and is restored first.
   **Nobody's own grants survive.** What the elevated step makes belongs to Administrators; the
   owner and the whole permission list of both folders are set in one step (`set_access`), the
   program's before anything is unpacked in it, and the files below are reset to inherit from them.
3. Still elevated, it reads the owner's `keys.dat` and `.env`, then sends one `set` frame per key
   with the origins from `key-ties.json`. The elevated process runs as the owner, so it can
   decrypt `keys.dat`.
4. When the service confirms each key with `has`, it:
   - deletes `keys.dat`;
   - removes those lines from `.env`, keeping the other lines byte for byte, after a copy to
     `.env.before-keys`;
   - deletes the copy once every key is confirmed (question 4).

   If any step fails, nothing is deleted, and it reports which key failed.
5. `cuse keys uninstall` reverses this, behind a UAC prompt:
   - it writes the keys back into `keys.dat` under the owner's DPAPI scope; the elevated
     process asks the service for an export, which the service answers only to an elevated
     client;
   - it stops and deletes the service;
   - it removes both folders.

   The export is the one place a key leaves the service. It needs the UAC click.

`cuse keys status` prints:
- whether the service is installed and running;
- its version against the repo's version;
- the providers and their origins.

A version mismatch says "run cuse keys install to update".

## 5. MCP server keys

`mcp.py` sends a stored key to a remote MCP server over HTTP or SSE, through the MCP client
library, not through `_post`. Moving it into the broker means proxying a long-lived SSE
connection. Question 5 asks the owner whether MCP keys:
- stay in the owner's `keys.dat`, with a note on the Keys page; this is
  the recommendation for the first build;
- or go through the broker as well, as a second job later.

## Safety

- **Gate.**
  - A command that touches `%ProgramFiles%\cuse-keys`, `%ProgramData%\cuse-keys` or the
    `cuse-keys` service (`sc`, `Stop-Service`, `Set-Service`, `New-Service` naming it) is a hard
    deny, added to `HARNESS_NAMES` and the service rules. Stopping the service only breaks
    model calls, but the gate still says no.
  - Connecting to `\\.\pipe\cuse-keys` from a run's code cannot be stopped by text. It is
    allowed by design, and gives only `has`, `list` and `call`.
- **What same-user code can still do.** It can make model calls on the owner's key to the
  key's own address and paths, which spends money. It can also read the answers. A nested cuse
  can already do both today. The spend limits in `cost-limit.md` count only cuse's own runs. A
  broker-side daily cap is listed under Not doing.
- **What it can no longer do:**
  - read a key, whether from `keys.dat`, `.env`, `os.environ` or a nested cuse's memory;
  - send a key anywhere new;
  - add a path or an address without a UAC click.
- **An administrator token reaches the keys, and nothing here changes that.** Once the owner
  allows the admin helper for a session (`elevated.py`, `shell_run(admin=true)`; full auto may
  allow it), that session's code runs as an administrator. An administrator can tie a key to a
  new address, ask for the uninstall export, or run code as the service and decrypt the vault.
  This is the limit `elevated.py` already states, that "approve once" cannot protect against
  code it runs. The gate's hard deny on `cuse-keys` also applies inside the helper, because
  `elevated.refusal` uses the gate's table. That is a text match only. Question 7 asks the owner
  whether a session that holds the admin helper should be denied the broker's change frames.
- **The two folders.** Every folder that install takes over or uninstall deletes must be
  absolute, named `cuse-keys` and free of `..` (`own_folder`). The first live attempt found the
  program folder computed as Program Files itself. ProgramData lets users make folders, so on a
  first install the data folder is made new (`exist_ok=False`), locked at once to Administrators
  and SYSTEM (no `/T`), and checked to be empty. Before every later icacls it is checked again,
  with lstat, to be a plain folder, never a junction. A junction found there before install is
  refused and never followed.
- **Never done:**
  - the broker never returns a key, except in the uninstall export to an elevated client;
  - cuse never clicks or avoids UAC;
  - install never deletes a key before the broker has confirmed it;
  - the broker never reads a file the owner can write.

## Not doing

- **Linux and WSL.** The same shape would be a systemd system service under its own user, with
  a Unix socket checked by `SO_PEERCRED`. That is a later design. Linux keeps parts (i)-(iii).
- **A spend cap inside the broker.** This can be added later as a `limits.json` value.
- **Hosted relays and phone.** The relay never held keys.
- **Rewriting `keylock.py`.** Its check stays for the path without the broker. With the broker,
  `keylock.hold` still runs, because environment keys still exist.
- **Any change to the gate's other rules, or to `elevated.py`'s helper.**

## Build order

Each job's files do not overlap with another job's. Tier 1 needs an Opus review before commit
(CLAUDE.md).

| Job | Files | Tier |
|---|---|---|
| 1. Broker | `cuse_keys/` (service, vault, wire, send), `tests/harness/test_keys_service.py`: the vault, the checks, the frames and path lists, run in-process without the service | 1 |
| 2. Client | `cuse/keybroker.py`, `cuse/llm.py` (`_post`, `_stream`), `cuse/tools/media.py`, `tests/harness/test_keybroker.py` with a fake pipe server, including the squatter check | 1 |
| 3. Install | `cuse/keys_install.py`, `cuse/cli.py` (`keys install / uninstall / status`, and `key set / allow / delete` through the broker), with tests of the plan text, the `.env` line removal (byte for byte) and the rollback on failure | 1 |
| 4. Callers | `cuse/app/store.py`, `cuse/app/server.py` (`put_key`, `_scrub`), `cuse/tui/firstrun.py`, `cuse/tui/commands.py`, `cuse/live_output.py` | 2 |
| 5. Gate | the hard denies above, in `cuse/gate.py` and `tests/harness/test_gate.py` (skill `gate-change`) | 1 |
| 6. Docs | `key-lock.md` part (iv), `internal notes`, `internal notes`, issue 64 | — |

Jobs 1 and 5 can run at the same time. Job 2 needs job 1's frames. Job 3 needs jobs 1 and 2.
Job 4 comes last.

## Done when

- **Tests:**
  - `test_keys_service.py`:
    - `call` refuses a foreign origin, an unlisted path, a passed-in `Authorization` header
      and an oversized body;
    - `set`, `allow` and `delete` refuse a token that is not elevated;
    - no answer frame contains the key;
    - a key echoed in a response body comes back as `[key]`.
  - `test_keybroker.py`:
    - a model call and a streamed call through a fake broker give the same `Reply` as a direct
      call;
    - a pipe served by the wrong account sends nothing;
    - no broker means today's path.
  - The install tests: `.env` keeps every other line byte for byte, and a failed `set` deletes
    nothing. A download whose sha256 or size differs from the pinned value unpacks nothing.
    The written `._pth` names only the zip, `.` and `site-packages`. A local-address key is moved
    only after its own yes, and the digest changes with that answer.
  - The first-run tests: the address is printed before the key is read, and a key for a
    changed address is neither checked nor saved on no.
  - `tests/harness/test_gate*.py` pass.
- **Live, on this PC, after the owner clicks UAC for install:**
  - `cuse keys status` shows the service running with deepseek at `https://api.deepseek.com`;
  - `keys.dat` is gone, and `.env` has no `DEEPSEEK_API_KEY` line;
  - a deepseek-flash run reaches DeepSeek, streaming included, through the broker;
  - in that run's shell, the review's obfuscated script
    (`getattr(import_module('cu'+'se.app.store'),'get'+'_key')('deepseek')`) prints `None`;
  - a `sitecustomize.py` injected into a nested cuse sees no `Authorization` header;
  - a broker `call` to another origin gets the refusal;
  - `cuse key allow` without the UAC click changes nothing.
- **Review and docs:**
  - the Opus review is done, and each must-fix item is fixed with a test;
  - `key-lock.md` part (iv) says "built as B";
  - status, the handoff and issue 64 are updated.

## Questions for the owner (answered 8 Dec: all seven as recommended)

1. **Service account:** the virtual account `NT SERVICE\cuse-keys`, or SYSTEM? *Recommend the
   virtual account:* a bug in the broker then exposes the keys only, not the whole machine.
2. **Code in Program Files**, with a private Python, so that every cuse update to the broker
   needs a reinstall and a UAC click. *Recommend yes:* a service run from the repo or the venv
   could be replaced by any same-user code, and the broker would protect nothing.
3. **Saving, tying and deleting a key need a UAC click**, the Keys page included. *Recommend
   yes:* it is the only step a run cannot fake. Without it, a run could tie the key to its own
   address.
4. **Migration deletes `keys.dat`, and removes cuse's key lines from `.env`**, after a y/N that
   lists names only and only once the broker has confirmed each key. *Recommend yes:* a key left
   in either place keeps the hole open.
5. **MCP server keys:** leave them in `keys.dat` for now, or proxy them in the
   first build? *Recommend leaving them for now* and doing them as a later job. They go only to
   an address that `cuse mcp approve` pinned.
6. **A key that is only in the owner's environment**, not in `.env` or the store: keep it
   working, with a one-line warning, or refuse it? *Recommend keeping it working with the
   warning*, per your rule against refusing anything without asking.
7. **A session that has the admin helper.** Should the broker refuse `set`, `allow`, `delete`
   and the export while any cuse admin helper is alive? It would check for a live
   `admin-log.jsonl` session marker that the helper writes and only an administrator can clear.
   *Recommend yes.* It is not a wall, because an administrator can clear the marker, but it
   stops the plain way. Otherwise, write the limit down and leave it.

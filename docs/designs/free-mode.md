# Free mode: every rule a setting (4 Dec 2026)

The owner's plan (3 Dec): every hard-coded rule becomes a setting in
`policy.toml`, and one opt-in preset, `mode = "free"` (or `CUSE_FREE=1` in `.env`), sets them all to
allow. With no edit, cuse behaves exactly as today. The prompt-injection defences stay on in free
mode, secrets never reach a model or a log, and every action taken under a relaxed rule is written
down with the rule that let it through.

## Permission modes (the owner, 8 Dec 2026)

- **Edit freely** (`edits`): writes and changes files inside the working folder without asking.
  A delete alone is still asked.
- **Full auto** (`goal`): complete access inside the working folder: writes, overwrites and
  deletes (file tools, and shell deletes whose every path the gate can list) without a question,
  and administrator commands without a question (bridge.md section 4). Hard denies, protected
  roots, credential stores and policy.toml settings still win. A shell delete the gate cannot
  resolve to paths is still asked.

Done when: the full-auto tests in `tests/harness/test_gate.py` pass.

## The rule that shapes everything

**One reader, one question.** `cuse/policy.py` reads the rule settings of `policy.toml` (the
`mode` line, `[approval]`, `[defences]`, `[run]`) and answers one question for every gate:
`policy.verdict(kind, today)`, where `today` is what the gate's own code decided. A kind left at its
default returns `today` unchanged, so the defaults cannot drift; only a value the person wrote, or
the free preset, changes anything.

Why `cuse/policy.py` and not `agent/policy.py`, which the plan named:

- The live path is `cuse/loop.py` -> `cuse/approve.py decide` -> `cuse/gate.py Gate.check`. The
  gate already imports `cuse/policy.py` for its layers (organization, user, project, session) and
  the organization's locks. `agent/policy.py`'s `[approval]` modes reach no gate of the harness
  (`cuse/app/server.py:1602`, `POLICY_NOTE`, says so); they serve the device layer (the app
  launch gate, `agent/surface.py:281`) and the old panel.
- The organization's file must be able to forbid free mode. Only `cuse/policy.py` reads it, and it
  fails closed.
- `agent/policy.py` stays the reader of the device layer's tables (`[sites]`, `[apps]`,
  `[approval_words]`, `[reader]`, `[crawler]`, `[prices]`). Its `load()` asks `cuse/policy.py`
  whether free mode is on and, when it is, starts from the free preset (every `[approval]` kind
  allow, `ask_before_opening` empty), so the launch gate obeys the same switch. Both modules read
  the same file: `agent/policy.path()` now resolves to `cuse.config.ROOT / "policy.toml"` (it
  read the code folder's copy, which differs from the home in an installed app).

## Where things stand (4 Dec)

The plan's file references are partly stale. `agent/engine.py`, `passwords.py`, `keys.py`,
`sandbox.py` and `agent/guard.py` are gone; the retired engine was removed after 14 Nov. Most of
`agent/loop.py`'s gates (`is_blocked`, `needs_approval`, `value_source`, `leaves_site`,
`private_field`) and `agent/commands.py`'s `gate` and `asks_for_secret` are reached by no live
code, only by old tests. The harness has its own versions, listed below.

| Plan item | Where the rule lives today (file:line) | Policy kind | Default (today) |
| --- | --- | --- | --- |
| `captcha` | handed to the person | `captcha` | `ask` (hand over) |
| `secrets` (card number, CVV) | `cuse/gate.py:1295` `NEVER_CARD`, hard deny at `:1378`, `:1385` | `secrets` | `block` |
| `secrets` (one-time code), `password` | `cuse/gate.py:1355` `goal_secret`, `:1388`; verdict `:2170` (allowed in goal mode, asked otherwise) | `password` | `goal` |
| `consent` | no consent rule in the harness; a click the checker thinks was not asked is raised to ask: `cuse/gate.py:1407`, `:2151` (`unasked_change`) | `unasked` | `ask` |
| `off_site` | `cuse/gate.py:1399` (`leave_site`), facts `cuse/tools/browser.py:897` `_leaves` | `off_site` | `goal` |
| `unsourced_values` | gone (`agent/loop.py:282` `value_source`, no caller). The harness traces outside text instead: `cuse/gate.py:1468` `_from_content` | `[defences] injection_guard` | on |
| `system_keys` | Windows key refused: `cuse/tools/app.py:1297`, `cuse/tools/screen.py:770`; the admin helper `cuse/elevated.py:233` | `system_keys` | `block` |
| Ctrl+Alt+Del | only the admin helper refused it (`cuse/elevated.py:235`) | never offered, every mode | - |
| `foreign_tabs` | tabs: `agent/web/page.py:641` `open_tabs`, `:663` `close_tab`, `agent/web/tab.py:395`, `:415`; windows: `cuse/tools/app.py:1427` `app_close`, Alt+F4 at `app.py:1299`, `screen.py:772` | `foreign_tabs` | `block` |
| `shell_secrets` | gone (`agent/commands.py:205` `asks_for_secret`, no caller; `shell_run` is not interactive). A call that sends a password stays asked: `cuse/gate.py:52` `credentials` | not relaxed | `ask` |
| `real_folders` | `APPEND_ONLY_NOTE` gone. Writing or reading outside the work folder: `cuse/gate.py:48` `outside_workdir`, `:50` `outside_read` | `real_folders` | `goal` |
| `outside_sandbox` | `cuse/gate.py:56`, `:75` `NEVER_ALLOWED`; already a setting, `cuse.toml [sandbox] shell` | not in the preset | `ask` |
| `local_only` | `cuse/tools/app.py:422`, `:850`; list in `policy.toml [apps] local_only` (already a setting) | not relaxed (invariant) | refused |
| restriction rules in the shell agent's prompt | gone (the old CLI agent's `shell.py:99-170`) | - | - |
| `strip_addressed` | `agent/loop.py:456`; used by `cuse/tools/browser_render.py:36`, `agent/_shared.py:35` | `[defences] strip_addressed` | on |
| `agent/guard.py` | gone; the injection defences are `cuse/gate.py:1468` `_from_content` and `:1535` `_program_taint` | `[defences] injection_guard` (`CUSE_GUARD`) | on |
| limits `max_steps`, `shell_timeout`, `refusal_streak` | already settings in `cuse.toml [limits]`: `steps` (`cuse/limits.py:88`, off), `shell.default_timeout` (`:230`), `run.max_refusals` (`:100`) | `cuse.toml [limits]` | as today |
| unattended | `cuse/approve.py:34` `DenyApprover`, `:149` (no approver: no); `cuse/schedule.py:574` | `[run] unattended` | `refuse` |
| risky apps | `agent/policy.py:28`, `agent/surface.py:281`, `cuse/tools/app.py:1576` | `risky_apps`, `[apps] ask_before_opening` | `ask`, the list |
| the old `[approval]` kinds | ignored by the harness gate, which has its own table `cuse/gate.py:41` `DEFAULT` | `purchase` `message` `delete` `account` `system` `files` | `ask` `goal` `ask` `ask` `ask` `goal` |
| other harness kinds the plan did not know | `cuse/gate.py:41`: `install`, `download`, `local_file`, `by_sight`, `synthetic_input` | `install` `download` `local_files` `by_sight` `script_input` | `ask` `goal` `ask` `goal` `ask` |
| `[sites] blocked` | read into `agent/config.py:222` but enforced only by the dead `agent/loop.py:377`: the harness ignores it today | hard deny in the gate, every mode | empty list |
| "without deleting" | `agent/commands.py:100` `NO_DELETING`, only in the old CLI gate | in the gate when `delete` is relaxed | asked as today |
| password placeholder swap | `agent/passwords.py` gone. Today a password in the goal reaches the model and the log; the log masks only the typed call (`cuse/loop.py:1884` `_mask`) | `cuse/held.py`, every mode | new |
| ledger | `agent/ledger.py` is the retired engine's and is not written by the harness; the harness's record is the session's `approval` events (`cuse/gate.py:2060`, `cuse/approve.py:164`) | `relaxed` field on approval events | - |

## The settings

`policy.toml`, read by `cuse/policy.py settings()` (cached by the file's time, the organization
file's time and `CUSE_FREE`, `CUSE_GUARD`, `CUSE_BLOCKED_SITES`):

```
mode = "default"          # or "free"; CUSE_FREE=1 in .env does the same

[approval]                # allow | goal | ask | block per kind (table above). Not written: the default.
[defences]
strip_addressed = true    # cut page text addressed to AI agents
injection_guard = true    # trace page text that leaves the PC (CUSE_GUARD=1 forces it on)
[run]
unattended = "refuse"     # or "allow": an ask nobody can answer is a yes, written down as such
```

How a mode applies (`policy.verdict(kind, today)`):

- the kind's default: `today`, whatever the gate decided;
- `allow`: allowed, and the approval event says which kind and who relaxed it;
- `block`: refused;
- `ask`: asked, or refused when `today` refuses;
- `goal` on a kind whose default is not `goal`: `today`. Money, accounts, deletes and installs are
  never the goal's to allow, as before.

The free preset: every `[approval]` kind `allow`, `ask_before_opening` empty, `[run] unattended =
"allow"`, and in `cuse.toml [limits]` the run budgets `steps`, `seconds` and `tokens` off unless
written there. `[limits] cost` stays: the owner named the dollar cap the one guard (24 Nov). Write
`cost = 0` to lift it. The defences are not touched. A key written in the file wins over the preset:
`mode = "free"` with `[approval] purchase = "ask"` still asks before a purchase. Because of that,
the shipped file keeps its `[approval]` lines and the risky-app list as comments.

The organization's file may forbid it: `[locks] free_mode = false` keeps the preset off; doctor and
run start say so.

## The gates, routed

Each gate keeps its detector and asks `policy.verdict` for the decision.

1. **The gate's kinds** (`Gate._by_mode`): `KIND_RULE` maps the gate's kinds to policy kinds
   (`overwrite` -> `files`, `leave_site` -> `off_site`, `outside_workdir` and `outside_read` ->
   `real_folders`, `local_file` -> `local_files`, `synthetic_input` -> `script_input`,
   `goal_secret` -> `password`, `unasked_change` -> `unasked`, the rest by name). Never routed:
   `secret`, `private_read`, `credentials`, `from_content`, `outside_sandbox` (the defences).
2. **The checker's raise** (`unasked`): with `allow`, a raised click goes ahead and is written down.
3. **Cards** (`secrets`): a card number the person held in their request (below), typed on a site
   they named, is a `goal_secret` judged by `secrets`; with anything but `allow`, `NEVER_CARD` as
   today. A card number from anywhere else is refused in every mode.
4. **CAPTCHA** (`captcha`): `allow` turns the bot-check prompt on for the run, unless the
   organization's `bot_checks` lock is off.
5. **System keys** (`system_keys`): the gate adds kind `system_key` for a Windows-key press in
   `app_key` or `screen_key` when the mode is `ask` or `allow`; the tools refuse only on `block`.
   Ctrl+Alt+Del is refused by both tools in every mode (Windows ignores it from injected input).
6. **Foreign tabs and windows** (`foreign_tabs`): `allow` lists and switches to every tab of the
   browser, closes any tab, lets `app_close` and Alt+F4 close a window the run did not open. `ask`
   is `block` here: whether a tab is the run's is known only inside the tool.
7. **Risky apps** (`risky_apps`, `apps`): unchanged code; `agent/policy.load()` applies the preset.
8. **Defences**: `strip_addressed` in `browser_render.text` and `agent/_shared.py`;
   `injection_guard` around `_from_content` and `_program_taint`.
9. **Unattended** (`approve.decide`): an `ask` that nobody can answer (no approver, the
   `DenyApprover`, a terminal that is not interactive) is a yes when `[run] unattended = "allow"`,
   except the defence kinds, which stay no.

## Secrets held out of the model (`cuse/held.py`)

`Session.new` holds every secret in the goal: a value after a password, passcode, PIN, one-time
code, CVV or security-answer label, and a card number that passes the Luhn check, is replaced by a
placeholder such as `{{password_1}}`. The map lives only in the `Session` object, never in a file.
`Session.append` replaces any held value in every event with its placeholder before the line is
written, so no model request (derived from the log), log line or trajectory has it, whatever tool
read it back. The model types the placeholder; the gate judges it as the person's secret
(`goal_secret`, or `secrets` for a card) on the site the request names; `browser_fill` and
`browser_fill_form` put the real value in at the device layer, after the gate. A placeholder that
is not held is refused as today (`secret`). A resumed session has no map: the person types it.

This is the one change in default behaviour: the model sees `{{password_1}}` instead of the value.
No verdict changes.

## Loud

- Run start: a `policy` event, shown by the terminal and the app's log: "Free mode is on (policy.toml)"
  with the relaxed kinds and the defences' state.
- `cuse doctor`: a high finding while free mode is on, one per relaxed kind and per defence off.
- The approval event of a relaxed allow has `relaxed: {kind, mode, by}` and its reason starts
  `[allowed: <kind>]`. `scripts/ledger.py --relaxed` lists them from the sessions.

## Surfaces

- `agent/panel` (Approvals tab): every kind in `agent/policy.KINDS`, a Free mode switch, the two
  defence switches. Its old `[limits]` table belongs to the retired engine and is not offered; the
  harness's limits are in the app's Settings, Limits.
- The app: Settings, Permissions gets a Free mode switch and the defence switches
  (`cuse/app/ui/views/settings.js` only), through `GET /api/policy` and a new
  `PUT /api/policy/free`, which is laptop-only (`cuse/app/phone_router.py`): a phone never turns
  free mode on.

## Safety

- Always, in every mode: `HARD_DENY`, credential stores and saved logins, harness files, `[sites]
  blocked`, a secret or card from a page or file, local-only apps, Ctrl+Alt+Del, the organization's
  locks, the sandbox when the person turned it on, the defences unless the person turns one off.
- The agent cannot turn free mode on: `policy.toml` and `.env` are harness files the gate never
  lets a run write, and the switch is laptop-only.
- "without deleting" in the person's words refuses a delete that `delete` would allow.

## Step 4 (7 Dec): what each item needed in the harness

The plan's step 4 named capabilities the retired engine lacked (`internal notes`). Checked
against the harness on 7 Dec, most exist; this section says where, and designs only what was missing.
Nothing here adds a refusal or turns anything on by default; every new tool goes through the gate by
the same facts as the tool it extends (a gesture is judged as a click on its control).

| Item | In the harness already | Missing, built here |
|---|---|---|
| Hand-off and resume (CAPTCHA, sign-in) | `ask_user` ("sign in, solve a CAPTCHA"); the app's browser pane with Take over for a hidden tab (`browser-pane.md`); a visible `own` browser by default; `browser_sign_in` from the vault; bot checks handed to the person | **Resume**: after an answer, the run is told where its browser is now, so it reads again instead of acting on a page the person changed. **Honest hand-off**: when the run's browser has no window and no pane shows it (a headless browser from the terminal), the question the person sees says so |
| Interruptions | app tools: a control covered by another window is refused as `blocked_by_window` and names it; new windows and an app's own dialogs that came up are reported (`app._new_windows`); `browser_dialog` for a page's alerts; `wait`; the person's pause (`background-input.md`, `presence`) | nothing new |
| Replanning | stall reminders, the recovery ladder and milestones (`bridge.md` 2, `milestones.py`); `update_plan`; rounds (`goal-rounds.md`) | nothing new |
| Drag and spatial | `screen_drag` and `browser_point` drag by sight; `agent/web/page.py` `Page.gesture` (double, triple, right, hover, ctrl-click, shift-click, drag onto another control, the page's own drag and drop) **with no tool calling it** | **`browser_gesture`**, and **left and right** for `browser_scroll` (the page, and a panel that scrolls sideways) |
| Input without the mouse | app tools act through UI Automation patterns in the background (`background-input.md`); the browser over CDP; `screen_key(scancode=true)` | nothing new |
| Large windows | `apps.max_controls`, `apps.full_controls`, the skeleton walk of a large window, "N more controls left out" (`agent/native/window.py`) | nothing new |
| Remaining word lists | every policy kind is a setting; the gate's remaining lists (`DELETERS`, `FETCHERS`, `READERS` ...) classify commands, they are not rules a person relaxes | nothing new; a list to expose needs the owner to name it |
| MINIMIZE (plan 2.8) | `Window` restores a minimised window before acting | **`app_window`**: minimise, maximise, restore, move and resize a window by UI Automation's WindowPattern and TransformPattern |

### Resume after a hand-off

`ask_user`, once answered, adds to its result when the run has a browser tab: "Your browser tab is
at <address> (<title>) now; read it again before acting: the person may have used it." Read from the
tab itself, never from the model. When the run's tab is hidden (`visible` false) and the app has no
pane box for this run, the question shown to the person ends with: "(cuse's browser for this run has
no window here: use the app's browser pane to take over, or say you cannot.)" No change when there
is no browser.

### `browser_gesture(id, how, to?)`

`how` is `double`, `triple`, `right`, `hover`, `ctrl` (Ctrl-click: add to a selection), `shift`
(Shift-click: select a range) or `drag` (`to` = the control to drop it on). It calls `Page.gesture`
(checked as `act` checks a click: the control is there, unchanged, shown, not covered; for a drag,
both on screen together) and reports what changed as `browser_click` does. Gate facts are
`control_facts` of `id`, with the drop target's label and role added as `to_label`, `to_role`, so
the checker sees a drag as acting on both. Effect `act`. A control in a frame is refused with "use
browser_point" (the gesture script runs in the top page).

`browser_scroll` takes `left` and `right` too: the page by most of its width, a panel by most of its
own width (a panel listed for vertical scrolling that does not move sideways says so).

### `app_window(action, x?, y?, width?, height?)`

On a window by its `app_list` number, or 0 for the window last used: `minimize`, `maximize`,
`restore`, `move` (x, y in screen pixels), `resize` (width, height; at least 100 x 60). As built:
`ShowWindow` and `SetWindowPos` (no activation, no z-order change) on the handle, in `Desktop.place`,
which works for every top-level window UI Automation would and needs no pattern. The same `_guard`
as every app tool (UAC, locked screen, cuse's own windows, administrator windows). Reports the
window's state and box after; a window that did not move says so. Effect `act`, gate facts as
`app_close`'s (the app and its title); nothing is closed by it.

### Done when (step 4)

- `tests/harness/test_handoff_resume.py`: an answered `ask_user` with a tab says the address and
  title; with no tab, the result is as before; a hidden tab with no pane adds the line to the
  question the person sees.
- `tests/harness/test_browser_gesture.py` on a local fixture page: double-click, Ctrl-click two
  items, a drag that reorders a list (mouse events) and one by HTML drag and drop, a hover that opens
  a menu, horizontal scroll of the page and of a panel; the gate facts carry `to_label`.
- `tests/harness/test_app_window.py`: minimise, restore, move and resize a fixture window this test
  started (by id), with its box checked after.
- Live, deepseek-flash: a goal that reorders a list by dragging on a local fixture page; a goal that
  moves and resizes a fixture app window.

## Not doing

- `scripts/demo.py --real` (2.11) and a local-only app routed to the local model (2.12).
- A headless browser handed to a terminal person (a headless tab cannot be shown; the app's pane
  is the way). Moving a run's tab into a visible window would need a second browser with its
  cookies: not done.
- `[sites] allowed` as an allow-list in the harness.
- `ask` for `foreign_tabs`.

## Build order

1. `cuse/policy.py` schema, preset, `verdict`, lock; `agent/policy.py` path and preset;
   `policy.toml`. Tests: `tests/harness/test_free_mode.py`, `tests/test_policy.py`.
2. `cuse/gate.py` routes, one kind group at a time, tests after each (tier 1, gate-change).
3. `cuse/held.py`, `cuse/session.py`, `cuse/tools/browser.py` fills.
4. `cuse/approve.py` unattended (tier 1); `cuse/loop.py` captcha and the run-start line.
5. Tools: system keys, tabs and windows, defences.
6. Doctor, `scripts/ledger.py`, panel, app Settings, server route, phone router (tier 1).

## As built (4 Dec)

- "Without deleting" is a hard deny in `classify` (`_no_deleting`), so its reason survives; it
  applies when `delete` is `allow`, also to a tool whose own kind is delete. A page action the
  checker raised while the request says not to delete is asked whatever the settings say (the
  checker has no delete question), and carries the `no_deleting` mark.
- `[sites] blocked` (`gate.blocked_in`): the call's address facts (`url`, `target`, `to`, the
  landed address), its address arguments (`url`, `href`, `target`, `to`, `follow`, `command`,
  `code`, `task` and the like; not a file's content or a search query) are read as a browser
  would: `\` as `/`, percent escapes decoded, full-width dots, any case, punycode and Unicode both
  ways. A blocked domain matches as a host, below it, or as a bare word in a shell line or a
  program ("curl blocked.example"). After the gate: `web_fetch` does not follow a redirect to a
  blocked site, `browser_open` leaves a page that landed on one, a crawl does not read a link to
  one.
- Where a page lands is checked after every browser action that can move it (review R4): open,
  click, a fill with submit, keys and `browser_fill_form` all end in `_report` or `browser_open`,
  which leave a blocked landing for `about:blank` and show nothing of it. `web_extract` (`crawl._page`)
  does not read a page whose final address is blocked; `download` does not follow a redirect to a
  blocked site and refuses a final address on one.
- Over-blocking, known and kept: a blocked domain written as a bare word anywhere in a shell
  line, a program, a sub-agent's task or a prompt is refused ("summarise why blocked.example is
  blocked" is refused too). The person can reword; a miss the other way would let the agent reach
  the site.
- The unattended yes looks at every kind of an asked call (`Decision.kinds`), not only the one
  that names it: a call that is `system` and `credentials` is never the unattended yes. The
  defence set (`policy.DEFENCE_KINDS`) also holds `goal_card` and `no_deleting`. Nor does it
  answer a question the organization's policy asks.
- Held secrets: only the person's words give (`Session.given`): the request, their notes, a
  follow-up, and a parent run's given secrets handed to a sub-agent. A secret a model wrote into
  a sub-agent's task or a forked task is held (kept out of the log) but judged as any other
  text: refused in a secret field, as before this change.
- What is held (review R2, R3), and only when the request names a website (placeholders are
  released only into browser fields, so a file or shell task keeps its value as before):
  - a quoted value after a free-standing label (`password = "p@ss word!"`);
  - an unquoted value after a label and `is`, `was`, `:` or `=` when it looks like a secret (a
    digit or a sign, or capitals past the first letter: `password: Hunter2!`), or when the person
    says it is theirs (`my password is admin`); never true, false, null, none and the like, nor
    `the default password is changeme` or `password: test`;
  - a number right after cvv, cvc, otp, 2fa or a code label, with or without `is` or a colon
    (`cvv 123`, `OTP 554433`); a plain "code" needs four digits or more (`error code is 500`
    stays); a password or PIN number needs four or more; a year-like number (`2024`) only with
    "my" and `is`, `:` or `=` (`my pin is 2024`);
  - a card number only when the text says card and the digits pass Luhn.
- `scrub` keeps to letter and digit boundaries, finds a card by its digits with or without spaces
  and dashes, and a value percent-encoded in an address. A held number under four digits (a CVV)
  is replaced only right after its label or when it is the whole text, so "Order 123 items" keeps
  its 123 while "cvv 123" does not. A value in another case is a different value and is not
  scrubbed.
- A held secret is typed only on its own (review R1): the browser releases a value only when the
  whole text of one field is exactly one placeholder the person gave (`held.typed`). The gate
  refuses, in every mode and on every site, a text that holds a held placeholder, or a held
  value of six characters or more, without being exactly one placeholder (`q {{password_1}}`,
  `{{password_1}} `, the placeholder twice): `HELD_ALONE`, before any other check of the text.
- A follow-up is held before anything reads it (the acceptance helper, the advisor, hooks,
  `ctx.state["request"]`); `acceptance_turn` compares the two with the secrets held.
- `CUSE_GUARD=1` forces the guard on; `CUSE_GUARD=0` is ignored and named as a problem. The
  old engine used `CUSE_GUARD=0` for its own, retired guard (the test suite's conftest still set it),
  and a stale line must not switch off the harness's. Only `[defences] injection_guard = false` does.
- `CUSE_POLICY` names the file both layers read (`Config.policy_path`, `policy.settings()`,
  `agent/policy.path()`).
- The upgrade (`policy.migrate`, run by `config.load`): once per file written before free mode (it
  has no top-level `mode` line), each `[approval]` line that repeats an old default (the old
  engine's panel wrote them) is commented out, and `mode = "default"` is added with a note, which
  marks the file done. Other `[approval]` lines are kept; doctor names every written line, since
  they now decide the harness gate and win over the free preset, and rates a written `allow` on
  one of the old engine's kinds as high (review R5). Two processes starting at once (the app and a
  terminal run): one takes the lock file `policy.toml.migrating` (a lock older than a minute is
  taken as left by a dead process), reads the file again and writes only if it is unchanged, to
  a temporary file that replaces the original whole; the other leaves the file alone.
- `Settings.relaxed()` names only `allow` over a stricter default; `goal` there is today's verdict.
- The bench pins the default policy (`CUSE_POLICY_PIN=default`: only `[sites] blocked` is read,
  `CUSE_FREE` is not) unless `--policy-free`, and prints the policy it ran under.
- The settings cache is keyed by the file's time and size.
- Editing and resending a goal from the app (`cuse/app/runs.py`, the edit-and-resend path) sends
  the held goal, with `{{password_1}}` written literally, into a new session that has no held map.
  It fails safe: the placeholder is not the person's secret there, so the gate refuses it in a
  secret field and the person types the value again. Left as is (review N6).
- Not yet: the app's run view does not show the `policy` event.

## Done when

- `tests/harness/test_free_mode.py` and `tests/test_policy.py` pass: every kind loads with today's
  value, `mode = "free"` and `CUSE_FREE=1` give `allow`, a written key wins, the lock wins; one test
  per routed gate with the kind at `allow`, `ask` and `block`.
- The invariants are tested in free mode: defaults unchanged, `[sites] blocked` wins, the defences
  on, held secrets absent from every event, "without deleting" refused, credential stores refused,
  Ctrl+Alt+Del refused, doctor and run start say free mode is on.
- The whole suite (`python scripts/test_shards.py`) passes as before (the three Chrome test files excluded).
- With the owner's yes: `scripts/bench_harness.py` scores as before with the default policy, and
  with `CUSE_FREE=1` no task fails on a refusal.

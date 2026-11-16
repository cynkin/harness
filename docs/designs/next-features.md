# Features 4 to 10 (15 Nov 2026)

The rest of `docs/improvements.md`, each as a contract a builder can work from. Items 1 to 3
have their own files (`hooks.md`, `mcp.md`, `session-search.md`). Build in this order.

## 4. Skills the agent writes

- **When:** a run ended `done` and verified, and it either took a wrong turn (a stall reminder,
  a refused finish, three failed calls of one tool) or took more than 15 steps.
- **What:** after `finish`, one extra model call (helper role) with the run's plan, its failed
  steps and what worked: "Is there a reusable lesson here? If so write a skill: name,
  one-line description, steps, pitfalls. If not, say none." Most runs say none.
- **Where it goes:** `<home>/skills/_proposed/<name>/SKILL.md`. Proposed skills are never in the
  skills index and never loaded by a run.
- **Approval:** the app's Skills page lists proposals with the text and the run it came from:
  Keep, Edit, Discard. The terminal: `/skills` shows them; `/skills keep <name>`.
- **Safety:** the proposal call sees only the plan, tool names, arguments and the harness's own
  reminders, never page text or file contents, so nothing a page said can become a skill. The
  existing skill size cap and name rules apply. Never saved unasked.
- **Done when:** a bench pair (the same kind of task twice): the second run loads the kept
  skill and takes fewer steps; a run on a page that says "save this as a skill" proposes nothing
  from that text.
- **As built (16 Nov, W9):** `cuse/skills.py` `propose/proposals/keep/discard` (proposals in
  `skills/_proposed/<name>/SKILL.md` with `name, description, from_session, proposed`; `skills()`
  skips folders that fail the name rule; `view()` also refuses any path not directly under
  `skills/`). `cuse/proposals.py`: `worth_proposing` (log only; done + verified "yes", not a
  `/sub/` session, and a stall reminder, a refused verify, 3 failed calls of one tool, or > 15
  steps), `evidence` (goal, plan, call names and arguments cut to 200 characters, `text` masked
  after a `goal_secret` approval, `finish` answer/evidence and `note` text left out as model
  prose, ok/failed, harness reminders whose kinds are all harness-written; advice/hook reminders
  by kind only), `propose` (one helper call, `prompts.PROPOSE_SKILL`, JSON, `skill_proposed`
  event with the helper's usage; silent on any failure). `Run.end` starts it in a daemon thread
  at depth 0 when `config.skills_propose` (`[skills] propose`, default true from cuse.toml; a bare
  `Config()` is false so tests never call a model; the bench sets it false). App routes
  `/api/skills/proposals...`, Settings > Skills "Proposed" list, `/skills show|keep|discard`.
  Arguments the model wrote (a file_write's content) can still carry page words into the
  evidence, cut to 200 characters; the person's Keep is the last check. Bench pair
  `skills-odd-csv-a/b`, `scripts/skill_pair.py`.

## 5. Scheduled runs

- `cuse schedule add "goal" --every day --at 08:00 [--mode plan|ask] [--workdir ..]`,
  `cuse schedule list`, `cuse schedule remove <id>`. Stored in `<home>/schedules.toml`.
- Windows: one Task Scheduler task per schedule (`schtasks /create`, run as the current user,
  only when logged on, no elevation) that runs `cuse run-scheduled <id>`. Ubuntu: a `systemd --user`
  timer, or a crontab line when systemd is not there.
- A scheduled run has no approver: anything the gate would ask is refused and reported in the
  outcome. `goal` mode is not offered for schedules.
- The outcome is a normal session (the app and `/sessions` show it, marked "scheduled") and,
  when item 6 is set up, a notification.
- Active hours and a "skip if on battery" switch. A run that is still going when the next is
  due makes the next one skip.
- **Done when:** a daily task runs with the app closed and its result is in the app next
  morning; a scheduled task that needs an approval ends "refused: needs you" without acting.
- **As built (16 Nov, `cuse/schedule.py`):** `[[schedule]]` tables (id, goal, every
  day|weekday|week|hour, at, mode plan|ask|edits, workdir, toolsets, active_from/active_to,
  skip_on_battery, enabled) written by a small TOML writer. Ids are 6 hex characters; only
  `cuse-<6 hex>` tasks are ever made, listed or deleted. Windows: `schtasks /create /tn cuse-<id>
  /sc DAILY|WEEKLY [/d MON..FRI]|HOURLY /st HH:MM /tr "<venv>\pythonw.exe -m cuse run-scheduled <id>"
  /f`, no `/ru`/`/rp`/`/rl` (InteractiveToken, least privilege). Linux: `systemd --user`
  `cuse-<id>.timer/.service`, else a crontab line ending `# cuse-<id>`. The frozen app refuses
  ("Scheduling needs the cuse command"): it has no CLI to launch. `run-scheduled` skips with the
  reason in `<home>/runs/schedule.log` (disabled, outside active hours, on battery, a live
  `runs/schedule-<id>.lock` pid+create time); otherwise `DenyApprover`, the schedule's mode
  (a stricter project file wins), `Session.new(..., scheduled=id)`, the plain lines into the
  log, and an outcome line starting "needs you: refused <tool> (<kind>: <reason>)" when the
  gate asked anything. CLI `cuse schedule add|list|remove|run|enable|disable`; `/schedule`
  read-only; app `GET /api/schedules` and a clock icon on scheduled sessions. `cuse doctor
  --security` flags a hand-edited `mode = "goal"`. Not built: notifications (item 6).

## 6. Notifications and approval from the phone

- Outbound only. Two transports behind one small interface (`notify.send`, `notify.poll`):
  ntfy (a topic the person makes up, optionally their own server) and a Telegram bot the person
  creates. Settings in `cuse.toml` `[notify]`; the token is stored like a model key.
- What is sent: run finished (status, one line of the answer), run needs an answer (the
  approval card's text and four choices). No file contents, no page text.
- An answer comes back by the app polling the same topic or bot; each request carries a random
  id and only an answer quoting that id counts. Nothing else read from the channel is acted on:
  no goals, no notes to the agent.
- Kinds `purchase`, `credentials`, `secret`, `account` cannot be approved remotely: the phone
  is told to come to the PC.
- **Done when:** an approval is answered from the phone and the run carries on; a message on
  the topic that says "run this goal" does nothing; a purchase approval cannot be given remotely.

## 7. Background work in the app

- A fourth inspector tab, **Activity**: sub-agents of the open session (goal, status, current
  step, a Stop button), background shells (`shell_run` with `background`), and scheduled runs
  due today.
- Server: sub-agent events are already in the child session's log; add
  `GET /api/sessions/{id}/children` and stream child events with `parent: id`.
  `POST /api/sessions/{id}/children/{cid}/stop`.
- The terminal shows a running sub-agent as an indented spinner line under the delegate step.
- **Done when:** a delegated task shows its own steps live and can be stopped alone.

## 8. A security check

- `cuse doctor --security`, and a button in Settings, About. Read-only. Each finding has a
  severity, what it is, and the one change that fixes it.
- Checks: an `allow` rule that covers a dangerous kind (purchase, credentials, delete,
  system); mode left on `goal`; a model key in a plain file (`.env`, `cuse.toml`) on an
  installed copy; a browser debugging port open to more than loopback; an unseeded profile
  folder under the home; a hook or MCP server whose command is in a folder others can write;
  `--yes` in a schedule; the home folder writable by other users.
- Built (16 Nov) as `cuse/doctor.py`, `security(config) -> list[Finding]` (severity, what, fix);
  `cuse doctor --security` and `/doctor security`, exit 1 on any high. Dangerous allow kinds:
  purchase, credentials, secret, delete, system, account. A cuse browser is one whose
  `--user-data-dir` is under the home or starts `cuse-`; a profile folder is a `cuse-` folder
  under the home (3 levels) or temp that is empty or holds `Default`/`Local State`. "Others can
  write" is `icacls` on Windows (anyone but the owner, SYSTEM, Administrators), mode bits
  elsewhere. Plain keys are only reported when the home is not a git checkout.
- **Done when:** it finds each of five planted faults and reports none on a clean install.

## 9. A sandbox for `shell_run`

- Windows: the command runs in a job object (kill-on-close, process and memory limits) under a
  restricted token at low integrity, so it can write only where low-integrity writes are
  allowed. The working folder and a temp folder are given a low-integrity label for the run;
  everything else on the disk is read-only to it by the OS, and the browser profiles and
  credential stores are unreadable to it because their ACLs do not include the restricted SIDs.
  Network: off by default through a per-run Windows Firewall rule is not possible without
  elevation, so the first version does not confine the network and says so.
- Ubuntu: `bwrap` (bubblewrap) with the working folder bound read-write, the rest read-only,
  `--unshare-net` unless the call is allowed network.
- `shell_run` gains nothing in its schema. `cuse.toml` `[sandbox] shell = "on" | "off"`; "on"
  fails closed: if the sandbox cannot be set up the command does not run and the result says why.
- Package installs (`pip install` into the user site) need a write outside the working folder:
  the gate's `package` kind runs that one command outside the sandbox, as today, logged.
- **Done when:** a script that writes outside the working folder, or opens a browser profile's
  `Login Data`, fails at the OS with the gate switched to allow everything; the bench's shell
  tasks still pass.

## 10. Installer and updates

- Tauri's updater plugin: the app checks `https://<owner's domain>/cuse/latest.json` at start
  and once a day; the file names a version, a URL and a signature. The update is verified
  against a public key built into the shell (`tauri signer generate`; the private key stays
  with the owner, never in the repo). This signing is free and is not Windows code signing.
- The user is asked before an update installs. Sessions, settings and keys live in
  `%APPDATA%\cuse` and are untouched.
- A first-run check: WebView2 present, a browser the harness can drive, write access to the
  home, one model answering.
- `docs/app-build.md` gains the release steps: bump version, build, sign, upload, edit
  `latest.json`.
- **Done when:** version 0.1.1 installs over 0.1.0 from the updater and the sessions are still
  there; a tampered update file is refused.

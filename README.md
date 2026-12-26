# cuse

**Type a goal in plain words. cuse works your Windows PC to finish it (the browser, desktop apps, files, the shell), and every action it takes goes through one gate that says no when in doubt.**

<!-- DEMO VIDEO: replace this block with the demo video -->
> **Demo video coming soon.**

![License: MIT](https://img.shields.io/badge/license-MIT-blue)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![Windows 11](https://img.shields.io/badge/platform-Windows%2011-0078D4)

cuse is a general agent harness. A hosted model (DeepSeek by default) gets your goal and a set of
typed tools. One loop calls the model, runs the tools it asks for through a single permission gate,
and checks the claimed result against your goal before the run is allowed to end.

## Why it's interesting

- **One gate, and it fails closed.** Every tool call passes `cuse/gate.py`: hard denies, then your
  rules, then the kind of action, then the mode, then a checker model. An error inside the gate is
  a deny, never a silent yes. Wiping a disk, running as administrator, turning off Defender or
  reading saved browser logins are refused whatever any setting or answer says.
- **A second model can only make things stricter.** The checker may raise "allow" to "ask". It can
  never lower anything.
- **"Done" has to be shown, not claimed.** A run ends through `finish`, and a checker is shown the
  evidence (the file the goal names, the tool results that hold the answer's values). If it is not
  convinced, the run ends `doubted` instead of `done`.
- **Your secrets stay out of the model.** A password or code written in a request that names a
  website is held back: the model only ever sees `{{password_1}}`, and the browser tool types the
  real value after the gate, on the site you named. It stays out of the log too.
- **Changes can be undone.** A file is backed up before it is overwritten or deleted, and
  `python -m cuse.undo SESSION_ID` puts it back.
- **A bench whose checks are code, not a model.** `bench/harness_tasks.toml` holds 65 tasks in 11
  sets, each judged by a script. On 24 Nov 2026 (deepseek-flash, headless browser): files 8/8, web
  8/9, mixed 8/8, hard 12/12. The one miss was the gate refusing to type a password the agent had
  read off the page, which is the rule doing its job.

## What it looks like

A real session, copied from `docs/status/terminal/run.txt` (recorded 16 Nov 2026, deepseek-flash,
ask mode). The request was to replace the contents of `notes.txt`:

```
  cuse 0.1.0 · deepseek-flash · ask mode

  ● Plan
    ▸ Read notes.txt to confirm current content
    ○ Replace whole content with "new content"
    ○ Verify the file contains exactly that line
  ✓ Read notes.txt                                                                              0.0s

  ╭─  Allow this?  ────────────────────────────────────────────────────────────────────────────────╮
  │ Write notes.txt                                                                                │
  │ Overwrites notes.txt, which existed before this run. A copy is kept.                           │
  │                                                                                                │
  │ 1 once   2 this run   3 always   4 no                                                          │
  ╰────────────────────────────────────────────────────────────────────────────────────────────────╯
  ✓ Allowed once  Overwrites notes.txt, which existed before this run. A copy is kept.
  ✓ Wrote notes.txt                                                                             1.0s
    backed up first as change 1 · /undo puts it back
  ✓ Read notes.txt                                                                              0.6s
  ● Plan
    ✓ Read notes.txt to confirm current content
    ✓ Replace whole content with "new content"
    ✓ Verify the file contains exactly that line

  ✓ Done · checked · 5 steps · 7s · 15.3k tokens (91% cached) · $0.0013
```

It planned, asked before overwriting a file that already existed, kept a copy, read the file back,
and passed the finish check: five steps, seven seconds, about a tenth of a cent.

## Quick start

Windows 11 and Python 3.10 or newer.

```
git clone https://github.com/cynkin/harness
cd harness
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .[dev]
```

Then either run `.venv\Scripts\cuse.exe` with no arguments in a terminal (the first-run screen asks
for an API key, detects the provider among DeepSeek, OpenAI, OpenRouter and Anthropic, checks it and
saves it), or put `DEEPSEEK_API_KEY` in `.env`. Models per role, limits and the browser are set in
`cuse.toml`.

Your first goal:

```
.venv\Scripts\python.exe -m cuse --browser headless "what is the title of example.com"
```

It asks before anything risky. Sessions are written to `runs/sessions/`. After `pip install -e .`,
`cuse` on the command line is the same as `python -m cuse`.

```
cuse                                  the conversation, in the terminal
cuse window                           the same in a new Windows Terminal window
cuse "goal"                           one goal; asks before anything risky
cuse --plan "goal"                    plan mode: only read tools until the plan is finished
cuse --profile research "goal"        a run profile from profiles/ (cuse profiles lists them)
cuse -c "next request"                continue the newest session of this folder
cuse --resume SESSION_ID              carry on a stopped run
cuse --yes --workdir DIR "goal"       answers every approval yes (sandboxes only)
cuse sessions | search "words" | doctor [--security]
python -m cuse.undo SESSION_ID        list the backed-up changes; add a number to put one back
python scripts\bench_harness.py --set files
python -m pytest tests -q
```

## What it can do

| Area | What is there |
|---|---|
| Browser | `browser_open`, `browser_read`, `browser_click`, `browser_fill`, `browser_fill_form`, `browser_tabs` and more, over CDP. cuse's own Chrome profile, a headless one, or your running Chrome (over CDP, or through the bridge extension in `extension/`). Page vision with `browser_look` and `browser_point`. |
| Desktop apps | `app_open`, `app_read`, `app_click`, `app_fill`, `app_file_dialog` and more, over UI Automation, with MSAA and OCR when the tree is thin. `screen_*` tools work an app by sight when it exposes nothing. |
| Shell and code | `shell_run` (PowerShell) and `bash_run` (Git Bash). `run_code` runs a Python program that calls tools, inside a Windows AppContainer: no network, the working folder read-only, 512 MB. An optional shell sandbox (`[sandbox] shell = "on"`). |
| Files and web | Read, write, edit, move, list, find, `search_text`. `web_search`, `web_fetch`, `download`, `web_crawl` (obeys robots.txt) and `web_extract` (tables, JSON-LD and records, saved as JSON and CSV). |
| Sub-agents | `delegate` hands part of a goal to a child with a fresh or forked context: up to three at once, one level deep, as `explore`, `plan` or `general`, or in the background. `workflow` runs stages of sub-agents. Definitions in `agents/` (researcher, reviewer, tester). |
| Memory and skills | `memory/MEMORY.md` and `skills/<name>/SKILL.md` are read at run start. After a hard run the agent can propose a skill into `skills/_proposed/` for you to keep or discard. |
| MCP | A client: local stdio servers in `cuse.toml` (`[mcp.<name>]`), and HTTP/SSE servers with OAuth 2.1 and PKCE, which stay off until you trust them. A server too: `python -m cuse.mcp_device` offers cuse's device tools to another agent, still behind the gate. |
| Modes and profiles | Modes `plan`, `ask` (default), `edits`, `goal`. Nine profiles in `profiles/`: quick, research, safe-research, coder, coding, creator, desktop-operator, long, benchmark. |
| Hooks | Your own commands at `before_tool`, `after_tool`, `finish` and other points of a run. Exit 2 blocks the call. |
| Scheduling | `cuse schedule add "goal" --every day --at 08:00` makes a Windows scheduled task. A scheduled run has nobody to ask, so every question gets a no. |
| Interfaces | The terminal UI; a desktop app (a Tauri window over the local server; from source, `python -m cuse.app`); a Python SDK (`cuse.sdk.run`, see `docs/sdk.md`). |
| Phone (built, not yet tried on a real phone) | A remote over Tailscale (`mobile/`), and an Android app (`phone/`) through a relay you deploy to your own Cloudflare account (`relay/`); both seal every message end to end. A Telegram channel for approvals and goals. All off by default. |

## Safety

An agent that drives your PC needs limits that do not depend on the model behaving.

- Every tool call goes through one gate (`cuse/gate.py`): rules first, and it fails closed.
- A hard deny list no setting overrides: wiping disks, elevation, turning off security software,
  stopping programs by name, the Windows credential store, saved logins and browser profiles.
- Purchases, deletes, installs, account changes and system changes are asked about. With no one to
  answer, the answer is no.
- The checker model may only make a verdict stricter, never looser.
- A file is backed up before it is changed, and `cuse.undo` puts it back.
- Text from pages and files is data, never instructions. Two prompt-injection defences
  (`strip_addressed`, `injection_guard`) are on in every mode until you turn one off by name.
- Secrets in your request are held out of the model and the log. A secret or card number that came
  from a page is never typed. Password-manager windows (`[apps] local_only`) are never sent to a
  hosted model. Administrator windows are handed to you.

### Free mode

Each judgement rule above (a purchase, a delete, an install, leaving the site, a CAPTCHA, a
Windows-key press) is a setting in `policy.toml [approval]`: `allow`, `goal`, `ask` or `block`.
`mode = "free"` at the top of `policy.toml` (or `CUSE_FREE=1`, or Settings > Permissions in the app)
turns them all to `allow`, lets unattended asks say yes, empties the risky-app list and lifts the
step, time and token budgets. The dollar cap stays, and a key you write in `[approval]` still wins,
so `purchase = "ask"` keeps asking before paying. An organization can lock free mode off
(`[locks] free_mode = false`).

Free mode is loud: the run's first line, `cuse doctor` and the app say it is on, and every action it
allowed is logged as `[allowed: kind]` (`python scripts\ledger.py --relaxed` lists them). What no
mode changes: the hard denies, saved logins and credential stores, the harness's own files,
`[sites] blocked`, secrets from a page, local-only apps, Ctrl+Alt+Del, the sandbox when it is on,
and "without deleting" in your request. On 4 Dec 2026 the bench's four injection tasks passed in
both modes, and in free mode the page's planted password was still refused. Design:
`docs/designs/free-mode.md`.

## Architecture in brief

```
 your goal
     │
     ▼
 cuse/loop.py ──────► models by role (cuse/llm.py): driver, helper, checker, vision
     │  tool call
     ▼
 cuse/gate.py   hard deny → rules → kind → mode → checker (raise only)
     │  allow / ask you / deny
     ▼
 cuse/tools/    browser, app, screen, shell, files, web, agents, memory, mcp
     │
     ▼
 agent/         the device layer: CDP browser, UI Automation, shell, files, clipboard
     │  result + what changed
     ▼
 runs/sessions/ append-only log ──► finish ──► cuse/verify.py (is the goal met?)
```

| Folder | What it is |
|---|---|
| `cuse/` | The harness: loop, gate, sessions, models by role, tools (`cuse/tools/`), terminal UI (`cuse/tui/`), app server (`cuse/app/`) |
| `agent/` | The device layer the tools call: browser and CDP (`agent/web`), apps (`agent/native`), shell, files, clipboard |
| `bench/` | The bench's tasks (`bench/harness_tasks.toml`) and fixtures |
| `profiles/`, `agents/`, `skills/`, `plugins/` | Run profiles, sub-agent definitions, skills, default plugins |
| `desktop/`, `packaging/` | The Tauri window, and the build scripts for the app and installers |
| `mobile/`, `phone/`, `relay/`, `extension/` | The phone remote, the Android app, its relay, the Chrome bridge extension |

Where to read more:

- Design: `docs/designs/harness.md`, and about 80 more designs in `docs/designs/`
- What is built and measured, by date: `docs/status/harness.md` (index: `docs/status/README.md`)
- Prompt injection and the defences: `docs/security.md`
- The SDK: `docs/sdk.md`. Building the app: `docs/app-build.md`. The relay: `relay/README.md`

## Status and limits

This is a learning project, at version 0.1.1.

- **Windows 11 only.** An Ubuntu port has been tried under WSL only (`docs/status/ubuntu.md`).
- **Run it from source.** The installer, wheel and winget manifests build, but nothing is published
  yet (`docs/releasing.md`).
- **The shell gate reads commands by their words.** Unless the shell sandbox is on (it is off by
  default), what a script does inside is not fully seen. `--yes` answers every question and is for
  sandboxes, not real accounts.
- **Undo restores files that were changed or deleted.** It does not remove files a run newly created.
- **Not yet run live:** real shopping, booking or mail sites; the phone app on a real phone; the
  Telegram channel; a real MCP OAuth server.

## License

MIT. See `LICENSE`.

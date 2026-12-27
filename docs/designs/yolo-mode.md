# YOLO: full auto, and the key install answers itself (9 Dec 2026)

The owner's answers, 9 Dec: only he starts `cuse keys install`, from his own terminal (a run
is still refused); YOLO is full auto plus a separate switch only the person sets; it answers only
the key install's y's (`cuse key allow` and every other typed y still ask).

## What it is

- **YOLO = full auto (`mode = "goal"`) + `yolo = true`**, both in the home `cuse.toml`. Everything
  a run does in YOLO is exactly full auto: the gate, approvals and hard denies do not know YOLO.
- **What it adds:** `cuse keys install` (key-broker.md, section 4), typed by the person in their own
  terminal, answers its own y for the plan and for the local-address question. It prints
  "YOLO: yes" after each question, so the plan is still on the screen. UAC is still the person's click,
  and the "the Windows prompt is silent here, install anyway?" warning still asks.
- **Who can set it:** only the person, and only past the Windows prompt (the owner, 9 Dec). Turning YOLO **on**, by any path, shows a UAC prompt on the secure desktop,
  which no run's input tool can reach. The process that writes the file shows it itself
  (`keys_install.windows_prompt`, called by `store.save_settings`), so no body, file or token can
  say it passed. Cancelled, or UAC off, silent for administrators, not on the secure desktop, or
  this cuse already elevated: YOLO stays off and says why. Turning YOLO **off** needs no prompt.
  Only the prompted program's real exit with code 0 counts; a child still running after 15
  seconds, or any other code, is a no. Its command line says "cuse: turn on YOLO mode" (UAC's
  "Show more details"). One prompt per 10 minutes (`<home>/yolo-asked`, a harness file), so a run
  that keeps raising it cannot wear the person down.
  - The app: Settings > Permissions lists **YOLO** after Full auto. Save writes `mode = "goal"`,
    `yolo = true`; saving any other mode removes the `yolo` line. Only from the PC: the phone gets
    "laptop only" for a settings body that names `yolo` (`phone_router.py`).
  - The terminal: `/mode` lists `yolo` after `goal`. Choosing it writes the same two lines to the
    home `cuse.toml` and sets the session to goal. Choosing another mode while YOLO is on
    removes the `yolo` line. Refused in a cuse a run started (`runjob.started_in_run_job()`), and without
    a real terminal.
- **Where it is read:** only the home `cuse.toml` (`config._load_home`). It counts only when
  that same file says `mode = "goal"`, and `share.full_auto(cfg)` holds: not in a cuse a run
  started. A project `.cuse/cuse.toml`, `--mode`, `CUSE_CONFIG` inside a run, an agent file, the
  SDK, RPC or `--yes` cannot set it. The settings tools never write mode (their test).

## A run typing as the person (Opus review, 9 Dec)

`isatty` and the run-job check see the process, not who typed. A run's input tools reach the
person's own terminal and the app, so the gate refuses, in every mode, typing tools
(`screen_type`, `screen_key`, `app_fill`, `app_key`, `app_select`, `terminal_send`, the browser's
fill and key tools, `clipboard_write`) whose text holds `/mode ... yolo`, `keys install` or
`yolo = true` (`gate.YOLO_TYPED`, any case, nested arguments included).

That text check is only a cheap extra layer. What closes the rest is the Windows prompt above: each of them ends in `save_settings`, which shows UAC from its
own process, and only the person can answer it.

A run also never drives cuse's own interface (third review): the gate hard-denies browser
input and `browser_open` at the app's own origin (`localhost`, `127.*` or `[::1]` at the port in
`app-port`), judged by the call's own address and by the tab it acts on now (`browser_seen`), so
a click with no address on a tab showing the app is refused too. It hard-denies screen and app
input aimed at cuse's own window: `cuse.exe`, a title "cuse" or ending "· cuse", or a terminal
whose title names cuse ("cuse - D:\x"; the idle TUI with its `/mode` picker shows "cuse"). An
editor open on the cuse folder is not a terminal, so it stays usable. Reading those
windows stays allowed.

Also checked (review, 9 Dec): `cuse keys` matches its verbs exactly (`keys inst` is not taken).
`do_steps`, `run_plan` and `workflow` send each inner call through the loop's own gate.
`remote_run` acts on another machine. `app-ask` and `app-port` are harness files.

A leftover `yolo = true` line never re-arms YOLO. Any mode choice (app or `/mode`) without
`yolo: true` removes the line, and a body that sets only `yolo` is judged by the file's own mode,
never the session's.

## Same protection as full auto, and no more

- A program that holds the app's token (made per start, kept by the desktop shell) can save
  full auto, but YOLO only past the Windows prompt.
- The home `cuse.toml` is a harness file: the gate refuses a run's write to it in every mode.

## Done when

- `config`: `yolo` is true only when the home file has `yolo = true` and `mode = "goal"`. A
  project file cannot set it (test).
- `keys_install.install`: in YOLO it asks nothing, prints the plan and "YOLO: yes", and moves the
  local keys too. In full auto without `yolo`, and in a cuse a run started, it still asks (tests).
- `store.save_settings`: `yolo` must be a bool. Saving another mode clears it (test). `yolo: true`
  is written only after the Windows prompt passes; cancelled, it stays off; off needs no prompt
  (tests with the prompt mocked, the app route included).
  `phone_router`: a settings body naming `yolo` is laptop only (test).
- `/mode yolo` writes the home file and is refused in a run's cuse (test).
- The app's Permissions page shows the YOLO radio, checked when `mode` is goal and `yolo` is true.
- `cuse key allow` and `cuse share` behave as before in YOLO (unchanged code).
- The prompt counts only on exit code 0 (a still-running child is a no), names its purpose,
  and shows once per 10 minutes (tests). The gate refuses browser input at the app's origin and
  input into cuse's own window; a `do_steps` step gets the same deny (tests).
- The gate refuses typing that arms YOLO; full auto cannot write the home `cuse.toml`, its `.tmp`
  or `overrides/` (tests). A profile cannot turn YOLO on (test).
- Built 9 Dec: tests in `tests/harness/test_yolo_mode.py` and the YOLO tests in
  `tests/harness/test_keys_install.py` (56 in all); the related suites pass, apart from the two
  failures already known.

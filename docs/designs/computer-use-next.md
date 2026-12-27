# Computer use, next: cua-driver's strengths added to cuse, elevation, games, a daemon

From `internal notes` (cuse and cua-driver, 24 Nov) and the owner's decisions of 24 Nov:
- freedom comes before token thrift;
- the never-elevate rule is removed, and elevation goes through the admin helper;
- cuse stays Windows first;
- features are added, never silently replaced.

The citations `CD`, `CW` and `CC` refer to the cua clone at `C:\Users\Owner\cua`, as in the comparison.

**What cuse loses:** one thing. Elevated windows are no longer always handed to the person: with the
admin tick, cuse operates them itself. The owner decided this. Nothing else is replaced. Every item
below adds a path beside the existing one, and the existing path stays as the fallback.

## 1. Reading the screen (OS-layer robustness, speed)

1. **Bulk UIA reads.**
   - One `IUIAutomationCacheRequest`, scope Subtree, fetches name, control type, rect, enabled,
     offscreen, automation id, class and the supported patterns in a single COM call (`CW/uia.rs`).
   - Caps: 400 elements and depth 25 by default. A `full=true` read raises it to 5000.
   - The current element-by-element walk stays: it is the fallback when the cache request fails or
     times out.
   - Files: `agent/native/window.py`, `agent/native/sight.py`.
   - Done when: Excel, Settings, Calculator, an Electron app and Chrome read with the same controls
     as today, and faster (10 reads each, cold and warm, numbers in status).
2. **Windows.Graphics.Capture.**
   - When `PrintWindow` returns black (DirectComposition, GPU and occluded windows), capture the window
     through WGC before falling back to a crop of the screen.
   - The password blackout runs on the WGC image too.
   - Files: `agent/primitives.py`, `agent/native/sight.py`, and a small WinRT helper. It uses Python's
     `winrt` bindings where present, otherwise a bundled helper process.
3. **Diff reads.**
   - `app_read(since=<read id>)` returns only the controls added, changed or removed since that read,
     with ids kept stable across reads.
   - Files: `cuse/tools/app.py`, `cuse/tools/app_render.py`.
4. **MSAA fallback.**
   - When UIA hangs past a timeout or returns a flat tree (one pane, no children) for a window that
     has visible content, read it through `IAccessible`. The trigger is a timeout or an empty tree,
     never an app name.
   - New file: `agent/native/msaa.py`.
5. **Typed refusals.** Each read and action failure says why, in one of a fixed set:
   - `elevated_window`;
   - `secure_desktop`;
   - `no_pattern`;
   - `stale_element`;
   - `offscreen`;
   - `blocked_by_window`;
   - `timeout`.

   The model then knows what to do next (`CC/` refusal codes). Files: `agent/primitives.py`,
   `cuse/tools/app.py`.

## 2. Seeing: richer, and images where the driver can use them (freedom over tokens)

- **Better screen descriptions.** The vision call's answer cap rises from 64 tokens to 400. It
  describes with purpose:
  - what changed since the last look;
  - the controls that matter for the current plan step, each pinned to its mark number and its
    UIA name;
  - any dialog, banner or overlay in front.

  Files: `cuse/tools/screen.py`, `agent/native/sight.py`.
- **Images for image-capable drivers.** When the driver accepts images (`vision = true` in its
  profile), the latest screenshot goes to the driver with the description, as an image part, long
  edge 1568 px. An older screenshot becomes a one-line text stub when a newer one of the same surface
  arrives, the same "latest per surface" rule as for observations. Default: on for image-capable
  drivers. `[limits] driver_images = 0` turns it off. DeepSeek Flash takes no images, so nothing
  changes for it.
- **Larger listings.** The `app_read` listing cap rises to 400 controls (more with `full=true`).
- **The one combined `look`.** It offers the accessibility tree, numbered marks, or the screenshot,
  and returns `click(n)`-ready numbers.

## 3. Acting

6. **Virtual-desktop coordinates.**
   - All coordinate math goes through one module with tests for monitors left of and above the
     primary, mixed DPI, and per-monitor scale.
   - Today a monitor change refuses the action. With this, cuse converts instead, and refuses only
     when the target is truly off every monitor.
   - Files: `agent/primitives.py`, new `agent/native/coords.py`.
7. **`LockSetForegroundWindow` while launching** an app in the background, so it cannot jump in
   front of the person's window. It is released when the launch settles. File: `cuse/tools/app.py`.
8. **A batch of steps with one read at the end.** `do_steps(read_after=true)` reads once after the
   last step, instead of reporting each step's observation. Each step still passes the gate. File:
   `cuse/steps.py`.

## 4. Elevated windows (the owner's decision of 24 Nov)

**Changed 8 Dec 2026:** "the tick" below now means full auto mode (elevation allowed
automatically) or, in every other mode, the person's approval asked first (`bridge.md` section 4).

- With "Allow administrator commands" ticked for the task (`bridge.md`, section 4), the elevated
  helper (`cuse/elevated.py`) gains a second job beside running commands: an **elevated device
  worker**.
  - It is a child the helper starts from the installed program's own files.
  - It runs the UIA read and act functions for windows whose process is elevated, which UIPI keeps a
    normal process from touching.
  - `app_*` calls aimed at an elevated window are routed to it over the helper's authenticated pipe.
- **Every such call passes the gate first**, as any call does, and the helper re-checks it against the
  never-allowed table.
- The worker ends with the helper: when the parent dies, after IDLE, or at LIFETIME.
- **Never:** reading, clicking or accepting a UAC prompt; turning off the secure desktop; starting
  the helper without full auto mode or the person's approval. A UAC prompt raised by another program is still the person's.
- Without full auto mode or approval, elevated windows are handed to the person as today (`elevated_window` refusal).
- Files: `cuse/elevated.py`, `agent/primitives.py` (routing), `cuse/tools/app.py`.
- Tests: the routing rule, the pipe authentication, the never-allowed re-check. A live check needs the
  owner's one click.

## 5. Drawn windows, canvas and games

- **Capture:** WGC (item 2) works for most DirectX and OpenGL windows that `PrintWindow` cannot see.
- **Input:**
  - Games read raw input and often ignore virtual-key messages.
  - Add scan-code `SendInput` (`KEYEVENTF_SCANCODE`) and relative mouse moves (`MOUSEEVENTF_MOVE`
    without absolute coordinates) for windows that take no UIA, as a `screen_*` option.
  - It uses the person's real input, so it needs the hand-over rules of `background-input.md`: their
    pause wins.
- **A watch loop** for things that move.
  - `screen_watch(region, until, every_ms, max_seconds)` captures a region repeatedly, compares
    frames, and returns when a described change happens or the time runs out. The model doesn't spend
    a reply per frame.
  - Real-time play (reaction under a second) is out of reach of any model-in-the-loop harness, and
    the design says so. Turn-based and menu-driven games, editors and canvas apps are in reach.
- Files: `cuse/tools/screen.py`, `agent/primitives.py`, `agent/native/sight.py`.

## 6. An isolated browser, safely

- `browser_open(isolated=true)` starts Chrome or Edge with a **seeded** profile copy
  (`agent.web.hidden.seed_profile`), never a fresh one. Each unseeded start is a failed Windows
  sign-in, and ten lock the owner out.
- One isolated browser at a time. It is deleted at the end of the run.
- The person's everyday Chrome over consented CDP stays the default. The cloud browser is a separate
  option, off by default.
- The bad-password counter is checked around every isolated start in tests.
- Files: `cuse/tools/browser.py`, `agent/web/`.

## 7. A daemon and an MCP server

**The daemon was removed on 24 Dec**. The MCP server stays.

- **`cuse.device`** is a long-lived process that owns the device layer: UIA COM objects, caches, the
  WGC session, the own desktop.
  - The loop talks to it over a local pipe instead of loading the device layer in every run, so reads
    stay warm across runs and across children.
  - It starts on first use and ends after 10 minutes idle. It never starts at logon unless the owner
    adds that.
- **`python -m cuse.mcp_device`** exposes the same device tools (`app_*`, `screen_*`, `look`) as an MCP
  server over stdio.
  - Other harnesses, Claude Code or Hermes, can then use cuse's computer use.
  - **Every call still passes cuse's gate.** The MCP server runs the gate with a session of its own,
    in `ask` mode by default, so an outside harness gets cuse's safety, not a bypass of it.
- **The head-to-head bench (section 9) uses this server**, as the adapter the comparison asked for.
- Files: new `cuse/device_daemon.py`, new `cuse/mcp_device.py`, `agent/primitives.py` (a client
  switch).

## 8. A reviewed capability ceiling (cua's bounded mode)

- A run may start with a **capability manifest**: which apps by executable path, which tool families,
  and whether input may be real or background only. It is fixed for the run.
- The gate refuses any desktop call outside it, before its normal checks.
- It is optional: with no manifest, today's behaviour holds. Presets can carry one.
- Files: `cuse/gate.py`, `cuse/config.py`, `cuse/profiles.py`.

## 9. Head-to-head bench, after 1-8 are built

The test plan of `internal notes`, section 11, with these terms:

- **cua-driver**
  - Built from the clone at a pinned commit (`0c4e933`), or its matching release binary.
  - Run on demand, unelevated, with no autostart.
  - Telemetry off: `CUA_DRIVER_RS_TELEMETRY_ENABLED=0` and `DO_NOT_TRACK=1`. Update checks off.
  - `bounded` mode with a manifest: desktop input only, no isolated browser, no shell.
- **cuse:** through `cuse.mcp_device` (section 7), default config, own desktop off, then on.
- **The same driving model and prompts** for both arms.
- **Tasks:**
  - the ten Cua Driver Bench v2 tasks on the Windows port;
  - cuse's 30 sight clicks;
  - the six desktop bench tasks;
  - read speed on Excel, Settings, Calculator, an Electron app and Chrome.
- **Metrics:**
  - full pass, meaning no "user undisturbed" criterion broken;
  - completion;
  - focus steals;
  - seconds per action and per read;
  - driver tokens;
  - wrong clicks;
  - false "done" claims;
  - failed Windows sign-ins, which must be 0.
- **The report** goes to `internal notes`, section 12.

## Done when

Sections 1-8 are built with tests, the full suite passes, the desktop bench and sight bench show no
loss, the head-to-head is run and reported, `internal notes` and the handoff are updated,
and the work is pushed.

## As built (24 Nov 2026, Opus, no Fable)

Every item is added beside what was there; the old path stays the fallback.

1. **Reading.**
   - `agent/native/bulk.py` reads a window in one UIA cache request (raw view, subtree). A `Cached`
     proxy keeps the walk's attribute names; patterns that the cache says are absent cost no call.
   - The live walk is the fallback when the request fails or takes more than 4 s. A window whose
     regions the last read folded is walked live, because the walk skips those regions.
   - `agent/native/wgc.py` captures through Windows.Graphics.Capture over the WinRT ABI with
     ctypes, because pywinrt cannot wrap a D3D device. `primitives.window_pixels` uses it when
     PrintWindow is one colour, and the blackout in `sight.capture` runs on it.
   - `agent/native/msaa.py` reads IAccessible on a bulk timeout or a flat tree. A press is
     accDoDefaultAction.
   - `app_read(since=, full=)` gives diff reads: each read ends with `READ n`, and the last 8 reads
     are kept. The listing cap is 400, or 5000 with `full`.
   - Typed refusals come from `app._refuse(text, code)`, as `[refused: code]` plus
     `data["refusal"]`.
   - `scripts/bench_reads.py` measures read speed.
2. **Seeing.**
   - The vision answer cap is 400. `screen.describe_prompt` asks what changed, for the controls of
     the plan step by mark number, and for any overlays.
   - `cuse/driver_images.py` gives the latest screenshot per surface as a user image part after its
     tool results. It applies when the profile has `vision = true` and `[limits] driver_images` is
     not 0.
   - `look(window, mode=tree|marks|screenshot)` is added; `look(question)` works as before.
3. **Acting.**
   - `agent/native/coords.py` covers monitors left of and above the primary and mixed DPI.
     `sight.to_screen` carries a point over when the window only moved, and refuses on a resize or
     when the point is on no monitor.
   - `app_open` holds `LockSetForegroundWindow` while launching.
   - `do_steps(read_after=true)` reads at the end through `prepare`, so the read passes the gate.
4. **Elevated windows.**
   - `cuse/elevated.py`: `device_refusal`, `target_refusal` and `typed_refusal` (text typed per
     window is judged as a whole), `Worker` and `device_worker`. The worker's key goes over stdin,
     and it accepts only the helper's pid.
   - `cuse/tools/app_elevated.py` handles routing. Only read, click, fill, select and key are
     routed; the other app tools refuse with `elevated_window`.
   - Live check pending: it needs the owner's click.
5. **Games.**
   - `screen_key(scancode=true)` and `screen_move(dx, dy, steps)` send real input after `_turn`,
     `check_turn` and `wait_for_pause`.
   - `screen_watch(region, until, every_ms, max_seconds)` asks the vision model only about frames
     that changed.
6. **Isolated browser.** `browser_open(isolated=true)` goes through `agent.web.hidden.isolated`:
   - only with a seeded profile, otherwise nothing is started;
   - one at a time, through a lock file;
   - its profile is deleted at the end of the run.
7. **Daemon and MCP server.** The daemon was removed on 24 Dec (section 7).
   - `cuse/device_daemon.py` runs when `[desktop] daemon = "on"`. Facts come from the daemon, so the
     gate stays in the loop and still judges what will really be pressed.
   - `cuse/mcp_device.py` exposes the device tools over stdio, with the gate in `ask` mode and the
     person asked through elicitation. A client that cannot ask gets a no.
8. **Manifest.**
   - `gate.manifest_refusal` covers tool families, apps by executable path or Start id, and
     background-only input. Background-only also stops app windows from borrowing real input.
   - It is read from `cuse.toml [manifest]`, from presets, and from `cuse.mcp_device --manifest`.
   - An unreadable manifest fails closed.

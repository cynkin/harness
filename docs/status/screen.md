# Seeing the screen: status (17 Nov 2026)

Design: `docs/designs/bridge.md`, section 1, with "As built". Code: `agent/native/sight.py`,
`cuse/tools/screen.py` (tool set `screen`), `[screen] send` in `cuse/config.py`. Bench set
`screen`: `bench/fixtures/screen_*.py`, the `canvas` site in `bench/fixtures/sites.py`, six tasks
in `bench/harness_tasks.toml`. Not committed.

## Built and tested

- Tests: `tests/harness/test_sight.py` (24, synthetic images), `tests/harness/test_screen_tools.py`
  (31, fake window, fake OCR, fake vision model), 12 new in `test_bench_harness.py`.
  The tests cover:
  - the right-window check: another app at the point, or a dialog of the same app, gets nothing;
  - no blind repeat: a click that changed nothing is not repeated; the next place is tried, else
    the call is refused;
  - a moved window is looked at again, and a mark from before the move is refused;
  - marks go stale after a change;
  - the route ladder: structure, then text with no model call, then marks (answers a number),
    then grounding;
  - no image is sent with `send = "never"`, with an unchecked password search, or with no vision
    role (the driver is never asked);
  - when the vision host is down, its failure is reported and the text is kept;
  - the facts given to the gate.
- Full suite, `tests/harness`: 1376 passed, 7 skipped (final run, 7 min 12 s).
- Live, on fixtures started by the check and stopped by their process id, OCR only
  (`send = "never"`):
  - Palette: Emerald, then Apply.
  - Harbour map: Old Town.
  - Sketch pad: a drag by mark numbers, and by "the dot labelled Start". Each joined the dots.
  - Desk: Report into Archive.
  - A WinForms window with a password box: the box was blacked out (`checked` True) and the
    plain box stayed readable.
  - Every window's process id was checked against the one started before any input.
- Bench, OCR-only tasks, two runs each, three rounds (DeepSeek driver, no vision host):
  - The first round (any `screen_` tool counted): 8/8.
  - With the stricter checks (`screen_click`/`screen_drag` must be used): 7/8, then 8/8 after the
    fixes. The failure was a draw run that drew through the shell.
  - The last round, 8/8: median 10.5 steps, 28 s, $0.078 for the eight runs.
  - The draw task still takes 17 to 21 steps: the driver checks a drawn line by pixel analysis
    in the shell, because a line has no text for OCR to report.

## Time per action, by route (live, 3200x2000 screen at 200 %, 900x650 Tk windows)

| step | time |
|---|---|
| look (capture + password search + OCR + accessibility + edges), route "text" | 0.14 to 0.35 s |
| capture alone (PrintWindow + password search), WinForms window | 0.12 s |
| click by text, including the look after it (0.45 s settle) | 0.82 to 0.84 s |
| drag by text or marks, including the look after | 1.6 to 2.3 s |
| routes 3 (marks) and 4 (grounding) | not measured: no vision host |

## Not run or not built

- Routes 3 and 4 were not run against a real model: the `vision` role's Ollama host (wdesktop)
  was off. They are tested with a fake model only. `screen-map-shape` (needs a vision model) was
  skipped; the 8 of 10 target on a hosted vision model is not measured.
- `screen-canvas-page` (`needs = "visible-browser"`) was not run: it needs `--browser own`, a
  visible Chrome. The canvas site is unit-tested only.
- The gate's part (the checker's click question for a click by sight, and asking once per
  session per app) is not built: `gate.py` is the session lead's. The tools give the facts.
- The native pointer twin is not built.
- Password fields are found only through UI Automation's `IsPassword`. A web page's password
  input relies on Chrome exposing it to UI Automation; that was not checked live.
- Real input moves the person's own pointer. Nothing checks for the person using the mouse at the
  same moment.

## 17 Nov, later: the vision routes with a real model (DeepSeek flash)

- `deepseek-flash` reads images (a test image: colour and a number, both right). `deepseek-v4-pro`
  ignores the image and makes up an answer: never put it in the `vision` role. With thinking on and
  a small answer limit flash returns an empty reply.
- `[models.vision] chain = ["deepseek:deepseek-flash"]` by the owner's choice, for now. The local
  MAI-UI model is downloaded on the laptop `legion` (reached by an SSH tunnel, nothing opened on
  its network) and is not in the chain until the owner says.
- Screen set, each task twice: text tasks 7 of 8 (`screen-drag` ran out of steps once);
  `screen-map-shape` (needs the vision model to pick a mark) 0 of 2, then 2 of 2 after two changes:
  `screen_find` says how to act on what it found, and `app_click_at` is refused in a window worked
  by sight (it skips the window check and the look after). In the failed runs the vision model had
  picked the right mark at once; the driver then re-derived the place by pixel analysis in the shell
  and clicked by bare coordinates. One of the two passing runs still took 21 steps.
- Bench: a task that needs a vision model has `needs = "vision"` (any model in the role), not
  `"ollama"`.
- Not run: the grounding route (no grounding model in the chain), the canvas page in a browser.

## 17 Nov, by the designer before handing over (lightly checked)

- **Confidence on a mark choice.** The vision model is asked for `sure` (0 to 100) and a `second`
  choice. Below 60 with a rival named, nothing is clicked: both marks are shown as "2 places
  match" and the model picks by number. A reply without `sure` behaves as before.
- **The grid of a grounding model** is a setting, `[screen] grid = 1000` (set it when the local
  MAI-UI model is put back in the `vision` chain); without it the old guess stands.
- Still to do: a constrained reply format, `app_survey`, file-dialog and new-window routines, the
  visual claim check, the native pointer, calling `agent/presence.py` before every real input.

## 20 Nov (Opus): constrained mark choice
- `ask_vision(..., json_reply=True)` asks the vision model for a JSON object (DeepSeek
  `response_format: json_object`, Ollama `format: json`) through `Chain.chat(json_mode=True)`;
  `_pick_mark` uses it. The regex reading stays as the fallback.
- Bench screen: 5/5 (canvas page skipped: needs --browser own).
- Left in the screen second pass: app_survey, file-dialog and new-window routines, the visual claim
  check, the native pointer, the canvas page in a visible browser.

# Vision clicking, on either desktop (22 Nov)

Follows `bridge.md` 1 (the screen tools' four routes) and `core-next.md` C2 (cuse's own desktop).

## What was missing

- The screen tools already found a target by structure, OCR text, a mark the vision model picks,
  or a grounded point, scaled back from the picture sent (`MODEL_WIDTH`, `[screen] grid`), DPI
  checked by `sight.to_screen`, and looked again after every click. But on cuse's own desktop
  (`[desktop] own = "on"`) they captured and clicked the person's screen: clicking there failed.
- No bench measured clicking by sight.

## The contract

1. With an own desktop active, every look of the screen tools (capture, UI Automation regions,
   the window at a point, the point on screen) runs on that desktop's worker thread
   (`own_desktop.on`). The screen-crop fallback of `sight.capture` is not used there (it would
   show the person's desktop): no picture instead.
2. The password check's own thread attaches to its caller's desktop, so a look on the own desktop
   is checked and may go to the vision model like any other.
3. A click on the own desktop (`agent/native/posted.py`): the UI Automation element at the point,
   if it takes Invoke, Toggle or SelectionItem (single left click only); else a posted
   WM_MOUSEMOVE + button down/up to the deepest child window at the point, in client coordinates.
   One rung only, never both (a posted click that changed nothing visible may still have worked).
   The route is reported, e.g. `marks, posted`.
4. `screen_type`, `screen_key`, `screen_drag`, `screen_scroll` are refused on the own desktop:
   they would use real input, which reaches the person's desktop. `app_type` / `app_key` work there.
5. On the person's desktop nothing changes: the real pointer, `reach`, the hands check.
6. No rule names an app: the bench fixture draws its own targets.

## The bench

`scripts/bench_sight.py --desktop own|person --rounds N`: a WinForms window that paints four text
boxes and two coloured shapes (no control UI Automation can name) at places that change per round;
`screen_click` by words ("the Bravo box", `"Archive"`, "the red circle"); success is what the
window itself recorded as hit, not what the tool said. Results in `bench/sight/results-*.json`.

## Done when

- Tests: `tests/harness/test_vision_click.py` (one rung, posted fallback, real input refused on
  the own desktop). Done.
- The bench on both desktops with a measured rate, shapes included. Done 22 Nov:
  own desktop 29/30 (text 20/20, marks 9/9, one unsure pick held back as two choices, no wrong
  click), pointer never moved; person's desktop 30/30 (text 20/20, marks 10/10). Median 0.7 s.

## Not yet

- Route 4 (a grounded point) was not reached in the bench: the marks route found every shape.
  A target with no edge region (a spot inside a picture) is the next fixture.
- Keys and typing by sight on the own desktop (posted WM_CHAR to the focused control).

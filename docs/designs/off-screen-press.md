# Design: pressing a control that is off the screen

**Status: built 8 Oct 2026.** From typesafe-computer-use's `press_offscreen`
(`docs/reference-repos.md`). The owner's queue, item 1.

**Teaches:** the accessibility tree knows more than the screen shows; a
control is reached where it is, by its own pattern, instead of scrolling the
screen to it; and "is it on the screen?" is answered by more than one flag.

## What it does

- **Read.** `Window._walk` keeps the clickable controls that are off the
  screen: UI Automation flags them `IsOffscreen`, or their box lies wholly
  outside their window (a WinForms button below its panel's fold is not
  flagged). At most 20 a read and 10 from any one region (a list, a pane), so
  one long list does not take every place; never one whose name is already in
  view (typesafe's dedup). Not a menu item, and nothing inside something
  closed (a collapsed node or menu): opening it is the move.
- **Offered** as ordinary controls with `where: "off screen"`; Jev's rules say
  such a control can be chosen directly.
- **Pressed** (`_press_off_screen`) by its own pattern where it is (Invoke,
  Toggle, SelectionItem, Expand), on a thread with a time limit, with no
  scrolling and no pointer; with no pattern that presses, scrolled into view
  (ScrollItemPattern) and clicked as any other control.

## Found on the way (8 Oct)

- A WinForms menu's items are in the tree while it is closed. Offered, the
  File click read as changing nothing (same names before and after), the
  engine climbed to Invoke, and Invoke on a WinForms menu waits until the menu
  closes, with every UI Automation call to the app waiting behind it: the
  bench hung. Fixed three ways: the window's fingerprint counts `where` and
  the open popups; menu items are not offered off the screen; something
  closed that opens is opened with Expand, which returns at once.
- A click posted to an item read by OCR (a WinForms tree) was dropped, and the
  Right arrow sent after it opened the first node: desktop-list claimed done.
  Now the pixels in the middle of the item's words are compared before and
  after; unchanged, the window joins those that take OS input only, and the
  click is borrowed as real input.

## Measured

- `tests/fixtures/desktop/offscreen.ps1`: 40 plans in a list (8 in view) and a
  panel with Register below its fold. Probe: Plan 15 and Register pressed by
  their patterns behind the person's window, pointer never moved. Bench task
  `desktop-offscreen`: pass, 7 s, 2 steps.
- The six desktop bench tasks: 6/6, no false claims.
- Unit tests in `tests/test_native.py` (offered once, capped, per region,
  outside the window, pressed by pattern, scrolled then clicked, the dropped
  OCR click made real).

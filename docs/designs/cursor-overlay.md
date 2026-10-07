# Design: a cursor overlay showing the next move

**Status: built 8 Oct 2026; not yet watched in a live run (the screen was
locked).** From agent-desktop's cursor overlay. The owner's queue, item 2.

**Teaches:** an agent that acts without moving the real pointer (CDP, posted
messages, UI Automation patterns) leaves the person nothing to watch; showing
intent *before* the input is what makes a fast agent followable, and stopping
it possible.

## What it does

- Before every input on a control, the engine (`Run.show_where`) sends the
  panel the control's box and the move in words (`intent`: "click 'Save
  changes'", "type 'Ana' into 'Name'", "choose 'Dark' in 'Theme'"). A password
  is never shown: "type your password into 'Password'".
- The panel's overlay (`agent/panel/edge.py`, `Pointer`) glides a drawn
  pointer from where it last pointed to the control's middle (0.3 s, eased
  out), with the move in a dark pill beside it, edged in the working colour;
  it stays 1.4 s and fades. The corner brackets still close in as before.
- The input waits `config.INTENT_LEAD` (0.35 s) after the pointer is sent, so
  the person sees it first. Only with the panel open: the bench and a run with
  no panel are not slowed.
- Like the edges: click-through, left out of every screen capture (MAI-UI and
  OCR never see it), never activated, and a picture only: the real pointer is
  not moved for it.
- A Display setting, "What cuse does next", shows or hides it.

## Measured

- Offline: `tests/test_panel.py` (the move sent with the box, the picture's
  size and tip, the glide easing, a password never in words, the lead only
  with the panel open). The picture checked by eye on a light and a dark page
  at 100% and 150%.
- Live: still to watch: one run with the panel open.

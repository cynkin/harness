# Design: background input for every desktop app

Status: built 8 Oct 2026. Open issue 36 started it (26 Sept: Win32 and WinForms
buttons, edit boxes and dropdowns by their own messages). This finishes it for
the rest: modern apps (XAML, WinUI), typing, keys, shortcuts, gestures,
scrolling, and opening an app.

## The rule

Whatever the app, an input never moves the person's pointer or leaves another
window in front of the one they were using. It is done the quietest way the
control itself supports, read back, and only then a louder way:

1. **Its own message or pattern, in the background.** Chosen by what the
   control is (does it have a window of its own, which UI Automation patterns
   it has) and by what the app did earlier in this run, never by the app's
   name or the framework that draws it.
2. **A pattern that brings the app forward, and the person's window put back
   at once** ("front kept"): measured below, some apps activate their window on
   any UI Automation action.
3. **Real input, borrowed**: wait for the person to stop (no input of theirs
   for a moment, up to a few seconds), remember the window in front and the
   pointer, bring the app forward, act, then put both back.

Nothing is remembered between runs. Within a run, a window that dropped a
posted click (the click changed nothing; the engine climbed a rung and the
control's pattern worked) is noted on the run's Window object: its later clicks
start at the pattern, and its keys are borrowed real input. A new run starts
with nothing noted. No app names, no framework names, no class tables
(`tests/test_background_input.py` holds the source to that).

`CUSE_BACKGROUND=0` turns it off: every input brings the app forward, as before.

## Measured (8 Oct, a window of the person's in front, apps the probe started)

| app (framework) | input | worked | app stayed behind | pointer still |
|---|---|---|---|---|
| Calculator (XAML) | posted WM_CHAR "12+30" to its CoreWindow | yes | yes | yes |
| Calculator | posted WM_KEYDOWN Escape; WM_CHAR Enter/Esc/Backspace | no | yes | yes |
| Calculator | Ctrl+C by AttachThreadInput key state | no | yes | yes |
| Calculator | Invoke a button | yes | **no** | yes |
| Calculator | SetFocus; ShowContextMenu | yes | **no** | yes |
| Paint (WinUI 3) | Toggle, SelectionItem, Invoke, ExpandCollapse | yes | **no** | yes |
| WinForms menu | Invoke on "Settings..." (opens a modal) | yes, after **>5 s stall**, reads time out | no | yes |
| WinForms list | SelectionItem.Select a row | yes | **no** | yes |
| any | the person's window put back after a steal | 5/5, 0.8 s | | |

No property tells these apart: a Calculator button and a WinForms menu item are
both windowless controls drawn by their own process's host window (probed). The
difference is only what the window does with a posted click, so that is what
decides, by trying: posted first, which a WinForms button or menu takes (and
which never stalls), then the pattern. A modal-opening Invoke is never the
first rung, and a pattern still waiting after 3 s is left on its own thread. Paint exposes each command's shortcut as
the control's `AcceleratorKey` ("Ctrl+S" on Save): a shortcut is pressed as that
control when the read has one.

## Per input

- **Click**: pattern by role (Toggle, ExpandCollapse, SelectionItem) with the front
  kept; a button with its own window: BM_CLICK; else a click posted to the app's
  own window under the point. A click that changed nothing climbs (the engine,
  up to two rungs): the control's pattern (Invoke, Toggle, SelectionItem,
  ExpandCollapse; front kept, on a thread with a time limit), then real input,
  borrowed. A window that dropped a posted click starts at the pattern for the
  rest of the run.
- **Fill**: ValuePattern.SetValue; WM_SETTEXT to any field with a window of its own
  (not only "Edit" classes: Notepad's RichEdit page too), read back; then typing,
  borrowed.
- **Key** (Enter, Escape, Tab): posted to the window with the app's keyboard focus,
  unless that window dropped a posted click this run: then borrowed.
- **Shortcut**: the control whose AcceleratorKey is that shortcut, pressed as a
  click; otherwise borrowed.
- **Gesture** (double, right, hover, drag): a double-click on a control that has
  Invoke is Invoke; a right-click on one is ShowContextMenu (front kept);
  otherwise borrowed.
- **Scroll**: ScrollPattern; the wheel otherwise, borrowed.
- **Opening an app**: started, found, and the person's window put back.

## The front, owed

When an input brings the app forward over the person's window, that window is
owed back. It is given back after the input, or at the next read when the app
comes forward late (Paint does, up to a second after a press), and at the run's
end. Not while a menu, a dropdown's list or an expanded control the run opened
has the focus (it would close: Paint's File menu did). Never once the person
has clicked or typed since the app came forward: they chose what is in front.

## Pixels

OCR, the gaps the tree leaves and the vision model's screenshot read the screen
with the app's own windows drawn over it (PrintWindow, in z-order), so a
covered app is read as itself; one of its own dialogs still hides what is under
it. A window PrintWindow cannot draw keeps what the screen shows.

## Measured through cuse's Window (8 Oct), the person's window in front throughout

| app | inputs | worked | person's window in front after | pointer moved |
|---|---|---|---|---|
| WinForms form | fill, dropdown, tick, Save | 4/4 | 4/4 | never |
| Calculator | 7 + 2 =, Escape | 5/5 (the first click climbed posted -> pattern) | 5/5 | never |
| Paint | Text tool, File menu, Escape, Ctrl+Z | 4/4 | 3/4 (in front while its menu was open, by design) | never |

## Safety kept

Hit-testing before any real click (issue 33), the pointer read back
(`primitives.reach`), a click never sent under another app's window, the
person's input watched (`Run.person_active`). Borrowing waits for a pause in
the person's own input, so cuse does not type into the middle of theirs.

## Not done

- Some apps cannot be pressed without their window coming forward for a moment
  (about 0.8 s): Windows lets only the foreground process stop that, and
  changing that system setting is not cuse's to do.
- The first click in such an app costs one rung: it is posted, changes nothing,
  and climbs.
- Not yet run live through the engine (a goal on screen): wdesktop, for the
  vision model, was offline on 8 Oct.
- A Win32 list row by its own messages (LVM_SETITEMSTATE needs memory in the
  app's process): front kept instead.

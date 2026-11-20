# The agent's own desktop: what the spike found (17 Nov 2026)

`python -m agent.native.desktop_spike` on the owner's PC (Windows 11, build 26300). It makes a
second desktop, starts its own small tkinter window there, and tries to see and use it from a
thread attached to that desktop. It moved nothing on the real desktop.

| Question | Answer | Evidence |
|---|---|---|
| S1 a program starts and draws on the second desktop | yes | the fixture wrote its state file |
| S2 its window can be captured from a thread there | yes | PrintWindow, 436x259, 14 colours sampled |
| S3 its window and children are found from that thread | yes | 3 visible windows, 3 child windows |
| S4a real input (`SendInput`) reaches it | **no** | 0 events accepted: real input goes to the desktop the person is on |
| S4b a click posted as mouse messages reaches it | **no** | tried on each child (frame, entry, native Button): 0 clicks |
| S4b the button's own click message (`BM_CLICK`) | **no** | 0 clicks |
| S4d UI Automation `Invoke` on the button, from that thread | **no** | the button is found as a ButtonControl, but Invoke counted 0 clicks |
| S4b keys posted as `WM_CHAR` reach it | yes | the field held `ok7` |
| S4c the person's pointer stayed where it was | yes | same position before and after |
| S7 nothing appeared on the person's desktop | yes | no new window there |

## What this means

- Seeing works on a second desktop; typing by message works; **clicking does not, by any of the
  three ways tried**, on a tkinter window. Real pointer input cannot reach a desktop the person
  is not on. So "work by sight in any app, on a desktop of its own" is **not established**.
- Not tried, and worth one more spike before the idea is dropped:
  1. UI Automation patterns (Invoke, Toggle, Value) called from a thread on that desktop: no
     input at all, works for apps that expose controls, not for canvas apps.
  2. A browser there driven over CDP: it needs no operating-system input, so it very likely
     works, and would already let web work run off the person's screen. The headless browser
     gives most of this today.
  3. A click posted to other kinds of window (WinForms, WPF, Win32 dialogs, Electron): tkinter
     is one toolkit; others may take posted clicks.
  4. A separate Windows session (a second sign-in over loopback remote desktop, or Windows
     Sandbox): real input works there, at the price of set-up and, for a second session, a
     licence question. This is the only route that would give true by-sight work off the
     person's screen for every app.
- Until one of these holds, sharing the PC is C1: the pause when the person touches the mouse
  or keyboard and the one key that hands the PC back (`agent/presence.py`).

Later the same day: route 1 (UI Automation Invoke) was tried on the same tkinter fixture and did not
click it either, though the control was found. tkinter draws and handles its own buttons, so it may
simply be a poor stand-in: before the idea is dropped, repeat S4b and S4d on a WinForms or WPF window
(a fixture started by the spike itself, never one of the owner's apps).

## 21 Nov 2026: the same spike on a WinForms window (`--winforms`)

| Question | Answer | Evidence |
|---|---|---|
| S1 starts there, S2 captured, S3 found | yes | 420x220, 17 colours; 2 child controls |
| S4a `SendInput` | no | as before: real input goes to the person's desktop |
| S4b a posted click (WM_LBUTTONDOWN/UP to the control) | **yes** | 1 click on the button |
| S4b the control's own `BM_CLICK` | **yes** | 1 click |
| S4d UI Automation `Invoke` from that thread | **yes** | 1 click; the controls are named ButtonControl "Press me", EditControl |
| S4b posted keys | yes | the field held `ok7` |
| S4c the person's pointer stayed where it was | NO this time | moved during the run; the only code that could move it is S4a's `SendInput`, which an implementation must never use there |

So clicking on a second desktop **works for real Win32 controls** (WinForms, and by the same
mechanism native dialogs; WPF answers UI Automation too) by posted messages or UI Automation,
with no operating-system input. It does not for toolkits that draw their own buttons (tkinter),
nor for canvas apps. Next, to make it usable: a desktop backend for the `app` tools that starts
programs on cuse's own desktop and acts only through UI Automation patterns and posted
messages, never `SendInput`; then the screen bench's native tasks on that desktop.

## 21 Nov 2026: built. `[desktop] own = "on"`

`cuse/tools/own_desktop.py`: the run makes a desktop `cuse-agent-<pid>`; the app tools' `DESKTOP`
is swapped for one whose every call runs on a thread attached to it; programs start there by
CreateProcess with lpDesktop (a file or a name through `cmd /c start`; Store apps refused).
`Window._borrowed` raises `NoRealInput` there, so only UI Automation patterns and posted
messages act. At the end the processes it started are ended by handle and the desktop closed.

Checked live (`tests/harness/test_own_desktop.py`): a WinForms window started there was listed by
`app_list`, read by `app_read` (button "Press me", textbox) and clicked by `app_click`; the
person's pointer did not move. Seen: the click counted twice, because the posted click changed
nothing visible and the ladder then also used UI Automation. That ladder is the same on the
person's desktop; worth a rule that a click that "changed nothing" is not repeated by another
rung when the control is a plain button.

Not yet: the screen tools (screen_find and the like capture the person's screen) are not moved
to this desktop; a way for the person to look at it (a live picture in the app).

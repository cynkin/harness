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

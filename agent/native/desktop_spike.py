"""The agent's own desktop: the spike (docs/designs/core-next.md, C2).

    python -m agent.native.desktop_spike

Makes a second Windows desktop in this session, starts a small window of its own on it, and
answers, on this PC, whether the agent could work there while the person keeps the real one:

  S1  a program starts and draws on the second desktop
  S2  its window can be captured from a thread attached to that desktop
  S3  UI Automation / window enumeration sees it from that thread
  S4a SendInput from that thread reaches it        (expected: no; real input goes to the desktop
                                                    the person is on)
  S4b a click and keys posted as window messages reach it
  S4c the person's pointer did not move meanwhile
  S7  nothing appeared on the person's desktop

It starts only its own fixture, ends it by its process id, and closes the desktop it made.
"""
from __future__ import annotations

import ctypes
import os
import json
import sys
import tempfile
import threading
import time
from ctypes import wintypes as w
from pathlib import Path

NAME = "cuse-spike-desktop"
FIXTURE = r'''
import json, sys, tkinter as tk
out = sys.argv[1]
state = {"clicks": 0, "keys": ""}
def save():
    open(out, "w").write(json.dumps(state))
root = tk.Tk(); root.title("cuse desktop spike"); root.geometry("420x220+60+60")
def click():
    state["clicks"] += 1; save()
b = tk.Button(root, text="Press me", command=click, width=20, height=3); b.pack(pady=20)
e = tk.Entry(root); e.pack(); e.focus_set()
def key(ev):
    state["keys"] += ev.char; save()
e.bind("<Key>", key)
save(); root.mainloop()
'''

# The same fixture in WinForms (--winforms): real Win32 controls, unlike tkinter's own drawing.
WINFORMS = r'''
param($out)
Add-Type -AssemblyName System.Windows.Forms
$state = @{clicks = 0; keys = ""}
function Save { ($state | ConvertTo-Json -Compress) | Set-Content -Path $out -Encoding ascii }
$f = New-Object Windows.Forms.Form; $f.Text = "cuse desktop spike"; $f.Width = 420; $f.Height = 220
$f.StartPosition = "Manual"; $f.Left = 60; $f.Top = 60
$b = New-Object Windows.Forms.Button; $b.Text = "Press me"; $b.Width = 200; $b.Height = 60; $b.Top = 20; $b.Left = 100
$b.Add_Click({ $state.clicks += 1; Save })
$t = New-Object Windows.Forms.TextBox; $t.Top = 110; $t.Left = 100; $t.Width = 200
$t.Add_KeyPress({ param($s, $e) $state.keys += [string]$e.KeyChar; Save })
$f.Controls.Add($b); $f.Controls.Add($t); $f.Add_Shown({ $t.Focus() | Out-Null })
Save; [Windows.Forms.Application]::Run($f)
'''

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
user32.CreateDesktopW.restype = w.HANDLE
user32.CreateDesktopW.argtypes = [w.LPCWSTR, w.LPCWSTR, ctypes.c_void_p, w.DWORD, w.DWORD, ctypes.c_void_p]
user32.SetThreadDesktop.argtypes = [w.HANDLE]
user32.CloseDesktop.argtypes = [w.HANDLE]
user32.GetDC.restype = w.HANDLE
user32.SendMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
user32.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
ENUM = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
user32.EnumDesktopWindows.argtypes = [w.HANDLE, ENUM, w.LPARAM]
user32.EnumChildWindows.argtypes = [w.HWND, ENUM, w.LPARAM]
GENERIC_ALL = 0x10000000


class STARTUPINFO(ctypes.Structure):
    _fields_ = [("cb", w.DWORD), ("lpReserved", w.LPWSTR), ("lpDesktop", w.LPWSTR), ("lpTitle", w.LPWSTR),
                ("dwX", w.DWORD), ("dwY", w.DWORD), ("dwXSize", w.DWORD), ("dwYSize", w.DWORD),
                ("dwXCountChars", w.DWORD), ("dwYCountChars", w.DWORD), ("dwFillAttribute", w.DWORD),
                ("dwFlags", w.DWORD), ("wShowWindow", w.WORD), ("cbReserved2", w.WORD),
                ("lpReserved2", ctypes.c_void_p), ("hStdInput", w.HANDLE), ("hStdOutput", w.HANDLE),
                ("hStdError", w.HANDLE)]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", w.HANDLE), ("hThread", w.HANDLE), ("dwProcessId", w.DWORD), ("dwThreadId", w.DWORD)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", w.LONG), ("dy", w.LONG), ("mouseData", w.DWORD), ("dwFlags", w.DWORD),
                ("time", w.DWORD), ("dwExtraInfo", ctypes.c_void_p)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", w.DWORD), ("mi", MOUSEINPUT), ("pad", ctypes.c_byte * 8)]


def windows_on(desktop) -> list[tuple[int, str, str]]:
    found = []

    def each(hwnd, _):
        title = ctypes.create_unicode_buffer(200)
        cls = ctypes.create_unicode_buffer(100)
        user32.GetWindowTextW(hwnd, title, 200)
        user32.GetClassNameW(hwnd, cls, 100)
        if user32.IsWindowVisible(hwnd):
            found.append((hwnd, title.value, cls.value))
        return True
    user32.EnumDesktopWindows(desktop, ENUM(each), 0)
    return found


def children(hwnd) -> list[tuple[int, str, tuple]]:
    out = []

    def each(h, _):
        cls = ctypes.create_unicode_buffer(100)
        user32.GetClassNameW(h, cls, 100)
        r = w.RECT()
        user32.GetWindowRect(h, ctypes.byref(r))
        out.append((h, cls.value, (r.left, r.top, r.right, r.bottom)))
        return True
    user32.EnumChildWindows(hwnd, ENUM(each), 0)
    return out


def capture(hwnd) -> tuple[int, int, int]:
    """(width, height, distinct colours in a sample) of the window drawn by PrintWindow."""
    r = w.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    width, height = r.right - r.left, r.bottom - r.top
    if width <= 0 or height <= 0:
        return 0, 0, 0
    dc = user32.GetDC(hwnd)
    mem = gdi32.CreateCompatibleDC(w.HANDLE(dc))
    bmp = gdi32.CreateCompatibleBitmap(w.HANDLE(dc), width, height)
    gdi32.SelectObject(w.HANDLE(mem), w.HANDLE(bmp))
    user32.PrintWindow(hwnd, w.HANDLE(mem), 2)       # PW_RENDERFULLCONTENT
    colours = set()
    gdi32.GetPixel.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_int]
    for x in range(4, width - 4, max(1, width // 40)):
        for y in range(4, height - 4, max(1, height // 30)):
            colours.add(gdi32.GetPixel(w.HANDLE(mem), x, y))
    gdi32.DeleteObject(w.HANDLE(bmp))
    gdi32.DeleteDC(w.HANDLE(mem))
    user32.ReleaseDC(hwnd, w.HANDLE(dc))
    return width, height, len(colours)


def main() -> int:
    if sys.platform != "win32":
        print("Windows only.")
        return 1
    rows: list[tuple[str, str, str]] = []
    work = Path(tempfile.mkdtemp(prefix="cuse-desk-"))
    winforms = "--winforms" in sys.argv[1:]
    script, state = work / ("fixture.ps1" if winforms else "fixture.py"), work / "state.json"
    script.write_text(WINFORMS if winforms else FIXTURE, encoding="utf-8")
    pythonw = Path(sys.base_prefix) / "pythonw.exe"
    before_windows = {h for h, _, _ in _visible_on_input_desktop()}
    cursor = w.POINT()
    user32.GetCursorPos(ctypes.byref(cursor))
    start = (cursor.x, cursor.y)

    desk = user32.CreateDesktopW(NAME, None, None, 0, GENERIC_ALL, None)
    if not desk:
        print("CreateDesktop failed:", ctypes.FormatError(ctypes.get_last_error()))
        return 1
    si = STARTUPINFO()
    si.cb = ctypes.sizeof(si)
    si.lpDesktop = NAME
    pi = PROCESS_INFORMATION()
    if winforms:
        ps = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        line = ctypes.create_unicode_buffer(f'"{ps}" -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{script}" "{state}"')
    else:
        line = ctypes.create_unicode_buffer(f'"{pythonw}" "{script}" "{state}"')
    ok = kernel32.CreateProcessW(None, line, None, None, False, 0, None, str(work), ctypes.byref(si), ctypes.byref(pi))
    if not ok:
        print("CreateProcess failed:", ctypes.FormatError(ctypes.get_last_error()))
        user32.CloseDesktop(desk)
        return 1
    try:
        for _ in range(60):
            if state.exists():
                break
            time.sleep(0.25)
        rows.append(("S1 a program starts on the second desktop", "yes" if state.exists() else "NO", ""))
        result: dict = {}

        def inside():                               # a thread of its own, attached to that desktop
            if not user32.SetThreadDesktop(desk):
                result["attach"] = ctypes.FormatError(ctypes.get_last_error())
                return
            wins = [x for x in windows_on(desk) if "cuse desktop spike" in x[1]]
            result["windows"] = len(windows_on(desk))
            if not wins:
                return
            hwnd = wins[0][0]
            result["hwnd"] = hwnd
            result["capture"] = capture(hwnd)
            kids = children(hwnd)
            result["children"] = [(c, r) for _, c, r in kids]
            r = w.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            # S4a: real input, aimed at the button (the largest child near the top).
            button = max(kids, key=lambda k: (k[2][2] - k[2][0]) * (k[2][3] - k[2][1])) if kids else None
            if button:
                bx, by = (button[2][0] + button[2][2]) // 2, (button[2][1] + button[2][3]) // 2
                sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
                def send(flags, dx=0, dy=0):
                    i = INPUT(type=0, mi=MOUSEINPUT(dx, dy, 0, flags, 0, None))
                    return user32.SendInput(1, ctypes.byref(i), ctypes.sizeof(INPUT))
                n0 = json.loads(state.read_text())["clicks"]
                sent = send(0x8001, int(bx * 65535 / sw), int(by * 65535 / sh)) + send(0x0002) + send(0x0004)
                time.sleep(0.6)
                result["sendinput"] = (sent, json.loads(state.read_text())["clicks"] - n0)
                # S4b: the same click as window messages to the button itself.
                n0 = json.loads(state.read_text())["clicks"]
                cx, cy = (button[2][2] - button[2][0]) // 2, (button[2][3] - button[2][1]) // 2
                lp = (cy << 16) | (cx & 0xFFFF)
                tried = []
                for h, cls, box in kids:                 # each child in turn: which one takes a click?
                    cx, cy = (box[2] - box[0]) // 2, (box[3] - box[1]) // 2
                    lp = (cy << 16) | (cx & 0xFFFF)
                    user32.SendMessageW(h, 0x0200, 0, lp)        # WM_MOUSEMOVE
                    time.sleep(0.15)
                    user32.SendMessageW(h, 0x0201, 1, lp)        # WM_LBUTTONDOWN
                    time.sleep(0.1)
                    user32.SendMessageW(h, 0x0202, 0, lp)        # WM_LBUTTONUP
                    time.sleep(0.4)
                    tried.append((cls, box[2] - box[0], box[3] - box[1], json.loads(state.read_text())["clicks"] - n0))
                result["tried"] = tried
                n1 = json.loads(state.read_text())["clicks"]
                for h, cls, box in kids:                 # a native button's own "click" message
                    if "BUTTON" in cls.upper():
                        user32.PostMessageW(h, 0x00F5, 0, 0)         # BM_CLICK
                time.sleep(0.6)
                result["bm_click"] = json.loads(state.read_text())["clicks"] - n1
                result["posted_click"] = json.loads(state.read_text())["clicks"] - n0
            # S4d: UI Automation's Invoke pattern from this thread: no input at all.
            try:
                import comtypes
                comtypes.CoInitialize()
                import uiautomation as auto
                n2 = json.loads(state.read_text())["clicks"]
                names = []
                for h, cls, box in kids:
                    c = auto.ControlFromHandle(h)
                    names.append((cls, c.ControlTypeName, c.Name))
                    if "BUTTON" in cls.upper():
                        pat = c.GetInvokePattern()
                        if pat:
                            pat.Invoke()
                time.sleep(0.8)
                result["uia"] = (json.loads(state.read_text())["clicks"] - n2, names)
            except Exception as e:
                result["uia"] = (0, f"{type(e).__name__}: {str(e)[:120]}")
            entry = [k for k in kids if k is not button]
            if entry:
                for ch in "ok7":
                    user32.PostMessageW(entry[-1][0], 0x0102, ord(ch), 0)   # WM_CHAR
                time.sleep(0.6)
                result["posted_keys"] = json.loads(state.read_text())["keys"]

        t = threading.Thread(target=inside)
        t.start()
        t.join(30)
        if "attach" in result:
            rows.append(("S2/S3 attach a thread to the desktop", "NO", result["attach"]))
        else:
            cw, ch_, colours = result.get("capture", (0, 0, 0))
            rows.append(("S3 its window is found from that thread", "yes" if result.get("hwnd") else "NO",
                         f"{result.get('windows', 0)} visible windows there; children: {len(result.get('children', []))}"))
            rows.append(("S2 its window can be captured", "yes" if colours > 3 else "NO", f"{cw}x{ch_}, {colours} colours sampled"))
            si_ = result.get("sendinput")
            rows.append(("S4a SendInput reaches it", "yes" if si_ and si_[1] else "no", f"sent {si_[0] if si_ else 0} events, clicks counted {si_[1] if si_ else 0}"))
            rows.append(("S4b a posted click reaches it", "yes" if result.get("posted_click") else "NO", f"clicks counted {result.get('posted_click', 0)}; {result.get('tried')}"))
            rows.append(("S4b a control's own click message reaches it", "yes" if result.get("bm_click") else "NO",
                         f"clicks counted {result.get('bm_click', 0)}"))
            u = result.get("uia", (0, "not run"))
            rows.append(("S4d UI Automation Invoke clicks it", "yes" if u[0] else "NO", f"clicks counted {u[0]}; {u[1]}"))
            rows.append(("S4b posted keys reach it", "yes" if result.get("posted_keys") == "ok7" else "NO", f"field holds {result.get('posted_keys', '')!r}"))
        user32.GetCursorPos(ctypes.byref(cursor))
        moved = (cursor.x, cursor.y) != start
        rows.append(("S4c the person's pointer stayed where it was", "NO" if moved else "yes", f"{start} -> {(cursor.x, cursor.y)}"))
        new = [x for x in _visible_on_input_desktop() if x[0] not in before_windows and "cuse desktop spike" in x[1]]
        rows.append(("S7 nothing appeared on the person's desktop", "yes" if not new else "NO", ""))
    finally:
        kernel32.TerminateProcess(pi.hProcess, 0)    # our own fixture, by its handle
        kernel32.WaitForSingleObject(pi.hProcess, 5000)
        kernel32.CloseHandle(pi.hThread)
        kernel32.CloseHandle(pi.hProcess)
        user32.CloseDesktop(desk)
        for f in (script, state):
            try:
                f.unlink()
            except OSError:
                pass
        try:
            work.rmdir()
        except OSError:
            pass
    width = max(len(r[0]) for r in rows)
    for name, answer, note in rows:
        print(f"{name:<{width}}  {answer:<4} {note}")
    return 0


def _visible_on_input_desktop() -> list[tuple[int, str, str]]:
    found = []

    def each(hwnd, _):
        title = ctypes.create_unicode_buffer(200)
        user32.GetWindowTextW(hwnd, title, 200)
        if user32.IsWindowVisible(hwnd):
            found.append((hwnd, title.value, ""))
        return True
    user32.EnumWindows(ENUM(each), 0)
    return found


if __name__ == "__main__":
    sys.exit(main())

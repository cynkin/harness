"""app_*: Windows apps, read and driven through agent.native.window.Window.

docs/designs/harness.md, "Phase 2: the contract", "Native apps". One Window per
top-level window the run works in, pinned to that window and what it owns (its
dialogs), never the rest of its process: Notepad's windows and every Store
app's frame share a process with the person's own.

- Reading has no side effects: the Window is made with quiet_read (no dropdown
  opened to list its options, no vision model asked) and nothing is brought
  to the front.
- Input goes in the background first: a control's UI Automation pattern, then
  a window message; the real pointer or keyboard only when both did nothing,
  and the result says so.
- Ids are this module's own, stable for as long as the control is there (by
  UI Automation's runtime id): the Window renumbers its controls on every read.
- close(ctx) closes only the windows this run opened, by handle, and only while
  the handle still belongs to the process that had it. Never a process, never
  by name.
"""
from __future__ import annotations

import contextlib
import json
import threading
import ctypes
import difflib
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

from agent.native import stop

from .. import judged, limits, platform_paths
from ..device_choice import Who, choose
from ..types import Context, Tool, ToolResult
from . import app_elevated, app_press
from . import app_render as render
from .browser_render import clean, quote, quote_value
from .registry import params, register
from .stopped import facts_unless_stopped, unless_stopped

if sys.platform == "win32":
    from ctypes import wintypes

    from agent import config as agent_config
    from agent import effects, primitives, surface
    from agent.native import control_act, own
    from agent.native import window as native
    from agent.native.window import Window, process_name
    from agent.web.page import PageChanged
else:                                       # imported on another OS: the tools are not offered
    PageChanged = RuntimeError

WM_CLOSE, WM_KEYDOWN, WM_KEYUP = 0x10, 0x100, 0x101
GW_OWNER, GA_ROOTOWNER = 4, 3
# The waits are the limits apps.open_wait ... apps.value_wait (Settings > Limits), read where used.
# These module values are the catalogue defaults; setting one here (a test does) overrides the limit.
OPEN_WAIT = limits.get_default("apps.open_wait")
CLOSE_WAIT = limits.get_default("apps.close_wait")
SETTLE_CAP = limits.get_default("apps.settle_cap")
UNCHANGED_WAIT = limits.get_default("apps.unchanged_wait")
POLL = limits.get_default("apps.poll")
VALUE_WAIT = limits.get_default("apps.value_wait")
READS_KEPT = limits.get_default("apps.reads_kept")
# FF-020: asked of Jev once, at the settle's cap, when the window was still changing.
LOADING_QUESTION = ("Is this app window still loading or busy (a page or list still filling, a dialog "
                    "still opening, work still in progress), so that it will change again on its own?")


def _lim(key: str, module_value):
    """The limit `key`, unless this module's own value was changed from the default."""
    return module_value if module_value != limits.get_default(key) else limits.get(None, key)
SECRET_LABEL = re.compile(r"password|passcode|one[- ]time|\botp\b|\bcvv\b|\bcvc\b|card number|"
                          r"security code|\bpin\b", re.I)
SCRIPTS = {".bat", ".cmd", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".msi", ".msc",
           ".scr", ".com", ".lnk", ".reg", ".hta", ".cpl", ".jar", ".py", ".pyw"}
BROWSERS = re.compile(r"\b(edge|chrome|firefox|brave|opera|vivaldi)\b", re.I)
VK = {"enter": 0x0D, "escape": 0x1B, "tab": 0x09, "space": 0x20, "backspace": 0x08, "delete": 0x2E,
      "insert": 0x2D, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "left": 0x25,
      "up": 0x26, "right": 0x27, "down": 0x28, **{f"f{n}": 0x6F + n for n in range(1, 13)}}
KEY_NAMES = {"esc": "escape", "return": "enter", "control": "ctrl", "del": "delete", "arrowdown": "down",
             "arrowup": "up", "arrowleft": "left", "arrowright": "right", "pgup": "pageup",
             "pgdn": "pagedown", "spacebar": "space", "windows": "win", "cmd": "win", "bksp": "backspace"}
MODIFIERS = ("ctrl", "alt", "shift", "win")
GUI_NAMES = {"escape": "esc"}       # pyautogui's names where they differ
RUNG_WORDS = {"pattern": "through UI Automation", "posted": "by a window message",
              "message": "by a window message", "real": "with the real pointer and keyboard"}

_sleep = time.sleep


# ------------------------------------------------------------------ the desktop

class Desktop:
    """The few Windows calls the tools make outside a Window, in one place so tests can
    stand in for the desktop."""

    def __init__(self):
        self.user32 = ctypes.WinDLL("user32")
        self.user32.GetWindow.restype = wintypes.HWND
        self.user32.GetAncestor.restype = wintypes.HWND
        self.user32.GetForegroundWindow.restype = wintypes.HWND
        self.user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]

    # windows
    def top_windows(self) -> list[int]:
        """Shown top-level windows that own themselves, the top one first. cuse's own windows
        (its approval, its panel, its main window) are never listed (app-v4.md, Safety)."""
        return [h for h in surface._top_windows() if not own.is_own(h)]

    def windows_of(self, pid: int) -> list[int]:
        """Every shown top-level window of process `pid`, owned or not, the top one first."""
        found = []
        each = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def collect(hwnd, _):
            if self.user32.IsWindowVisible(hwnd) and native._pid(hwnd) == pid:
                found.append(hwnd)
            return True
        self.user32.EnumWindows(each(collect), 0)
        return found

    def title(self, hwnd) -> str:
        return surface._title(hwnd)

    def pid(self, hwnd) -> int:
        return native._pid(hwnd)

    def exists(self, hwnd) -> bool:
        """There and shown: a menu's host window is kept, hidden, after the menu closes."""
        return bool(hwnd) and bool(self.user32.IsWindow(hwnd)) and bool(self.user32.IsWindowVisible(hwnd))

    def framed(self, hwnd) -> bool:
        """Has a title bar (WS_CAPTION): a dialog or a window, not a menu or a list's popup, which
        stay part of the window that opened them."""
        return (self.user32.GetWindowLongW(hwnd, -16) & 0x00C00000) == 0x00C00000

    def cloaked(self, hwnd) -> bool:
        """Shown but not drawn: a suspended Store app's frame, a window on another desktop."""
        value = ctypes.c_int(0)
        try:
            ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 14, ctypes.byref(value), 4)
        except Exception:
            return False
        return bool(value.value)

    def owner(self, hwnd) -> int:
        return self.user32.GetWindow(hwnd, GW_OWNER) or 0

    def root_owner(self, hwnd) -> int:
        return self.user32.GetAncestor(hwnd, GA_ROOTOWNER) or 0

    def app_of(self, hwnd) -> str:
        """The program a window is, without .exe. A Store app's frame belongs to
        ApplicationFrameHost; the app is the process drawing inside it."""
        pid = self.pid(hwnd)
        name = process_name(pid)
        if name == "applicationframehost.exe":
            inner = []
            each = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

            def collect(child, _):
                if native._pid(child) != pid:
                    inner.append(native._pid(child))
                return True
            self.user32.EnumChildWindows(hwnd, each(collect), 0)
            name = next((process_name(p) for p in inner if process_name(p)), name)
        return (name or "").removesuffix(".exe")

    def foreground(self) -> int:
        # Its top window: a field that is a window itself can be named here once it has the focus (issue 108).
        front = self.user32.GetForegroundWindow() or 0
        return (self.user32.GetAncestor(front, native.GA_ROOT) or front) if front else 0

    def post_close(self, hwnd) -> None:
        self.user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)

    def rect(self, hwnd):
        return primitives.window_rect(hwnd)

    def placement(self, hwnd) -> str:
        """minimized, maximized or normal."""
        if self.user32.IsIconic(hwnd):
            return "minimized"
        return "maximized" if self.user32.IsZoomed(hwnd) else "normal"

    def place(self, hwnd, action: str, x=None, y=None, width=None, height=None) -> bool:
        """Minimise, maximise, restore, move or resize a top-level window by its handle
        (free-mode.md, step 4). Never activates it for a move or a resize."""
        show = {"minimize": 6, "maximize": 3, "restore": 9}            # SW_MINIMIZE, SW_MAXIMIZE, SW_RESTORE
        if action in show:
            self.user32.ShowWindow(wintypes.HWND(hwnd), show[action])
            return True
        if self.user32.IsIconic(hwnd) or self.user32.IsZoomed(hwnd):
            self.user32.ShowWindow(wintypes.HWND(hwnd), 9)               # a move needs a normal window
        flags = 0x0004 | 0x0010                                          # SWP_NOZORDER | SWP_NOACTIVATE
        flags |= 0x0001 if action == "move" else 0x0002                  # SWP_NOSIZE or SWP_NOMOVE
        return bool(self.user32.SetWindowPos(wintypes.HWND(hwnd), None, int(x or 0), int(y or 0),
                                             int(width or 0), int(height or 0), flags))

    def pixels(self, hwnd):
        """What the window draws, small, as bytes to compare; None when it cannot be drawn."""
        drawn = primitives.window_pixels(hwnd)
        return drawn[0].resize((160, 120)).tobytes() if drawn else None

    # who may act
    def elevated(self, pid) -> bool:
        return bool(primitives._elevated(pid)) and not primitives._elevated(os.getpid())

    def locked(self) -> bool:
        return bool(primitives.screen_locked())

    def uac(self) -> bool:
        """A UAC prompt is up: Windows' secure screen, or consent.exe on this one."""
        if primitives.secure_desktop():
            return True
        return any(process_name(self.pid(h)) == "consent.exe" for h in self.top_windows())

    # opening
    def start_apps(self, cached: bool = False) -> dict:
        """The Start menu's apps. `Get-StartApps` takes about a second (speed-screen.md 13,
        part 6), so with `cached` the list kept on disk from the last read is used and a fresh
        read is started in the background; a fresh read writes that list."""
        global _APPS_MEMO, _APPS_AT
        if cached and _APPS_MEMO is not None:
            if time.monotonic() - _APPS_AT > 60:        # a long-lived process refreshes it now and then
                _APPS_AT = time.monotonic()
                threading.Thread(target=self.start_apps, daemon=True, name="cuse-start-apps").start()
            return _APPS_MEMO
        if cached:
            try:
                kept = json.loads(_apps_file().read_text(encoding="utf-8"))
                if isinstance(kept, dict) and kept:
                    _APPS_MEMO, _APPS_AT = kept, time.monotonic()
                    threading.Thread(target=self.start_apps, daemon=True, name="cuse-start-apps").start()
                    return kept
            except (OSError, ValueError):
                pass
        apps = surface.start_menu()
        if apps:
            _APPS_MEMO, _APPS_AT = apps, time.monotonic()
            try:
                _apps_file().parent.mkdir(parents=True, exist_ok=True)
                _apps_file().write_text(json.dumps(apps), encoding="utf-8")
            except OSError:
                pass
        return apps

    def default_app(self, suffix: str) -> str | None:
        return surface._default_app(suffix)

    def expected(self, hwnd, expect: dict) -> bool:
        """Is `hwnd` the window of what was opened (its program, or its app id)? A Store app's
        frame is checked by the process drawing inside it."""
        if surface._is_expected(hwnd, expect):
            return True
        pid, found = self.pid(hwnd), []
        each = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def collect(child, _):
            if native._pid(child) != pid and surface._is_expected(child, expect):
                found.append(child)
            return True
        self.user32.EnumChildWindows(hwnd, each(collect), 0)
        return bool(found)

    def lock_foreground(self, on: bool) -> bool:
        """LockSetForegroundWindow: while locked, a launching app cannot jump in front of the person's
        window (computer-use-next.md 7). False when Windows refused it (cuse is not in front)."""
        try:
            return bool(self.user32.LockSetForegroundWindow(1 if on else 2))
        except Exception:
            return False

    def launch(self, spec: dict) -> None:
        if spec["how"] == "file":
            os.startfile(spec["path"])                  # its default app, as a double-click
        elif spec["how"] == "exe":
            subprocess.Popen([spec["path"]], cwd=str(Path(spec["path"]).parent)
                             if Path(spec["path"]).is_absolute() else None)
        elif spec["how"] == "name":
            os.startfile(spec["path"])                  # "notepad.exe": App Paths, as Run does
        else:
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{spec['id']}"])

    def survey(self, hwnd, reads: str = "python") -> dict:
        """An app's menus and the shortcuts they show (bridge.md 5, "Unknown apps"), read with
        UI Automation only: each top menu is expanded by its pattern, read and collapsed again.
        {"menus": [{"name", "key", "items": [{"name", "key"}]}], "shortcuts": [(name, key)]}."""
        import time as _t
        import uiautomation as auto
        stop.refuse()
        root = None
        if reads == "control":
            from agent.native import control_tree
            root = control_tree.read(hwnd).root
        root = root or auto.ControlFromHandle(hwnd)
        out = {"menus": [], "shortcuts": []}
        bars = [c for c in root.GetChildren() if c.ControlTypeName == "MenuBarControl"]
        for bar in bars[:2]:
            for top in [c for c in bar.GetChildren() if c.ControlTypeName == "MenuItemControl"][:12]:
                stop.refuse()
                menu = {"name": top.Name, "key": top.AccessKey or "", "items": []}

                def take(items):
                    for it in items:
                        if it.ControlTypeName == "MenuItemControl" and it.Name:
                            menu["items"].append({"name": it.Name, "key": it.AcceleratorKey or ""})
                take(top.GetChildren())             # many toolkits list a menu's items unopened
                if not menu["items"]:
                    try:
                        top = getattr(top, "fresh", lambda t=top: t)()      # it is opened: no longer as it was read
                        pat = top.GetExpandCollapsePattern()
                    except Exception:  # noqa: BLE001
                        pat = None
                    if pat is not None:
                        try:
                            pat.Expand(waitTime=0)
                            _t.sleep(0.3)
                            stop.refuse()       # the menu is still closed again below
                            pid = root.ProcessId
                            popups = [m for m in auto.GetRootControl().GetChildren()      # a menu opened
                                      if m.ControlTypeName in ("MenuControl", "WindowControl")   # as a popup
                                      and m.ProcessId == pid and m.NativeWindowHandle != hwnd]
                            take(top.GetChildren())
                            for m in popups + [c for c in top.GetChildren() if c.ControlTypeName == "MenuControl"]:
                                take(m.GetChildren())
                        except stop.ControlStopped:
                            raise
                        except Exception:  # noqa: BLE001
                            pass
                        finally:
                            try:
                                pat.Collapse(waitTime=0)
                            except Exception:  # noqa: BLE001
                                pass
                out["menus"].append(menu)
        def walk(c, depth):
            if depth > 6:
                return
            stop.often()
            for k in c.GetChildren():
                if k.AcceleratorKey and k.Name and k.ControlTypeName != "MenuItemControl":
                    out["shortcuts"].append((k.Name, k.AcceleratorKey))
                walk(k, depth + 1)
        try:
            walk(root, 0)
        except stop.ControlStopped:
            raise
        except Exception:  # noqa: BLE001
            pass
        return out

    def window(self, hwnd) -> "Window":
        """The Window for one top-level window: pinned to it, read quietly, patterns first."""
        win = Window(self.pid(hwnd), anchor=hwnd, only_anchor=True, quiet_read=True, patterns_first=True)
        win.background = True
        return win


DESKTOP = Desktop() if sys.platform == "win32" else None
_PERSONS = DESKTOP


def use_own_desktop(desktop: dict | None = None) -> str:
    """[desktop] own = "on": the app tools work on cuse's own desktop for this run. "" or why not. `desktop`: the run's
    [desktop] settings; with reads = "control" the control program is started there too."""
    global DESKTOP
    from . import own_desktop
    try:
        DESKTOP, _ = own_desktop.start(Desktop, control=choose(SimpleNamespace(desktop=desktop)).reads)
    except OSError as e:
        return str(e)
    return ""


def leave_own_desktop() -> None:
    global DESKTOP
    from . import own_desktop
    own_desktop.stop()
    DESKTOP = _PERSONS


def available() -> bool:
    return sys.platform == "win32"


# ------------------------------------------------------------------ run state

def _st(ctx: Context) -> dict:
    """This module's per-run state: ctx.state["app_windows"] (the handles the run opened) and
    the rest under app_*."""
    s = ctx.state
    s.setdefault("app_windows", [])
    s.setdefault("app_owner", {})         # hwnd -> the pid that had it when the run opened it
    s.setdefault("app_parent", {})        # hwnd -> the window it was opened from
    s.setdefault("app_surfaces", {})      # hwnd -> its Window
    s.setdefault("app_ids", {})           # hwnd -> {"keys": {element key: id}, "next": int}
    s.setdefault("app_list", {})          # n -> hwnd, from the last app_list
    return s


def _claim(ctx: Context, hwnd: int, parent: int = 0) -> None:
    s = _st(ctx)
    if hwnd not in s["app_windows"]:
        s["app_windows"].append(hwnd)
        s["app_owner"][hwnd] = DESKTOP.pid(hwnd)
    if parent:
        s["app_parent"][hwnd] = parent


def _ours(ctx: Context, hwnd: int) -> bool:
    """Opened by this run, and the handle still the same window (a handle is reused once its
    window has gone)."""
    s = _st(ctx)
    return hwnd in s["app_windows"] and DESKTOP.exists(hwnd) and DESKTOP.pid(hwnd) == s["app_owner"].get(hwnd)


def _who(ctx: Context) -> Who:
    """Who does what now, control or cuse: asked anew each time, since a control may come up during a run."""
    from . import own_desktop
    return choose(ctx.config, own_desktop.active(), own_desktop.has_control())


def _reads(ctx: Context) -> str:
    """[desktop] reads: "control" when the control program reads app windows (internal notes, phase 3)."""
    return "control" if _who(ctx).reads else "python"


def _acts(ctx: Context) -> str:
    """[desktop] acts: "control" when the control program also presses, fills and chooses (phase 4). It
    needs reads = "control": only what control read can be named to it."""
    return "control" if _who(ctx).acts else "python"


def _surface(ctx: Context, hwnd: int):
    s = _st(ctx)
    win = s["app_surfaces"].get(hwnd)
    if win is None:
        win = s["app_surfaces"][hwnd] = DESKTOP.window(hwnd)
    manifest = getattr(ctx.config, "manifest", None) or {}
    # The person's control cannot see the windows on cuse's own desktop: there it takes one started on it (own_control.py).
    from . import own_desktop
    alone = getattr(win, "own_desktop", False) and not own_desktop.has_control()
    win.reads, win.acts = ("python", "python") if alone else (_reads(ctx), _acts(ctx))
    if manifest.get("input") == "background":
        win.no_real_input = True                # computer-use-next.md 8: no borrowed pointer or keys
    headless = getattr(ctx.config, "headless", None)        # island.md, 4
    if headless:
        win.no_real_input = True
    win.real_first = headless is False and not _no_real(win)
    return win


def _current(ctx: Context) -> int:
    """The window last touched; if it has closed, the one it was opened from."""
    s = _st(ctx)
    hwnd = s.get("app_current") or 0
    while hwnd and not DESKTOP.exists(hwnd):
        hwnd = s["app_parent"].get(hwnd, 0)
    s["app_current"] = hwnd
    return hwnd


def _touch(ctx: Context, hwnd: int) -> None:
    _st(ctx)["app_current"] = hwnd
    ctx.state["surface_read"] = lambda: _fresh_read(ctx)


def _local_driver(ctx: Context) -> bool:
    """Is the driver model on this PC or its network (Ollama), not a hosted service?"""
    cfg = ctx.config
    chain = cfg.chain("driver") if cfg else []
    if not chain:
        return False
    spec = (cfg.providers or {}).get(chain[0].split(":", 1)[0]) or {}
    url = str(spec.get("url") or "")
    return spec.get("kind") == "ollama" or any(h in url for h in ("localhost", "127.0.0.1", "{host}"))


# ------------------------------------------------------------------ refusals

# Typed refusals (docs/designs/computer-use-next.md item 5): every read or action that cannot
# go ahead says why in one of these words, so the model knows what to do next.
REFUSALS = ("elevated_window", "secure_desktop", "no_pattern", "stale_element", "offscreen",
            "blocked_by_window", "timeout")


def _refuse(text: str, code: str | None = None) -> ToolResult:
    data = {}
    if code:
        assert code in REFUSALS, code
        text = f"[refused: {code}] {text}"
        data["refusal"] = code
    return ToolResult(text, ok=False, changed=False, data=data)


def _guard(ctx: Context, hwnd: int) -> ToolResult | None:
    """Where only the person can act: Windows' secure screen or a UAC prompt, a locked screen,
    a window run as administrator. A local-only app's text never goes to a hosted model."""
    if DESKTOP.uac():
        return _refuse("Windows is showing a UAC prompt or its sign-in screen: only the person can "
                       "answer it; cuse never reads, clicks or accepts it. Call ask_user to have them "
                       "deal with it.", "secure_desktop")
    if DESKTOP.locked():
        return _refuse("The screen is locked: nothing can be read or pressed until the person unlocks "
                       "it. Call ask_user.", "secure_desktop")
    if not hwnd:
        return None
    if own.is_own(hwnd):
        return _refuse(own.REFUSAL)             # app-v4.md, Safety: never cuse's own windows
    if not DESKTOP.exists(hwnd):
        return _refuse("That window has closed: call app_list.")
    if DESKTOP.elevated(DESKTOP.pid(hwnd)) and not _elevated_route(ctx, hwnd):
        return _refuse(f"{quote(DESKTOP.title(hwnd), 80)} runs as administrator: Windows keeps a normal "
                       "process from reading or pressing anything in it. With 'Allow administrator "
                       "commands' ticked for the task, cuse works it through its admin helper; without "
                       "it, call ask_user to have the person do this part.", "elevated_window")
    app = DESKTOP.app_of(hwnd)
    if app.lower() in {a.lower() for a in agent_config.LOCAL_ONLY_APPS} and not _local_driver(ctx):
        return _refuse(f"{app} is a local-only app (policy.toml): what it shows is never sent to a "
                       "hosted model, so it is not read here. Call ask_user to have the person do it, "
                       "or run with a local driver.")
    return None


def _elevated_route(ctx: Context, hwnd: int) -> bool:
    """Is there an elevated device worker for this task (section 4 of computer-use-next.md),
    started by the admin helper after the person ticked "Allow administrator commands"?"""
    return app_elevated.available(ctx)


# ------------------------------------------------------------------ reading

def _key(win, c: dict):
    """What a control is across reads: UI Automation's runtime id and type, or for a row only
    OCR saw, its words and place."""
    if c.get("opens"):
        return ("part", c["opens"])
    el = win.elements.get(c["id"])
    if isinstance(el, dict):
        return ("seen", el.get("label"), tuple(el.get("box") or ()))
    try:
        return ("uia", tuple(el.GetRuntimeId()), el.ControlTypeName)
    except Exception:
        return ("row", c.get("role"), c.get("label"), c.get("region"))


def _rect(hwnd: int):
    try:
        return DESKTOP.rect(hwnd)
    except Exception:
        return None


def _register(ctx: Context, hwnd: int, win, state: dict) -> dict:
    """Give each control of a read its stable id ("sid"), keep the read as the one ids are
    checked against, and return {sid: control}."""
    reg = _st(ctx)["app_ids"].setdefault(hwnd, {"keys": {}, "next": 1})
    controls = {}
    for c in state.get("controls") or ():
        key = _key(win, c)
        sid = reg["keys"].get(key)
        if sid is None or sid in controls:
            sid = reg["next"]
            reg["next"] += 1
            reg["keys"].setdefault(key, sid)
        c["sid"] = sid
        controls[sid] = c
    _st(ctx)["app_seen"] = {"hwnd": hwnd, "state": state, "controls": controls, "rect": _rect(hwnd)}
    # Diff reads (computer-use-next.md item 3): each read has a number, and the last few are kept
    # as {sid: line} so app_read(since=n) can say only what was added, changed or removed.
    reads = _st(ctx).setdefault("app_reads", {}).setdefault(hwnd, {"n": 0, "kept": {}})
    reads["n"] += 1
    reads["kept"][reads["n"]] = {sid: render.line(c) for sid, c in controls.items()}
    for old in [n for n in reads["kept"] if n <= reads["n"] - _lim("apps.reads_kept", READS_KEPT)]:
        del reads["kept"][old]
    state["read_id"] = reads["n"]
    return controls



def proof_rows(before: dict, after: dict) -> list[str]:
    """FF-019: the rows of `after` that `before` did not have, as listed: controls added or
    changed, and lines of window text. A field the run types into is left out (its value is the
    run's own input, not the app's answer), and so is a password field."""
    def lines(state):
        rows = []
        for c in state.get("controls") or ():
            if c.get("kind") == "fill" or c.get("secret"):
                continue
            rows.append(render.line(c) if "sid" in c else f"{c.get('role')} {c.get('label')} {c.get('value') or ''}")
        rows += [t for t in str(state.get("text") or "").split("\n") if t.strip()]
        return rows
    seen = {}
    for r in lines(before):
        seen[r] = seen.get(r, 0) + 1
    out = []
    for r in lines(after):
        if seen.get(r):
            seen[r] -= 1
        else:
            out.append(r)
    return out


def diff_lines(old: dict, new: dict) -> list[str]:
    """What changed between two reads' {sid: line}: added, changed, removed."""
    added = [new[s] for s in new if s not in old]
    changed = [new[s] for s in new if s in old and old[s] != new[s]]
    removed = [s for s in old if s not in new]
    out = ["+ " + line for line in added] + ["~ " + line for line in changed]
    if removed:
        out.append("- gone: " + ", ".join(f"[{s}]" for s in removed))
    return out or ["(no control added, changed or removed)"]


def _fill_values(win, state: dict) -> None:
    """A text area that has no Value pattern (Notepad's page) still says what it holds through
    its Text pattern: read that, with no input."""
    for c in state.get("controls") or ():
        if c["kind"] == "fill" and not c.get("secret") and c.get("value") is None:
            el = win.elements.get(c["id"])
            if el is not None and not isinstance(el, dict):
                with contextlib.suppress(Exception):
                    text = getattr(el, "text_as_read", None)        # control read it with the window
                    c["value"] = text if text is not None else _read_field(el)


def _observe(ctx: Context, hwnd: int, win) -> dict:
    state = win.observe()
    _fill_values(win, state)
    _register(ctx, hwnd, win, state)
    return state


def _others(ctx: Context, hwnd: int) -> int:
    """Other windows of the run's (its own, or ones it has read) still open."""
    s = _st(ctx)
    return sum(1 for h in set(s["app_windows"]) | set(s["app_surfaces"]) if h != hwnd and DESKTOP.exists(h))


def _full(ctx: Context, hwnd: int, state: dict, mode: str = "both", limit: int | None = None) -> str:
    return render.compact(state, mode, DESKTOP.app_of(hwnd), _others(ctx, hwnd), limit=limit)


def _fresh_read(ctx: Context) -> str:
    """For the verifier: the window last touched, as it is now."""
    hwnd = _current(ctx)
    if not hwnd:
        return "(no app window has been used)"
    try:
        stop.refuse()
        if (r := _guard(ctx, hwnd)):
            return r.text
        win = _surface(ctx, hwnd)
        return _full(ctx, hwnd, _observe(ctx, hwnd, win))
    except stop.ControlStopped as e:
        return f"(the window was not read: {e})"


def _settle(ctx: Context, hwnd: int, win, before_sig: str | None, budget: float | None = None,
            before_windows: set | None = None) -> dict | None:
    """Read until two reads agree (polled, never a fixed wait); while the window still looks
    as it did before the action, keep reading for at least apps.unchanged_wait. None when the
    window has closed. With a `budget` (seconds), the first read taken after it is used as it
    is and the state says "cut": a single read is never interrupted. With `before_windows` (the
    app's windows before the action), the settle ends as soon as the action has opened a new
    window: the report reads that one, and this one is covered by it (speed-screen.md 14). One
    read is always taken, so a window that came and went still leaves this one's state."""
    start, last, state = time.monotonic(), None, None
    pid = DESKTOP.pid(hwnd) if before_windows is not None else 0
    # Act or wait (internal notes, FF-020): two reads that agree do not end the settle while
    # the read says the app is still working (a chat still writing, a progress bar that moves or
    # came into view); the cap still ends it, with the read marked "loading".
    before = _before_progress(ctx, hwnd) if before_sig is not None else None
    progress = before
    signals = bool(limits.get(getattr(ctx, "config", None), "apps.settle_signals"))
    working = ""
    while True:
        if not DESKTOP.exists(hwnd):
            return None
        try:
            state = win.observe()
        except PageChanged:
            state = None
        took = time.monotonic() - start
        if state and pid and _new_windows(ctx, hwnd, pid, before_windows):
            break
        sig = state["fingerprint"] if state else None
        if state and signals:
            working, progress = _working(state, before, progress), state.get("progress")
        if state and sig == last and not working \
                and (sig != before_sig or took >= _lim("apps.unchanged_wait", UNCHANGED_WAIT)):
            break
        if state and before_sig is not None and sig != before_sig and ctx.state.get("fast_steps"):
            # Inside a do_steps list (speed-screen.md): the first read that shows a change is
            # taken; the next step's read and the list's last read see anything that comes later.
            break
        if state and budget is not None and took >= budget:
            state["cut"] = True
            break
        if took >= _lim("apps.settle_cap", SETTLE_CAP):
            if signals:
                _still_loading(ctx, state, working, still_moving=sig != last)
            break
        last = sig
        _sleep(_lim("apps.poll", POLL))
    if state is None:
        return None
    _fill_values(win, state)
    _register(ctx, hwnd, win, state)
    return state


def _before_progress(ctx: Context, hwnd: int):
    """The progress bars of the read taken before the action (the last read of this window),
    or None when there is none to compare with."""
    seen = (getattr(ctx, "state", None) or {}).get("app_seen") if ctx is not None else None
    if not seen or seen.get("hwnd") != hwnd:
        return None
    return (seen.get("state") or {}).get("progress")


def _working(state: dict, before, prev) -> str:
    """Why this read says the app is still working, or "" (FF-020): a chat still writing its
    reply; a progress bar with no value (indeterminate) that came into view since `before` (the
    read before the action; None: unknown); or a progress bar whose value moved since `prev`
    (the read before this one). A bar that stays where it was (a storage gauge, a finished
    download) is no reason to wait."""
    if state.get("busy"):
        return "still writing"
    now = list(state.get("progress") or ())
    if not now:
        return ""
    if before is not None and now.count(None) > list(before).count(None):
        return "a progress bar came into view"
    if prev is not None and [v for v in now if v is not None] != [v for v in prev if v is not None]:
        return "a progress bar is moving"
    return ""


def _still_loading(ctx: Context, state: dict | None, working: str, still_moving: bool) -> None:
    """At the settle's cap: mark a read that may still be loading, so the driver reads again
    before acting on it. The read's own signals say so for free; when they say nothing but the
    window was still changing, one cheap question goes to Jev, and only to Jev (the checker
    chain's small model: no chat model is asked), with the read's text. Never a longer wait."""
    if not state:
        return
    if working:
        state["loading"] = working
        return
    if not still_moving or ctx is None or not limits.get(getattr(ctx, "config", None), "apps.loading_question"):
        return
    checker = ((getattr(ctx, "state", None) or {}).get("family") or {}).get("checker")
    if checker is None or not getattr(checker, "has_jev", lambda: False)():
        return
    try:
        p = checker.jev_p(LOADING_QUESTION, render.compact(state, "both", limit=40)[:3000])
    except Exception:           # a question that fails leaves the read as it is
        return
    if isinstance(p, (int, float)) and p >= float(limits.get(getattr(ctx, "config", None), "apps.loading_sure")):
        state["loading"] = "the window was still changing and looks like it is loading"


# ------------------------------------------------------------------ helpers patched in tests

def _read_field(el) -> str:
    return native._text_of(el)


def _value_pattern(el):
    import uiautomation as auto
    return native._pattern(el, auto.PatternId.ValuePattern)


def _in_browser(el) -> bool:
    return native._in_browser(el)


def _type_real(win, el, text: str) -> None:
    """The real keyboard, borrowed: the field emptied and `text` typed key by key. Never the
    clipboard, so the person's clipboard is left as it was."""
    with win._borrowed():
        stop.refuse()
        el.SetFocus()
        if not (win.real_key(["ctrl", "a"]) and win.real_key(["delete"])):
            stop.refuse()
            el.SendKeys("{Ctrl}a{Del}", waitTime=0.05)
        if not win.real_text(text):
            primitives.type_text(text)


def _post_key(hwnd: int, vk: int) -> None:
    stop.refuse()
    DESKTOP.user32.PostMessageW(hwnd, WM_KEYDOWN, vk, 0)
    DESKTOP.user32.PostMessageW(hwnd, WM_KEYUP, vk, 0xC0000001)


def _send_posted(win, fh: int, key: str = "", text: str = "") -> str:
    """One key or some characters as window messages to `fh`, the checked control with the keyboard: through control
    with [desktop] acts = "control", else, and when control sent nothing and cannot, by cuse. "message" instead of
    "posted": it is not known whether they arrived, so they must not be sent again. control_act.Stopped: not sent, and
    not to be sent another way."""
    if _by_control(win) and fh:
        sent = control_act.post(fh, text=text) if text else control_act.post(fh, keys=key)
        win.control_why = sent.code
        if sent.ok or sent.unsure:
            return "posted" if sent.ok else "message"
        if not sent.by_cuse:
            why = sent.detail.get("why")
            raise control_act.Stopped("the control with the keyboard changed" if why == "stale" else why or sent.code)
    if text:
        _post_chars_to(fh, text)
    else:
        _post_key(fh, VK[key])
    return "posted"


def _real_key(win, combo: list[str]) -> None:
    gui = primitives.pyautogui
    names = [GUI_NAMES.get(k, k) for k in combo]
    with win._borrowed():
        if win.real_key(combo):
            return
        if len(names) == 1:
            gui.press(names[0])
        else:
            gui.hotkey(*names)


# ------------------------------------------------------------------ after an action

def _window_arg(ctx: Context, n) -> tuple[int, ToolResult | None]:
    try:
        n = int(n)
    except (TypeError, ValueError):
        return 0, _refuse("window must be a number from app_list, or 0 for the window last used.")
    if n == 0:
        hwnd = _current(ctx)
        if not hwnd:
            return 0, _refuse("No window has been used yet: call app_list, then app_read(window).")
        return hwnd, None
    hwnd = _st(ctx)["app_list"].get(n)
    if not hwnd:
        return 0, _refuse(f"There is no window {n} in the last app_list: call app_list.")
    return hwnd, None


def _here(ctx: Context, routed: bool = False):
    """(hwnd, Window, refusal) for the window last touched. A window run as administrator, with
    the admin tick, gives Window None: the caller routes through the helper (app_elevated), and
    only the callers that do (`routed`) may use it."""
    hwnd = _current(ctx)
    if not hwnd:
        return 0, None, _refuse("No app window is in use: app_open an app, or app_list and app_read one.")
    if (r := _guard(ctx, hwnd)):
        return hwnd, None, r
    if app_elevated.routes(ctx, hwnd):
        if not routed:
            return hwnd, None, _refuse("This window runs as administrator: through the administrator helper "
                                       "only app_read, app_click, app_fill, app_select and app_key work in it.",
                                       "elevated_window")
        return hwnd, None, None
    return hwnd, _surface(ctx, hwnd), None


def _norm_label(text) -> str:
    return " ".join(str(text or "").lower().split()).strip(" .:…")


LABEL_SURE = 0.8        # Jev's probability needed before a label it picked is acted on


def _resolve_label(ctx: Context, label) -> int | None:
    """The id of the control `label` names in the last read (speed-screen.md part 10), or None.
    One exact match (case and spacing aside) is it; otherwise Jev picks among the matches, or
    among every control when none matched, and only a pick at LABEL_SURE or above counts. Kept
    per read, so the gate's facts and the action see the same control."""
    st = _st(ctx)
    seen = st.get("app_seen") or {}
    controls = seen.get("controls") or {}
    want = _norm_label(label)
    if not controls or not want:
        return None
    key = (seen.get("hwnd"), (seen.get("state") or {}).get("read_id"), want)
    cache = st.setdefault("label_ids", {})
    if key in cache:
        return cache[key]
    exact = [sid for sid, c in controls.items() if _norm_label(c.get("label")) == want]
    sid = exact[0] if len(exact) == 1 else _jev_pick(ctx, str(label), controls, exact)
    cache[key] = sid
    return sid


def _jev_pick(ctx: Context, label: str, controls: dict, among: list) -> int | None:
    checker = (ctx.state.get("family") or {}).get("checker")
    if checker is None or not hasattr(checker, "pick"):
        return None
    pool = among or list(controls)[:limits.get(ctx.config, "apps.label_options")]
    options = {f"c{sid}": f'{controls[sid].get("role", "")} "{clean(controls[sid].get("label") or "")}"'
               for sid in pool}
    title = clean((((_st(ctx).get("app_seen") or {}).get("state") or {}).get("title")) or "")
    try:
        got = checker.pick(f'Which control of the window is the one called "{label}"?',
                           f'Window "{title}". Controls: ' + "; ".join(options.values()), options)
    except Exception:
        return None
    if not got or got[1] < LABEL_SURE:
        return None
    return int(got[0][1:])


def _control(ctx: Context, sid, label=None):
    """(hwnd, Window, control, refusal) for control `sid` of the last read, or when no id is
    given, the control `label` names (_resolve_label)."""
    hwnd, win, r = _here(ctx, routed=True)
    if r:
        return hwnd, win, None, r
    seen = _st(ctx).get("app_seen")
    if not seen or seen["hwnd"] != hwnd:
        return hwnd, win, None, _refuse("This window has not been read yet: call app_read(0), then use "
                                        "an id it lists.")
    if sid in (None, "") and label:
        sid = _resolve_label(ctx, label)
        if sid is None:
            return hwnd, win, None, _refuse(
                f"no control of this window is surely the one called {quote(str(label), 80)}: nothing "
                "was done. Read the window (app_read) and use an id it lists.")
    try:
        sid = int(sid)
    except (TypeError, ValueError):
        return hwnd, win, None, _refuse("id must be a control's number from the last app_read.")
    c = seen["controls"].get(sid)
    if c is None:
        known = sid in _st(ctx)["app_ids"].get(hwnd, {}).get("keys", {}).values()
        return hwnd, win, None, _refuse(
            f"control {sid} changed or is gone since the window was read: read the window again "
            "(app_read)" if known else
            f"There is no control {sid} in the last read: call app_read and use an id it lists.")
    return hwnd, win, c, None


def _name(c: dict) -> str:
    return f"[{c['sid']}] {render.kind_word(c)} {quote(c.get('label') or '')}"


def _refused(c: dict, detail: dict, sig: str | None) -> ToolResult:
    why = detail.get("why") or "it could not be used"
    code = None
    if why == "stale":
        text = f"control {c['sid']} changed since the window was read ({detail.get('now', '')}): read the window again (app_read)"
        code = "stale_element"
    elif why == "covered":
        text = (f"control {c['sid']} is covered by {quote(detail.get('by') or 'something', 60)}: "
                + (primitives.admin_in_front_note() or "answer or close that first, then try again"))
        code = "blocked_by_window"
    elif "no longer there" in why:
        text = f"control {c['sid']} is no longer there: read the window again (app_read)"
        code = "stale_element"
    else:
        text = f"control {c['sid']} could not be used: {clean(why)[:320]}"
        code = _refusal_of(why)
    if code:
        text = f"[refused: {code}] {text}"
    return ToolResult(text, ok=False, changed=False, signature=sig, data={"refusal": code} if code else {})


def _refusal_of(why: str) -> str | None:
    """The refusal word for a failure the Window described in prose, when one fits."""
    w = why.lower()
    if "timed out" in w or "timeout" in w or "still waiting" in w:
        return "timeout"
    if "off screen" in w or "offscreen" in w or "outside" in w:
        return "offscreen"
    if "pattern" in w and ("not" in w or "no " in w):
        return "no_pattern"
    if "covered" in w or "in front" in w or "blocked" in w:
        return "blocked_by_window"
    return None


def _new_windows(ctx: Context, hwnd: int, pid: int, before: set) -> list[int]:
    """Titled windows that came up during the action: the window's own dialogs, or new
    windows of the same app."""
    app = DESKTOP.app_of(hwnd)
    return [h for h in DESKTOP.windows_of(pid) if h not in before and DESKTOP.title(h)
            and not DESKTOP.cloaked(h) and DESKTOP.framed(h)
            and (DESKTOP.root_owner(h) == hwnd or DESKTOP.owner(h) == hwnd or DESKTOP.app_of(h) == app)]


def _new_controls(before: dict, after: dict, scrolled: bool = False) -> list[str]:
    old = {c["sid"]: c for c in before.get("controls") or () if "sid" in c}
    if scrolled:
        new = [c for c in after.get("controls") or () if c.get("where") != "off screen"
               and (old.get(c["sid"]) or {}).get("where", "off screen") == "off screen"]
    else:
        new = [c for c in after.get("controls") or () if c["sid"] not in old]
    if not new:
        return []
    out = ["NOW SHOWN" if scrolled else "NEW CONTROLS"]
    shown = limits.get(None, "apps.new_shown")
    out += [render.line(c) for c in new[:shown]]
    if len(new) > shown:
        out.append(f"... and {len(new) - shown} more: app_read")
    return out


def _how(rungs: list[str]) -> str:
    used = [RUNG_WORDS[r] for r in dict.fromkeys(rungs) if r in RUNG_WORDS]
    return ", then ".join(used)


def _report(ctx: Context, hwnd: int, win, before: dict, before_windows: set, state: dict | None,
            did: str, rungs: list[str], extra: list[str] = (), scrolled: bool = False,
            drawn_changed: bool = False) -> ToolResult:
    """What an action did: whether it took effect, how the input went, what changed, a dialog or
    window it opened (which becomes the window worked in, read whole), the new controls."""
    pid = DESKTOP.pid(hwnd) if DESKTOP.exists(hwnd) else _st(ctx)["app_owner"].get(hwnd, 0)
    new = _new_windows(ctx, hwnd, pid, before_windows) if pid else []
    before_sig = (before or {}).get("fingerprint")
    closed = state is None and not DESKTOP.exists(hwnd)
    changed = bool(new) or closed or drawn_changed or (state is not None and state["fingerprint"] != before_sig)
    how = _how(rungs)
    head = f"{did}: " + ("it took effect" if changed else "nothing in the window changed")
    head += f" ({how})." if how else "."
    out = [head]
    if "real" in rungs:
        out.append("The person's pointer and keyboard were borrowed for a moment and put back: the "
                   "background ways did nothing here.")
    out += list(extra)
    data = {"hwnd": hwnd, "rungs": rungs}
    _st(ctx).pop("app_proof", None)
    if new:
        target = new[0]
        for h in new:
            _claim(ctx, h, parent=hwnd)
        _touch(ctx, target)
        dialog = DESKTOP.root_owner(target) == hwnd or DESKTOP.owner(target) == hwnd
        # A list of steps (do_steps, replay) stops here: it was planned on the other window.
        data["surprise"] = f"it opened {'a dialog' if dialog else 'a new window'}"
        out.append(f"It opened {'a dialog' if dialog else 'a new window'} "
                   f"{quote(DESKTOP.title(target), 80)}, which is now the window worked in (app_read 0 "
                   "reads it; app_close 0 closes it).")
        if (r := _guard(ctx, target)):
            out.append(r.text)
            return ToolResult("\n".join(out), changed=True, data=data)
        twin = _surface(ctx, target)
        tstate = _settle(ctx, target, twin, None, budget=limits.get(None, "app.dialog_read_seconds"))
        if tstate is None:
            return ToolResult("\n".join(out + ["It closed again at once."]), changed=True, data=data)
        out += ["", _full(ctx, target, tstate)]
        if tstate.get("cut"):
            out.append("more controls: app_read reads the rest")
        return ToolResult("\n".join(out), changed=True, signature=tstate["fingerprint"], data=data)
    if closed:
        data["surprise"] = "the window closed"
        back = _current(ctx)
        out.append("The window closed." + (f" The window worked in is now {quote(DESKTOP.title(back), 80)}."
                                           if back else ""))
        out += _file_after_dialog(ctx, hwnd)
        return ToolResult("\n".join(out), changed=True, data=data)
    if state is None:
        return ToolResult("\n".join(out + ["The window could not be read after it: app_read 0."]),
                          changed=changed, data=data)
    _touch(ctx, hwnd)
    # internal notes, FF-019: what this action brought into the window, for the finish's
    # read proof (cuse/read_proof.py). Kept until the next action; the proof checks that the
    # window's latest read is still this one.
    _st(ctx)["app_proof"] = {"hwnd": hwnd, "fingerprint": state.get("fingerprint"), "changed": changed,
                             "rows": proof_rows(before or {}, state),
                             "settled": not (state.get("busy") or state.get("loading") or state.get("cut")),
                             "open": bool(state.get("dialogs") or state.get("popups"))}
    out += ["- " + clean(f).replace("the page now says", "the window now says")
            for f in effects.changes(before, state)[:6] if not f.startswith(("new:", "gone:"))]
    out += _new_controls(before or {}, state, scrolled)
    if not changed and not scrolled:
        if rungs and rungs[-1] == "pattern":
            out.append("The app took the input, but shows nothing new: check with app_read, or try "
                       "another control.")
        else:
            out.append("The input may not have reached the app: try another control or app_key, or "
                       "app_read to see what the window wants first.")
    return ToolResult("\n".join(out), changed=changed, signature=state["fingerprint"], data=data)


def _file_after_dialog(ctx: Context, hwnd: int) -> list[str]:
    """speed-screen.md 16: a file dialog that closed after a full path was typed into its file-name
    field says what is at that path now, so the driver need not check with other tools: whether
    it exists, its size, whether it was written in the last minute, and inside the working
    folder its first lines. Nothing when no full path was typed into this window."""
    named = _st(ctx).pop("file_named", None)
    if not named or named[0] != hwnd:
        return []
    p = Path(os.path.expandvars(str(named[1]).strip().strip('"'))).expanduser()
    if not p.is_absolute():
        return []
    end = time.monotonic() + float(limits.get(ctx.config, "app.saved_file_wait"))
    while not p.is_file() and time.monotonic() < end:
        time.sleep(0.05)
    if not p.is_file():
        return [f"The file {p} is not there (yet): the dialog may have opened it, or saved it elsewhere."]
    st = p.stat()
    fresh = time.time() - st.st_mtime < 60
    line = f"The file {p} is there: {st.st_size} bytes, " + ("written just now." if fresh else
                                                              "not written in the last minute.")
    out = [line]
    with contextlib.suppress(Exception):
        inside = p.resolve().is_relative_to(Path(ctx.workdir).resolve())
        from .. import office_text
        office = p.suffix.lower() in office_text.KINDS
        if inside and st.st_size <= (4_000_000 if office else 64_000):
            if office:
                # A Word, Excel or PowerPoint file is a zip: its paragraphs with their styles, or
                # its cells with their formulas (speed-screen.md 18: raw bytes here sent the
                # driver to unzip the file in a shell to check a heading's style).
                text = office_text.text(p) or ""
                shown = "\n".join(text.splitlines()[:40])[:2000]
            else:
                raw = p.read_bytes()
                text = "" if b"\x00" in raw[:8192] else raw.decode("utf-8", errors="replace")
                shown = "\n".join(text.splitlines()[:12])[:600]
            if shown.strip():
                out.append("It holds:\n" + shown if office else "It starts:\n" + shown)
    out.append("This is the check of the file: no need to read it again.")
    return out


REPEATABLE = {"tab", "listitem", "treeitem", "radio"}     # pressing twice selects the same thing


def _act(ctx: Context, hwnd: int, win, c: dict, act, did, extra=None, click: bool = False) -> ToolResult:
    """The shared path of click, fill and select: the input, a settled read, and for a click
    that went by a window message (which says nothing of whether it landed) and changed
    nothing, the next rung of the ladder: the control's pattern, then the real pointer."""
    _st(ctx).pop("just_filled", None)
    before = _st(ctx)["app_seen"]["state"]
    before_windows = set(DESKTOP.windows_of(DESKTOP.pid(hwnd)))
    ok, detail = act(c)
    if not ok:
        return _refused(c, detail, before.get("fingerprint"))
    rungs = [detail.get("rung") or "pattern"]
    state = _settle(ctx, hwnd, win, before.get("fingerprint"), before_windows=before_windows)

    def moved():
        return state is None or state["fingerprint"] != before.get("fingerprint") or \
            bool(_new_windows(ctx, hwnd, DESKTOP.pid(hwnd), before_windows))

    # A second press of a button, checkbox, menu item or link may do the thing twice (send
    # twice, toggle back): such a click that "changed nothing" is not pressed again by another
    # rung; the model is told to look first. Selecting a tab, row or radio twice is harmless.
    again = c.get("role") in REPEATABLE
    if click and not again and not moved() and rungs[-1] in ("posted", "pattern"):
        _st(ctx).setdefault("pressed_once", {})[c["sid"]] = hwnd     # a second app_click goes a rung up
        lines_once = ["It was pressed once and nothing visible changed. It may still have worked "
                      "(something saved or sent with no change on screen): check with app_read before "
                      "pressing it again; app_click on it again presses it with the real pointer."]
    else:
        lines_once = []
    if click and again:
        for _ in range(2):
            # A tab, row or tile selected by its pattern may still want a click to open
            # (a start screen's "Blank" tile, speed-screen.md 16): the real click is next.
            if moved() or rungs[-1] not in ("posted", "refused", "pattern"):
                break
            latest = _st(ctx)["app_seen"]["controls"].get(c["sid"])
            if latest is None:
                break
            ok2, d2 = win.escalate(latest)
            if not ok2:
                if d2.get("rung") == "pattern":
                    rungs.append("refused")
                    continue
                if d2.get("stopped"):
                    lines_once = [f"The real click was not made: {d2['why']}."]
                break
            rungs.append(d2.get("rung") or "real")
            state = _settle(ctx, hwnd, win, before.get("fingerprint"), before_windows=before_windows)
    rungs = [r for r in rungs if r != "refused"]
    lines = list(extra(detail) if extra else []) + lines_once
    if detail.get("waiting"):
        lines.append("The app is still answering the press (it may have opened something that waits).")
    r = _report(ctx, hwnd, win, before, before_windows, state, did, rungs, lines)
    if isinstance(r.data, dict) and c.get("label"):
        r.data.setdefault("label", c["label"])      # the label whole, for a replay (replay_runs.py)
    return r


# ------------------------------------------------------------------ the tools

def app_list(args: dict, ctx: Context) -> ToolResult:
    s = _st(ctx)
    me = os.getpid()
    rows, numbered = [], {}
    for hwnd in DESKTOP.top_windows():
        title = DESKTOP.title(hwnd)
        if not title or DESKTOP.cloaked(hwnd) or DESKTOP.pid(hwnd) == me:
            continue
        n = len(numbered) + 1
        numbered[n] = hwnd
        app = DESKTOP.app_of(hwnd) or "unknown"
        local = app.lower() in {a.lower() for a in agent_config.LOCAL_ONLY_APPS}
        marks = []
        if _ours(ctx, hwnd):
            marks.append("opened by this run")
        if hwnd == s.get("app_current"):
            marks.append("last used")
        if DESKTOP.elevated(DESKTOP.pid(hwnd)):
            marks.append("administrator: only the person can use it")
        shown = '"(title kept local)"' if local else quote(title, 80)
        rows.append(f"[{n}] {shown} ({app})" + (f" - {', '.join(marks)}" if marks else ""))
        if n >= 40:
            break
    s["app_list"] = numbered
    if not rows:
        return ToolResult("No app windows are open. app_open starts one.")
    return ToolResult("\n".join(rows) + "\napp_read(window=n) reads one.")


def _resolve(target: str, look: bool = True) -> tuple[dict | None, str]:
    """What app_open was given, as how to start it: a file or folder (its default app), an
    executable, or an app of the Start menu by its name. `look` False, for the gate: a network path
    is taken to be there and is not looked at (issue 114)."""
    target = target.strip().strip('"').strip("'")
    if not target:
        return None, "give an app's name, an executable or a file"
    from ..platform_paths import network_path
    if host := network_path(os.path.expandvars(target), windows=True):
        # internal notes, FF-064: looking at it would sign in to that machine as the person.
        where = "a device path" if host == "device" else f"a path on another computer ({host})"
        return None, (f"{target} is {where}: app_open does not open those, since Windows would sign in "
                      "there as you. The person can open it themselves.")
    path = Path(os.path.expandvars(target)).expanduser()
    there, network = platform_paths.led(path)
    unseen = there if network and not look else None
    path = path if network or there == path else there      # a share of this PC's own drive: the drive itself
    if path.is_absolute() and (unseen or path.exists()):
        if path.suffix.lower() in SCRIPTS:
            return None, (f"{path.name} is a script or installer: app_open opens apps and files, it never "
                          "runs scripts. Use shell_run if running it is the task.")
        if path.suffix.lower() == ".exe":
            return {"how": "exe", "path": str(path), "name": path.stem,
                    "expect": {"exe": path.name.lower()}}, ""
        if unseen:
            return {"how": "file", "path": str(unseen), "name": unseen.name, "expect": {}}, ""
        exe = DESKTOP.default_app(path.suffix) if path.is_file() else None
        expect = {"exe": "explorer.exe"} if path.is_dir() else ({"exe": Path(exe).name.lower()} if exe else {})
        return {"how": "file", "path": str(path), "name": path.name, "expect": expect}, ""
    if path.is_absolute():
        return None, f"there is no file or folder {target}"
    if BROWSERS.search(target):
        return None, f"{target} is a web browser: use browser_open for web pages."
    if target.lower().endswith(".exe") and not any(ch in target for ch in "\\/"):
        return {"how": "name", "path": target, "name": target[:-4], "expect": {"exe": target.lower()}}, ""
    try:
        apps, kept = DESKTOP.start_apps(cached=True), True
    except TypeError:                   # a stand-in without the cache
        apps, kept = DESKTOP.start_apps(), False
    spec, why = _match_app(target, apps)
    if spec is None and kept:
        spec, why = _match_app(target, DESKTOP.start_apps())     # not in the kept list: read it fresh
    return spec, why


def _apps_file() -> Path:
    from ..config import home
    return home() / "runs" / "start_apps.json"


_APPS_MEMO: dict | None = None
_APPS_AT = 0.0


def _match_app(target: str, apps: dict) -> tuple[dict | None, str]:
    want = " ".join(target.lower().split())
    exact = [n for n in apps if n.lower() == want]
    words = set(re.findall(r"[a-z0-9]+", want))
    close = exact or [n for n in apps if words and words <= set(re.findall(r"[a-z0-9]+", n.lower()))]
    if len(close) > 1:
        close = [n for n in close if n.lower().startswith(want)] or close
    if len(close) == 1:
        name = close[0]
        app_id = apps[name]
        if app_id.lower().endswith(".exe") and Path(app_id).is_absolute():
            return {"how": "exe", "path": app_id, "name": name, "expect": {"exe": Path(app_id).name.lower()}}, ""
        return {"how": "start", "id": app_id, "path": app_id, "name": name,
                "expect": {"aumid": app_id.lower()} if "!" in app_id else {}}, ""
    if close:
        return None, f"{target!r} could be {', '.join(sorted(close)[:8])}: give the full name"
    return None, (f"no installed app is called {target!r}. Give its name as the Start menu shows it, "
                  "its .exe, or a file's full path.")


def app_open(args: dict, ctx: Context) -> ToolResult:
    spec, why = _resolve(str(args.get("target") or ""))
    if spec is None:
        return _refuse(why)
    if surface.launch_blocked(spec["name"]):
        return _refuse(f"policy.toml blocks opening {spec['name']}: it is not opened. Tell the person.")
    if (r := _guard(ctx, 0)):
        return r
    before = set(DESKTOP.top_windows())
    front = DESKTOP.foreground()
    launched = time.time()
    locked = [DESKTOP.lock_foreground(True)]

    def unlock():
        if locked[0]:
            locked[0] = False
            DESKTOP.lock_foreground(False)
    try:
        return _open(ctx, spec, before, front, launched, locked, unlock)
    finally:
        unlock()


def _open(ctx: Context, spec: dict, before: set, front: int, launched: float, locked: list, unlock) -> ToolResult:
    sent, found, others = _launch_by_control(spec, before) if _opens_by_control(ctx) else (None, 0, [])
    if sent is None:
        stop.refuse()
        DESKTOP.launch(spec)
        found, others = _wait_window(spec, before)
    if sent is not None and sent.detail.get("why"):
        return _refuse(f"{spec['name']} was not opened: {sent.detail['why']}")
    if found == -1:
        return _refuse(f"Opening {spec['name']} brought up a UAC prompt: it wants to run as "
                       "administrator, which only the person can allow; cuse never reads, clicks or "
                       "accepts it. Call ask_user.", "secure_desktop")
    if not found:
        seen = (f" A window {quote(DESKTOP.title(others[0]), 60)} came up, but it is not {spec['name']}'s, "
                "so it was not taken.") if others else ""
        return ToolResult(f"{spec['name']} was started, but no new window of it came up in "
                          f"{int(_lim('apps.open_wait', OPEN_WAIT))} seconds: it may have opened in a window that was already "
                          f"open (app_list), or failed to start.{seen}", ok=False, changed=bool(others))
    return _opened(ctx, spec, found, front, launched, locked, unlock)


def _windows_by_control(ctx: Context) -> bool:
    """Does control place and close windows? On cuse's own desktop only when one was started there."""
    return _who(ctx).windows


def _opens_by_control(ctx: Context) -> bool:
    """And does it start programs? Never on cuse's own desktop: cuse ends there what it started, by the handle it holds."""
    from . import own_desktop
    return _windows_by_control(ctx) and not own_desktop.active()


def _launch_by_control(spec: dict, before: set) -> tuple:
    """(control's answer, the app's new window, other new windows); (None, 0, []) when cuse has to start it. control answers
    half a second after the window is there, so it is asked on a thread of its own: the window is worked in at once, and a UAC
    prompt is seen here while control still waits for its answer."""
    if stop.without_control():
        return None, 0, []
    box: dict = {}

    def ask():
        try:
            box["sent"] = control_act.launch(spec)
        except Exception as e:  # noqa: BLE001  (it may have started: never started twice)
            box["sent"] = control_act.Sent(unsure=True, code=type(e).__name__)
    asked = threading.Thread(target=stop.carried(ask), daemon=True, name="cuse-launch")
    asked.start()

    def over():
        sent = box.get("sent")
        return sent is not None and not sent.unsure and (not sent.ok or bool(sent.detail.get("already_running")))
    found, others = _wait_window(spec, before, over)
    sent = box.get("sent") or control_act.Sent(unsure=True)
    return (None, 0, []) if sent.by_cuse else (sent, found, others)


# Seconds between two looks for an opened app's window: at first, and once it is a slow one. A look takes 2 ms.
OPEN_LOOKS, OPEN_SLOW_AFTER = (0.025, 0.1), 3.0


def _wait_window(spec: dict, before: set, over=lambda: False) -> tuple[int, list]:
    """(the launched app's new window, other new windows); found -1 when a UAC prompt came up. `over()`: no window will come."""
    start, found, others = time.monotonic(), 0, []
    while time.monotonic() - start < _lim("apps.open_wait", OPEN_WAIT):
        _sleep(OPEN_LOOKS[time.monotonic() - start > OPEN_SLOW_AFTER])
        last = over()               # asked before the look: a window that came up by then is still found
        if DESKTOP.uac():
            return -1, []
        new = [h for h in DESKTOP.top_windows() if h not in before and DESKTOP.title(h)
               and not DESKTOP.cloaked(h)]
        found = next((h for h in new if not spec["expect"] or DESKTOP.expected(h, spec["expect"])), 0)
        others = new
        if found or last:
            break
    return found, others


def _opened(ctx: Context, spec: dict, found: int, front: int, launched: float, locked: list, unlock) -> ToolResult:
    _claim(ctx, found)
    with contextlib.suppress(Exception):     # held processes: only one this launch started
        from .. import processes
        processes.register(ctx, _st(ctx)["app_owner"][found], spec["name"], "app", not_before=launched)
    _touch(ctx, found)
    if (r := _guard(ctx, found)):
        return r
    win = _surface(ctx, found)
    if front and front != found:
        # A new app comes up in front: the person's window goes back in front (unless they
        # have clicked or typed since), and the app is worked where it is.
        win._owed, win._owed_at = front, time.time()
        if not locked[0] or DESKTOP.foreground() != front:
            unlock()                # the lock would keep the person's window back too
            with contextlib.suppress(Exception):
                win.give_front_back()
    try:
        state = _settle(ctx, found, win, None)
    finally:
        unlock()                    # held until here: a window noticed at once may not have come forward yet
        if front and front != found:
            with contextlib.suppress(Exception):
                win.give_front_back()
    if state is None:
        return ToolResult(f"{spec['name']} opened a window and closed it again.", ok=False, changed=True)
    return ToolResult(f"Opened {spec['name']}: it is the window worked in now.\n" + _full(ctx, found, state),
                      changed=True, signature=state["fingerprint"], data={"hwnd": found})


def app_read(args: dict, ctx: Context) -> ToolResult:
    mode = args.get("mode") or "both"
    if mode not in ("controls", "text", "both", "look"):
        return _refuse(f"mode must be controls, text, both or look, not {mode!r}")
    hwnd, r = _window_arg(ctx, args.get("window", 0))
    if r:
        return r
    if (r := _guard(ctx, hwnd)):
        return r
    if app_elevated.routes(ctx, hwnd):
        if mode == "look":              # no picture of an elevated window: its controls only
            r = app_elevated.read(ctx, hwnd, {**args, "mode": "controls"})
            r.text += "\n(look: no picture of a window run as administrator; the controls are all there is)"
            return r
        return app_elevated.read(ctx, hwnd, args)
    since = int(args.get("since") or 0)
    full = bool(args.get("full"))
    win = _surface(ctx, hwnd)
    win.full = full
    try:
        state = _observe(ctx, hwnd, win)
    finally:
        win.full = False
    _touch(ctx, hwnd)
    reads = _st(ctx).get("app_reads", {}).get(hwnd, {"kept": {}})
    looking = mode == "look"
    if looking:
        mode, since = "controls", 0     # the whole list: the marks on the picture are its numbers
    if since and since in reads["kept"] and since != state["read_id"]:
        lines = diff_lines(reads["kept"][since], reads["kept"][state["read_id"]])
        text = "\n".join(render.header(state, DESKTOP.app_of(hwnd), _others(ctx, hwnd))
                         + [f"READ {state['read_id']}: changes since read {since}"] + lines)
        return ToolResult(text, signature=state["fingerprint"], data={"hwnd": hwnd, "read": state["read_id"]})
    text = _full(ctx, hwnd, state, mode, limit=(limits.get(None, "apps.full_controls") or 10 ** 9) if full else None)
    gone = f" (read {since} is no longer kept: the whole window follows)" if since else ""
    text += (f"\nREAD {state['read_id']}{gone}: app_read(since={state['read_id']}) later lists only "
             "what changed")
    data = {"hwnd": hwnd, "read": state["read_id"]}
    if looking:
        text += _look(ctx, hwnd, state, data,
                      limit=(limits.get(None, "apps.full_controls") or 10 ** 9) if full else None)
    if _drawn(hwnd, state):
        # Its controls say almost nothing (docs/designs/vision-click.md): what it shows is drawn.
        # Worked by sight from here, so a bare app_click_at is refused for screen_click, which
        # checks the point and looks again after (live, 23 Nov: guessed points missed).
        (ctx.state.setdefault("screen", {}).setdefault("by_sight", {}))[hwnd] = True
        text += ("\nThis window names almost no controls: what it shows is drawn. Work it by sight: "
                 "screen_click(target=\"<the words or shape you want>\") finds and clicks it, and says "
                 "what changed. For a canvas or grid, screen_find lists marks with place and size: click or "
                 "drag exact points \"@x,y\" worked out from them.")
    return ToolResult(text, signature=state["fingerprint"], data=data)


def _screen_box(el):
    """A control's box on the screen (left, top, right, bottom), or None: a UI Automation element
    says it by its bounding rectangle, a row only OCR or MSAA saw by its own box."""
    if isinstance(el, dict):
        box = el.get("box")
        return tuple(box) if box and len(box) == 4 else None
    try:
        r = el.BoundingRectangle
        return (r.left, r.top, r.right, r.bottom)
    except Exception:
        return None


def _look(ctx: Context, hwnd: int, state: dict, data: dict, limit: int | None = None) -> str:
    """app_read mode "look" (internal notes 6): the picture of the window with a numbered mark on
    each listed control that has a box on screen, the number being the control's id for app_click.
    A driver that sees gets the picture (data["image_path"]); one that does not gets the OCR text
    of each mark instead, and never an image. Returns the lines to add to the read."""
    from . import screen
    shot = screen._capture(ctx, hwnd)
    if shot is None:
        return ("\nlook: no picture (the window is minimised, hidden or too small to look at): the "
                "controls above are all there is.")
    from agent import marks as marks_mod
    controls = {c["sid"]: c for c in state.get("controls") or ()}
    shown, _ = render.kept(list(controls.values()), limit)
    win = _st(ctx)["app_surfaces"].get(hwnd)
    boxes: list[tuple] = []
    for c in shown:
        if not render.markable(c):
            continue
        el = win.elements.get(c["id"]) if win is not None else None
        box = render.mark_box(_screen_box(el), shot.rect[:2], shot.image.size)
        if box:
            boxes.append((c["sid"], box))
    marked_image = marks_mod.annotate(shot.image, [marks_mod.Element(s, "", "", b) for s, b in boxes])
    sids = [s for s, _ in boxes]
    sees = screen.driver_may_see(ctx, shot)
    saved = False
    if sees:
        import dataclasses
        screen.offer_image(ctx, dataclasses.replace(shot, image=marked_image), data)
        saved = bool(data.get("image_path"))
    ocr_text = loose = None
    if saved:
        picture = (f"look: the picture is attached with {len(sids)} numbered marks; each number is the "
                   "control's id above (app_click(id)), not a screen_* mark.")
    else:
        why = ("" if not sees else " (it could not be saved)") if shot.checked else \
            " (its password fields could not be ruled out, so no image or OCR text is sent)"
        picture = (f"look: no picture goes to this driver{why}; {len(sids)} controls have a mark box. "
                   "Numbers are the control ids above (app_click(id)).")
        if shot.checked:
            from agent.native import sight
            ocr_text, loose = render.ocr_in_marks(boxes, sight.ocr_regions(shot.image))
    data["marks"] = sids
    return "\n" + "\n".join(render.look_text({c["sid"]: c for c in shown}, sids, ocr_text, loose, picture))


FRAME ={"system", "minimize", "maximize", "restore", "close"}


def _drawn(hwnd: int, state: dict) -> bool:
    """A large window whose only controls are its frame and panes (bridge.md 1: decided by code,
    never by a list of apps)."""
    try:
        box = DESKTOP.rect(hwnd)
        from agent import primitives
        if not box or (box[2] - box[0]) * (box[3] - box[1]) < 0.25 * primitives.SCREEN_W * primitives.SCREEN_H:
            return False
    except Exception:
        return False
    real = [c for c in state.get("controls") or ()
            if (c.get("label") or "").strip().lower() not in FRAME and c.get("role") not in ("pane", "region", "window")]
    return len(real) == 0


def app_click(args: dict, ctx: Context) -> ToolResult:
    hwnd, win, c, r = _control(ctx, args.get("id"), args.get("label"))
    if r:
        return r
    if c["kind"] == "select":
        return _refuse(f"control {c['sid']} is a dropdown: use app_select({c['sid']}, option)")
    if c["kind"] == "fill":
        return _click_field(ctx, hwnd, win, c)
    if win is None:                         # a window run as administrator: through the helper
        return app_elevated.act(ctx, hwnd, "click", c, f"clicked {_name(c)}")
    if c.get("opens"):
        # An outline's row: no input at all, the next read lists that part whole.
        return _act(ctx, hwnd, win, c, lambda ctl: (win.act(ctl)[0], {"rung": "none"}), f"opened {_name(c)}")
    once = _st(ctx).setdefault("pressed_once", {})
    if once.pop(c["sid"], None) == hwnd:
        # Pressed once already with no sign it landed, and the model, having looked, asks again:
        # this time on the next rung (the control's pattern, then the real pointer), not the same.
        def up(ctl):
            latest = _st(ctx)["app_seen"]["controls"].get(c["sid"]) or ctl
            return win.escalate(latest)
        return _act(ctx, hwnd, win, c, up, f"clicked {_name(c)} again, another way", click=True)
    return _act(ctx, hwnd, win, c, lambda ctl: win.act(ctl), f"clicked {_name(c)}", click=True)


def _same(now, text) -> bool:
    return native._same(now, text)


def _wait_value(el, text: str) -> str:
    """The field's value, read back until it holds `text` or the wait (apps.value_wait) has passed."""
    end = time.monotonic() + _lim("apps.value_wait", VALUE_WAIT)
    while True:
        stop.refuse()
        try:
            now = _read_field(el)
        except Exception:
            now = ""
        if _same(now, text) or time.monotonic() >= end:
            return now
        _sleep(0.05)


TYPED_MOST = 200        # characters typed by hand in a task that is not headless (about a second); longer text is put in


def _fill_field(win, c: dict, text: str) -> tuple[bool, dict]:
    """Put `text` in the field: a field that is a window of its own by WM_SETTEXT (UI
    Automation's SetValue would give it the focus, which brings the app forward), any other by
    its Value pattern; the real keyboard only when neither kept the text."""
    if c.get("covered_by"):
        return False, {"why": "covered", "by": c["covered_by"]}
    el, read_as = win._element(c)
    if read_as is None:
        return False, {"why": "stale", "now": "from a read too long ago"}
    if el is None or isinstance(el, dict):
        return False, {"why": "it is no longer there"}
    web = _in_browser(el)
    by_hand = getattr(win, "real_first", False) and len(text) <= TYPED_MOST and "\n" not in text
    if not web and not by_hand:
        done = win.control_fill(el, text)       # it checks first what the field is now, as _stale does
        if done is not None:
            return done
    if (stale := win._stale(c, el, read_as)):
        return False, stale
    try:
        old = _read_field(el)
    except Exception:
        old = ""

    def took(now):
        # It holds the text, or it took it and changed it (a number formatted, a length cut):
        # typing it again at the keyboard would only do the same.
        # A "cut" to less than half of what was typed is not a length limit but a field that
        # ignored the value (an address bar that went back to its place, speed-screen.md 16):
        # the real keyboard is tried then.
        if _same(now, text):
            return True
        kept = (now or "").strip()
        if kept and len(kept) * 2 < len(text.strip()) and text.strip().lower().startswith(kept.lower()):
            return False
        return now != old and bool(kept)

    if by_hand:                                 # not headless: the person sees it typed (island.md, 4)
        try:
            _type_real(win, el, text)
        except control_act.Stopped as e:
            return False, {"why": f"the keyboard was stopped: {e}"}
        now = _wait_value(el, text)
        if took(now):
            return True, {"value": now, "rung": "real"}
    if not web and win._set_text(el, text):
        now = _wait_value(el, text)
        if took(now):
            return True, {"value": now, "rung": "message"}
    value = None if web else _value_pattern(el)
    if value is not None and not value.IsReadOnly:
        stop.refuse()
        with win._front_kept():
            value.SetValue(text)
        now = _wait_value(el, text)
        if took(now):
            return True, {"value": now, "rung": "pattern"}
    try:
        _type_real(win, el, text)
    except control_act.Stopped as e:
        return False, {"why": f"the keyboard was stopped: {e}"}
    now = _wait_value(el, text)
    if not (now or "").strip() and text.strip():
        return True, {"value": None, "rung": "real", "unverified": True}
    return True, {"value": now, "rung": "real"}


def _secret(c: dict) -> bool:
    return bool(c.get("secret")) or (c["kind"] == "fill" and bool(SECRET_LABEL.search(c.get("label") or "")))


def app_fill(args: dict, ctx: Context) -> ToolResult:
    hwnd, win, c, r = _control(ctx, args.get("id"), args.get("label"))
    if r:
        return r
    # A bare \r from the model is a line break: written as \n, the break every fill path keeps (a
    # field given "a\rb" saved it as one line with a carriage return, speed-screen.md 13).
    text = re.sub(r"\r(?!\n)", "\n", str(args.get("text") or ""))
    if c["kind"] != "fill":
        return _refuse(f"control {c['sid']} is a {c.get('role')}, not a text field: "
                       + ("use app_select" if c["kind"] == "select" else "use app_click"))
    # By the window's class, not its program (_is_terminal): a form that PowerShell runs is no terminal.
    if c.get("role") == "terminal" or _window_class(hwnd) in CONSOLE_CLASSES or TERMINAL_NAME.search(c.get("label") or ""):
        return _refuse(f"control {c['sid']} is a terminal: run commands with shell_run, never by typing "
                       "into a terminal window")
    if _secret(c):
        return _refuse(f"control {c['sid']} asks for a password or code, which is never typed for the "
                       "person: call ask_user so the person types it themself")
    if win is None:
        return app_elevated.act(ctx, hwnd, "fill", c, f"filled {_name(c)}", text=text)

    matches = None

    def extra(detail):
        nonlocal matches
        held = detail.get("value")
        if detail.get("unverified") or held is None:
            return ["The field does not say what it holds: app_read, or what the app does next, shows it."]
        matches = _same(held, text)
        if matches:
            return [f"The field holds {quote_value(held)} now."]
        return [f"The field holds {quote_value(held)}, not what was typed: it cut or changed the text, so "
                "typing it again will not help."]

    if c.get("kind") == "fill" and FILE_FIELD.search(clean(c.get("label") or "")):
        _st(ctx)["file_named"] = (hwnd, text)       # speed-screen.md 16: told when the dialog closes
    r = _act(ctx, hwnd, win, c, lambda ctl: _fill_field(win, ctl, text), f"filled {_name(c)}", extra)
    r.data["value_matches"] = matches
    if r.ok:
        _st(ctx)["just_filled"] = (hwnd, c)     # a key next goes to this field (app_key)
    return r


def _match(options: list[str], want: str) -> list[str]:
    low = want.casefold()
    return [o for o in options if o.casefold() == low] or [o for o in options if low in o.casefold()]


def app_select(args: dict, ctx: Context) -> ToolResult:
    hwnd, win, c, r = _control(ctx, args.get("id"), args.get("label"))
    if r:
        return r
    want = str(args.get("option") or "").strip()
    if c["kind"] != "select":
        return _refuse(f"control {c['sid']} is not a dropdown: app_click it to open it, then click the "
                       "option")
    known = [o["label"] for o in c.get("options") or ()]
    if known:
        found = _match(known, want)
        if len(found) != 1:
            return _refuse(f"{'no' if not found else 'more than one'} option of control {c['sid']} matches "
                           f"{want!r}; its options: " + " | ".join(clean(o)[:40] for o in known[:30]))
        want = found[0]
    if win is None:
        return app_elevated.act(ctx, hwnd, "select", c, f"chose {want!r} in {_name(c)}", option=want)
    chosen = {"label": want}

    def act(ctl):
        ok, detail = win.act(ctl, option=chosen)
        if ok or known:
            return ok, detail
        listed = detail.get("options") or []
        found = _match(listed, want)
        if len(found) == 1 and found[0] != want:
            chosen["label"] = found[0]
            return win.act(ctl, option=chosen)
        if listed:
            return False, {"why": f"no single option matches {want!r}; app_select opened the list and "
                                  "found: " + " | ".join(listed[:30])}
        return ok, detail

    return _act(ctx, hwnd, win, c, act, f"selected {quote(want)} in {_name(c)}",
                lambda d: [f"It shows {quote(d['value'], 80)} now."] if d.get("value") else [])


def _keys(text: str) -> list[list[str]]:
    """"ctrl+s", "Down Down Enter", "a" -> [["ctrl", "s"], ["down"], ...]; ValueError for a key
    it does not know."""
    out = []
    for part in text.replace(",", " ").split():
        names = ["+"] if part == "+" else [KEY_NAMES.get(k.lower(), k.lower()) for k in part.split("+") if k]
        if len(part) == 1 and part.isalpha():
            names = [part]                  # a capital letter stays one (speed-screen.md 16: "Rent" came out "rent")
        for k in names[:-1]:
            if k not in MODIFIERS:
                raise ValueError(f"{k!r} is not a modifier (ctrl, alt, shift)")
        last = names[-1]
        if last not in VK and len(last) != 1:
            raise ValueError(f"unknown key {last!r}")
        out.append(names)
    return out


def app_key(args: dict, ctx: Context) -> ToolResult:
    hwnd, win, r = _here(ctx, routed=True)
    if r:
        return r
    raw = str(args.get("keys") or "")
    try:
        combos = _keys(raw)
    except ValueError as e:
        return _refuse(f"{e}: use key names like Enter, Escape, Tab, Down, PageDown, F5, ctrl+a, shift+Tab, "
                       "or single characters; several keys apart by spaces. To type words, app_fill the field, or "
                       "app_type the text where the keyboard is (a document, a cell).")
    if not combos:
        return _refuse("no keys given")
    from ..policy import mode as rule
    for combo in combos:
        if {"ctrl", "alt"} <= set(combo) and ({"delete", "del"} & set(combo)):
            return _refuse("ctrl+alt+delete is never sent: Windows does not take it from a program, and it is the person's")
        if "win" in combo and rule("system_keys", ctx.config) not in ("ask", "allow"):     # the gate judged ask/allow
            return _refuse("keys with the Windows key go to Windows itself, not the app: not sent")
        if combo == ["alt", "f4"] and rule("foreign_tabs", ctx.config) != "allow":
            return _refuse("alt+F4 closes the window: use app_close, which closes only this run's windows")
    if win is None:                         # a window run as administrator: through the helper
        return app_elevated.act(ctx, hwnd, "key", None, "pressed " + " ".join("+".join(c) for c in combos),
                                keys=raw)
    if why := app_press.changed(ctx, "app_key", args, hwnd, combos):
        return ToolResult(why, ok=False, changed=False)
    seen = _st(ctx).get("app_seen")
    before = seen["state"] if seen and seen["hwnd"] == hwnd else _observe(ctx, hwnd, win)
    before_windows = set(DESKTOP.windows_of(DESKTOP.pid(hwnd)))
    rungs, posted, stopped, retry, moved, left = [], [], "", "", [], combos       # left: the keys not sent yet

    def real(win, combo):
        """_real_key, and before the first of them the look that a window behind another could not answer."""
        if not ctx.state.get("app_unread") or not any(map(app_press._presses, left)):
            return _real_key(win, combo)
        with win._borrowed():
            primitives.wait_for_focus()
            if why := app_press.changed_in_front(ctx, hwnd, combos):
                moved.append(why)
                raise control_act.Stopped(why)
            _real_key(win, combo)
    in_field = (_st(ctx).get("just_filled") or (0,))[0] == hwnd
    by_hand = getattr(win, "real_first", False)      # not headless (island.md, 4)
    direct = not by_hand and (DESKTOP.root_owner(hwnd) or hwnd) not in win._no_posts and all(
        len(c) == 1 and (len(c[0]) == 1 or c[0] in EDIT_KEYS) for c in combos)
    with _keyboard_in_field(ctx, hwnd, win, direct) as (missed, field):
        for n, combo in enumerate(combos):
            left = combos[n:]
            at = field or (win._focus(hwnd) or 0 if in_field and not missed and _by_control(win) else 0)
            try:
                if by_hand or "real" in rungs and len(combo) == 1 and len(combo[0]) > 1:
                    # Posted now, it could be lost: a real key gives the front back, and what that key changed hides the loss (issue 98).
                    _real_key(win, combo)
                    rung = "real"
                else:
                    rung = _press_combo(win, hwnd, combo, at, real)
            except control_act.Stopped as e:
                stopped = str(e)
                break
            rungs.append(rung)
            if rung == "posted":
                posted.append(combo)
            if at and not field and combo in (["enter"], ["tab"]):
                # The app handles it while it still has the focus: Excel's Name Box drops it otherwise (E6).
                _until(lambda: win._focus(hwnd) != at, FOCUS_MOVE_WAIT)
    if moved and not rungs:
        return ToolResult(moved[0], ok=False, changed=False)
    if stopped and not rungs:
        return _refuse(f"No key was pressed: {stopped}.")
    state = _settle(ctx, hwnd, win, before.get("fingerprint"), before_windows=before_windows)
    unchanged = state is not None and state["fingerprint"] == before.get("fingerprint") and \
        not _new_windows(ctx, hwnd, DESKTOP.pid(hwnd), before_windows)
    if unchanged and posted and len(posted) == len(combos):
        # Posted keys say nothing of whether they landed; the window shows they did not.
        # Keys sent straight to a field left the focus where it was: real ones need it there.
        with contextlib.nullcontext(("", 0)) if _no_real(win) else _keyboard_in_field(ctx, hwnd, win, False) as (lost, _):
            left = combos
            for n, combo in enumerate(combos):
                try:
                    real(win, combo)
                except control_act.Stopped as e:
                    if moved:                       # the posted keys did nothing, and no real one was sent
                        return ToolResult(moved[0], ok=False, changed=False)
                    retry = f"With the real keyboard it stopped after {n} of {len(combos)} keys: {e}."
                    break
        missed = missed or lost
        rungs.append("real")
        root = DESKTOP.root_owner(hwnd) or hwnd
        win._no_posts.add(root)
        state = _settle(ctx, hwnd, win, before.get("fingerprint"), before_windows=before_windows)
    done = combos[:len(rungs)] if stopped else combos
    r = _report(ctx, hwnd, win, before, before_windows, state, "pressed " + " ".join("+".join(c) for c in done), rungs,
                [f"It stopped after {len(done)} of {len(combos)} keys: {stopped}. Nothing after that was pressed."]
                if stopped else [retry] if retry else [])
    if stopped or retry:
        r.ok = False
    if missed:
        # The keys went where the keyboard was, not to the field just filled: say so, since
        # "took effect" alone read as the field's Enter (11 Dec: a cell address filled in a box
        # the app had turned into another control while a cell was being edited; Enter moved
        # the grid instead, and the formula went to the wrong cell).
        r = ToolResult(r.text + f"\nNote: {missed} did not take the keyboard focus, so the keys went to "
                       "whatever had it, not to that field. Read the window before relying on it.",
                       ok=r.ok, changed=r.changed, signature=r.signature, data=r.data)
    return r


def _click_field(ctx: Context, hwnd: int, win, c: dict) -> ToolResult:
    """app_click on a text field puts the keyboard in it, as a person's click does (speed-screen.md
    18: a refusal here sent "A1" meant for Excel's Name Box into cell A1). The field is focused by
    its pattern now and again before the next app_key or app_type, as after app_fill."""
    if win is None:
        return _refuse(f"control {c['sid']} is a text field in a window run as administrator: "
                       "app_fill replaces what it holds")
    focused = None
    stop.refuse()
    try:
        el, read_as = win._element(c)
        if el is not None and not isinstance(el, dict) and read_as is not None:
            if _by_control(win) and _own_window(win, c):
                focused = True          # keys are sent straight to it, or it is focused for them (_keyboard_in_field)
            else:
                with win._front_kept(0.1) if _by_control(win) else contextlib.nullcontext():
                    el.SetFocus()
                    focused = el.HasKeyboardFocus
    except Exception:
        focused = False
    if focused is False:
        return _refuse(f"control {c['sid']} is a text field the keyboard could not be put in: app_fill "
                       "replaces what it holds")
    _st(ctx)["just_filled"] = (hwnd, c)     # the next app_key or app_type goes to this field
    return ToolResult(f"the keyboard is in {_name(c)} now: app_type types there, app_key "
                      "presses keys there (Enter to go to an address typed in a Name Box); app_fill "
                      "replaces what it holds.", changed=False, data={"hwnd": hwnd, "rungs": ["pattern"]})


# Keys a field takes as window messages while its app is behind; Enter and Tab are the app's, and need the focus.
EDIT_KEYS = {"backspace", "delete", "home", "end", "left", "right", "up", "down", "space"}


def _by_control(win) -> bool:
    return getattr(win, "acts", "python") == "control"


def _own_window(win, c: dict) -> int:
    """The child window that field `c` is, or 0 when it is drawn in a larger one."""
    try:
        el, read_as = win._element(c)
        fh = 0 if el is None or isinstance(el, dict) or read_as is None else el.NativeWindowHandle
        return fh if fh and ctypes.windll.user32.GetAncestor(fh, 2) not in (0, fh) else 0      # GA_ROOT
    except Exception:
        return 0


@contextlib.contextmanager
def _keyboard_in_field(ctx: Context, hwnd: int, win, direct: bool):
    """The keyboard in the field just filled or clicked, for the keys sent inside. Gives (the field's name when it did not
    take the focus, its window when the keys can go straight to it). SetFocus brings the app in front (23 of 24
    times on EventProbe), and an app put back behind has no focused control. So with control, a field with a window of its own
    is not focused for `direct` keys; else the app is in front only for as long as the keys take."""
    filled = _st(ctx).get("just_filled")
    if not _by_control(win) or not filled or filled[0] != hwnd:
        yield _focus_filled(ctx, hwnd, win), 0
        return
    if direct and (fh := _own_window(win, filled[1])):
        yield "", fh                    # just_filled stays: the next keys go there too
        return
    if getattr(win, "own_desktop", False):      # the person's typing cannot land there, and no window of theirs loses the front
        yield _focus_filled(ctx, hwnd, win), 0
        return
    primitives.check_turn()
    primitives.wait_for_pause()         # the person's own typing must not land in the app
    with win._front_kept():
        missed = _focus_filled(ctx, hwnd, win)
        # The app comes in front a moment after SetFocus returns; until then no control of it has the focus.
        _until(lambda: win._focus(hwnd) and (not missed or _has_focus(win, filled[1])), FOCUS_MOVE_WAIT)
        yield missed if missed and not _has_focus(win, filled[1]) else "", 0


def _has_focus(win, c: dict) -> bool:
    try:
        el, _ = win._element(c)
        return bool(el is not None and not isinstance(el, dict) and el.HasKeyboardFocus)
    except Exception:
        return False


def _until(test, seconds: float) -> None:
    end = time.monotonic() + seconds
    while not test() and time.monotonic() < end:
        _sleep(0.01)


def _focus_filled(ctx: Context, hwnd: int, win) -> str:
    """speed-screen.md 16: keys pressed right after app_fill go to the field it filled, as a
    person's Enter after typing does: a value set by a pattern leaves the keyboard focus where
    it was (an address bar filled so did not go anywhere on Enter). Nothing when the last
    action in the window was not a fill. Returns the field's name when it is known not to hold
    the keyboard focus after that, else ""."""
    filled = _st(ctx).pop("just_filled", None)
    if not filled or filled[0] != hwnd:
        return ""
    stop.refuse()
    try:
        el, read_as = win._element(filled[1])
        if el is None or isinstance(el, dict) or read_as is None:
            return ""
        el.SetFocus()
        focused = el.HasKeyboardFocus
    except Exception:
        return ""
    return "" if focused or focused is None else _name(filled[1])


# ------------------------------------------------------------------ app_type (app-type.md)

def _type_parts(text: str) -> list[str]:
    """"a\\tb\\nc" -> ["a", "\\t", "b", "\\n", "c"]: runs of characters, and each tab and line
    break on its own (pressed as Tab and Enter). \\r\\n and a bare \\r are one line break."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return [p for p in re.split(r"([\t\n])", text) if p]


def _short_row(text: str) -> str:
    """The first line typed after a line with tabs that has fewer cells than that line: in a grid it
    lands in the first column, which a driver often did not mean ("=SUM(B1:B3)" under two
    columns went to A4, 11 Dec). "" when every line is as wide as the widest one before it."""
    widest = 0
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if not line:
            continue
        cells = line.count("\t") + 1
        if widest > 1 and cells < widest:
            return line
        widest = max(widest, cells)
    return ""


def _in_front(hwnd: int) -> bool:
    """The window in front is `hwnd` or a window it owns (a popup of the same program)."""
    fg = DESKTOP.foreground()
    if not fg:
        return False
    root = DESKTOP.root_owner(hwnd) or hwnd
    return fg == hwnd or (DESKTOP.root_owner(fg) or fg) in (hwnd, root) or DESKTOP.owner(fg) == hwnd


def _bring_front(hwnd: int) -> bool:
    if _in_front(hwnd):
        return True
    with contextlib.suppress(Exception):
        primitives.bring_forward(hwnd)
    return _in_front(hwnd)


# Console hosts by window class (agent/investigate/collect.py's list, and the pseudo-console).
CONSOLE_CLASSES = {"ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS", "PseudoConsoleWindow"}
# A terminal inside another window: Windows Terminal's control, or an xterm.js text area, whose
# accessible name is "Terminal 1, powershell" or its default "Terminal input" (reviews of 50e15499
# and 81932245).
TERMINAL_CONTROL = re.compile(r"^TermControl", re.I)
TERMINAL_NAME = re.compile(r"^(?:terminal \d+\b|terminal input$)", re.I)
GRID_ROLES = {"dataitem", "datagrid", "table"}
# A web page names a grid by its ARIA role (open items, N4); the short-row check looks this many
# parents up for one, and in the page the control is in (_in_sheet).
GRID_ARIA = {"grid", "treegrid", "gridcell", "row", "rowheader", "columnheader"}
GRID_PARENTS = 8
UIA_HAS_KEYBOARD_FOCUS, UIA_ARIA_ROLE, UIA_CONTROL_TYPE = 30008, 30101, 30003
UIA_DATAGRID, UIA_DOCUMENT = 50028, 50030
PAGE_ROLES = {"document", "window", "pane"}     # a page's name is no field label (SECRET_LABEL)
# Frameworks whose document control is a native text surface: it keeps the focus on Tab and
# Enter, and says so at once. A web page (Chrome, Gecko, ...) reports "document" while nothing
# inside has the focus yet (third review, M2), so it is polled like any other control.
NATIVE_FRAMEWORKS = {"win32", "directui", "xaml", "wpf", "winform"}
# Round 4, N1: and only an Edit or RichEdit control, outside a dialog (#32770).
NATIVE_TEXT_CLASS = re.compile(r"^(?:edit|richedit)", re.I)
CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
WM_CHAR = 0x0102
FOCUS_MOVE_WAIT = 0.25          # seconds a Tab or Enter is given to move the keyboard focus


def _window_class(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    ctypes.windll.user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _is_terminal(hwnd: int) -> bool:
    """A terminal window: typed text there runs as a command the gate never saw. By the
    window's class or the program (the gate's TERMINAL_EXES); when the program cannot be told
    (the lookup failed or gave nothing), it counts as one (fails closed)."""
    from ..gate import TERMINAL_EXES, _exe_path
    with contextlib.suppress(Exception):
        if _window_class(hwnd) in CONSOLE_CLASSES:
            return True
    try:
        exe = _exe_path(DESKTOP.pid(hwnd))
    except Exception:
        return True
    return not exe or Path(exe).name.lower() in TERMINAL_EXES


def _describe(el) -> dict:
    """A focused control: role, name, class, what it holds, whether it is a password, whether
    it is a grid's cell (it, or a parent up to three levels, is a grid by control type), and an
    id that tells one control from another."""
    secret = bool(el.IsPassword)
    held = "" if secret else _read_field(el)
    role = el.ControlTypeName.removesuffix("Control").lower()
    grid, up = _grid_like(el), el
    for _ in range(GRID_PARENTS):
        if grid or up is None:
            break
        try:
            up = up.GetParentControl()
        except Exception:
            break
        grid = up is not None and _grid_like(up)
    try:
        rid = tuple(el.GetRuntimeId())
    except Exception:
        rid = (role, el.Name or "", el.ClassName or "")
    try:
        framework = (el.FrameworkId or "").lower()
    except Exception:
        framework = ""
    in_dialog, up = False, el
    if role == "document":
        for _ in range(6):
            try:
                up = up.GetParentControl()
            except Exception:
                break
            if up is None:
                break
            if (up.ClassName or "") == "#32770":
                in_dialog = True
                break
    return {"role": role, "name": el.Name or "", "cls": el.ClassName or "", "value": held or "",
            "secret": secret, "grid": grid, "id": rid, "framework": framework, "in_dialog": in_dialog}


def _grid_like(el) -> bool:
    """A grid or one of its cells or rows, by control type or by ARIA role."""
    try:
        if el.ControlTypeName.removesuffix("Control").lower() in GRID_ROLES:
            return True
    except Exception:
        return False
    try:
        return str(el.AriaRole or "").strip().lower() in GRID_ARIA
    except Exception:
        return False


def _client():
    from uiautomation import uiautomation as u
    return u._AutomationClient.instance().IUIAutomation


def _in_sheet(el) -> bool:
    """Is the focused control `el` the editor of a sheet drawn in a page (open items, N4)? A sheet
    in a browser gives the keyboard to a text area that is not inside its grid: the grid is told
    by a parent of `el` that is grid-like, or by a grid (a DataGrid, or ARIA grid or treegrid)
    anywhere in the document `el` is in. Asked only for text with a short row, so the search's
    cost is paid only then."""
    if el is None:
        return False
    up, page = el, None
    for _ in range(GRID_PARENTS * 2):
        if _grid_like(up):
            return True
        if up.ControlTypeName == "DocumentControl":
            page = up
            break
        try:
            up = up.GetParentControl()
        except Exception:
            break
        if up is None:
            break
    if page is None:
        return False
    client = _client()
    cond = client.CreateOrCondition(
        client.CreatePropertyCondition(UIA_CONTROL_TYPE, UIA_DATAGRID),
        client.CreateOrCondition(client.CreatePropertyCondition(UIA_ARIA_ROLE, "grid"),
                                 client.CreatePropertyCondition(UIA_ARIA_ROLE, "treegrid")))
    return bool(page.Element.FindFirst(4, cond))                 # TreeScope_Descendants


def _in_sheet_focus() -> bool:
    """_in_sheet for the control with the keyboard focus (real typing)."""
    try:
        import uiautomation as auto
        return _in_sheet(auto.GetFocusedControl())
    except Exception:
        return False


def _in_sheet_posted(fh: int) -> bool:
    """_in_sheet for posted typing: the element focused inside window `fh`, else `fh` itself."""
    try:
        import uiautomation as auto
        el = _inner_focus_element(fh) or auto.ControlFromHandle(fh)
        return _in_sheet(el)
    except Exception:
        return False


def _inner_focus_element(fh: int):
    """The element inside window `fh` that has the keyboard focus (a field drawn in a larger
    surface, item 7), or None."""
    import uiautomation as auto
    client = _client()
    found = client.ElementFromHandle(fh).FindFirst(4, client.CreatePropertyCondition(UIA_HAS_KEYBOARD_FOCUS, True))
    return auto.Control.CreateControlFromElement(found) if found else None


def _inner_focus(fh: int) -> dict:
    el = _inner_focus_element(fh)
    return _describe(el) if el is not None else {}


def _surface_passwords(fh: int):
    """The password fields UI Automation finds inside window `fh` (screen boxes), or None when the
    search failed or took too long."""
    from agent.native import sight
    return sight.password_boxes(fh)


def _focused() -> dict:
    """The control with the keyboard focus, described; {} when it cannot be read."""
    try:
        import uiautomation as auto
        el = auto.GetFocusedControl()
        return _describe(el) if el is not None else {}
    except Exception:
        return {}


def _focused_posted(win, hwnd: int, field: int = 0) -> dict:
    """The focused control of a window typed into by posted input (reviews, item 7 and M2): on
    cuse's own desktop the process-wide UI Automation focus is the person's desktop's, so the
    window's own GUI thread is asked which child window has its focus. That window is described
    and returned as "hwnd": the characters are posted to it and nowhere else. Item 7: a field
    drawn inside that window (no child window of its own) is found by UI Automation's keyboard
    focus among its descendants and described instead (`field`: the window the characters go to, focused or not); when none is found and the window holds
    a password field, or could not be searched for one, it is "unsure" and typing is refused."""
    try:
        fh = field or _focus_handle(hwnd)
    except Exception:
        fh = 0
    if not fh:
        return {}
    try:
        f = _describe_handle(fh)
    except Exception:
        f = {}
    f["described"] = bool(f)
    if f:
        try:
            inner = _inner_focus(fh)
        except Exception:
            inner = {}
        if inner:
            secret = f.get("secret") or inner.get("secret")      # the window's own mark stays (review R11)
            f.update(inner)
            f["secret"] = secret
        elif not f.get("secret"):
            try:
                boxes = _surface_passwords(fh)
            except Exception:
                boxes = None
            if boxes is None or boxes:
                f["unsure"] = True
    with contextlib.suppress(Exception):
        if _password_edit(fh):
            f["secret"] = True
    with contextlib.suppress(Exception):
        f["cls"] = _window_class(fh)
    f["hwnd"], f["id"] = fh, f.get("id") or ("hwnd", fh)
    f["outside"] = not _belongs(fh, hwnd)
    if _is_terminal(fh):
        f["role"] = "terminal"
    return f


def _belongs(fh: int, hwnd: int) -> bool:
    """Is window `fh` the target window, a child of it, or in a window it owns (third review, S1)?"""
    if fh == hwnd:
        return True
    root = ctypes.windll.user32.GetAncestor(fh, 2)          # GA_ROOT
    return root == hwnd or DESKTOP.owner(root) == hwnd or (DESKTOP.root_owner(root) or root) == hwnd


def _focus_handle(hwnd: int) -> int:
    return native.Window._focus(hwnd) or 0


def _describe_handle(fh: int) -> dict:
    import uiautomation as auto
    el = auto.ControlFromHandle(fh)
    return _describe(el) if el is not None else {}


def _password_edit(fh: int) -> bool:
    """A Win32 edit with the ES_PASSWORD style."""
    return _window_class(fh).lower() == "edit" and bool(ctypes.windll.user32.GetWindowLongW(fh, -16) & 0x20)


def _post_chars_to(fh: int, text: str) -> None:
    """`text` as WM_CHAR to window `fh` (the focused control that was checked), one by one."""
    for ch in text:
        stop.refuse()
        DESKTOP.user32.PostMessageW(fh, WM_CHAR, ord(ch), 0)
        _sleep(0.01)


def _focus_refusal(f: dict) -> str:
    """Why typing must not go on in the focused control, or ""."""
    if f.get("secret") or (f.get("role") not in PAGE_ROLES and SECRET_LABEL.search(f.get("name") or "")):
        return ("the keyboard is in a password or code field, which is never typed for the person: call "
                "ask_user so the person types it themself")
    if f.get("role") == "terminal" or TERMINAL_CONTROL.search(f.get("cls") or "") \
            or f.get("cls") in CONSOLE_CLASSES or TERMINAL_NAME.search(f.get("name") or ""):
        return "the keyboard is in a terminal: run commands with shell_run, never by typing into a terminal"
    if f.get("unsure"):
        return ("the keyboard is in a surface that holds a password field (or could not be searched for "
                "one), and which of its fields has the keyboard cannot be told: app_fill the field, or call "
                "ask_user")
    return ""


def _after_key(read, before: dict) -> dict:
    """The focused control after a Tab or Enter (review S2): read until it is another control
    than `before`, for at most FOCUS_MOVE_WAIT; the last read then. A native multi-line text
    surface (role document of a NATIVE_FRAMEWORKS framework) keeps the focus on both keys, so it
    is read once; a web page's document is polled (third review, M2)."""
    now = read()
    if before.get("role") == "document" and before.get("framework") in NATIVE_FRAMEWORKS \
            and NATIVE_TEXT_CLASS.match(before.get("cls") or "") and not before.get("in_dialog"):
        return now
    end = time.monotonic() + FOCUS_MOVE_WAIT
    while now.get("id") == before.get("id") and time.monotonic() < end:
        _sleep(0.03)
        now = read()
    return now


def _posted_stop(f: dict) -> str:
    """Why posted typing stops at the focus read after a key, or ""."""
    if not f.get("hwnd"):
        return "where the keyboard went could not be told"
    if f.get("outside"):
        return "the keyboard focus moved to another window"
    if not f.get("described"):
        return "where the keyboard went could not be read"
    return _focus_refusal(f)


def _type_chars(text: str) -> None:
    primitives.type_text(text)


def _press_key(key: str) -> None:
    primitives.pyautogui.press(key)


def _no_real(win) -> bool:
    return bool(getattr(win, "no_real_input", False) or getattr(win, "own_desktop", False))


LOST_WAIT = 0.6         # seconds an app gets to take in the last characters before some count as lost
SHORT_ROW = ("Nothing was typed: the line {line} has fewer cells than the lines above it, so in this grid "
             "it would land in the column the rows started in (Enter after Tabs goes back there). Start it "
             "with a Tab per column to skip ('\\t=SUM(B1:B3)'), or call again with as_is=true when the "
             "first column is meant.")
NOT_SURE = "whether the last part arrived is not known, so look before typing it again"
NO_FOCUS = ("Nothing was typed: where the keyboard is in this window cannot be read, and the text has "
            "Tab or Enter in it, which could move it into a password field or a terminal unseen. Type it "
            "in parts without them, with app_key Tab or Enter between, or app_fill the fields.")


def _lost(before: str, after: str, text: str) -> list[tuple[int, str]]:
    """The stretches of `text`, (place, characters), that are not in what was typed into a field holding `before` and now `after`.
    Only when the field says so plainly: what was there is still around it, and what came in between is `text` with stretches left
    out. An app that changed the words itself (a completion, a capital), or shows no change, is not judged."""
    before, after = before.rstrip("\r\n"), after.rstrip("\r\n")         # Notepad ends its text with one
    if len(after) <= len(before):
        return []
    start = len(os.path.commonprefix([before, after]))
    end = len(before) - start
    if end and after[-end:] != before[start:]:
        return []
    came = after[start:len(after) - end]
    left = iter(text)
    if came.rstrip(" ") == text.rstrip(" ") or not all(c in left for c in came):     # whole, or something of the app's own
        return []
    steps = [s for s in difflib.SequenceMatcher(None, text, came, autojunk=False).get_opcodes() if s[0] != "equal"]
    if any(kind != "delete" for kind, *_ in steps):
        return [(steps[0][1], text[steps[0][1]:])]                      # not one clear way to lay them over each other
    return [(a, text[a:b]) for _, a, b, _, _ in steps]


def _lost_said(lost: list[tuple[int, str]]) -> str:
    return ("NOT all of it arrived; missing: " + ", ".join(f"{quote(t, 60)} at character {n + 1}" for n, t in lost[:5])
            + (f" and {len(lost) - 5} more" if len(lost) > 5 else "") + ". Put in what is missing, not the whole text again.")


def _lost_in(before: dict, state: dict | None, text: str) -> list[tuple[int, str]]:
    """_lost for the one field of the window that changed between two reads of it. By the window's fields, not by the control with the
    keyboard focus: right after Notepad came in front UI Automation still names the desktop as that."""
    old, new = ([c["value"] for c in (s or {}).get("controls") or () if c["kind"] == "fill" and not c.get("secret")
                 and isinstance(c.get("value"), str)] for s in (before, state))
    changed = [(a, b) for a, b in zip(old, new) if a != b]
    return _lost(*changed[0], text) if len(old) == len(new) and len(changed) == 1 else []


def app_type(args: dict, ctx: Context) -> ToolResult:
    hwnd, win, r = _here(ctx, routed=True)
    if r:
        return r
    text = str(args.get("text") or "")
    if not text:
        return _refuse("text is empty.")
    if CONTROL_CHARS.search(text):
        return _refuse("text holds control characters: only tabs and line breaks are keys here; press "
                       "other keys with app_key.")
    most = int(_lim("app.type_max_chars", 4000))
    if len(text) > most:
        return _refuse(f"text is {len(text)} characters; one app_type types at most {most}: split it.")
    if win is None:
        return _refuse("This window runs as administrator: type into its fields with app_fill, and keys "
                       "with app_key.")
    if _is_terminal(hwnd):
        return _refuse("This is a terminal window (or its program cannot be told): run commands with "
                       "shell_run, never by typing into a terminal.")
    if why := app_press.changed(ctx, "app_type", args, hwnd, app_press.combos_of(text)):
        return ToolResult(why, ok=False, changed=False)
    short = "" if args.get("as_is") else _short_row(text)
    parts = _type_parts(text)
    keyed = any(p in "\t\n" for p in parts)
    seen = _st(ctx).get("app_seen")
    before = seen["state"] if seen and seen["hwnd"] == hwnd else _observe(ctx, hwnd, win)
    before_windows = set(DESKTOP.windows_of(DESKTOP.pid(hwnd)))
    typed, rungs, stopped, focus = 0, [], "", None
    with _keyboard_in_field(ctx, hwnd, win, _no_real(win) and not keyed) as (_, field):
        if _no_real(win):
            # Real keys cannot reach this window (cuse's own desktop, a background-only manifest):
            # characters posted as WM_CHAR and Tab and Enter as posted keys, all to the focused
            # control that was checked, never to whatever lies at the window's centre.
            def read():
                return _focused_posted(win, hwnd, field) if field else _focused_posted(win, hwnd)
            f = read()
            if not f.get("hwnd"):
                return _refuse("Nothing was typed: the control with the keyboard focus in this window cannot be "
                               "told, so posted characters would have no checked place to go. app_fill a field "
                               "instead.")
            if f.get("outside"):
                return _refuse("Nothing was typed: the keyboard focus is in a window that is not this one.")
            if not f.get("described") and keyed:
                return _refuse(NO_FOCUS)
            if (why := _focus_refusal(f)):
                return _refuse(f"Nothing was typed: {why}.")
            if short and (f.get("grid") or _in_sheet_posted(f["hwnd"])):
                return _refuse(SHORT_ROW.format(line=quote(short, 40)))
            for p in parts:
                if p in "\t\n":
                    try:
                        sent = _send_posted(win, f["hwnd"], key="tab" if p == "\t" else "enter")
                    except control_act.Stopped as e:
                        stopped = str(e)
                        break
                    typed += 1
                    if sent != "posted":
                        stopped = NOT_SURE
                        break
                    f = _after_key(read, f)
                    if (why := _posted_stop(f)):
                        stopped = why
                        break
                    continue
                if typed:
                    # Third review, S3: the focus read just before the characters, checked again
                    # when it is another control than the one checked after the key.
                    now = read()
                    if now.get("id") != f.get("id"):
                        if (why := _posted_stop(now)):
                            stopped = why
                            break
                        f = now
                try:
                    sent = _send_posted(win, f["hwnd"], text=p)
                except control_act.Stopped as e:
                    stopped = str(e)
                    break
                typed += 1
                if sent != "posted":
                    stopped = NOT_SURE
                    break
            rungs.append("posted")
        else:
            with win._borrowed():
                if not _bring_front(hwnd):
                    return _refuse("Nothing was typed: " + (
                        primitives.admin_in_front_note() or "the window could not be brought in front, and the keys "
                        "would go to the window that is") + ".")
                front = DESKTOP.foreground()
                primitives.wait_for_focus()         # else the checks below are made on the desktop
                if why := app_press.changed_in_front(ctx, hwnd, app_press.combos_of(text)):
                    return ToolResult(why, ok=False, changed=False)
                f = _focused()
                if not f and keyed:
                    return _refuse(NO_FOCUS)
                if (why := _focus_refusal(f)):
                    return _refuse(f"Nothing was typed: {why}.")
                if short and (f.get("grid") or _in_sheet_focus()):
                    return _refuse(SHORT_ROW.format(line=quote(short, 40)))
                for p in parts:
                    if DESKTOP.foreground() != front:
                        # Another window came in front: the person's, or a dialog the last Enter opened.
                        stopped = "the window in front changed"
                        break
                    try:
                        if p in "\t\n":
                            key = "tab" if p == "\t" else "enter"
                            if not win.real_key([key]):
                                _press_key(key)
                    except control_act.Stopped as e:
                        stopped = str(e)
                        break
                    if p in "\t\n":
                        typed += 1
                        f = _after_key(_focused, f)
                        if not f:
                            stopped = "where the keyboard went could not be read"
                            break
                        if (why := _focus_refusal(f)):
                            stopped = why
                            break
                        continue
                    if typed:
                        # Third review, S3: read again just before the characters; another control
                        # than the one checked is checked too.
                        now = _focused()
                        if now.get("id") != f.get("id"):
                            if not now:
                                stopped = "where the keyboard went could not be read"
                                break
                            if (why := _focus_refusal(now)):
                                stopped = why
                                break
                            f = now
                    try:
                        if not win.real_text(p):
                            _type_chars(p)
                    except control_act.Stopped as e:
                        stopped = str(e)
                        break
                    typed += 1
                # Read while the window is still in front: the person's window comes back after.
                focus = _focused()
            rungs.append("real")
    state = _settle(ctx, hwnd, win, before.get("fingerprint"), before_windows=before_windows)
    lost, end = [], time.monotonic() + LOST_WAIT
    while len(parts) == 1 and not stopped and (lost := _lost_in(before, state, text)) and time.monotonic() < end:
        _sleep(0.05)                    # the app may still be taking characters in
        state = _observe(ctx, hwnd, win)
    cells = sum(1 for p in parts if p in "\t\n") + 1
    did = f"typed {len(text)} characters" + (f" ({cells} parts apart by Tab or Enter)" if cells > 1 else "")
    extra = []
    if stopped:
        extra.append(f"It stopped after {typed} of {len(parts)} parts: {stopped}. Nothing after that was typed.")
    if lost:
        extra.append(_lost_said(lost))
    if focus is None and DESKTOP.exists(hwnd) and not _no_real(win):
        focus = _focused() if _in_front(hwnd) else {}
    if (f := focus) and not _focus_refusal(f):
        where = " ".join(x for x in (f.get("role"), quote(f["name"], 40) if f.get("name") else "") if x)
        held = f" holding {quote(f['value'], 120)}" if f.get("value") else ""
        extra.append(f"The keyboard is now in {where or 'the window'}{held}.")
    result = _report(ctx, hwnd, win, before, before_windows, state, did, [x for x in rungs if x != "real"], extra)
    if stopped or lost:
        result.ok = False
    return result


def _press_combo(win, hwnd: int, combo: list[str], field: int = 0, real=None) -> str:
    """One key or shortcut, in the background where it can go: a single key posted to the
    control with the keyboard focus, a character as WM_CHAR, a shortcut as the control the app
    says it is the shortcut of. Else the real keyboard, borrowed. `field`: the window of the
    field the keyboard was just put in, where keys and characters go then. `real`: what presses the real
    keyboard (_real_key). Returns the rung."""
    stop.refuse()
    real = real or _real_key
    if len(combo) > 1:
        el = win._shortcut_of("+".join(combo))
        if el is not None:
            role = native.ROLES.get(el.ControlTypeName, ("click", "button"))[1]
            done = win._press_by_control(el, role)
            if done and not done[0] and win.control_why in control_act.STOPPED:
                raise control_act.Stopped(done[1].get("why") or win.control_why)
            ok, detail = done or win._click(el, role)
            if ok:
                return detail.get("rung") or "pattern"
        real(win, combo)
        return "real"
    key = combo[0]
    if len(key) == 1:               # a character as WM_CHAR: taken where posted keys are not
        if field:
            return _send_posted(win, field, text=key)
        return "posted" if win.post_chars(key) else "none"
    if (DESKTOP.root_owner(hwnd) or hwnd) in win._no_posts:
        real(win, combo)
        return "real"
    return _send_posted(win, field or win._focus(hwnd) or hwnd, key=key)


def app_scroll(args: dict, ctx: Context) -> ToolResult:
    hwnd, win, r = _here(ctx)
    if r:
        return r
    way = args.get("direction")
    if way not in ("up", "down"):
        return _refuse("direction must be up or down")
    seen = _st(ctx).get("app_seen")
    before = seen["state"] if seen and seen["hwnd"] == hwnd else _observe(ctx, hwnd, win)
    panels = [p["id"] for p in before.get("scrollables") or ()]
    panel = str(args.get("id") or "0").strip()
    if panel == "0":
        if not panels:
            return ToolResult("Nothing in this window scrolls: every control is read whether it is on "
                              "screen or not (those off it are marked).", changed=False,
                              signature=before.get("fingerprint"))
        panel = panels[0]
    if panel not in win._scrolls:
        return _refuse(f"there is no panel {panel} in the last read: app_read lists them as PANEL [s1]")
    rung = "real" if isinstance(win._scrolls[panel][0], tuple) else "pattern"
    before_windows = set(DESKTOP.windows_of(DESKTOP.pid(hwnd)))
    if not win.scroll_in(panel, way):
        return ToolResult(f"panel {panel} did not move: it is at its end that way.", changed=False,
                          signature=before.get("fingerprint"))
    state = _settle(ctx, hwnd, win, before.get("fingerprint"), before_windows=before_windows)
    return _report(ctx, hwnd, win, before, before_windows, state, f"scrolled panel {panel} {way}", [rung],
                   scrolled=True)


def app_click_at(args: dict, ctx: Context) -> ToolResult:
    hwnd, win, r = _here(ctx)
    if r:
        return r
    if (ctx.state.get("screen") or {}).get("by_sight", {}).get(hwnd):
        # A window worked by sight (docs/designs/bridge.md, 1): a click at bare coordinates skips
        # the check of what is under the pointer and the look after it.
        return _refuse("this window is worked by sight: click with screen_click (a mark number from "
                       "screen_find, words, or an exact point \"@x,y\" of its last look), which checks the "
                       "window first and looks again after")
    try:
        x, y = int(args.get("x")), int(args.get("y"))
    except (TypeError, ValueError):
        return _refuse("x and y must be whole numbers of pixels from the window's top left corner")
    box = DESKTOP.rect(hwnd)
    if box is None:
        return _refuse("the window is minimised or too small to click in: app_read it first")
    left, top, right, bottom = box
    if not (0 <= x < right - left and 0 <= y < bottom - top):
        return _refuse(f"({x}, {y}) is outside the window, which is {right - left} by {bottom - top}")
    sx, sy = left + x, top + y
    if (was := judged.take("app_click_at", args, ctx)) is not None and (why := judged.changed(was, point_facts(args, ctx))):
        return ToolResult(why, ok=False, changed=False)
    seen = _st(ctx).get("app_seen")
    before = seen["state"] if seen and seen["hwnd"] == hwnd else _observe(ctx, hwnd, win)
    before_windows = set(DESKTOP.windows_of(DESKTOP.pid(hwnd)))
    pixels = DESKTOP.pixels(hwnd)

    def drew(state) -> bool:
        """Does the window look different, where its controls do not tell already? One picture may be half drawn
        (issue 79): a difference is looked at twice."""
        if pixels is None or state is not None and state["fingerprint"] != before.get("fingerprint"):
            return False
        return all(DESKTOP.pixels(hwnd) != pixels for _ in range(2))
    ok, detail = win._post_click_at(sx, sy)
    if not ok:
        return _refuse(f"the point is covered by {quote(detail.get('by') or 'another window', 60)}")
    rungs = ["posted"]
    state = _settle(ctx, hwnd, win, before.get("fingerprint"), before_windows=before_windows)
    drawn = drew(state)
    if state is not None and not drawn and state["fingerprint"] == before.get("fingerprint") \
            and not _new_windows(ctx, hwnd, DESKTOP.pid(hwnd), before_windows):
        ok, detail = win._real_click_at(sx, sy)
        if not ok:
            why = detail.get("why") or "covered"
            if why == "covered":
                why = primitives.admin_in_front_note() or f"covered by {quote(detail.get('by') or 'another window', 60)}"
            return _refuse(f"the window message did nothing, and a real click is not possible there: {why}")
        rungs.append("real")
        state = _settle(ctx, hwnd, win, before.get("fingerprint"), before_windows=before_windows)
        drawn = drew(state)
    return _report(ctx, hwnd, win, before, before_windows, state, f"clicked at ({x}, {y})", rungs,
                   drawn_changed=drawn)


def app_close(args: dict, ctx: Context) -> ToolResult:
    hwnd, r = _window_arg(ctx, args.get("window", 0))
    if r:
        return r
    title = DESKTOP.title(hwnd)
    from ..policy import mode as rule
    if not _ours(ctx, hwnd) and rule("foreign_tabs", ctx.config) != "allow":     # free-mode.md
        return _refuse(f"{quote(title, 80)} is not a window this run opened: only the person closes it.")
    if (r := _guard(ctx, hwnd)):
        return r
    pid = DESKTOP.pid(hwnd)
    before_windows = set(DESKTOP.windows_of(pid))
    end = time.monotonic() + _lim("apps.close_wait", CLOSE_WAIT)
    from . import own_desktop
    sent = own_desktop.on(control_act.close, hwnd) if _windows_by_control(ctx) else None
    if sent is None or sent.by_cuse:
        stop.refuse()
        DESKTOP.post_close(hwnd)
    elif sent.detail.get("why"):
        return _refuse(f"{quote(title, 80)} was not closed: {sent.detail['why']}")
    elif sent.detail.get("blocked_by"):
        end = 0.0                   # it asks something: control has seen the question already
    while DESKTOP.exists(hwnd) and time.monotonic() < end:
        _sleep(0.1)
    if not DESKTOP.exists(hwnd):
        s = _st(ctx)
        if hwnd in s["app_windows"]:
            s["app_windows"].remove(hwnd)
        s["app_surfaces"].pop(hwnd, None)
        back = _current(ctx)
        return ToolResult(f"Closed {quote(title, 80)}." + (f" The window worked in is now "
                                                         f"{quote(DESKTOP.title(back), 80)}." if back else ""),
                          changed=True)
    # Still there: it asks first (save changes?). That question is the run's to answer.
    win = _surface(ctx, hwnd)
    seen = _st(ctx).get("app_seen")
    before = seen["state"] if seen and seen["hwnd"] == hwnd else {}
    state = _settle(ctx, hwnd, win, before.get("fingerprint"), before_windows=before_windows)
    return _report(ctx, hwnd, win, before, before_windows, state, f"asked {quote(title, 80)} to close", [],
                   ["It is still open: it asks something first. Answer it, then app_close again."])


PLACES = ("minimize", "maximize", "restore", "move", "resize")


def app_window(args: dict, ctx: Context) -> ToolResult:
    """Minimise, maximise, restore, move or resize a window (free-mode.md, step 4). Closing stays
    app_close's; this changes only where and how big a window is."""
    action = str(args.get("action") or "")
    if action not in PLACES:
        return _refuse(f"action must be one of {', '.join(PLACES)}.")
    hwnd, r = _window_arg(ctx, args.get("window", 0))
    if r:
        return r
    if (r := _guard(ctx, hwnd)):
        return r
    nums = {}
    need = {"move": ("x", "y"), "resize": ("width", "height")}.get(action, ())
    for k in need:
        try:
            nums[k] = int(args[k])
        except (KeyError, TypeError, ValueError):
            return _refuse(f"{action} needs {' and '.join(need)} as whole numbers of screen pixels.")
    if action == "resize" and (nums["width"] < 100 or nums["height"] < 60):
        return _refuse("width must be at least 100 and height at least 60 pixels.")
    title = quote(DESKTOP.title(hwnd), 80)
    before = DESKTOP.rect(hwnd)
    from . import own_desktop
    sent = own_desktop.on(control_act.place, hwnd, action, **nums) if _windows_by_control(ctx) else None
    if sent is not None and sent.detail.get("why"):
        return _refuse(f"{title} was not changed: {sent.detail['why']}")
    if sent is None or sent.by_cuse:
        stop.refuse()
    # Where control is not sure, the look below says what became of it.
    ok = DESKTOP.place(hwnd, action, **nums) if sent is None or sent.by_cuse else True
    end = time.monotonic() + 1.0
    while time.monotonic() < end:          # the window takes a moment to get there
        now = DESKTOP.rect(hwnd)
        if (DESKTOP.placement(hwnd) == {"minimize": "minimized", "maximize": "maximized"}.get(action, "normal")
                and (action not in ("move", "resize") or now != before)):
            break
        _sleep(0.05)
    state, box = DESKTOP.placement(hwnd), DESKTOP.rect(hwnd)
    where = f" at {box[0]},{box[1]}, {box[2] - box[0]} x {box[3] - box[1]}" if box else ""
    if not ok or (action in ("move", "resize") and box == before):
        return ToolResult(f"{title} did not {action}: it may not allow it (a fixed-size dialog, or a window "
                          f"run as administrator). It is {state}{where}.", ok=False, changed=False)
    return ToolResult(f"{title} is {state} now{where}.", changed=True)


def close(ctx: Context) -> None:
    """End of a run: ask each window this run opened, and still has, to close (WM_CLOSE by its
    handle, newest first). Never a process, never a window found by its name."""
    s = ctx.state
    for hwnd in reversed(list(s.get("app_windows") or ())):
        with contextlib.suppress(Exception):
            if DESKTOP.exists(hwnd) and DESKTOP.pid(hwnd) == (s.get("app_owner") or {}).get(hwnd):
                DESKTOP.post_close(hwnd)
    for key in ("app_windows", "app_owner", "app_parent", "app_surfaces", "app_ids", "app_list",
                "app_seen", "app_current"):
        s.pop(key, None)


# ------------------------------------------------------------------ the facts

def _facts_here(ctx: Context) -> tuple[str, str]:
    hwnd = _st(ctx).get("app_current") or 0
    if not hwnd or not DESKTOP.exists(hwnd):
        return "", ""
    return DESKTOP.app_of(hwnd), clean(DESKTOP.title(hwnd))[:120]


def app_survey(args: dict, ctx: Context) -> ToolResult:
    """Menus and shortcuts of an app window, read once and kept for the run: prefer a shortcut
    or a menu path over hunting for a control."""
    hwnd, r = _window_arg(ctx, args.get("window", 0))
    if r:
        return r
    if (r := _guard(ctx, hwnd)):
        return r
    kept = _st(ctx).setdefault("app_surveys", {})
    if hwnd not in kept:
        try:
            kept[hwnd] = DESKTOP.survey(hwnd, reads="control") if _reads(ctx) == "control" else DESKTOP.survey(hwnd)
        except stop.ControlStopped:
            raise
        except Exception as e:  # noqa: BLE001
            return _refuse(f"the window's menus could not be read: {type(e).__name__}: {e}")
    s = kept[hwnd]
    lines = [f'MENUS of "{DESKTOP.title(hwnd)}"']
    for m in s["menus"]:
        items = ", ".join(i["name"] + (f" ({i['key']})" if i["key"] else "") for i in m["items"]) or "(not read)"
        lines.append(f"- {m['name']}" + (f" [{m['key']}]" if m["key"] else "") + f": {items}")
    if s["shortcuts"]:
        lines.append("SHORTCUTS: " + ", ".join(f"{n} = {k}" for n, k in s["shortcuts"][:30]))
    if len(lines) == 1:
        lines.append("(no menu bar or shortcuts this app reports; use app_read)")
    lines.append("Press a shortcut with app_key; a menu item by clicking it after opening its menu.")
    _touch(ctx, hwnd)
    return ToolResult("\n".join(lines), data={"hwnd": hwnd})


FILE_FIELD = re.compile(r"file\s*name|^name$|^path$", re.I)
FILE_BUTTON = re.compile(r"^(save|open|ok|upload|select|choose)$", re.I)
# A panel's way to the full file dialog (a save panel that takes a name only).
FULL_DIALOG = re.compile(r"^(more (save )?options|browse)\b", re.I)


DIALOG_CLOSES = 0.5     # seconds a pressed file dialog is given to close before it is read again


def app_file_dialog(args: dict, ctx: Context) -> ToolResult:
    """A Save, Open or upload dialog: the whole path typed into its file-name field and the
    dialog's own button pressed (bridge.md 5): never clicked through folders."""
    path = str(args.get("path") or "").strip()
    if not path:
        return _refuse("give the full path of the file")
    hwnd = _current(ctx)
    if not hwnd:
        return _refuse("no app window has been used: open the dialog first")
    if (r := _guard(ctx, hwnd)):
        return r
    win = _surface(ctx, hwnd)
    state = _observe(ctx, hwnd, win)
    controls = _st(ctx)["app_seen"]["controls"]
    field = next((c for c in controls.values() if c["kind"] == "fill" and FILE_FIELD.search(c.get("label") or "")), None)
    if field is None:
        return _refuse("the window in front has no file-name field; is the file dialog open? app_read it")
    if (done := _dialog_at_once(ctx, hwnd, win, state, field, path)) is not None:
        return done
    filled = app_fill({"id": field["sid"], "text": path}, ctx)
    if not filled.ok:
        return filled
    button = _file_button(_st(ctx)["app_seen"]["controls"])
    if button is None:
        r = app_key({"keys": "enter"}, ctx)
        if r.ok and r.changed is False and win is not None:
            _observe(ctx, hwnd, win)
            now = _st(ctx)["app_seen"]["controls"]
            # A save panel drawn inside the window takes a name only, its folder chosen apart: a
            # whole path leaves its Save off and Enter does nothing (11 Dec, 3 runs of 4). Its
            # "More options" or "Browse" opens the full dialog, which takes the path.
            full = next((c for c in now.values() if c["kind"] == "click" and not c.get("covered_by")
                         and FULL_DIALOG.search(clean(c.get("label") or ""))), None)
            if full is not None and not args.get("_again"):
                if _open_full_dialog(ctx, full):
                    again = app_file_dialog({"path": path, "_again": True}, ctx)
                    return ToolResult(f"the save panel took no path, so its {full.get('label')} opened the full "
                                      f"dialog.\n{again.text}", ok=again.ok, changed=again.changed,
                                      data=again.data)
            # Else it kept the text set by a message but did not take it as typed: typed for real.
            again = next((c for c in now.values() if c["kind"] == "fill"
                          and FILE_FIELD.search(c.get("label") or "")), None)
            el = None
            with contextlib.suppress(Exception):
                el, read_as = win._element(again) if again else (None, None)
            if el is not None and not isinstance(el, dict):
                _type_real(win, el, path)
                r = app_key({"keys": "enter"}, ctx)
                return ToolResult(f"typed {path} into the file name with the keyboard and pressed Enter (the "
                                  f"field ignored the first way).\n{r.text}", ok=r.ok, changed=r.changed)
        return ToolResult(f"typed {path} into the file name and pressed Enter.\n{r.text}", ok=r.ok, changed=r.changed)
    clicked = app_click({"id": button["sid"]}, ctx)
    return ToolResult(f"typed {path} into the file name and pressed {button.get('label')}.\n{clicked.text}",
                      ok=clicked.ok, changed=clicked.changed, data=clicked.data)


def _file_button(controls: dict) -> dict | None:
    """The dialog's own Save or Open. Never a button behind it: a save panel drawn inside the window covers the window's
    own toolbar Save, and its own Save may have no name (11 Dec); then Enter in the name field."""
    return next((c for c in controls.values() if c["kind"] == "click" and not c.get("covered_by")
                 and FILE_BUTTON.search((c.get("label") or "").replace("&", "").strip())), None)


def _dialog_at_once(ctx: Context, hwnd: int, win, state: dict, field: dict, path: str) -> ToolResult | None:
    """Windows' own file dialog with [desktop] acts = "control": its field filled and its button pressed from one read,
    without the settled read app_fill takes between them. control asks the app again what each of the two is right
    before it acts. None: nothing was pressed, and it goes step by step."""
    button = _file_button(_st(ctx)["app_seen"]["controls"])
    if button is None or not _by_control(win) or _window_class(hwnd) != "#32770" or _secret(field):
        return None
    _st(ctx)["file_named"] = (hwnd, path)
    if not _fill_field(win, field, path)[0]:
        return None
    # A dialog puts its own default over the name a moment after it opens (native Window._fill): Save would write that file.
    try:
        el, _ = win._element(field)
        if not _same(_read_field(el), path):
            return None
    except Exception:
        return None
    if (r := _guard(ctx, hwnd)):
        return r
    field["value"] = path                       # the name just typed is not what the press changed
    state["fingerprint"] = native.fingerprint(state)
    before = set(DESKTOP.windows_of(DESKTOP.pid(hwnd)))

    def press(c):
        done = win.act(c)
        if done[0]:         # it closes, or asks something: seen without reading a dialog that is going away
            _until(lambda: not DESKTOP.exists(hwnd) or _new_windows(ctx, hwnd, DESKTOP.pid(hwnd), before), DIALOG_CLOSES)
        return done
    r = _act(ctx, hwnd, win, button, press, f"clicked {_name(button)}", click=True)
    still = "" if not r.ok or (r.data or {}).get("surprise") else \
        "\nThe dialog is still open: it did not take the path, or shows a folder now. app_read 0 shows it."
    return ToolResult(f"typed {path} into the file name and pressed {button.get('label')}.\n{r.text}{still}",
                      ok=r.ok, changed=r.changed, signature=r.signature, data=r.data)


def _open_full_dialog(ctx: Context, first: dict) -> bool:
    """Click `first` ("More options"), then at most one more such button ("Browse": a panel can
    lead to a page that leads to the dialog), each time waiting up to 3 s for a window in use
    with a file-name field. True when one is there."""
    target = first
    for _ in range(2):
        if not app_click({"id": target["sid"]}, ctx).ok:
            return False
        deadline, nxt = time.monotonic() + 3, None
        while True:
            hwnd = _current(ctx)
            _observe(ctx, hwnd, _surface(ctx, hwnd))
            now = _st(ctx)["app_seen"]["controls"]
            if any(c["kind"] == "fill" and FILE_FIELD.search(c.get("label") or "") for c in now.values()):
                return True
            nxt = next((c for c in now.values() if c["kind"] == "click" and not c.get("covered_by")
                        and c["sid"] != target["sid"] and FULL_DIALOG.search(clean(c.get("label") or ""))), None)
            if nxt is not None or time.monotonic() > deadline:
                break
            _sleep(0.3)
        if nxt is None:
            return False
        target = nxt
    return False


def dialog_facts(args: dict, ctx: Context) -> dict:
    """A path given to a file dialog is judged as a write there (a save can replace a file)."""
    p = Path(str(args.get("path") or "")).expanduser()
    if not p.is_absolute():
        p = Path(ctx.workdir) / p
    return {"path": str(platform_paths.away(p) or p), "exists": platform_paths.exists(p)}


def control_facts(args: dict, ctx: Context) -> dict:
    """What the gate needs about the control a call acts on, from the last read."""
    app, title = _facts_here(ctx)
    seen = _st(ctx).get("app_seen") or {}
    c = None
    sid = args.get("id")
    if sid in (None, "") and args.get("label"):
        # The same resolution, kept per read, that _control acts on: the gate judges the control
        # that will be pressed. None (unsure) leaves the facts empty and _control refuses.
        sid = _resolve_label(ctx, args.get("label"))
    with contextlib.suppress(TypeError, ValueError):
        c = (seen.get("controls") or {}).get(int(sid))
    if c is None:
        return {"app": app, "role": "", "label": "", "secret": False, "title": title}
    out = {"app": app, "role": c.get("role", ""), "label": clean(c.get("label") or ""),
           "secret": _secret(c), "title": title}
    if "checked" in c and c["kind"] != "fill":
        out["checked"] = bool(c["checked"])     # so a click is judged as turning it on or off
    return out


def _plain_facts(label_of):
    def facts(args: dict, ctx: Context) -> dict:
        app, title = _facts_here(ctx)
        return {"app": app, "role": "", "label": label_of(args), "secret": False, "title": title}
    return facts


ES_MULTILINE = 0x4


def _focus_kind(fh: int) -> dict:
    """A light description of window `fh`'s control for the gate: its role, whether it or a
    parent up to three levels is a grid, whether it sits in a dialog, whether it is a multi-line
    Win32 edit. No text is read (a large document would make every call slow)."""
    import uiautomation as auto
    el = auto.ControlFromHandle(fh)
    if el is None:
        return {}
    role = el.ControlTypeName.removesuffix("Control").lower()
    grid, in_dialog, up = role in GRID_ROLES, False, el
    for depth in range(6):
        try:
            up = up.GetParentControl()
        except Exception:
            break
        if up is None:
            break
        if depth < 3 and up.ControlTypeName.removesuffix("Control").lower() in GRID_ROLES:
            grid = True
        if (up.ClassName or "") == "#32770":
            in_dialog = True
            break
    cls = _window_class(fh)
    multi = bool(re.match(r"^(?:edit|richedit)", cls, re.I)) and \
        bool(ctypes.windll.user32.GetWindowLongW(fh, -16) & ES_MULTILINE)
    return {"role": role, "grid": grid, "multiline": multi, "in_dialog": in_dialog or cls == "#32770",
            "cls": cls}


def _focused_element(hwnd: int):
    """The UI Automation element that has the keyboard in window `hwnd`, or None. In front, Windows is asked for it; behind
    another window (or on cuse's own desktop) the window's own GUI thread is."""
    import uiautomation as auto
    if _in_front(hwnd):
        return auto.GetFocusedControl()
    fh = _focus_handle(hwnd)
    if not fh or not _belongs(fh, hwnd):
        return None
    return _inner_focus_element(fh) or auto.ControlFromHandle(fh)


def point_facts(args: dict, ctx: Context) -> dict:
    """app_click_at is judged as app_click on the control under the point (`press`, issue 134)."""
    out = _plain_facts(lambda a: f"point ({a.get('x')}, {a.get('y')})")(args, ctx)
    out.update(app_press.told(out["app"], out["title"], lambda: app_press.at_point(ctx, args.get("x"), args.get("y"))))
    return out


def _typing_facts(label_of, combos_of):
    """app_type and app_key: as _plain_facts, and the control with the keyboard focus in the
    window last used (gate: text typed into a one-line box is judged as a command it may run,
    app-type.md N5). The window's own focus, asked of its GUI thread; {} when it cannot be told
    or lies outside the window (judged then). `press`: the control that Enter or Space in
    `combos_of(args)` presses, as app_click's facts have it (app_press)."""
    def facts(args: dict, ctx: Context) -> dict:
        app, title = _facts_here(ctx)
        out = {"app": app, "role": "", "label": label_of(args), "secret": False, "title": title, "focus": {}}
        hwnd = _st(ctx).get("app_current") or 0
        with contextlib.suppress(Exception):
            out["focus"] = _focus_now(ctx, hwnd)
        out.update(app_press.told(app, title, lambda: app_press.by_keys(ctx, hwnd, combos_of(args), out["focus"], app, title)))
        return out
    return facts


def _focus_now(ctx: Context, hwnd: int) -> dict:
    """focus_of, or the field just filled: the tools move the focus there first."""
    filled = _st(ctx).get("just_filled")
    if filled and filled[0] == hwnd:
        return {"role": filled[1].get("role", ""), "grid": False, "multiline": False, "in_dialog": False}
    return focus_of(hwnd)


def focus_of(hwnd: int) -> dict:
    """The gate's light description (_focus_kind) of the control with the keyboard focus in
    window `hwnd`, asked of its GUI thread; {} when it cannot be told or lies outside the window.
    screen_type and screen_key use it too (open items, 5)."""
    try:
        fh = _focus_handle(hwnd) if hwnd else 0
        if not fh or not _belongs(fh, hwnd):
            return {}
        return _focus_kind(fh)
    except Exception:
        return {}


type_facts = _typing_facts(lambda a: f"text {str(a.get('text', ''))[:80]}", lambda a: app_press.combos_of(str(a.get("text") or "")))
key_facts = _typing_facts(lambda a: f"keys {a.get('keys', '')}", lambda a: _keys(str(a.get("keys") or "")))


def open_facts(args: dict, ctx: Context) -> dict:
    """app_open: the app and what is started (a file's path, an executable, an app id); an app
    on policy.toml's risky list is a `system` call, asked first."""
    spec, _ = _resolve(str(args.get("target") or ""), look=False)
    name = spec["name"] if spec else str(args.get("target") or "")
    out = {"app": name, "path": spec["path"] if spec else ""}
    if spec and surface.ask_before_opening(name):
        out.update(kind="system", why=f"it opens {name}, one of the apps policy.toml opens only with "
                                       "the person's yes")
    return out


def close_facts(args: dict, ctx: Context) -> dict:
    app, title = "", ""
    with contextlib.suppress(Exception):
        hwnd, r = _window_arg(ctx, args.get("window", 0))
        if not r:
            app, title = DESKTOP.app_of(hwnd), clean(DESKTOP.title(hwnd))[:120]
    return {"app": app, "role": "window", "label": title, "secret": False, "title": title}


# ------------------------------------------------------------------ registration

def _safe(name: str, run):
    """Any failure of the layer becomes one line the model can act on, never a traceback."""
    def wrapped(args: dict, ctx: Context) -> ToolResult:
        try:
            result = run(args, ctx)
            result.text = render.tidy(result.text)
            return result
        except PageChanged as e:
            return ToolResult(f"{name}: the window changed while it was read ({clean(str(e))[:150]}). "
                              "Call app_read and try again.", ok=False)
        except Exception as e:
            if isinstance(e, stop.ControlStopped):
                raise                   # unless_stopped says it
            if type(e).__name__ == "ScreenLocked":
                return _refuse("The screen locked: nothing was sent. Call ask_user.")
            cause = (str(e).strip().splitlines() or [""])[0][:200]
            return ToolResult(f"{name} failed: {type(e).__name__}: {clean(cause)}", ok=False,
                              uncertain=name not in {"app_read", "app_list", "app_survey"})
    return wrapped


ID = {"type": "integer", "description": "a control's id from the last app_read"}
LABEL = {"type": "string", "description": "instead of id: the control's label as the window shows it "
                                         "(\"Save\", \"Equals\"); usable in a do_steps list before any read"}
WINDOW = {"type": "integer", "description": "a window's number from app_list, or 0 for the window last used"}

TOOLS = [
    ("app_survey", "An app window's menus with their items and the shortcuts they show, read once and kept: "
     "prefer a shortcut (app_key) or a menu path over hunting for a control.",
     {"window": WINDOW}, app_survey, "read", None),
    ("app_file_dialog", "In an open Save, Open or upload dialog: type the full path into its file name and "
     "press its Save/Open button. Never click through folders.",
     {"path": {"type": "string", "description": "the full path of the file"}}, app_file_dialog, "write", dialog_facts),
    ("app_list", "List the open app windows with numbers for app_read; marks the ones this run opened.",
     {}, app_list, "read", None),
    ("app_open", "Start an app by its name (as the Start menu shows it), an .exe, or open a file or folder "
     "with its default app. Returns the new window's read.",
     {"target": {"type": "string"}}, app_open, "act", open_facts),
    ("app_read", "Read an app window without touching it: 'controls' lists usable controls with ids, "
     "'text' gives its text and what its fields hold, 'both' both. 'look' lists the controls AND shows a "
     "picture of the window with each control's id drawn on it, in one call: use it when the control "
     "list is thin or does not say where things are (a window mixing controls with drawn content, an "
     "unlabelled toolbar); click by the number with app_click. Without a picture to show you, it gives "
     "each mark's on-screen text instead. since=<READ number> lists only the "
     "controls added, changed or removed since that read; full=true lists up to 5000 controls.",
     {"window": WINDOW, "mode": {"type": "string", "enum": ["controls", "text", "both", "look"]},
      "since": {"type": "integer", "description": "a READ number from an earlier app_read, or 0"},
      "full": {"type": "boolean", "description": "list every control, up to 5000"}},
     app_read, "read", None, ("since", "full")),
    ("app_click", "Click a control (button, menu item, tab, list item, checkbox) of the window last used, "
     "by its id, or by its label when you have not read the window (a do_steps list written up front).",
     {"id": ID, "label": LABEL}, app_click, "act", control_facts, ("id", "label")),
    ("app_fill", "Replace what a text field of the window last used holds with `text`. Reports what the "
     "field holds afterwards. The field by id, or by label.",
     {"id": ID, "label": LABEL, "text": {"type": "string"}}, app_fill, "act", control_facts, ("id", "label")),
    ("app_select", "Choose an option of a dropdown ('select' control) by its label. The dropdown by id, or "
     "by label.", {"id": ID, "label": LABEL, "option": {"type": "string"}}, app_select, "act", control_facts,
     ("id", "label")),
    ("app_key", "Press keys in the window last used, e.g. 'Enter', 'Escape', 'Down Down Enter', 'ctrl+s', "
     "or single characters. Goes to what has the keyboard focus there. When a window takes typed "
     "input, one app_key with the characters apart by spaces ('4 2 + 7 Enter') is faster than "
     "clicking its buttons one by one.",
     {"keys": {"type": "string"}}, app_key, "act", key_facts),
    ("app_type", "Type text where the keyboard is in the window last used: a document's page, a cell, the "
     "field just clicked or filled. A tab in the text presses Tab and a line break presses Enter, so "
     "'Item\\tCost\\nRent\\t1200' fills two rows of two cells in a grid, or two lines in a document, in "
     "one call. In a grid, Enter after Tabs goes back to the column the row started in: to reach "
     "another column on the next row, start that row with Tabs ('\\t=SUM(B1:B3)'). Click the place to "
     "start first. Stops at a password field or a terminal. Not for one field's whole value (app_fill) or for "
     "shortcuts (app_key).",
     {"text": {"type": "string"},
      "as_is": {"type": "boolean", "description": "type a line with fewer cells than the lines above it as it "
                                                  "is (it lands in the first column)"}},
     app_type, "act", type_facts, ("as_is",)),
    ("app_scroll", "Scroll a panel of the window last used up or down: id is a PANEL id from app_read "
     "(like s1), or 0 for its first panel.",
     {"direction": {"type": "string", "enum": ["up", "down"]},
      "id": {"type": "string", "description": "a PANEL id like s1, or 0"}},
     app_scroll, "act", _plain_facts(lambda a: f"scroll {a.get('direction', '')}")),
    ("app_click_at", "Click a point of the window last used, in pixels from its top left corner: only for "
     "drawn surfaces UI Automation does not list, after `look` named the point.",
     {"x": {"type": "integer"}, "y": {"type": "integer"}}, app_click_at, "act",
     point_facts),
    ("app_close", "Close a window this run opened (its number from app_list, or 0 for the window last "
     "used). Never closes the person's own windows.", {"window": WINDOW}, app_close, "act", close_facts),
    ("app_window", "Minimise, maximise or restore a window, or move it (x, y: its top left corner in screen "
     "pixels) or resize it (width, height). window is its number from app_list, or 0 for the window last used.",
     {"window": WINDOW, "action": {"type": "string", "enum": list(PLACES)},
      "x": {"type": "integer"}, "y": {"type": "integer"},
      "width": {"type": "integer"}, "height": {"type": "integer"}},
     app_window, "act", close_facts, ("x", "y", "width", "height")),
]

for _name_, _desc, _props, _run, _effect, _facts, *_opt in TOOLS:
    register(Tool(name=_name_, description=_desc, parameters=params(_props, *_opt), run=unless_stopped(_safe(_name_, _run)),
                  toolset="app", effect=_effect, available=available, facts=facts_unless_stopped(_facts)))

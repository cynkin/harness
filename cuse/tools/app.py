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
import ctypes
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from .. import limits
from ..types import Context, Tool, ToolResult
from . import app_elevated
from . import app_render as render
from .browser_render import clean, quote
from .registry import params, register

if sys.platform == "win32":
    from ctypes import wintypes

    from agent import config as agent_config
    from agent import effects, primitives, surface
    from agent.native import own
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
        return self.user32.GetForegroundWindow() or 0

    def post_close(self, hwnd) -> None:
        self.user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)

    def rect(self, hwnd):
        return primitives.window_rect(hwnd)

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
    def start_apps(self) -> dict:
        return surface.start_menu()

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

    def survey(self, hwnd) -> dict:
        """An app's menus and the shortcuts they show (bridge.md 5, "Unknown apps"), read with
        UI Automation only: each top menu is expanded by its pattern, read and collapsed again.
        {"menus": [{"name", "key", "items": [{"name", "key"}]}], "shortcuts": [(name, key)]}."""
        import time as _t
        import uiautomation as auto
        root = auto.ControlFromHandle(hwnd)
        out = {"menus": [], "shortcuts": []}
        bars = [c for c in root.GetChildren() if c.ControlTypeName == "MenuBarControl"]
        for bar in bars[:2]:
            for top in [c for c in bar.GetChildren() if c.ControlTypeName == "MenuItemControl"][:12]:
                menu = {"name": top.Name, "key": top.AccessKey or "", "items": []}

                def take(items):
                    for it in items:
                        if it.ControlTypeName == "MenuItemControl" and it.Name:
                            menu["items"].append({"name": it.Name, "key": it.AcceleratorKey or ""})
                take(top.GetChildren())             # many toolkits list a menu's items unopened
                if not menu["items"]:
                    try:
                        pat = top.GetExpandCollapsePattern()
                    except Exception:  # noqa: BLE001
                        pat = None
                    if pat is not None:
                        try:
                            pat.Expand()
                            _t.sleep(0.3)
                            pid = root.ProcessId
                            popups = [m for m in auto.GetRootControl().GetChildren()      # a menu opened
                                      if m.ControlTypeName in ("MenuControl", "WindowControl")   # as a popup
                                      and m.ProcessId == pid and m.NativeWindowHandle != hwnd]
                            take(top.GetChildren())
                            for m in popups + [c for c in top.GetChildren() if c.ControlTypeName == "MenuControl"]:
                                take(m.GetChildren())
                        except Exception:  # noqa: BLE001
                            pass
                        finally:
                            try:
                                pat.Collapse()
                            except Exception:  # noqa: BLE001
                                pass
                out["menus"].append(menu)
        def walk(c, depth):
            if depth > 6:
                return
            for k in c.GetChildren():
                if k.AcceleratorKey and k.Name and k.ControlTypeName != "MenuItemControl":
                    out["shortcuts"].append((k.Name, k.AcceleratorKey))
                walk(k, depth + 1)
        try:
            walk(root, 0)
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


def use_own_desktop() -> str:
    """[desktop] own = "on": the app tools work on cuse's own desktop for this run. "" or why not."""
    global DESKTOP
    from . import own_desktop
    try:
        DESKTOP, _ = own_desktop.start(Desktop)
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


def _surface(ctx: Context, hwnd: int):
    s = _st(ctx)
    win = s["app_surfaces"].get(hwnd)
    if win is None:
        win = s["app_surfaces"][hwnd] = DESKTOP.window(hwnd)
    manifest = getattr(ctx.config, "manifest", None) or {}
    if manifest.get("input") == "background":
        win.no_real_input = True                # computer-use-next.md 8: no borrowed pointer or keys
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
    _st(ctx)["app_seen"] = {"hwnd": hwnd, "state": state, "controls": controls}
    # Diff reads (computer-use-next.md item 3): each read has a number, and the last few are kept
    # as {sid: line} so app_read(since=n) can say only what was added, changed or removed.
    reads = _st(ctx).setdefault("app_reads", {}).setdefault(hwnd, {"n": 0, "kept": {}})
    reads["n"] += 1
    reads["kept"][reads["n"]] = {sid: render.line(c) for sid, c in controls.items()}
    for old in [n for n in reads["kept"] if n <= reads["n"] - _lim("apps.reads_kept", READS_KEPT)]:
        del reads["kept"][old]
    state["read_id"] = reads["n"]
    return controls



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
                    c["value"] = _read_field(el)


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
    if (r := _guard(ctx, hwnd)):
        return r.text
    win = _surface(ctx, hwnd)
    return _full(ctx, hwnd, _observe(ctx, hwnd, win))


def _settle(ctx: Context, hwnd: int, win, before_sig: str | None) -> dict | None:
    """Read until two reads agree (polled, never a fixed wait); while the window still looks
    as it did before the action, keep reading for at least apps.unchanged_wait. None when the
    window has closed."""
    start, last, state = time.monotonic(), None, None
    while True:
        if not DESKTOP.exists(hwnd):
            return None
        try:
            state = win.observe()
        except PageChanged:
            state = None
        took = time.monotonic() - start
        sig = state["fingerprint"] if state else None
        if state and sig == last and (sig != before_sig or took >= _lim("apps.unchanged_wait", UNCHANGED_WAIT)):
            break
        if took >= _lim("apps.settle_cap", SETTLE_CAP):
            break
        last = sig
        _sleep(_lim("apps.poll", POLL))
    if state is None:
        return None
    _fill_values(win, state)
    _register(ctx, hwnd, win, state)
    return state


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
        el.SetFocus()
        el.SendKeys("{Ctrl}a{Del}", waitTime=0.05)
        primitives.type_text(text)


def _post_key(hwnd: int, vk: int) -> None:
    DESKTOP.user32.PostMessageW(hwnd, WM_KEYDOWN, vk, 0)
    DESKTOP.user32.PostMessageW(hwnd, WM_KEYUP, vk, 0xC0000001)


def _real_key(win, combo: list[str]) -> None:
    gui = primitives.pyautogui
    names = [GUI_NAMES.get(k, k) for k in combo]
    with win._borrowed():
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


def _control(ctx: Context, sid):
    """(hwnd, Window, control, refusal) for control `sid` of the last read."""
    hwnd, win, r = _here(ctx, routed=True)
    if r:
        return hwnd, win, None, r
    seen = _st(ctx).get("app_seen")
    if not seen or seen["hwnd"] != hwnd:
        return hwnd, win, None, _refuse("This window has not been read yet: call app_read(0), then use "
                                        "an id it lists.")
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
                "answer or close that first, then try again")
        code = "blocked_by_window"
    elif "no longer there" in why:
        text = f"control {c['sid']} is no longer there: read the window again (app_read)"
        code = "stale_element"
    else:
        text = f"control {c['sid']} could not be used: {clean(why)[:200]}"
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
        tstate = _settle(ctx, target, twin, None)
        if tstate is None:
            return ToolResult("\n".join(out + ["It closed again at once."]), changed=True, data=data)
        out += ["", _full(ctx, target, tstate)]
        return ToolResult("\n".join(out), changed=True, signature=tstate["fingerprint"], data=data)
    if closed:
        data["surprise"] = "the window closed"
        back = _current(ctx)
        out.append("The window closed." + (f" The window worked in is now {quote(DESKTOP.title(back), 80)}."
                                           if back else ""))
        return ToolResult("\n".join(out), changed=True, data=data)
    if state is None:
        return ToolResult("\n".join(out + ["The window could not be read after it: app_read 0."]),
                          changed=changed, data=data)
    _touch(ctx, hwnd)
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


REPEATABLE = {"tab", "listitem", "treeitem", "radio"}     # pressing twice selects the same thing


def _act(ctx: Context, hwnd: int, win, c: dict, act, did, extra=None, click: bool = False) -> ToolResult:
    """The shared path of click, fill and select: the input, a settled read, and for a click
    that went by a window message (which says nothing of whether it landed) and changed
    nothing, the next rung of the ladder: the control's pattern, then the real pointer."""
    before = _st(ctx)["app_seen"]["state"]
    before_windows = set(DESKTOP.windows_of(DESKTOP.pid(hwnd)))
    ok, detail = act(c)
    if not ok:
        return _refused(c, detail, before.get("fingerprint"))
    rungs = [detail.get("rung") or "pattern"]
    state = _settle(ctx, hwnd, win, before.get("fingerprint"))

    def moved():
        return state is None or state["fingerprint"] != before.get("fingerprint") or \
            bool(_new_windows(ctx, hwnd, DESKTOP.pid(hwnd), before_windows))

    # A second press of a button, checkbox, menu item or link may do the thing twice (send
    # twice, toggle back): such a click that "changed nothing" is not pressed again by another
    # rung; the model is told to look first. Selecting a tab, row or radio twice is harmless.
    again = c.get("role") in REPEATABLE
    if click and not again and not moved() and rungs[-1] == "posted":
        _st(ctx).setdefault("pressed_once", {})[c["sid"]] = hwnd     # a second app_click goes a rung up
        lines_once = ["It was pressed once and nothing visible changed. It may still have worked "
                      "(something saved or sent with no change on screen): check with app_read before "
                      "pressing it again."]
    else:
        lines_once = []
    if click and again:
        for _ in range(2):
            if moved() or rungs[-1] not in ("posted", "refused"):
                break
            latest = _st(ctx)["app_seen"]["controls"].get(c["sid"])
            if latest is None:
                break
            ok2, d2 = win.escalate(latest)
            if not ok2:
                if d2.get("rung") == "pattern":
                    rungs.append("refused")
                    continue
                break
            rungs.append(d2.get("rung") or "real")
            state = _settle(ctx, hwnd, win, before.get("fingerprint"))
    rungs = [r for r in rungs if r != "refused"]
    lines = list(extra(detail) if extra else []) + lines_once
    if detail.get("waiting"):
        lines.append("The app is still answering the press (it may have opened something that waits).")
    return _report(ctx, hwnd, win, before, before_windows, state, did, rungs, lines)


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


def _resolve(target: str) -> tuple[dict | None, str]:
    """What app_open was given, as how to start it: a file or folder (its default app), an
    executable, or an app of the Start menu by its name."""
    target = target.strip().strip('"').strip("'")
    if not target:
        return None, "give an app's name, an executable or a file"
    path = Path(os.path.expandvars(target)).expanduser()
    if path.is_absolute() and path.exists():
        if path.suffix.lower() in SCRIPTS:
            return None, (f"{path.name} is a script or installer: app_open opens apps and files, it never "
                          "runs scripts. Use shell_run if running it is the task.")
        if path.suffix.lower() == ".exe":
            return {"how": "exe", "path": str(path), "name": path.stem,
                    "expect": {"exe": path.name.lower()}}, ""
        exe = DESKTOP.default_app(path.suffix) if path.is_file() else None
        expect = {"exe": "explorer.exe"} if path.is_dir() else ({"exe": Path(exe).name.lower()} if exe else {})
        return {"how": "file", "path": str(path), "name": path.name, "expect": expect}, ""
    if path.is_absolute():
        return None, f"there is no file or folder {target}"
    if BROWSERS.search(target):
        return None, f"{target} is a web browser: use browser_open for web pages."
    if target.lower().endswith(".exe") and not any(ch in target for ch in "\\/"):
        return {"how": "name", "path": target, "name": target[:-4], "expect": {"exe": target.lower()}}, ""
    apps = DESKTOP.start_apps()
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
    locked = DESKTOP.lock_foreground(True)
    try:
        DESKTOP.launch(spec)
        found, others = _wait_window(spec, before)
    finally:
        if locked:
            DESKTOP.lock_foreground(False)       # released once the launch has settled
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
    return _opened(ctx, spec, found, front, launched)


def _wait_window(spec: dict, before: set) -> tuple[int, list]:
    """(the launched app's new window, other new windows); found -1 when a UAC prompt came up."""
    start, found, others = time.monotonic(), 0, []
    while time.monotonic() - start < _lim("apps.open_wait", OPEN_WAIT):
        _sleep(0.2)
        if DESKTOP.uac():
            return -1, []
        new = [h for h in DESKTOP.top_windows() if h not in before and DESKTOP.title(h)
               and not DESKTOP.cloaked(h)]
        found = next((h for h in new if not spec["expect"] or DESKTOP.expected(h, spec["expect"])), 0)
        others = new
        if found:
            break
    return found, others


def _opened(ctx: Context, spec: dict, found: int, front: int, launched: float) -> ToolResult:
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
        with contextlib.suppress(Exception):
            win.give_front_back()
    state = _settle(ctx, found, win, None)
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
                 "what changed; do not guess pixel points.")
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
    """app_read mode "look" (next-batch.md 6): the picture of the window with a numbered mark on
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
    hwnd, win, c, r = _control(ctx, args.get("id"))
    if r:
        return r
    if c["kind"] == "select":
        return _refuse(f"control {c['sid']} is a dropdown: use app_select({c['sid']}, option)")
    if c["kind"] == "fill":
        return _refuse(f"control {c['sid']} is a text field: app_fill replaces what it holds, app_key "
                       "presses keys in the window")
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
        try:
            now = _read_field(el)
        except Exception:
            now = ""
        if _same(now, text) or time.monotonic() >= end:
            return now
        _sleep(0.05)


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
    if (stale := win._stale(c, el, read_as)):
        return False, stale
    web = _in_browser(el)
    try:
        old = _read_field(el)
    except Exception:
        old = ""

    def took(now):
        # It holds the text, or it took it and changed it (a number formatted, a length cut):
        # typing it again at the keyboard would only do the same.
        return _same(now, text) or (now != old and bool((now or "").strip()))

    if not web and win._set_text(el, text):
        now = _wait_value(el, text)
        if took(now):
            return True, {"value": now, "rung": "message"}
    value = None if web else _value_pattern(el)
    if value is not None and not value.IsReadOnly:
        with win._front_kept():
            value.SetValue(text)
        now = _wait_value(el, text)
        if took(now):
            return True, {"value": now, "rung": "pattern"}
    _type_real(win, el, text)
    now = _wait_value(el, text)
    if not (now or "").strip() and text.strip():
        return True, {"value": None, "rung": "real", "unverified": True}
    return True, {"value": now, "rung": "real"}


def _secret(c: dict) -> bool:
    return bool(c.get("secret")) or (c["kind"] == "fill" and bool(SECRET_LABEL.search(c.get("label") or "")))


def app_fill(args: dict, ctx: Context) -> ToolResult:
    hwnd, win, c, r = _control(ctx, args.get("id"))
    if r:
        return r
    text = str(args.get("text") or "")
    if c["kind"] != "fill":
        return _refuse(f"control {c['sid']} is a {c.get('role')}, not a text field: "
                       + ("use app_select" if c["kind"] == "select" else "use app_click"))
    if c.get("role") == "terminal":
        return _refuse(f"control {c['sid']} is a terminal: run commands with shell_run, never by typing "
                       "into a terminal window")
    if _secret(c):
        return _refuse(f"control {c['sid']} asks for a password or code, which is never typed for the "
                       "person: call ask_user so the person types it themself")
    if win is None:
        return app_elevated.act(ctx, hwnd, "fill", c, f"filled {_name(c)}", text=text)

    def extra(detail):
        held = detail.get("value")
        if detail.get("unverified") or held is None:
            return ["The field does not say what it holds: app_read, or what the app does next, shows it."]
        if _same(held, text):
            return [f"The field holds {quote(held, 120)} now."]
        return [f"The field holds {quote(held, 120)}, not what was typed: it cut or changed the text, so "
                "typing it again will not help."]

    return _act(ctx, hwnd, win, c, lambda ctl: _fill_field(win, ctl, text), f"filled {_name(c)}", extra)


def _match(options: list[str], want: str) -> list[str]:
    low = want.casefold()
    return [o for o in options if o.casefold() == low] or [o for o in options if low in o.casefold()]


def app_select(args: dict, ctx: Context) -> ToolResult:
    hwnd, win, c, r = _control(ctx, args.get("id"))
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
                       "or single characters; several keys apart by spaces")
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
    seen = _st(ctx).get("app_seen")
    before = seen["state"] if seen and seen["hwnd"] == hwnd else _observe(ctx, hwnd, win)
    before_windows = set(DESKTOP.windows_of(DESKTOP.pid(hwnd)))
    rungs, posted = [], []
    for combo in combos:
        rung = _press_combo(win, hwnd, combo)
        rungs.append(rung)
        if rung == "posted":
            posted.append(combo)
    state = _settle(ctx, hwnd, win, before.get("fingerprint"))
    unchanged = state is not None and state["fingerprint"] == before.get("fingerprint") and \
        not _new_windows(ctx, hwnd, DESKTOP.pid(hwnd), before_windows)
    if unchanged and posted and len(posted) == len(combos):
        # Posted keys say nothing of whether they landed; the window shows they did not.
        for combo in combos:
            _real_key(win, combo)
        rungs.append("real")
        root = DESKTOP.root_owner(hwnd) or hwnd
        win._no_posts.add(root)
        state = _settle(ctx, hwnd, win, before.get("fingerprint"))
    return _report(ctx, hwnd, win, before, before_windows, state, "pressed " + " ".join("+".join(c) for c in combos),
                   rungs)


def _press_combo(win, hwnd: int, combo: list[str]) -> str:
    """One key or shortcut, in the background where it can go: a single key posted to the
    control with the keyboard focus, a character as WM_CHAR, a shortcut as the control the app
    says it is the shortcut of. Else the real keyboard, borrowed. Returns the rung."""
    if len(combo) > 1:
        el = win._shortcut_of("+".join(combo))
        if el is not None:
            ok, detail = win._click(el, native.ROLES.get(el.ControlTypeName, ("click", "button"))[1])
            if ok:
                return detail.get("rung") or "pattern"
        _real_key(win, combo)
        return "real"
    key = combo[0]
    if len(key) == 1:               # a character as WM_CHAR: taken where posted keys are not
        return "posted" if win.post_chars(key) else "none"
    if (DESKTOP.root_owner(hwnd) or hwnd) in win._no_posts:
        _real_key(win, combo)
        return "real"
    _post_key(win._focus(hwnd) or hwnd, VK[key])
    return "posted"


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
    state = _settle(ctx, hwnd, win, before.get("fingerprint"))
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
                       "screen_find, or words), which checks the window first and looks again after")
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
    seen = _st(ctx).get("app_seen")
    before = seen["state"] if seen and seen["hwnd"] == hwnd else _observe(ctx, hwnd, win)
    before_windows = set(DESKTOP.windows_of(DESKTOP.pid(hwnd)))
    pixels = DESKTOP.pixels(hwnd)
    ok, detail = win._post_click_at(sx, sy)
    if not ok:
        return _refuse(f"the point is covered by {quote(detail.get('by') or 'another window', 60)}")
    rungs = ["posted"]
    state = _settle(ctx, hwnd, win, before.get("fingerprint"))
    drawn = pixels is not None and DESKTOP.pixels(hwnd) != pixels
    if state is not None and not drawn and state["fingerprint"] == before.get("fingerprint") \
            and not _new_windows(ctx, hwnd, DESKTOP.pid(hwnd), before_windows):
        ok, detail = win._real_click_at(sx, sy)
        if not ok:
            return _refuse(f"the window message did nothing, and a real click is not possible there: "
                           f"covered by {quote(detail.get('by') or 'another window', 60)}")
        rungs.append("real")
        state = _settle(ctx, hwnd, win, before.get("fingerprint"))
        drawn = pixels is not None and DESKTOP.pixels(hwnd) != pixels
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
    DESKTOP.post_close(hwnd)
    end = time.monotonic() + _lim("apps.close_wait", CLOSE_WAIT)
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
    state = _settle(ctx, hwnd, win, before.get("fingerprint"))
    return _report(ctx, hwnd, win, before, before_windows, state, f"asked {quote(title, 80)} to close", [],
                   ["It is still open: it asks something first. Answer it, then app_close again."])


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
            kept[hwnd] = DESKTOP.survey(hwnd)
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
    filled = app_fill({"id": field["sid"], "text": path}, ctx)
    if not filled.ok:
        return filled
    controls = _st(ctx)["app_seen"]["controls"]
    button = next((c for c in controls.values() if c["kind"] == "click"
                   and FILE_BUTTON.search((c.get("label") or "").replace("&", "").strip())), None)
    if button is None:
        r = app_key({"keys": "enter"}, ctx)
        return ToolResult(f"typed {path} into the file name and pressed Enter.\n{r.text}", ok=r.ok, changed=r.changed)
    clicked = app_click({"id": button["sid"]}, ctx)
    return ToolResult(f"typed {path} into the file name and pressed {button.get('label')}.\n{clicked.text}",
                      ok=clicked.ok, changed=clicked.changed, data=clicked.data)


def dialog_facts(args: dict, ctx: Context) -> dict:
    """A path given to a file dialog is judged as a write there (a save can replace a file)."""
    p = Path(str(args.get("path") or "")).expanduser()
    if not p.is_absolute():
        p = Path(ctx.workdir) / p
    return {"path": str(p), "exists": p.exists()}


def control_facts(args: dict, ctx: Context) -> dict:
    """What the gate needs about the control a call acts on, from the last read."""
    app, title = _facts_here(ctx)
    seen = _st(ctx).get("app_seen") or {}
    c = None
    with contextlib.suppress(TypeError, ValueError):
        c = (seen.get("controls") or {}).get(int(args.get("id")))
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


def open_facts(args: dict, ctx: Context) -> dict:
    """app_open: the app and what is started (a file's path, an executable, an app id); an app
    on policy.toml's risky list is a `system` call, asked first."""
    spec, _ = _resolve(str(args.get("target") or ""))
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
            if type(e).__name__ == "ScreenLocked":
                return _refuse("The screen locked: nothing was sent. Call ask_user.")
            cause = (str(e).strip().splitlines() or [""])[0][:200]
            return ToolResult(f"{name} failed: {type(e).__name__}: {clean(cause)}", ok=False)
    return wrapped


ID = {"type": "integer", "description": "a control's id from the last app_read"}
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
     "by its id.", {"id": ID}, app_click, "act", control_facts),
    ("app_fill", "Replace what a text field of the window last used holds with `text`. Reports what the "
     "field holds afterwards.", {"id": ID, "text": {"type": "string"}}, app_fill, "act", control_facts),
    ("app_select", "Choose an option of a dropdown ('select' control) by its label.",
     {"id": ID, "option": {"type": "string"}}, app_select, "act", control_facts),
    ("app_key", "Press keys in the window last used, e.g. 'Enter', 'Escape', 'Down Down Enter', 'ctrl+s', "
     "or single characters. Goes to what has the keyboard focus there.",
     {"keys": {"type": "string"}}, app_key, "act", _plain_facts(lambda a: f"keys {a.get('keys', '')}")),
    ("app_scroll", "Scroll a panel of the window last used up or down: id is a PANEL id from app_read "
     "(like s1), or 0 for its first panel.",
     {"direction": {"type": "string", "enum": ["up", "down"]},
      "id": {"type": "string", "description": "a PANEL id like s1, or 0"}},
     app_scroll, "act", _plain_facts(lambda a: f"scroll {a.get('direction', '')}")),
    ("app_click_at", "Click a point of the window last used, in pixels from its top left corner: only for "
     "drawn surfaces UI Automation does not list, after `look` named the point.",
     {"x": {"type": "integer"}, "y": {"type": "integer"}}, app_click_at, "act",
     _plain_facts(lambda a: f"point ({a.get('x')}, {a.get('y')})")),
    ("app_close", "Close a window this run opened (its number from app_list, or 0 for the window last "
     "used). Never closes the person's own windows.", {"window": WINDOW}, app_close, "act", close_facts),
]

for _name_, _desc, _props, _run, _effect, _facts, *_opt in TOOLS:
    register(Tool(name=_name_, description=_desc, parameters=params(_props, *_opt), run=_safe(_name_, _run),
                  toolset="app", effect=_effect, available=available, facts=_facts))

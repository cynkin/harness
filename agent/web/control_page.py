"""A page that control, the C# program, drives over CDP (internal notes, phase 6).

`ControlPage` is a `Page` with the same calls and answers: each becomes one call to control, which does the same steps in the
same order with the same page scripts (page_scripts.py). What is said about a page, its fingerprint and the page's own
dialog as controls are still made here, so the gate judges the same words from either driver.

    page = open_page(url, ws=..., visible=True)     None: control cannot do it, and cuse does it itself

Nothing here repeats an input. An answer that was lost, or a press the page did not answer, is a CDPError: it may have been done.
"""
import base64
import contextlib
import os
import time

from .. import timing
from ..native import stop
from . import hidden, page_scripts
from .cdp import CDPError, _keep
from .page import POINTER_GLIDE, Page, PageChanged, _limit, fingerprint, own_id

DOWN_FOR = 30.0         # seconds control is not asked again once it was not there
_down_until = 0.0
CONTROLS = ("Runtime.enable", "Log.enable", "Network.enable")


class Unavailable(RuntimeError):
    """control cannot open the page and has started nothing: cuse does it itself."""


def _client():
    from cuse.control_client import Control             # not at the top: cuse imports agent
    return Control()


def _failed(e):
    """control's refusal to open or connect, as what the caller has to do about it. Always raises."""
    global _down_until
    if e.code == "killed":              # also before the event shows it
        raise stop.ControlStopped() from None
    if e.code in ("not_running", "bad_answer", "refused", "unknown_action"):      # an older control opens no page at all
        _down_until = time.monotonic() + DOWN_FOR
        raise Unavailable(str(e)) from None
    if e.code == "conflict":
        raise hidden.Busy(str(e)) from None
    if e.delivered is False:
        raise Unavailable(str(e)) from None
    raise CDPError(str(e)) from None


def open_page(url, **how):
    """`url` in a tab that control drives, or None when cuse has to do it itself. `how`: see ControlPage."""
    stop.refuse()
    if time.monotonic() < _down_until or stop.without_control():
        return None
    try:
        return ControlPage(_client(), url, **how)
    except Unavailable as e:
        stop.refuse()
        print(f"  .. control does not drive this page ({e}): cuse does")
        return None


def connect(ws, seconds=0.0):
    """Let control into the running browser at `ws`; it keeps the connection. The person may be asked in the browser meanwhile.
    Without `seconds` nobody is asked: True when control has a connection already. Unavailable: control cannot do it at all;
    CDPError: the browser did not let it in."""
    from cuse.control_client import ControlError
    if time.monotonic() < _down_until or stop.without_control():
        raise Unavailable("control is not running")
    client = _client()
    try:
        return client.call("page_connect", ws=ws, expect_scripts=page_scripts.digest(), ask=bool(seconds),
                           connect_ms=max(1, round(seconds * 1000)))["data"]["connected"]
    except ControlError as e:
        if seconds and e.code != "killed":
            raise CDPError(str(e)) from None            # it may have been asked and refused: never a second question
        _failed(e)
    finally:
        client.close()


class _Wire:
    """What callers outside Page read of its connection: the browser's address (the browser pane), the log and the frames' addresses."""

    def __init__(self, page, url):
        self._page, self.url = page, url

    @property
    def dialogs(self):
        d = self._page.dialog()
        return {self._page.session: d} if d else {}

    @property
    def events(self):
        return {self._page.session: self._page._ask("page_look", op="log").get("value") or []}

    def call(self, method, **params):
        if method != "Target.getTargets":
            raise CDPError(f"{method} does not go through control")
        rows = [{"targetId": t["id"], "type": "page", "title": t["title"], "url": t["url"]}
                for t in self._page.open_tabs(every=True)]
        frames = self._page._ask("page_look", op="frames").get("value") or []
        return {"targetInfos": rows + [{"targetId": f["frame"], "type": "iframe", "url": f["url"]} for f in frames]}


class ControlPage(Page):
    gives_files = False
    driven_by_control = True

    def __init__(self, client, url, ws=None, visible=False, shared=False, alone=False, size=(1120, 780), load_timeout=15):
        """`ws`: a running browser's debugging address; None: a throwaway one without a window, which ends with the page
        (`alone`: refused, hidden.Busy, while another isolated browser runs). The rest as for Page."""
        self._control, self.windowless = client, not ws
        self.visible, self.size, self.shared = visible, size, shared
        self.tabs, self.opened, self.worked, self.frames = set(), [], [], {}
        self._open_dialog, self._attached, self.target = None, 0, None
        how = {"url": url, "expect_scripts": page_scripts.digest(), "owner_pid": os.getpid(), "width": size[0], "height": size[1],
               "load_ms": round(load_timeout * 1000), "frame_ms": round(_limit("browser.frame_timeout") * 1000),
               "pointer_ms": round(_limit("browser.pointer_cap") * 1000)}
        if ws:
            how.update(browser="running", ws=ws, visible=visible, shared=shared)
        else:
            how.update(browser="throwaway", alone=alone)
            if facts := hidden.password_facts():
                how["password_facts"] = {"blank": facts["os_password_blank"], "last_changed": str(facts["os_password_last_changed"])}
            elif os.name == "nt":               # never an unseeded profile: a failed Windows sign-in (hidden.seed_profile)
                client.close()
                raise Unavailable("no older browser profile could seed a new one")
        from cuse.control_client import ControlError
        try:
            got = client.call("page_open", **how)["data"]
        except ControlError as e:
            client.close()                      # its session ends, and with it whatever may have been opened
            _failed(e)
        self._id = got["page"]
        self.cdp = _Wire(self, got["ws"])
        self._took(got)

    @classmethod
    def existing(cls, cdp, target, visible=True):
        raise NotImplementedError("control opens its own tabs")

    # ------------------------------------------------ one call

    def _ask(self, action, **args):
        """control's data for one call on this page, as Page's own calls would end: PageChanged when the page went away or did
        not answer a read, CDPError for the rest."""
        from cuse.control_client import ControlError
        try:
            got = self._control.call(action, page=self._id, **args)["data"]
        except ControlError as e:
            if e.code == "killed":
                raise stop.ControlStopped() from None
            if e.code != "page_changed":
                raise CDPError(str(e)) from None
            # Most often a dialog of the page: callers ask dialog() next.
            with contextlib.suppress(ControlError):
                self._took(self._control.call("page_go", page=self._id, op="state")["data"])
            raise PageChanged(str(e)) from None
        self._took(got)
        return got

    def _took(self, got, moved=False):
        """How the page is after a call."""
        self.opened[:] = got["opened"]          # in place: the run keeps this list (ctx.state["browser_opened"])
        self._open_dialog = got["dialog"]
        if got["tab"] != self.target or moved:
            self.target = got["tab"]
            self._attached += 1                 # a new CDP session: the log is off in it
        if self.target not in self.worked:
            self.worked.append(self.target)

    def _go(self, op, **args):
        return self._ask("page_go", op=op, **args)

    @property
    def session(self):
        return f"{self.target}#{self._attached}"

    def dialog(self):
        return self._open_dialog

    def evaluate(self, expression, await_promise=False):
        return self._ask("page_script", script=expression, **{"await": bool(await_promise)}).get("value")

    def frame_evaluate(self, frame, expression):
        raise NotImplementedError("control runs no script of cuse's in another site's frame")

    def _send(self, method, **p):
        raise CDPError(f"{method} does not go through control")

    def call(self, method, **p):
        """The raw CDP calls the tools make (browser_devtools, browser_sight). Any other is refused, never dropped."""
        if method == "Runtime.evaluate" and p.get("returnByValue"):
            return {"result": {"value": self.evaluate(p["expression"], p.get("awaitPromise", False))}}
        if method in CONTROLS:
            self._ask("page_look", op="log_on", keep=max(1, _keep()))
            return {}
        if method in ("HeapProfiler.collectGarbage", "Performance.enable"):
            return {}                           # part of the next one
        if method == "Runtime.getHeapUsage":
            return self._ask("page_look", op="heap")["value"]
        if method == "Performance.getMetrics":
            return {"metrics": self._ask("page_look", op="metrics")["value"]}
        if method == "Network.getResponseBody":
            return self._ask("page_look", op="body", request=p["requestId"])["value"]
        if method == "Page.captureScreenshot":
            return {"data": self._ask("page_look", op="picture")["png"]}
        if method == "Page.reload":
            self.evaluate("setTimeout(() => location.reload(), 0) && null")
            return {}
        if method == "Input.dispatchMouseEvent" and p.get("button", "left") == "left" and not p.get("modifiers"):
            what = {"mouseMoved": "move", "mousePressed": "press", "mouseReleased": "release"}[p["type"]]
            self._ask("page_act", do="mouse", event=what, x=p["x"], y=p["y"], count=p.get("clickCount", 1),
                      held=what == "move" and "button" in p)
            return {}
        raise CDPError(f"{method} does not go through control")

    # ------------------------------------------------ reading and waiting

    def observe(self, attempts=10):
        with timing.timed("observe"):
            got = self._ask("page_read")
            state = got["state"]
            if state is None:
                return self.dialog_state(getattr(self, "_last_state", None))
            self._add_frames(state, [(f["frame"], f["state"]) for f in got["frames"]], self._frame_numbers())
            state["fingerprint"] = fingerprint(state)
            self._last_state = state
            return state

    def settle(self, quiet=0.15, cap=1.5, load_cap=10.0):
        ms = lambda s: max(1, round(s * 1000))
        with timing.timed("settle"):
            start = time.monotonic()
            if self.dialog():
                return 0.0
            self._go("settle", quiet_ms=ms(quiet), cap_ms=ms(cap), load_cap_ms=ms(load_cap))
            return time.monotonic() - start

    def navigate(self, url):
        self._go("navigate", url=url)

    def back(self):
        return self._go("back")["done"]

    # ------------------------------------------------ tabs

    def _page_targets(self):
        return {t["id"] for t in self.open_tabs(every=True)}

    def _attach(self, target, own=True):
        got = self._go("take", tab=target) if own else self._go("switch", tab=target, every=True)
        if not got["done"]:
            raise CDPError("that tab is not open")
        self._took(got, moved=True)

    def follow_new_tab(self):
        got = self._go("follow")
        return got["done"]

    def open_tabs(self, every=False):
        return self._go("tabs", every=every)["tabs"]

    def switch_tab(self, target, every=False):
        got = self._go("switch", tab=target, every=every)
        if got["done"]:
            self._took(got, moved=True)
        return got["done"]

    def close_tab(self, every=False):
        closing = self.target
        got = self._go("close_tab", every=every)
        if got["done"] and closing in self.worked:
            self.worked.remove(closing)
        return got["done"]

    def show(self):
        self._attach(self.target, own=False)

    def close(self, keep=None):
        from cuse.control_client import ControlError
        try:
            self._control.call("page_close", page=self._id, **({"keep": keep} if keep in self.opened else {}))
        except ControlError:
            pass                                # already gone; closing the session closes what is left
        finally:
            self._control.close()
        self.opened[:] = [t for t in self.opened if t == keep]

    # ------------------------------------------------ input

    @staticmethod
    def _named(control):
        return {"id": own_id(control), "guard": control["guard"]}

    @staticmethod
    def _said(got):
        detail = got.get("result") or {"why": "gone"}
        return bool(detail.get("ok")), detail

    def act(self, control, text=None, option=None):
        if control.get("dialog"):
            return self.answer_dialog(control, text)
        a = {**self._named(control), "kind": control["kind"]}
        if control.get("frame"):
            a["frame"] = control["frame"]
        if control["kind"] == "select":
            a["option"] = option["value"]
        elif control["kind"] == "fill" and text is not None:
            a["text"] = text
            if control.get("format"):
                a["set"] = True
        return self._said(self._ask("page_act", do="use", **a))

    def answer_dialog(self, control, text=None):
        if control["id"] == "dialog:text":
            self._dialog_text = text or ""
            return True, {"value": self._dialog_text}
        got = self._ask("page_act", do="dialog", accept=control["id"] == "dialog:ok", text=getattr(self, "_dialog_text", ""))
        ok, detail = self._said(got)
        if ok:
            self._dialog_text = ""
        return ok, detail

    def fill_many(self, pairs):
        out = self._ask("page_act", do="fill_many", fields=[{**self._named(c), "text": text} for c, text in pairs])["results"] if pairs else []
        return self._filled(pairs, out)

    def upload(self, upload_id, paths):
        """control has no way to give a page a file (internal notes, "Not moved")."""
        return False, {"why": "the control program drives this page and cannot give it a file: cuse's own code can "
                              '([browser] drives = "python")'}

    def gesture(self, control, how, to=None):
        return self._said(self._ask("page_act", do=how, **self._named(control), **({"to": self._named(to)} if to else {})))

    def scroll(self, direction):
        self._ask("page_act", do="scroll", way=direction)

    def scroll_in(self, panel, way="down"):
        return self._said(self._ask("page_act", do="scroll", panel=int(panel), way=way))[0]

    def key(self, name):
        self.shortcut({"Enter": "enter", "Escape": "esc"}[name])

    def shortcut(self, keys):
        self._ask("page_act", do="keys", keys=keys)

    # ------------------------------------------------ the picture and the pointer

    def screenshot(self):
        return base64.b64decode(self._ask("page_look", op="picture")["png"])

    def _show(self, **what):
        """The pointer is for show: its failure never stops a step."""
        with contextlib.suppress(PageChanged, CDPError):
            self._ask("page_look", op="pointer", **what)

    def set_pointer(self, mode):
        self.pointer = mode if mode in POINTER_GLIDE and self.visible else None
        if self.visible:
            self._show(pointer=self.pointer or "off", step=self.step)

    def point_step(self, words):
        self.step = str(words or "")[:60]
        if self.pointer:
            self._show(step=self.step)

    @contextlib.contextmanager
    def pointer_hidden(self):
        hide = bool(self.pointer) and not self.dialog()
        if hide:
            self._show(pointer="hide")
        try:
            yield
        finally:
            if hide:
                self._show(pointer="show")

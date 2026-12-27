"""The scenes of the device recorder (internal notes, "The speed check"): one operation each, with one answer of
control, on fakes at the outer edge. What reaches that edge is noted in order: calls to control with their arguments, input sent by
cuse, UI Automation calls, sleeps (on a clock of their own) and the checks for stop, lock, turn and cuse's own windows.
test_device_recorder.py compares the notes with the kept ones. Not seen: reads, pictures, OCR and threads."""
import contextlib
import json
import time
from types import SimpleNamespace

from .test_app_tools import FakeWindow, call
from .test_control_acting import FIELD, HWND, OK, Client, choose, error, node, press

BACK = ("not_running", False)               # control says nothing was sent: cuse's to do
# What control answers, call by call; after the last one it says ok. None: [desktop] acts = "python".
ANSWERS = {
    "done": [], "handed back": [BACK] * 9, "cannot": [("layer_unavailable", False)] * 9, "unsure": [("connection_lost", None)],
    "stopped": [("killed", False)], "interrupted": [("interrupted", True)], "changed": [("target_changed", False)],
    "second part handed back": [None, BACK], "third handed back": [None, None, BACK],
    "later text part handed back": [None, None, None, BACK], "python": None}
OPERATIONS = ["press", "press radio", "press desktop icon", "fill", "select", "shortcut", "real click", "real key", "real text 70",
              "real text lines", "post key", "post text", "window act fill", "web fill", "fill in front", "press in front",
              "fill python read", "press python read", "posted long", "press off screen", "press terminal"]
SETTINGS = {"control": {"reads": "control", "acts": "control"}, "reads only": {"reads": "control"}, "python": {}}
TYPED = ["yes", "no", "text only", "stops"]                         # control's part in one app_type
OWN = {"own 0": (None, None), "own 1": ((1, 1), None), "own 2": ((1, 1), 1)}       # cuse's own desktop: none, without a control, with one
BY_HAND = {"done": [], "handed back": ANSWERS["handed back"], "second part handed back": ANSWERS["second part handed back"],
           "unsure": ANSWERS["unsure"], "killed second": [None, ("killed", True)]}

NAMES = [f"{op} / {answer}" for answer in ANSWERS for op in OPERATIONS] \
    + [f"app_type / {who} / {answer}" for answer in TYPED for who in SETTINGS] \
    + [f"by_hand / {own} / {who} / {answer}" for answer in BY_HAND for who in SETTINGS for own in OWN]


def play(name, request, monkeypatch) -> list:
    """The notes of one scene, as JSON gives them back."""
    first, *rest = name.split(" / ")
    if first == "app_type":
        notes = _app_type(*rest, request, monkeypatch)
    elif first == "by_hand":
        notes = _by_hand(*rest, monkeypatch)
    else:
        try:
            notes = _operation(first, *rest, request.getfixturevalue("real"), monkeypatch)
        finally:
            monkeypatch.undo()              # the clock above all: pytest needs it
    return json.loads(json.dumps(notes))


def _client(answers) -> Client:
    return Client(*[OK if a is None else error(*a) for a in answers or []])


def _noting(client, note):
    """client.call with each call noted before it is answered."""
    answer = type(client).call

    def noted(action, **args):
        note(action, json.dumps(args, sort_keys=True, default=str))
        return answer(client, action, **args)
    return noted


def _operation(op, answer, real, monkeypatch) -> list:
    """One operation of Window, or of app.py on a Window; in the background unless its name says "in front"."""
    from agent import primitives
    from agent.native import control_act, control_tree, own, stop, window
    from cuse.tools import app
    answers = ANSWERS[answer]
    client = _client(answers)
    win = real(client)
    if answers is None:
        win.reads = win.acts = "python"
    win.background = "in front" not in op
    notes = win.did = []

    def noting(result, *what):
        """A stand-in that notes `what` (a function in it is given the call's arguments) and answers `result`."""
        def does(*a, **k):
            notes.append(what[0] if len(what) == 1 else [w(*a) if callable(w) else w for w in what])
            return result(*a) if callable(result) else result
        return does

    def put(target, **stand_ins):
        for name, stand_in in stand_ins.items():
            monkeypatch.setattr(target, name, stand_in, raising=False)

    now = [100.0]

    def sleep(s):
        notes.append(f"sleep {s:.3f}")
        now[0] += s

    @contextlib.contextmanager
    def front_kept(wait=0.0):
        notes.append(f"front kept {wait}")
        yield
        notes.append("front back")

    def gui(name):
        return lambda *a, **k: notes.append(["cuse", name, *a])

    put(time, monotonic=lambda: now[0], perf_counter=lambda: now[0], sleep=sleep)
    put(client, call=_noting(client, lambda *what: notes.append(["control", *what])))
    put(stop, refuse=noting(None, "stop?"))
    put(primitives, check_unlocked=noting(None, "check_unlocked?"), check_turn=noting(None, "check_turn?"),
        wait_for_pause=noting(None, "wait_for_pause?"), put_pointer=noting(None, "pointer back"),
        type_text=noting(None, "cuse typed", lambda text: text),
        pyautogui=SimpleNamespace(**{n: gui(n) for n in ("click", "press", "hotkey", "scroll", "doubleClick")}))
    put(own, refuse_keys=noting(None, "own keys?"), refuse_point=noting(None, "own point?"), is_own=noting(False, "own window?"))
    put(control_tree.Node, Exists=noting(True, "uia Exists"), SetFocus=noting(None, "uia SetFocus"),
        SendKeys=noting(None, "uia SendKeys", lambda self, keys: keys), IsEnabled=property(noting(True, "uia IsEnabled")))
    put(control_act.ctypes, windll=SimpleNamespace(user32=SimpleNamespace(GetAncestor=lambda h, how: HWND)))
    put(window, _on_desktop=lambda e: op == "press desktop icon")
    put(win, _stale=noting(None, "stale?"), _hit=noting((FIELD, None), "hit?"), _reach=noting(None, "reach?"),
        _front_for_real_input=noting(None, "app in front"), _front_kept=front_kept,
        _press_off_screen=noting((True, {}), "cuse pressed off screen"),
        _press_kept=noting((True, {}), "cuse pressed", lambda e, role: role),
        _select_from_list=noting(lambda c, option: (True, {"value": option}), "cuse chose", lambda c, option: option),
        _set_text=noting(False, "cuse set text", lambda e, text: text),
        _fill=noting((True, {}), "cuse filled", lambda e, text: text))
    put(app, _in_browser=lambda e: op == "web fill", _read_field=lambda e: "", _value_pattern=lambda e: None,
        _wait_value=noting(lambda e, text: text, "read back"), _post_key=noting(None, "cuse posted", lambda h, vk: vk),
        _post_chars_to=noting(None, "cuse posted", lambda h, text: text))

    if "python read" in op:                 # an element of cuse's own read: never control's
        el = SimpleNamespace(Exists=noting(True, "uia Exists"), IsEnabled=True, SetFocus=noting(None, "uia SetFocus"),
                             SendKeys=noting(None, "uia SendKeys", lambda keys: keys), ControlTypeName="ButtonControl",
                             NativeWindowHandle=0, BoundingRectangle=SimpleNamespace(left=0, top=0, right=20, bottom=20))
    elif "fill" in op or "text" in op:
        el = node("Edit", "Total")
    elif op == "select":
        el = node("ComboBox", "Sort")
    elif op in ("press radio", "press desktop icon"):
        el = node("RadioButton" if op == "press radio" else "ListItem", "A", invokable=True)
    else:
        el = node(invokable=True)
    field = {"id": 1, "kind": "fill", "role": "field", "label": "Total", "sid": 1}
    win.elements, win._read_as = {1: el}, {}
    put(win, _shortcut_of=lambda keys: el)

    def fill():
        return app._fill_field(win, field, "hi")

    def pressed(role="button"):
        return press(win, el, role)
    do = {"press": pressed, "press in front": pressed, "press python read": pressed, "press radio": lambda: pressed("radio"),
          "press desktop icon": lambda: pressed("listitem"), "press terminal": lambda: pressed("terminal"),
          "press off screen": lambda: win.act({"id": 1, "kind": "click", "role": "button", "where": "off screen"}),
          "fill": fill, "web fill": fill, "fill in front": fill, "fill python read": fill,
          "window act fill": lambda: win.act({**field}, text="hi"),
          "select": lambda: choose(win, el, "Oldest"),
          "shortcut": lambda: app._press_combo(win, HWND, ["ctrl", "s"]),
          "real click": lambda: win._real_click_at(50, 60),
          "real key": lambda: app._real_key(win, ["ctrl", "s"]),
          "real text 70": lambda: app._type_real(win, el, "a" * 70),
          "real text lines": lambda: app._type_real(win, el, "a\nb"),
          "post key": lambda: app._send_posted(win, FIELD, key="enter"),
          "post text": lambda: app._send_posted(win, FIELD, text="hi"),
          "posted long": lambda: app._send_posted(win, FIELD, text="hi" * 40)}[op]
    try:
        end = ["gave", repr(do())]
    except Exception as e:
        end = ["raised", type(e).__name__, str(e)]
    return [*notes, end, ["state", win.control_why, str(win._rung), bool(getattr(win, "_took_over", False))]]


def _app_type(who, answer, request, monkeypatch) -> list:
    """app_type as a run calls it, into a field, with the choice made from the settings."""
    from cuse.tools import app
    ctx, keys = request.getfixturevalue("ctx"), request.getfixturevalue("keys")
    ctx.config.desktop = SETTINGS[who]
    monkeypatch.setattr(app, "_keyboard_in_field", lambda *a: contextlib.nullcontext(("", 0)))
    asked = []

    def by_control(kind):
        def does(self, what):
            if self.acts != "control":
                return False
            keys["sent"].append((f"control {kind}", what))
            asked.append(kind)
            if answer == "stops" and len(asked) == 2:
                raise app.control_act.Stopped("interrupted")
            return answer in ("yes", "stops") or answer == "text only" and kind == "text"
        return does
    # Here and not in FakeWindow, so that the scenes are the same whoever asks, the tool or the window.
    monkeypatch.setattr(FakeWindow, "real_text", by_control("text"), raising=False)
    monkeypatch.setattr(FakeWindow, "real_key", by_control("key"), raising=False)
    r = call(ctx, "app_type", text="Item\tCost")
    return [*(s if isinstance(s, tuple) else (s,) for s in keys["sent"]), [r.ok, r.text]]


def _by_hand(own, who, answer, monkeypatch) -> list:
    """Three keys by sight (screen._by_hand), with and without cuse's own desktop."""
    from agent import primitives
    from agent.native import control_tree, own as own_windows, sight
    from cuse.tools import own_desktop, screen
    notes = []
    client = _client(BY_HAND[answer])
    client.call = _noting(client, lambda *what: notes.append(what))
    active, control = OWN[own]
    monkeypatch.setattr(control_tree, "_client", client)
    monkeypatch.setattr(control_tree, "_down_until", 0.0)
    monkeypatch.setattr(own_desktop, "_active", active)
    monkeypatch.setattr(own_desktop, "_control", control)
    for name in ("check_unlocked", "check_turn", "wait_for_pause", "stop_asked"):
        monkeypatch.setattr(primitives, name, lambda name=name: notes.append(f"{name}?"))
    monkeypatch.setattr(own_windows, "refuse_keys", lambda: notes.append("own keys?"))
    monkeypatch.setattr(sight, "foreground", lambda: 5)
    monkeypatch.setattr(screen, "_where", lambda s: "it")
    monkeypatch.setattr(screen, "_admin_note", lambda: "")
    ctx = SimpleNamespace(config=SimpleNamespace(desktop=SETTINGS[who], browser={}), state={})
    done, refusal = screen._by_hand(ctx, SimpleNamespace(hwnd=5), [("key", {"keys": k}) for k in "abc"])
    return [*notes, [done, refusal and refusal.text]]

"""Act or wait (internal notes, FF-020): a settling window is watched, not only polled.

app._settle keeps reading while the read says the app is working (a chat still writing, a
progress bar moving or come into view) and, at its cap, marks a read that may still be loading;
one Jev question decides that only when the read's own signals say nothing. screen._settled does
not count a caret's blink as a change and keeps settling while a small area turns (a spinner).
Stand-ins only: no window, no input; runs on any platform.
"""
import time
from types import SimpleNamespace as NS

import pytest
from PIL import Image, ImageDraw

from cuse.config import Config
from cuse.tools import app, app_render, screen


def _cfg(**values):
    cfg = Config()
    cfg.limits = {k.replace("__", "."): v for k, v in values.items()}
    return cfg


# ------------------------------------------------------------------ app._settle

class Win:
    """A window that gives the reads it is handed, then the last one again."""

    def __init__(self, *reads):
        self.reads, self.n = list(reads), 0

    def observe(self):
        r = self.reads[min(self.n, len(self.reads) - 1)]
        self.n += 1
        return dict(r, controls=[])


@pytest.fixture
def desk(monkeypatch):
    monkeypatch.setattr(app, "DESKTOP", NS(exists=lambda h: True, pid=lambda h: 7, app_of=lambda h: "x"),
                        raising=False)
    monkeypatch.setattr(app, "_fill_values", lambda w, s: None)
    monkeypatch.setattr(app, "_register", lambda *a, **k: None)
    monkeypatch.setattr(app, "_sleep", lambda s: None)
    monkeypatch.setattr(app, "SETTLE_CAP", 0.3)


def _ctx(before_progress=None, checker=None, **limits_):
    state = {"family": {"checker": checker} if checker else {}}
    if before_progress is not None:
        state["app_seen"] = {"hwnd": 1, "state": {"progress": before_progress}}
    return NS(state=state, config=_cfg(**limits_))


def test_two_reads_that_agree_end_the_settle_when_nothing_says_working(desk):
    win = Win({"fingerprint": "b"})
    state = app._settle(_ctx(), 1, win, "a")
    assert state["fingerprint"] == "b" and win.n == 2 and "loading" not in state


def test_a_chat_still_writing_keeps_the_window_read(desk):
    win = Win({"fingerprint": "b", "busy": True}, {"fingerprint": "b", "busy": True},
              {"fingerprint": "b", "busy": True}, {"fingerprint": "b"})
    state = app._settle(_ctx(), 1, win, "a")
    assert win.n == 4 and not state.get("busy") and "loading" not in state     # agreed once busy went


def test_a_moving_progress_bar_keeps_the_window_read_and_a_still_one_does_not(desk):
    win = Win({"fingerprint": "b", "progress": [10.0]}, {"fingerprint": "b", "progress": [40.0]},
              {"fingerprint": "b", "progress": [100.0]}, {"fingerprint": "b", "progress": [100.0]})
    app._settle(_ctx(before_progress=[]), 1, win, "a")
    assert win.n == 4
    gauge = Win({"fingerprint": "b", "progress": [62.0]})                          # a storage gauge
    app._settle(_ctx(before_progress=[62.0]), 1, gauge, "a")
    assert gauge.n == 2


def test_an_indeterminate_bar_that_came_into_view_holds_the_settle_until_it_goes(desk):
    win = Win({"fingerprint": "b", "progress": [None]}, {"fingerprint": "b", "progress": [None]},
              {"fingerprint": "b", "progress": [None]}, {"fingerprint": "b", "progress": []})
    app._settle(_ctx(before_progress=[]), 1, win, "a")
    assert win.n == 4                                                           # the read after it went
    there = Win({"fingerprint": "b", "progress": [None]})                       # it was there before
    app._settle(_ctx(before_progress=[None]), 1, there, "a")
    assert there.n == 2


def test_the_cap_still_ends_it_and_marks_the_read_as_loading(desk, slow):
    moving = _Endless(lambda n: {"fingerprint": "b", "progress": [float(n)], "controls": []})
    t = time.monotonic()
    state = app._settle(_ctx(before_progress=[]), 1, moving, "a")
    assert time.monotonic() - t < 2.0                                           # the cap, not longer
    assert state["loading"] == "a progress bar is moving"
    head = app_render.header(dict(state, title="Setup"), "setup")[0]
    assert "may still be loading (a progress bar is moving): read it again before acting" in head


def test_the_signals_switch_off_gives_the_old_settle(desk):
    win = Win({"fingerprint": "b", "busy": True})
    state = app._settle(_ctx(apps__settle_signals=0), 1, win, "a")
    assert win.n == 2 and "loading" not in state


class Jev:
    def __init__(self, p, jev=True):
        self.p, self.jev, self.asked = p, jev, []

    def has_jev(self):
        return self.jev

    def jev_p(self, question, facts):
        self.asked.append((question, facts))
        return self.p


class _Endless(Win):
    def __init__(self, read):
        self.read, self.n = read, 0

    def observe(self):
        self.n += 1
        return self.read(self.n)


def _never_settles():
    return _Endless(lambda n: {"fingerprint": str(n), "title": "Shop", "controls": []})


@pytest.fixture
def slow(monkeypatch):
    monkeypatch.setattr(app, "_sleep", lambda s: time.sleep(0.005))


def test_at_the_cap_a_window_still_changing_for_no_reason_is_put_to_jev_once(desk, slow):
    jev = Jev(0.9)
    state = app._settle(_ctx(checker=jev), 1, _never_settles(), "a")
    assert len(jev.asked) == 1 and "still loading" in jev.asked[0][0] and "Shop" in jev.asked[0][1]
    assert state["loading"].startswith("the window was still changing")
    jev = Jev(0.4)
    state = app._settle(_ctx(checker=jev), 1, _never_settles(), "a")
    assert len(jev.asked) == 1 and "loading" not in state


def test_no_question_without_jev_with_the_switch_off_or_when_the_window_settled(desk, slow):
    chat = Jev(0.9, jev=False)                                                   # a chat model only
    assert "loading" not in app._settle(_ctx(checker=chat), 1, _never_settles(), "a") and not chat.asked
    jev = Jev(0.9)
    app._settle(_ctx(checker=jev, apps__loading_question=0), 1, _never_settles(), "a")
    assert not jev.asked
    app._settle(_ctx(checker=jev), 1, Win({"fingerprint": "b"}), "a")             # settled early
    assert not jev.asked


def test_a_question_that_fails_leaves_the_read_as_it_is(desk, slow):
    class Broken(Jev):
        def jev_p(self, question, facts):
            raise RuntimeError("down")
    state = app._settle(_ctx(checker=Broken(0)), 1, _never_settles(), "a")
    assert state is not None and "loading" not in state


def test_a_working_read_at_the_cap_asks_no_question(desk, slow):
    jev = Jev(0.9)
    win = _Endless(lambda n: {"fingerprint": str(n), "busy": True, "controls": []})
    state = app._settle(_ctx(checker=jev), 1, win, "a")
    assert state["loading"] == "still writing" and not jev.asked


# ------------------------------------------------------------------ screen._settled

def _img(spinner_angle=None, caret=False, changed=False):
    image = Image.new("RGB", (400, 300), "white")
    d = ImageDraw.Draw(image)
    if changed:
        d.rectangle([20, 20, 200, 120], fill="black")
    if caret:
        d.rectangle([300, 200, 301, 230], fill="black")                           # 2 px wide
    if spinner_angle is not None:
        d.pieslice([180, 140, 210, 170], spinner_angle, spinner_angle + 90, fill="blue")
    return image


def _feed(monkeypatch, images):
    shots = iter(images)
    last = {}

    def capture(ctx_, hwnd, **_):
        try:
            last["i"] = next(shots)
        except StopIteration:
            pass
        return NS(image=last["i"], since=None, words=None, hwnd=7)
    monkeypatch.setattr(screen, "_capture", capture)


def test_a_caret_blink_is_not_the_window_moving(monkeypatch):
    before = NS(image=_img(), since=None, words=None, hwnd=7)
    blinks = [_img(changed=True, caret=n % 2 == 0) for n in range(200)]
    _feed(monkeypatch, blinks)
    monkeypatch.setattr(screen, "SETTLE", 2.0)
    t = time.monotonic()
    shot = screen._settled(NS(config=_cfg(sight__poll=0.01), state={}), before)
    assert shot is not None and time.monotonic() - t < 0.5                      # agreed despite the caret
    only_caret = [_img(caret=True)] * 50
    _feed(monkeypatch, only_caret)
    monkeypatch.setattr(screen, "SETTLE", 0.2)
    t = time.monotonic()
    screen._settled(NS(config=_cfg(sight__poll=0.01), state={}), before)
    assert time.monotonic() - t >= 0.19                                          # a caret alone: still as before


def test_a_turning_spinner_keeps_it_settling_until_it_stops(monkeypatch):
    before = NS(image=_img(), since=None, words=None, hwnd=7)
    frames = [_img(changed=True, spinner_angle=a * 45) for a in range(8)] + [_img(changed=True)] * 50
    _feed(monkeypatch, frames)
    monkeypatch.setattr(screen, "SETTLE", 3.0)
    ctx = NS(config=_cfg(sight__poll=0.01), state={})
    shot = screen._settled(ctx, before)
    assert shot.image.tobytes() == _img(changed=True).tobytes()     # the spinner had gone
    assert not ctx.state["screen"].get("loading")


def test_a_spinner_still_turning_at_the_cap_says_so(monkeypatch):
    before = NS(image=_img(), since=None, words=None, hwnd=7)
    _feed(monkeypatch, [_img(changed=True, spinner_angle=(a * 45) % 360) for a in range(10_000)])
    monkeypatch.setattr(screen, "SETTLE", 0.3)
    ctx = NS(config=_cfg(sight__poll=0.01), state={})
    t = time.monotonic()
    screen._settled(ctx, before)
    assert time.monotonic() - t < 1.0 and ctx.state["screen"]["loading"] is True
    from agent.native import sight
    monkeypatch.setattr(sight, "ocr_regions", lambda image: [])
    _, _, whole = screen._after(ctx, before)
    assert whole and "still turning" in ctx.state["screen"]["change"]


def test_the_sight_switch_off_ends_on_two_agreeing_captures_as_before(monkeypatch):
    before = NS(image=_img(), since=None, words=None, hwnd=7)
    _feed(monkeypatch, [_img(changed=True, spinner_angle=(a * 45) % 360) for a in range(10_000)])
    monkeypatch.setattr(screen, "SETTLE", 2.0)
    ctx = NS(config=_cfg(sight__poll=0.01, sight__settle_signals=0), state={})
    t = time.monotonic()
    screen._settled(ctx, before)
    assert time.monotonic() - t < 0.5 and not ctx.state.get("screen", {}).get("loading")

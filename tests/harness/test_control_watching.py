"""Unified control, phase 5 part 3: the screen tools watch a window, and wait for it to settle after an action, through control.
control is faked at its client; nothing here looks at a real window or sends input."""
import mmap
import sys
import threading
import time

import pytest
from PIL import Image, ImageDraw

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows device layer")

from agent import primitives  # noqa: E402
from agent.native import control_sight, control_tree, sight  # noqa: E402
from cuse.config import Config  # noqa: E402
from cuse.control_client import ControlError  # noqa: E402
from cuse.tools import screen  # noqa: E402
from cuse.types import Context  # noqa: E402

HWND, RECT = 0x1A2B, (100, 50, 500, 350)
BOTH = {"reads": "control", "looks": "control"}


def picture(changed=False):
    image = Image.new("RGB", (400, 300), (250, 240, 230))
    if changed:
        ImageDraw.Draw(image).rectangle([200, 200, 299, 259], fill="black")
    return image


class Client:
    """control's client. `watch` compares what it is given with `now` once, as the real one does with its last picture."""

    def __init__(self):
        self.calls, self.now, self.fails, self.rect, self.more = [], picture(), {}, RECT, {}
        self.lines, self.closed, self.timeout = [], 0, 120.0
        self.hang = None

    def another(self):
        self.lines.append(self)
        return self

    def close(self):
        self.closed += 1

    def hang_up(self):
        self.hang.set()

    def named(self, action):
        return [args for a, args in self.calls if a == action]

    def call(self, action, **args):
        self.calls.append((action, args))
        if action in self.fails:
            raise self.fails[action]
        left, top, right, bottom = args["region"]
        ox, oy = left - RECT[0], top - RECT[1]
        now = self.now.crop((ox, oy, ox + right - left, oy + bottom - top))
        data = {"window": {}, "box": [left, top, right, bottom], "dpi": 144, "drawn_by": "window", "passwords": []}
        if action == "watch":
            if self.hang:
                self.hang.wait(10)
                raise ControlError("connection_lost", "hung up")
            before = now
            if args.get("before_from"):
                with mmap.mmap(-1, now.width * now.height * 4, tagname=args["before_from"]) as m:
                    before = Image.frombytes("RGB", now.size, m[:], "raw", "BGRX")
            box = sight.changed_box(before, now)
            changed = sight.changed(before, now)
            data |= {"changed": changed, "met": changed, "frames": 3}
            if box:
                data["changed_box"] = [box[0] + left, box[1] + top, box[2] + left, box[3] + top]
        if args.get("pixels_to"):
            raw = now.convert("RGBA").tobytes("raw", "BGRA")
            with mmap.mmap(-1, len(raw), tagname=args["pixels_to"]) as m:
                m[:] = raw
        if args.get("words") and data["changed"] or args.get("text") and action == "watch":
            data["items"] = [{"text": "Saved", "box": [310, 260, 380, 280]}]
        if args.get("shapes") and action == "watch" and data["changed"]:
            data["shapes"] = [[300, 250, 400, 310]]
        return {"data": {**data, **self.more}}


@pytest.fixture
def control(monkeypatch):
    client = Client()
    monkeypatch.setattr(control_tree, "_client", client)
    monkeypatch.setattr(control_tree, "_down_until", 0.0)
    monkeypatch.setattr(primitives, "_shown", lambda h: True)
    monkeypatch.setattr(primitives, "window_rect", lambda h: client.rect)
    return client


@pytest.fixture
def no_python(monkeypatch):
    def forbidden(*a, **k):
        raise AssertionError("cuse's own code looked")
    for name in ("capture", "password_boxes", "ocr_regions", "edge_regions"):
        monkeypatch.setattr(sight, name, forbidden)
    monkeypatch.setattr(primitives, "window_pixels", forbidden)


def context(tmp_path, **desktop):
    cfg = Config()
    cfg.desktop = desktop
    return Context(goal="", session=None, workdir=tmp_path, config=cfg)


def before():
    return sight.Shot(HWND, 7, "Paint", RECT, 144, picture(), words=[("Unsaved", (20, 20, 80, 40))], shapes=[])


# ---------------------------------------------------------------- after an action

def test_the_wait_after_an_action_is_one_call(control, no_python, tmp_path):
    ctx, was = context(tmp_path, **BOTH), before()
    screen._st(ctx)["ocr"] = was.words
    control.now = picture(changed=True)
    after, there, whole = screen._after(ctx, was, (190, 190, 210, 210))
    assert [a for a, _ in control.calls] == ["watch"]
    asked = control.calls[0][1]
    assert (asked["until"], asked["region"], asked["timeout_ms"], asked["every_ms"]) == ("settled", list(RECT), 450, 60)
    assert there and whole and after.image.tobytes() == picture(changed=True).tobytes()
    assert after.words == [("Saved", (210, 210, 280, 230))] and after.shapes == [(200, 200, 300, 260)]
    s = screen._st(ctx)
    assert s["shot"] is after and s["ocr"] == after.words
    assert s["change"] == ' Changed area: 200,200 to 300,260. Text: new "Saved" at 245,220; "Unsaved" is gone.'


def test_a_change_elsewhere_is_not_one_at_the_target(control, no_python, tmp_path):
    control.now = picture(changed=True)
    _, there, whole = screen._after(context(tmp_path, **BOTH), before(), (10, 10, 30, 30))
    assert whole and not there


def test_nothing_changed(control, no_python, tmp_path):
    ctx = context(tmp_path, **BOTH)
    after, there, whole = screen._after(ctx, before())
    assert not there and not whole and screen._st(ctx)["change"] == "" and "stale" not in screen._st(ctx)
    assert len(control.calls) == 1


def test_password_fields_stay_black_after_an_action(control, no_python, tmp_path):
    control.now, control.more = picture(changed=True), {"passwords": [[140, 80, 220, 120]]}
    after, _, _ = screen._after(context(tmp_path, **BOTH), before())
    assert after.checked and after.image.crop((40, 30, 120, 70)).getcolors() == [(80 * 40, (0, 0, 0))]


@pytest.mark.parametrize("why", ["older control", "another size", "moved size before", "too late"])
def test_what_control_cannot_watch_is_looked_at_as_before(control, no_python, tmp_path, monkeypatch, why):
    if why == "older control":
        control.fails["watch"] = ControlError("invalid_args", "unknown action 'watch'", False)
    elif why == "another size":
        control.more = {"resized": True, "changed": True, "met": False}
    elif why == "moved size before":
        control.rect = (100, 50, 480, 350)
    else:
        control.fails["watch"] = ControlError("layer_unavailable", "the window does not respond")
    control.now = picture(changed=True)
    monkeypatch.setattr(screen, "SETTLE", 0.3)
    after, _, whole = screen._after(context(tmp_path, **BOTH), before())
    assert whole and control.named("look") and after.image.width in (400, 380)


@pytest.mark.parametrize("desktop", [{}, {"looks": "control"}, {"reads": "control"}])
def test_off_unless_both_are_control(control, tmp_path, monkeypatch, desktop):
    monkeypatch.setattr(sight, "capture", lambda h, **kw: before())
    monkeypatch.setattr(screen, "SETTLE", 0.05)
    screen._after(context(tmp_path, **desktop), before())
    assert control.calls == []


# ---------------------------------------------------------------- screen_watch

@pytest.fixture
def watch(control, no_python, tmp_path, monkeypatch):
    monkeypatch.setattr(screen, "_where", lambda s: "Paint")
    ctx = context(tmp_path, **BOTH)
    screen._st(ctx)["shot"] = before()

    def run(**args):
        return screen.screen_watch(args, ctx)
    run.ctx = ctx
    return run


def test_watch_until_change(control, watch):
    control.more = {"met": True, "changed": True}
    r = watch(region="10,20,100,50", until="change", every_ms=200, max_seconds=7)
    asked = control.named("watch")[0]
    assert asked["region"] == [110, 70, 210, 120] and asked["until"] == "changed" and asked["every_ms"] == 200
    assert 6000 < asked["timeout_ms"] <= 7000 and "pixels_to" not in asked
    assert r.ok and r.data["met"] and r.data["frames"] == 3 and "it changed" in r.text
    assert control.closed == 1 and control.timeout > 7       # a line of its own, so other calls go on


def test_watch_that_ends_without_it(control, watch):
    control.more = {"met": False}
    r = watch(until="still", max_seconds=1)
    asked = control.named("watch")[0]
    assert (asked["until"], asked["still_ms"]) == ("still", 1000)
    assert r.ok and not r.data["met"] and r.changed is False and len(control.named("watch")) == 1


def test_watch_until_words_show(control, watch):
    control.more = {"met": True}
    r = watch(until="text:saved", max_seconds=5)
    asked = control.named("watch")[0]
    assert (asked["until"], asked["text"]) == ("text", "saved")
    assert "'saved' shows" in r.text and "Text there now: Saved" in r.text


def test_a_description_is_judged_by_the_model_only_when_the_picture_changed(control, watch, monkeypatch):
    seen = []
    monkeypatch.setattr(screen, "sending", lambda ctx, shot=None: True)

    def vision(ctx, image, prompt, **kw):
        seen.append(image.getpixel((250, 230)))
        control.now = picture(changed=True)
        return "yes" if len(seen) == 2 else "no"
    monkeypatch.setattr(screen, "ask_vision", vision)
    r = watch(until="the dialog closes", max_seconds=5)
    assert seen == [(250, 240, 230), (0, 0, 0)] and "seen: the dialog closes" in r.text
    assert [("before_from" in a, a["until"]) for a in control.named("watch")] == [(True, "changed")]


def test_a_window_that_changed_size_is_watched_on_in_its_new_one(control, watch, monkeypatch):
    real, answers = control.call, iter([{"resized": True, "changed": True, "met": False}, {"met": True}])

    def call(action, **args):
        if action == "watch":
            control.more = next(answers)
        return real(action, **args)
    monkeypatch.setattr(control, "call", call)
    assert watch(until="still", max_seconds=5).data == pytest.approx({"frames": 6, "seconds": 0, "met": True}, abs=1)
    assert len(control.named("watch")) == 2


def test_a_change_of_size_is_a_change(control, watch):
    control.more = {"resized": True, "changed": True, "met": True}
    assert watch(until="change", max_seconds=5).data["met"]


def test_a_window_that_closed_ends_the_watch(control, watch):
    control.fails["watch"] = ControlError("not_found", "the window closed while it was watched")
    r = watch(until="change", max_seconds=5)
    assert "gone or cannot be seen" in r.text


def test_a_control_that_cannot_watch_leaves_it_to_cuse(control, watch):
    control.fails["watch"] = ControlError("invalid_args", "unknown action 'watch'", False)
    r = watch(until="still", every_ms=100, max_seconds=3)
    assert r.data["met"] and len(control.named("watch")) == 1 and len(control.named("look")) > 5


def test_a_stopped_run_does_not_wait_for_control(control, watch):
    control.hang = threading.Event()
    threading.Timer(0.3, watch.ctx.cancel.set).start()
    t = time.monotonic()
    r = watch(until="change", max_seconds=60)
    assert "the run was stopped" in r.text and time.monotonic() - t < 2 and control.hang.is_set()


# ---------------------------------------------------------------- the client

def test_hanging_up_ends_a_call_that_waits():
    import socket
    from cuse.control_client import Control
    with socket.create_server(("127.0.0.1", 0)) as server:
        line = Control(server.getsockname()[1], "token")
        line._session, failed = "s", []

        def call():
            try:
                line.call("watch", window="handle:0x1")
            except ControlError as e:
                failed.append(e.code)
        t = threading.Thread(target=call)
        t.start()
        there, _ = server.accept()
        there.settimeout(3)
        try:
            there.recv(10)
            line.hang_up()
            # The real control closes its side when the other hangs up, and only then does Windows wake the thread that
            # waits in recv. This one closes for the same reason and no other, so a hang_up that does nothing still fails.
            try:
                while there.recv(4096):
                    pass
            except TimeoutError:
                pytest.fail("the other side never heard the hang up")
            there.close()
            t.join(3)
            assert not t.is_alive() and failed == ["connection_lost"]
            server.settimeout(0.3)
            with pytest.raises(OSError):
                server.accept()         # a watch that was ended is not begun again
        finally:
            there.close()
            t.join(3)


def test_still_is_not_said_of_time_nobody_watched(control, watch, monkeypatch):
    def slow(action, **args):
        if action == "watch":
            time.sleep(1.2)
            raise ControlError("layer_unavailable", "the window does not respond")
        return Client.call(control, action, **args)
    monkeypatch.setattr(control, "call", slow)
    r = watch(until="still", every_ms=100, max_seconds=5)
    assert r.data["met"] and r.data["seconds"] >= 2.2

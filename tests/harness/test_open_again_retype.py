"""Repeats that a reworded call hides are stalls too (internal notes, FF-026, FF-027): the same
web address opened again within `run.open_again` seconds, and the same text typed `run.retype` times
by any typing tool. A reminder, never a stop and never a question."""
import itertools

from cuse import loop, typed
from cuse.tools import registry
from cuse.tools.registry import params
from cuse.types import Tool, ToolResult

from .test_loop import PLAN, done, go, only_core_and_test_tools, reminders, reply  # noqa: F401

_n = itertools.count()


def act(name, props):
    """An acting tool whose every call changes the surface, so the exact-repeat rule never fires."""
    registry.register(Tool(name=name, description=name, toolset="test", effect="act",
                           parameters=params(props, optional=tuple(props)),
                           run=lambda a, c: ToolResult(f"{name} ok", changed=True, signature=f"view{next(_n)}")))


def tools():
    act("browser_open", {"url": {"type": "string"}, "isolated": {"type": "boolean"}})
    act("app_fill", {"id": {"type": "integer"}, "text": {"type": "string"}})
    act("screen_type", {"text": {"type": "string"}})
    act("browser_fill_form", {"fields": {"type": "array"}})


def stalls(session):
    return [r["content"] for r in reminders(session) if "stall" in r["kinds"]]


def test_the_address_is_normalised():
    assert loop.open_address("Example.com") == loop.open_address("https://EXAMPLE.com/") == "https://example.com"
    assert loop.open_address("https://example.com/a/#top") == "https://example.com/a"
    assert loop.open_address("https://example.com/a") != loop.open_address("https://example.com/b")
    assert loop.open_address("") == ""


def test_opening_the_same_address_again_soon_is_a_stall_whatever_its_spelling(tmp_path):
    tools()
    out, _, s = go(tmp_path, reply(PLAN), reply(("browser_open", {"url": "shop.example.com/cart"})),
                   reply(("browser_open", {"url": "https://Shop.Example.com/cart/", "isolated": False})),
                   reply(done()))
    assert out.status == "done"
    found = stalls(s)
    assert found and "shop.example.com" in found[0] and "already open" in found[0], found


def test_another_address_or_after_the_window_is_not(tmp_path, monkeypatch):
    tools()
    out, _, s = go(tmp_path, reply(PLAN), reply(("browser_open", {"url": "https://a.example.com"})),
                   reply(("browser_open", {"url": "https://b.example.com"})), reply(done()))
    assert not stalls(s)
    import time as real

    class Later:                        # loop's clock, a minute on at every look
        t = real.monotonic()

        def __getattr__(self, name):
            return getattr(real, name)

        def monotonic(self):
            Later.t += 60
            return Later.t
    monkeypatch.setattr(loop, "time", Later())
    out, _, s = go(tmp_path, reply(PLAN), reply(("browser_open", {"url": "https://a.example.com"})),
                   reply(("browser_open", {"url": "https://a.example.com"})), reply(done()))
    assert not [x for x in stalls(s) if "already open" in x]


def test_open_again_can_be_turned_off(tmp_path):
    tools()
    out, _, s = go(tmp_path, reply(PLAN), reply(("browser_open", {"url": "https://a.example.com"})),
                   reply(("browser_open", {"url": "https://a.example.com/"})), reply(done()),
                   limits={"run.open_again": 0})
    assert not stalls(s)


SECRET_ISH = "Dear Sam, the launch moves to May 3"


def test_the_same_text_typed_by_three_tools_is_a_stall_that_never_shows_the_text(tmp_path):
    tools()
    out, _, s = go(tmp_path, reply(PLAN), reply(("app_fill", {"id": 3, "text": SECRET_ISH})),
                   reply(("screen_type", {"text": SECRET_ISH + "  "})),
                   reply(("browser_fill_form", {"fields": [{"id": 1, "text": SECRET_ISH}]})), reply(done()))
    assert out.status == "done"
    found = stalls(s)
    assert found and "same text" in found[0] and "3 times" in found[0] and "browser_fill_form" in found[0]
    assert all(SECRET_ISH not in x for x in found)
    assert SECRET_ISH not in (s.dir / "events.jsonl").read_text(encoding="utf-8")      # nowhere in the log


def test_twice_is_not_a_stall_by_default_and_the_limit_moves(tmp_path):
    tools()
    script = [reply(PLAN), reply(("app_fill", {"id": 3, "text": "hunter2!pass"})),
              reply(("app_fill", {"id": 4, "text": "hunter2!pass"})), reply(done())]
    out, _, s = go(tmp_path, *script)
    assert not stalls(s)                                        # a password and its confirm field
    tools()
    script = [reply(PLAN), reply(("app_fill", {"id": 3, "text": "hunter2!pass"})),
              reply(("app_fill", {"id": 4, "text": "hunter2!pass"})), reply(done())]
    out, _, s = go(tmp_path, *script, limits={"run.retype": 2})
    assert [x for x in stalls(s) if "same text" in x]
    tools()
    script = [reply(PLAN)] + [reply(("app_fill", {"id": i, "text": "hunter2!pass"})) for i in range(4)] + [reply(done())]
    out, _, s = go(tmp_path, *script, limits={"run.retype": 0})
    assert not [x for x in stalls(s) if "same text" in x]


def test_short_texts_and_steps_in_one_list_count_once():
    assert typed.texts("do_steps", {"steps": [{"tool": "app_fill", "args": {"text": "abc"}},
                                              {"tool": "app_fill", "args": {"text": "abc"}},
                                              {"tool": "app_click", "args": {"label": "Go"}}]}) == ["abc"]
    assert typed.texts("app_click", {"label": "Send"}) == []
    assert typed.texts("browser_fill_form", {"fields": [{"text": "a"}, {"text": "b"}, {"text": "•••"}]}) == ["a", "b"]

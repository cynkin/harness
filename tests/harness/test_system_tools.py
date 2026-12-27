"""clipboard_read/write, screenshot and look: capture and model stood in; the clipboard restored."""
from types import SimpleNamespace

import pytest
from PIL import Image

from agent import clipboard
from cuse.config import Config, load
from cuse.tools import registry, system
from cuse.types import Context


@pytest.fixture
def ctx(tmp_path):
    return Context(goal="test", session=SimpleNamespace(dir=tmp_path / "session"), workdir=tmp_path, config=load())


def call(name, ctx, **args):
    return registry.get(name).run(args, ctx)


def test_clipboard_with_a_stand_in(ctx, monkeypatch):
    held = {"text": None}
    monkeypatch.setattr(clipboard, "read", lambda: held["text"])
    monkeypatch.setattr(clipboard, "write", lambda t: held.update(text=t) or True)
    assert "no text" in call("clipboard_read", ctx).text
    r = call("clipboard_write", ctx, text="hello there")
    assert r.ok and r.changed and "11 characters" in r.text
    assert "hello there" in call("clipboard_read", ctx).text
    monkeypatch.setattr(clipboard, "write", lambda t: False)
    assert not call("clipboard_write", ctx, text="x").ok


def test_clipboard_round_trip_restores_the_persons_text(ctx, real_clipboard):
    before = clipboard.read()
    if before is None:
        pytest.skip("the clipboard holds no text now; restoring an image or files is not possible here")
    try:
        assert call("clipboard_write", ctx, text="cuse test 123").ok
        assert "cuse test 123" in call("clipboard_read", ctx).text
    finally:
        clipboard.write(before)
    assert clipboard.read() == before


def test_screenshot_saves_under_the_session(ctx, tmp_path, monkeypatch):
    monkeypatch.setattr(system, "_capture", lambda target: Image.new("RGB", (64, 48), "white"))
    r = call("screenshot", ctx, target="screen")
    assert r.ok and "64x48" in r.text
    saved = list((tmp_path / "session" / "shots").glob("*.png"))
    assert len(saved) == 1 and str(saved[0]) in r.text
    assert not call("screenshot", ctx, target="desk").ok


def test_screenshot_without_a_session(tmp_path, monkeypatch):
    monkeypatch.setattr(system, "_capture", lambda target: Image.new("RGB", (10, 10)))
    monkeypatch.setattr(system.tempfile, "gettempdir", lambda: str(tmp_path))
    c = Context(goal="t", session=None, workdir=tmp_path, config=load())
    r = call("screenshot", c, target="window")
    assert r.ok and (tmp_path / "cuse-shots").exists()


def test_screenshot_failure_is_one_line(ctx, monkeypatch):
    def locked(target):
        raise OSError("screen grab failed")
    monkeypatch.setattr(system, "_capture", locked)
    r = call("screenshot", ctx, target="screen")
    assert not r.ok and "screen grab failed" in r.text


def test_look_asks_the_vision_model(ctx, monkeypatch):
    asked = {}
    monkeypatch.setattr(system, "_capture", lambda target: Image.new("RGB", (32, 32)))

    def ask(model, image, question):
        asked.update(model=model, question=question)
        return "  A blue   button labelled OK. "
    monkeypatch.setattr(system, "_ask", ask)
    ctx.config.models["vision"] = ["ollama:some-vlm"]
    r = call("look", ctx, question="What button is shown?")
    assert r.ok and "A blue button labelled OK." in r.text
    assert asked == {"model": "some-vlm", "question": "What button is shown?"}
    monkeypatch.setattr(system, "_ask", lambda *a: "")
    assert not call("look", ctx, question="x").ok


def test_look_without_a_vision_model(ctx, monkeypatch):
    ctx.config = Config(models={"driver": ["deepseek:deepseek-flash"]})
    r = call("look", ctx, question="anything")
    assert not r.ok and "no vision model" in r.text


def test_available_checks_config_and_host_and_caches(monkeypatch):
    from agent import ollama
    calls = []
    monkeypatch.setattr(system, "_ready", {"at": -1e9, "ok": False})
    monkeypatch.setattr("cuse.config.load", lambda: Config(models={"vision": ["ollama:vlm"]}))
    monkeypatch.setattr(ollama, "base", lambda: calls.append(1) or "http://h:11434")
    assert system.available() and system.available() and len(calls) == 1

    def down():
        calls.append(1)
        raise ollama.HostDown("no host")
    monkeypatch.setattr(system, "_ready", {"at": -1e9, "ok": False})
    monkeypatch.setattr(ollama, "base", down)
    assert not system.available() and not system.available() and len(calls) == 2
    monkeypatch.setattr(system, "_ready", {"at": -1e9, "ok": False})
    monkeypatch.setattr("cuse.config.load", lambda: Config(models={"driver": ["deepseek:x"]}))
    assert not system.available()

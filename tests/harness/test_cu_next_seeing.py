"""computer-use-next.md section 2: richer descriptions, screenshots for drivers that can see, look."""
from types import SimpleNamespace

from PIL import Image

from cuse import driver_images
from cuse.config import Config
from cuse.types import Context


def _cfg(**limits):
    c = Config()
    c.limits.update(limits)
    return c


def test_wanted_only_for_vision_drivers_and_not_when_off():
    assert driver_images.wanted({"vision": True}, _cfg())
    assert not driver_images.wanted({}, _cfg())                     # DeepSeek Flash: nothing changes
    assert not driver_images.wanted({"vision": True}, _cfg(driver_images=0))


def _png(tmp_path, name, size=(3000, 1000)):
    p = tmp_path / name
    Image.new("RGB", size, (10, 20, 30)).save(p)
    return str(p)


def test_attach_sends_only_the_latest_picture_per_surface(tmp_path):
    a, b, c = _png(tmp_path, "a.png"), _png(tmp_path, "b.png"), _png(tmp_path, "c.png")
    events = [
        {"seq": 2, "type": "tool", "name": "screen_find", "data": {"image_path": a, "surface": "window 1"}},
        {"seq": 4, "type": "tool", "name": "screen_find", "data": {"image_path": b, "surface": "window 1"}},
        {"seq": 5, "type": "tool", "name": "screen_read", "data": {"image_path": c, "surface": "window 2"}},
        {"seq": 6, "type": "tool", "name": "app_read", "data": {}},
    ]
    entries = [(1, {"role": "assistant", "tool_calls": [{"id": "x"}]}), (2, {"role": "tool", "content": "a"}),
               (3, {"role": "assistant", "tool_calls": [{"id": "y"}, {"id": "z"}, {"id": "w"}]}),
               (4, {"role": "tool", "content": "b"}), (5, {"role": "tool", "content": "c"}),
               (6, {"role": "tool", "content": "d"}), (7, {"role": "user", "content": "go on"})]
    out = driver_images.attach(entries, events)
    images = [m for m in out if isinstance(m.get("content"), list)]
    assert len(images) == 1                                     # one user message after the tool block
    parts = images[0]["content"]
    assert [p["type"] for p in parts] == ["text", "image_url", "text", "image_url"]
    # It comes after every tool result of its block, never between them (the API needs that).
    i = out.index(images[0])
    assert out[i - 1]["content"] == "d" and out[i + 1]["content"] == "go on"
    # The long edge is capped.
    import base64, io
    raw = base64.b64decode(parts[1]["image_url"]["url"].split(",", 1)[1])
    assert max(Image.open(io.BytesIO(raw)).size) == driver_images.LONG_EDGE


def test_attach_without_pictures_is_the_history_unchanged():
    entries = [(1, {"role": "user", "content": "hi"})]
    assert driver_images.attach(entries, []) == [{"role": "user", "content": "hi"}]


def _ctx(tmp_path, sees=True, send="window"):
    cfg = Config()
    cfg.screen = {"send": send}
    ctx = Context(goal="", session=SimpleNamespace(dir=tmp_path), workdir=tmp_path, config=cfg)
    ctx.state["driver_sees"] = sees
    return ctx


def test_offer_image_respects_send_never_and_the_password_check(tmp_path):
    from cuse.tools import screen
    shot = SimpleNamespace(hwnd=7, checked=True, image=Image.new("RGB", (20, 20)))
    data = screen.offer_image(_ctx(tmp_path), shot, {})
    assert data["surface"] == "window 7" and data["image_path"].endswith(".png")
    assert "image_path" not in screen.offer_image(_ctx(tmp_path, send="never"), shot, {})
    assert "image_path" not in screen.offer_image(_ctx(tmp_path, sees=False), shot, {})
    unchecked = SimpleNamespace(hwnd=7, checked=False, image=Image.new("RGB", (20, 20)))
    assert "image_path" not in screen.offer_image(_ctx(tmp_path), unchecked, {})


def test_description_is_purposeful(tmp_path):
    from cuse.tools import screen
    from agent.native.sight import Region
    ctx = _ctx(tmp_path)
    ctx.state["plan"] = [{"text": "open the export dialog", "status": "in_progress"}]
    screen._st(ctx)["last_description"] = "a blank canvas"
    prompt = screen.describe_prompt(ctx, "where is Export?", [Region(3, (0, 0, 10, 10), "ocr", "Export")])
    assert "open the export dialog" in prompt and "a blank canvas" in prompt and "changed" in prompt
    assert "3" in prompt and "dialog, banner or overlay" in prompt
    assert screen.ANSWER_TOKENS == 400


def test_look_modes_route(monkeypatch, tmp_path):
    from cuse.tools import app, screen, system
    from cuse.types import ToolResult
    calls = []
    monkeypatch.setattr(app, "app_read", lambda a, c: calls.append(("tree", a)) or ToolResult("[1] button \"Go\""))
    monkeypatch.setattr(screen, "screen_find", lambda a, c: calls.append(("marks", a)) or ToolResult("Looked\nmarks 1 2"))
    monkeypatch.setattr(screen, "screen_read", lambda a, c: calls.append(("read", a)) or ToolResult("described"))
    ctx = _ctx(tmp_path)
    assert system.look({"mode": "tree", "window": 2}, ctx).text.startswith("[1]")
    assert system.look({"mode": "marks"}, ctx).text.endswith("marks 1 2")
    r = system.look({"mode": "screenshot", "question": "what is here?"}, ctx)
    assert r.text.startswith("described") and "marks 1 2" in r.text
    assert [c[0] for c in calls] == ["tree", "marks", "marks", "read"]
    assert not system.look({"mode": "x"}, ctx).ok

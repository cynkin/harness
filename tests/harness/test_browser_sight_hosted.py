"""browser_look / browser_point with a hosted vision model (docs/designs/captcha.md, "Vision model").
Fakes only: no network, no browser."""
from types import SimpleNamespace

import pytest
from PIL import Image

from cuse.config import Config
from cuse.tools import browser_sight, system


class FakeModel:
    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def chat(self, messages, tools=None, **kw):
        self.calls.append((messages, kw))
        return SimpleNamespace(content=self.answer)


def config(chain):
    return Config(models={"vision": chain, "driver": ["deepseek:deepseek-flash"]},
                  providers={"deepseek": {"url": "https://example.invalid/v1", "key_env": "X"},
                             "other": {"url": "https://example.invalid/v1", "key_env": "Y"},
                             "ollama": {"url": "http://127.0.0.1:11434/v1"}})


@pytest.fixture
def rig(monkeypatch, tmp_path):
    img = Image.new("RGB", (400, 200), "white")
    monkeypatch.setattr(browser_sight.web, "_page", lambda ctx: object())
    monkeypatch.setattr(browser_sight, "_shot", lambda page: (img, 1.0))
    made = []

    def build(spec, cfg):
        made.append(spec)
        return build.fake
    monkeypatch.setattr(system, "_hosted_model", build)
    build.fake = FakeModel("a red square")
    build.made = made

    def ctx(chain):
        return SimpleNamespace(config=config(chain), workdir=str(tmp_path), state={})
    return SimpleNamespace(build=build, ctx=ctx, img=img)


def test_look_asks_the_hosted_model_with_the_picture_and_the_question(rig):
    r = browser_sight.browser_look({"question": "what colour?"}, rig.ctx(["deepseek:deepseek-flash"]))
    assert r.ok and "a red square" in r.text
    assert rig.build.made == ["deepseek:deepseek-flash"]
    messages, _ = rig.build.fake.calls[0]
    parts = messages[0]["content"]
    assert any(p["type"] == "text" and "what colour?" in p["text"] for p in parts)
    assert any(p["type"] == "image_url" and p["image_url"]["url"].startswith("data:image/png;base64,")
               for p in parts)


def test_only_the_first_usable_vision_model_sees_the_picture(rig):
    browser_sight.browser_look({"question": "q"}, rig.ctx(["deepseek:a", "other:b"]))
    assert rig.build.made == ["deepseek:a"]


def test_point_parses_x_y_and_scales_to_the_image(rig):
    rig.build.fake.answer = "200,100"
    x, y, said = browser_sight._where("the box", rig.img, 2.0, config(["deepseek:m"]))
    assert (x, y) == (100.0, 50.0) and "the box" in said
    assert "400x200" in rig.build.fake.calls[0][0][0]["content"][0]["text"]


@pytest.mark.parametrize("reply", ["401,100", "100,201", "-1,5", "left of the box", "100", ""])
def test_point_refuses_a_reply_that_is_not_a_point_inside_the_picture(rig, reply):
    rig.build.fake.answer = reply
    with pytest.raises(ValueError):
        browser_sight._where("the box", rig.img, 1.0, config(["deepseek:m"]))


def test_point_accepts_parentheses(rig):
    rig.build.fake.answer = "(10, 20)"
    assert browser_sight._where("t", rig.img, 1.0, config(["deepseek:m"]))[:2] == (10.0, 20.0)


def test_an_ollama_vision_role_keeps_the_ollama_path(rig, monkeypatch):
    seen = {}
    monkeypatch.setattr(system, "_ask", lambda model, img, q: seen.update(model=model) or "from ollama")
    r = browser_sight.browser_look({"question": "q"}, rig.ctx(["ollama:qwen"]))
    assert "from ollama" in r.text and seen["model"] == "qwen" and rig.build.made == []

    from agent import vision
    monkeypatch.setattr(vision, "locate", lambda img, spec: (30.0, 40.0))
    assert browser_sight._where("t", rig.img, 1.0, config(["ollama:qwen"]))[:2] == (30.0, 40.0)
    assert rig.build.made == []


def test_no_vision_role_gives_the_old_message(rig):
    cfg = Config(models={"driver": ["deepseek:deepseek-flash"]}, providers={})
    r = browser_sight.browser_look({"question": "q"}, SimpleNamespace(config=cfg, workdir=".", state={}))
    assert not r.ok and "no vision model is set" in r.text


def test_available_counts_a_hosted_model_without_a_ping(monkeypatch):
    import cuse.config
    monkeypatch.setattr(cuse.config, "load", lambda *a, **k: config(["deepseek:deepseek-flash"]))
    import agent.ollama as ollama
    monkeypatch.setattr(ollama, "base", lambda: (_ for _ in ()).throw(AssertionError("pinged")))
    monkeypatch.setattr(system, "_ready", {"at": -1e9, "ok": False})
    assert system.available() is True

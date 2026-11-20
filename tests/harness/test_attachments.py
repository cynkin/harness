"""Attachments (the app's composer) and images read through the vision model."""
import base64
from types import SimpleNamespace as NS

from cuse.config import Config
from cuse.tools import files, screen


def test_an_image_is_read_by_the_vision_role(tmp_path, monkeypatch):
    from PIL import Image
    Image.new("RGB", (20, 10), "white").save(tmp_path / "a.png")
    cfg = Config(root=tmp_path)
    cfg.models["vision"] = ["x:y"]
    asked = []
    monkeypatch.setattr(screen, "ask_vision", lambda ctx, im, prompt: asked.append(prompt) or "a white box")
    r = files._read_image(tmp_path / "a.png", NS(config=cfg), "is it white?")
    assert r.ok and "a white box" in r.text and asked[0].startswith("is it white?")
    cfg.models["vision"] = []
    assert not files._read_image(tmp_path / "a.png", NS(config=cfg)).ok


def test_an_attachment_lands_in_the_working_folder(tmp_path):
    from cuse.app import server
    app = NS(config=lambda: Config(root=tmp_path), runs=NS(workdir=lambda cfg: tmp_path))
    body = {"name": "../notes?.txt", "data": base64.b64encode(b"hello").decode(), "workdir": str(tmp_path)}
    first = server.add_attachment(app, body)
    second = server.add_attachment(app, body)
    assert first["path"] == "attachments/.._notes_.txt" or first["path"].startswith("attachments/")
    assert (tmp_path / first["path"]).read_bytes() == b"hello" and second["path"] != first["path"]
    assert (tmp_path / "attachments").resolve() in (tmp_path / first["path"]).resolve().parents

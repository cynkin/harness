"""Attached images reach a driver that sees (docs/designs/multimodal.md, section 2)."""
from PIL import Image

from cuse import driver_images


def test_an_attached_image_becomes_an_image_part(tmp_path):
    (tmp_path / "attachments").mkdir()
    Image.new("RGB", (40, 30), "red").save(tmp_path / "attachments" / "shot.png")
    (tmp_path / "attachments" / "notes.txt").write_text("x", encoding="utf-8")
    m = {"role": "user", "content": "What is this?\n\nAttached: attachments/shot.png, attachments/notes.txt"}
    got = driver_images.with_attached(m, tmp_path)
    assert got is not m and isinstance(m["content"], str)          # the log's message is untouched
    assert got["content"][0] == {"type": "text", "text": m["content"]}
    assert len(got["content"]) == 2 and got["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert driver_images.with_attached(m, tmp_path) == got          # the same each step: the cache holds


def test_no_image_or_a_missing_file_leaves_the_message(tmp_path):
    for content in ("plain request", "See\n\nAttached: attachments/notes.txt", "See\n\nAttached: gone.png"):
        m = {"role": "user", "content": content}
        assert driver_images.with_attached(m, tmp_path) is m
    tool = {"role": "tool", "content": "\n\nAttached: x.png"}
    assert driver_images.with_attached(tool, tmp_path) is tool


def test_attach_adds_them_in_the_history(tmp_path):
    Image.new("RGB", (10, 10), "blue").save(tmp_path / "a.png")
    entries = [(1, {"role": "system", "content": "s"}), (2, {"role": "user", "content": "go\n\nAttached: a.png"})]
    out = driver_images.attach(entries, [], tmp_path)
    assert isinstance(out[1]["content"], list) and out[1]["content"][1]["type"] == "image_url"

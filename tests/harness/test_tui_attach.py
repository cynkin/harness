"""Files and pictures in the terminal (multimodal.md 6): /attach, /paste and @path give the request
the app's "Attached:" line, so images reach a seeing driver and media turns the media tools on."""
from PIL import Image

from cuse import driver_images, loop
from cuse.config import Config
from cuse.tui import attach, commands


class Conv:
    def __init__(self, tmp_path):
        self.cfg, self.workdir, self.running = Config(root=tmp_path), tmp_path / "work", False
        self.workdir.mkdir()
        self.said, self.files = [], []

    def say(self, text, style="muted"):
        self.said.append(str(text))


def test_a_file_inside_is_named_and_one_outside_is_copied(tmp_path):
    work = tmp_path / "work"
    (work / "sub").mkdir(parents=True)
    (work / "sub" / "a.pdf").write_bytes(b"%PDF")
    (tmp_path / "memo.wav").write_bytes(b"RIFF")
    assert attach.add("sub/a.pdf", work) == "sub/a.pdf"
    assert attach.add(tmp_path / "memo.wav", work) == "attachments/memo.wav"
    assert attach.add(tmp_path / "memo.wav", work) == "attachments/memo (1).wav"   # never overwrites
    assert (work / "attachments" / "memo.wav").read_bytes() == b"RIFF"


def test_paste_saves_the_clipboard_picture_or_copied_files(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    got = attach.paste(work, grab=lambda: Image.new("RGB", (8, 8), "red"))
    assert len(got) == 1 and got[0].startswith("attachments/pasted-") and (work / got[0]).is_file()
    (tmp_path / "x.png").write_bytes(b"png")
    assert attach.paste(work, grab=lambda: [str(tmp_path / "x.png"), str(tmp_path / "gone.png")]) == ["attachments/x.png"]
    assert attach.paste(work, grab=lambda: None) == []


def test_mentions_attach_existing_files_only(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / "shot.png").write_bytes(b"png")
    assert attach.mentions("what is in @shot.png, and @nothing.png? mail me@example.com", work) == ["shot.png"]


def test_the_request_carries_the_apps_attached_line(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    Image.new("RGB", (10, 10), "blue").save(work / "p.png")
    goal = attach.suffix("describe it", ["p.png"])
    assert goal == "describe it\n\nAttached: p.png"
    msg = driver_images.with_attached({"role": "user", "content": goal}, work)
    assert msg["content"][1]["type"] == "image_url"                 # a seeing driver gets the picture
    assert loop._media_attached(goal)                               # and the media tools are on
    assert attach.suffix("plain", []) == "plain"


def test_attach_and_paste_commands(tmp_path, monkeypatch):
    conv = Conv(tmp_path)
    (conv.workdir / "a.txt").write_text("x", encoding="utf-8")
    commands.dispatch(conv, "/attach a.txt missing.txt")
    assert conv.files == ["a.txt"] and any("Not attached" in s for s in conv.said)
    commands.dispatch(conv, "/attach clear")
    assert conv.files == []
    monkeypatch.setattr(attach, "paste", lambda workdir: ["attachments/pasted.png"])
    commands.dispatch(conv, "/paste")
    assert conv.files == ["attachments/pasted.png"]
    monkeypatch.setattr(attach, "paste", lambda workdir: [])
    commands.dispatch(conv, "/paste")
    assert any("holds no picture" in s for s in conv.said)

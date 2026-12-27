"""The media toolset turns on when the person attaches media (multimodal.md 3; owner, 7 Dec)."""
from cuse import loop
from cuse.config import Config
from cuse.tools import registry

from tests.harness.test_loop import PLAN, Checker, Driver, Gate, Strong, done, reply


def test_attached_media_is_recognised():
    assert loop._media_attached("read this\n\nAttached: attachments/scan.pdf")
    assert loop._media_attached("what is said\n\nAttached: a.txt, attachments/memo.WAV")
    assert loop._media_attached("see\n\nAttached: attachments/shot.png")
    assert not loop._media_attached("see\n\nAttached: notes.txt, data.csv")
    assert not loop._media_attached("transcribe memo.wav please")      # no attachment line


def _toolsets(tmp_path, monkeypatch, goal):
    seen = []
    real = registry.tools_for
    monkeypatch.setattr(registry, "tools_for", lambda sets: seen.append(set(sets)) or real(sets))
    loop.run(goal, config=Config(root=tmp_path), driver=Driver(reply(PLAN), reply(done())), gate=Gate(),
             checker=Checker(True), strong=Strong(), toolsets=["test"])
    return seen[0]


def test_a_run_with_attached_media_gets_the_media_toolset(tmp_path, monkeypatch):
    assert "media" in _toolsets(tmp_path, monkeypatch, "read it\n\nAttached: attachments/scan.pdf")


def test_a_run_without_media_does_not(tmp_path, monkeypatch):
    assert "media" not in _toolsets(tmp_path, monkeypatch, "rename the files")

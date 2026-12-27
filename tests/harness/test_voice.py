"""Voice input (docs/designs/multimodal.md, section 4): /voice records or takes a file, and the
transcription is sent as the message."""
import wave
from types import SimpleNamespace

import numpy as np
import pytest

from cuse import voice
from cuse.config import Config
from cuse.tui import commands


class FakeSD:
    def __init__(self):
        self.stopped = False

    def rec(self, frames, samplerate, channels, dtype):
        return np.full((frames, 1), 7, dtype=np.int16)

    def wait(self):
        pass

    def stop(self):
        self.stopped = True


class Conv:
    def __init__(self, root, workdir):
        self.cfg, self.workdir = Config(root=root), workdir
        self.said, self.ran, self.echoed, self.running = [], [], [], False

    def say(self, text, style="muted"):
        self.said.append((str(text), style))

    def echo(self, text):
        self.echoed.append(text)

    def run(self, text):
        self.ran.append(text)
        return "done"


def test_record_writes_a_wav(tmp_path):
    out = tmp_path / "a.wav"
    kept = voice.record(out, 0.2, sd=FakeSD())
    with wave.open(str(out)) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, voice.RATE)
        assert 0 < w.getnframes() <= int(0.2 * voice.RATE)
    assert 0 < kept <= 0.2


def test_voice_without_sounddevice_says_how_to_install(tmp_path, monkeypatch):
    def missing(*a, **k):
        raise voice.NoRecorder(voice.INSTALL)
    monkeypatch.setattr(voice, "record", missing)
    conv = Conv(tmp_path, tmp_path)
    assert commands.dispatch(conv, "/voice") is None
    assert any("pip install sounddevice" in t for t, _ in conv.said) and conv.ran == []


def test_voice_file_is_transcribed_and_sent(tmp_path, monkeypatch):
    (tmp_path / "say.wav").write_bytes(b"RIFF")
    seen = {}

    def fake(path, cfg, workdir):
        seen["path"] = path
        return True, "open the report", 0.0001
    monkeypatch.setattr(voice, "to_text", fake)
    conv = Conv(tmp_path, tmp_path)
    assert commands.dispatch(conv, "/voice say.wav") == "done"
    assert conv.ran == ["open the report"] and seen["path"] == tmp_path / "say.wav"


@pytest.mark.parametrize("reply", [(False, "transcribe failed: HTTP 402", 0.0), (True, "(no speech found)", 0.0)])
def test_nothing_sent_on_failure_or_silence(tmp_path, monkeypatch, reply):
    monkeypatch.setattr(voice, "to_text", lambda *a: reply)
    conv = Conv(tmp_path, tmp_path)
    assert commands.dispatch(conv, "/voice x.wav") is None and conv.ran == []


def test_recordings_go_to_the_home_voice_folder(tmp_path, monkeypatch):
    got = {}
    monkeypatch.setattr(voice, "record", lambda path, seconds: got.update(path=path, seconds=seconds) or 1.0)
    monkeypatch.setattr(voice, "to_text", lambda *a: (True, "hi", 0.0))
    conv = Conv(tmp_path / "home", tmp_path / "work")
    commands.dispatch(conv, "/voice")
    assert got["path"].parent == tmp_path / "home" / "voice" and got["seconds"] == 60.0


# ---- the app's microphone: POST /api/voice in parts ---------------------------------------------

def test_app_voice_route_joins_parts_and_transcribes(tmp_path, monkeypatch):
    import base64
    from cuse.app import server
    app = SimpleNamespace(config=lambda: Config(root=tmp_path))
    seen = {}

    def fake(path, cfg, workdir):
        seen["bytes"] = path.read_bytes()
        return True, "book a table", 0.0002
    monkeypatch.setattr(voice, "to_text", fake)
    wav = b"RIFF" + b"x" * 100
    b = lambda d: base64.b64encode(d).decode()
    assert server.voice_text(app, {"id": "abcdefgh1", "part": 0, "data": b(wav[:60])}) == {"ok": True}
    got = server.voice_text(app, {"id": "abcdefgh1", "part": 1, "data": b(wav[60:]), "last": True})
    assert got == {"text": "book a table", "cost": 0.0002} and seen["bytes"] == wav
    assert (tmp_path / "voice" / "voice-abcdefgh1.wav").is_file()
    assert server.voice_settings(app) == {"seconds": 60.0}


@pytest.mark.parametrize("body", [
    {"id": "../../x", "part": 0, "data": "UklGRg=="},
    {"id": "abcdefgh2", "part": 0, "data": "aGVsbG8="},          # not a WAV
    {"id": "abcdefgh3", "part": 1, "data": "aGVsbG8="},          # no part 0
    {"id": "abcdefgh4", "part": -1, "data": "UklGRg=="},
])
def test_app_voice_route_refuses_bad_parts(tmp_path, body):
    from cuse.app import server
    app = SimpleNamespace(config=lambda: Config(root=tmp_path))
    with pytest.raises(server.ApiError):
        server.voice_text(app, body)


def test_app_voice_route_reports_a_failed_transcription(tmp_path, monkeypatch):
    from cuse.app import server
    monkeypatch.setattr(voice, "to_text", lambda *a: (False, "transcribe failed: HTTP 402", 0.0))
    app = SimpleNamespace(config=lambda: Config(root=tmp_path))
    with pytest.raises(server.ApiError) as e:
        server.voice_text(app, {"id": "abcdefgh5", "part": 0, "data": "UklGRg==", "last": True})
    assert e.value.status == 502

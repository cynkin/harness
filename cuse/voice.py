"""Voice input (docs/designs/multimodal.md, section 4): a recording becomes the person's message.

`record` takes audio from the default microphone with the optional `sounddevice` package, for at
most `[limits] voice.seconds`, Ctrl+C ending it early, and writes a 16-bit mono WAV. `to_text`
sends a WAV or Ogg file to DeepSeek's speech recognition through the `transcribe` media tool, so
the key, the limits and the price are the tool's. Recordings are kept in <home>/voice/, never in
the working folder.
"""
from __future__ import annotations

import time
import wave
from pathlib import Path

RATE = 16_000
INSTALL = "Recording needs the sounddevice package: pip install sounddevice"


class NoRecorder(RuntimeError):
    """sounddevice is not installed (it is optional)."""


def folder(root) -> Path:
    p = Path(root) / "voice"
    p.mkdir(parents=True, exist_ok=True)
    return p


def record(path: Path, seconds: float, *, sd=None, tick=None) -> float:
    """Record up to `seconds` into `path` (WAV); Ctrl+C stops early. Returns the seconds kept.
    `tick(left)` is called about once a second for a countdown."""
    if sd is None:
        try:
            import sounddevice as sd  # optional
        except Exception as e:  # noqa: BLE001 - missing or broken audio stack
            raise NoRecorder(INSTALL) from e
    frames = int(seconds * RATE)
    audio = sd.rec(frames, samplerate=RATE, channels=1, dtype="int16")
    start = time.monotonic()
    try:
        while time.monotonic() - start < seconds:
            if tick:
                tick(max(0, round(seconds - (time.monotonic() - start))))
            time.sleep(min(1.0, max(0.0, seconds - (time.monotonic() - start))))
        sd.wait()
    except KeyboardInterrupt:
        sd.stop()
    kept = min(frames, int((time.monotonic() - start) * RATE))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(bytes(audio[:kept]))
    return kept / RATE


def to_text(path: Path, cfg, workdir) -> tuple[bool, str, float]:
    """(ok, the text or why not, cost in USD) for the recording at `path`."""
    from .tools import media
    from .types import Context
    ctx = Context(goal="voice", session=None, workdir=Path(workdir or Path(path).parent), config=cfg)
    r = media.transcribe({"path": str(Path(path).resolve())}, ctx)
    cost = float((r.data or {}).get("cost") or 0.0) if isinstance(r.data, dict) else 0.0
    return r.ok, r.text.strip(), cost

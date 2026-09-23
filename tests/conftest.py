"""What every test shares: no advisor, so no test ever asks a text model, and
no typing, so no test ever sends keys to whatever window has the focus.

A test that is about either stands one in with monkeypatch. The desktop tests,
which drive real windows on purpose, are asked for with CUSE_DESKTOP_TESTS=1.
"""
import os

import pytest


@pytest.fixture(autouse=True)
def no_advisor(monkeypatch):
    monkeypatch.setenv("CUSE_ADVISOR", "off")


@pytest.fixture(autouse=True)
def no_typing(monkeypatch):
    if os.getenv("CUSE_DESKTOP_TESTS"):
        return
    from agent import primitives

    def refuse(text, *a, **k):
        raise AssertionError(f"a test tried to type {text!r} at the real keyboard")
    monkeypatch.setattr(primitives, "type_text", refuse)


@pytest.fixture(autouse=True)
def unlocked(monkeypatch):
    """Whether this machine's screen happens to be locked is not the test's business."""
    if os.getenv("CUSE_DESKTOP_TESTS"):
        return
    from agent import primitives
    monkeypatch.setattr(primitives, "screen_locked", lambda: False)

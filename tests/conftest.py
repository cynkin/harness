"""What every test shares: no advisor, so no test ever asks a text model.

A test that is about the advisor stands one in with monkeypatch.
"""
import pytest


@pytest.fixture(autouse=True)
def no_advisor(monkeypatch):
    monkeypatch.setenv("CUSE_ADVISOR", "off")

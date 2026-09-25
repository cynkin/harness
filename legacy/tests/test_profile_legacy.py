"""Tests of the retired engine, moved out of tests/test_profile.py on 25 Sept 2026 (legacy/README.md). Not run."""
"""The person's details: read locally, checked for secrets, offered to the planner."""
import json

import pytest

from agent import config, loop, profile


def test_facts_are_read_and_offered_to_the_planner(tmp_path, monkeypatch):
    path = tmp_path / "profile.json"
    path.write_text(json.dumps({"name": "Ana", "phone": 5550100}), encoding="utf-8")
    monkeypatch.setattr(config, "PROFILE_PATH", path)
    assert profile.load() == {"name": "Ana", "phone": "5550100"}

    seen = {}
    monkeypatch.setattr(loop.ollama, "generate",
                        lambda *a, **k: seen.update(prompt=k["prompt"])
                        or '{"verb": "done", "arg": "ok"}')
    loop.plan("fill in this form with my details", "a form", [])
    assert "- name: Ana" in seen["prompt"]
    assert "- phone: 5550100" in seen["prompt"]

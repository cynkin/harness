"""The person's details: read locally, checked for secrets, offered to the planner."""
import json

import pytest

from agent import config, loop, profile


def test_no_profile_file_means_no_facts(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PROFILE_PATH", tmp_path / "profile.json")
    assert profile.load() == {}
    assert profile.as_prompt() == ""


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


@pytest.mark.parametrize("key", ["password", "Card number", "CVV", "api_key", "PIN",
                                 "social security number", "one-time token"])
def test_a_secret_in_the_profile_is_refused(key):
    """The agent types what it is given into pages that are not always genuine."""
    with pytest.raises(ValueError, match="secret"):
        profile.check({key: "x"})


def test_ordinary_details_are_not_mistaken_for_secrets():
    details = {"name": "Ana", "email": "a@example.com", "phone": "1",
               "shipping address": "1 Road", "company": "Acme"}
    assert profile.check(details) == details


def test_a_stand_in_replaces_the_file_and_then_steps_aside(tmp_path, monkeypatch):
    """The bench uses this so a task never sees your own details."""
    monkeypatch.setattr(config, "PROFILE_PATH", tmp_path / "missing.json")
    with profile.use({"name": "Bench"}):
        assert profile.load() == {"name": "Bench"}
    assert profile.load() == {}

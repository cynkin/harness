"""The person's details: read locally, checked for secrets, offered to the planner."""
import json

import pytest

from agent import config, loop, profile


def test_no_profile_file_means_no_facts(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PROFILE_PATH", tmp_path / "profile.json")
    assert profile.load() == {}
    assert profile.as_prompt() == ""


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

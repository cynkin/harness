"""agent/policy.py: one file for what a run may do; its defaults are what cuse did before it."""
from agent import loop, policy


def write(tmp_path, text):
    f = tmp_path / "policy.toml"
    f.write_text(text, encoding="utf-8")
    return policy.load(f)


def test_the_shipped_file_changes_nothing():
    shipped = policy.load()
    for table in ("sites", "apps", "approval", "approval_words", "limits"):
        assert shipped[table] == policy.DEFAULTS[table]
    # The words asked about before [approval]: the same, and checkout, place order.
    assert set(shipped["words"]["ask"]) == {
        "send", "submit", "delete", "remove", "confirm", "purchase", "buy", "pay", "publish", "post",
        "disable", "turn off", "deactivate", "revoke", "reset", "overwrite", "format", "rm", "2fa",
        "two.factor", "password", "sign out", "log out", "checkout", "place order"}
    assert set(shipped["words"]["goal_can_allow"]) == {"send", "submit", "post", "publish", "confirm"}
    assert loop.needs_approval("click", "Delete account") == "RISKY"
    assert loop.needs_approval("click", "Send", goal="type hi and send it") is None


def test_a_missing_file_is_the_defaults(tmp_path):
    assert policy.load(tmp_path / "none.toml")["limits"] == {"navigate": 2, "advisor": 3,
                                                              "run_seconds": 600, "tokens": 0, "dollars": 0}


def test_an_operation_denied_and_rules_on_a_controls_words(tmp_path, monkeypatch):
    got = write(tmp_path, """
[limits]
navigate = 0
[operations]
NAVIGATE = "deny"
[[rule]]
op = "CLICK"
label = "delete (my )?account"
action = "deny"
why = "the person's to do"
[[rule]]
label = "export"
action = "ask"
""")
    assert got["limits"] == {"navigate": 0, "advisor": 3, "run_seconds": 600, "tokens": 0, "dollars": 0}   # the rest kept
    monkeypatch.setattr(policy, "POLICY", got)
    assert not policy.allows("NAVIGATE") and policy.allows("CLICK")
    assert policy.rule_for({"kind": "click"}, "Delete my account")["why"] == "the person's to do"
    assert policy.rule_for({"kind": "fill"}, "Delete my account") is None     # CLICK only
    assert policy.rule_for({"kind": "fill"}, "Export as")["action"] == "ask"   # any op

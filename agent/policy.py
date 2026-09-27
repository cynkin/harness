"""cuse's policy file: what a run may do, in one place (cua's permission policies).

policy.toml at the repository's root, or the file CUSE_POLICY names. It holds
what was spread over config.py and loop.py: the sites a run may use, the apps
opened only after a yes and those never sent anywhere, the words on a control
that need the person's yes, the run's limits. And two things there was no
place for: an operation denied outright (never offered to Jev), and rules on a
control's words, "deny" or "ask".

Read once, at import. A missing file or entry keeps the default below, which
is what cuse did before the file: the file changes nothing until it is edited.
The lines that are never a choice stay in the code (policy.toml says which).
"""
import os
import re
import tomllib
from pathlib import Path

DEFAULTS = {
    "sites": {"allowed": [], "blocked": []},
    "apps": {
        # The risky apps only (the owner, 27 Sept): browsers open unasked.
        "ask_before_opening": [
            "whatsapp",
            "file explorer",
            "visual studio", "code", "cursor", "pycharm", "intellij", "android studio", "windsurf",
            "settings", "control panel", "registry editor", "task manager", "services",
            "device manager", "disk management", "computer management", "group policy"],
        "local_only": ["keepass", "keepassxc", "bitwarden", "1password", "lastpass", "dashlane",
                       "enpass", "credentialuibroker"]},
    "words": {
        "ask": ["send", "submit", "delete", "remove", "confirm", "purchase", "buy", "pay",
                "publish", "post", "disable", "turn off", "deactivate", "revoke", "reset",
                "overwrite", "format", "rm", "2fa", "two.factor", "password", "sign out", "log out"],
        "goal_can_allow": ["send", "submit", "post", "publish", "confirm"],
        "ask_on_a_tick": ["delete", "remove", "purchase", "buy", "pay", "disable", "turn off",
                          "deactivate", "revoke", "reset", "overwrite", "format", "rm", "2fa",
                          "two.factor", "password", "sign out", "log out"]},
    "limits": {"navigate": 2, "advisor": 3, "run_seconds": 600},
    "operations": {},
    "rule": [],
}
KIND_OPS = {"click": "CLICK", "fill": "TYPE_TEXT", "select": "SELECT"}


def path():
    return Path(os.getenv("CUSE_POLICY") or Path(__file__).resolve().parent.parent / "policy.toml")


def load(file=None):
    """The policy: DEFAULTS, with what `file` sets over them, table by table."""
    data = {k: (dict(v) if isinstance(v, dict) else list(v)) for k, v in DEFAULTS.items()}
    try:
        with open(file or path(), "rb") as f:
            read = tomllib.load(f)
    except FileNotFoundError:
        return data
    for key, value in read.items():
        if isinstance(data.get(key), dict) and isinstance(value, dict):
            data[key].update(value)
        else:
            data[key] = value
    for rule in data["rule"]:
        rule["pattern"] = re.compile(rule["label"], re.I)
    return data


POLICY = load()


def words(key):
    """A regular expression for one of the word lists: whole words, any case."""
    return re.compile(r"\b(" + "|".join(POLICY["words"][key]) + r")\b", re.I)


def allows(op):
    """May the engine offer operation `op` at all?"""
    return str(POLICY["operations"].get(op, "allow")).lower() != "deny"


def rule_for(control, label):
    """The first rule whose op and words match this control, or None."""
    op = KIND_OPS.get(control.get("kind"))
    for rule in POLICY["rule"]:
        if rule.get("op") in (None, op) and rule["pattern"].search(label or ""):
            return rule
    return None

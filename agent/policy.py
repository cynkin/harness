"""cuse's policy file: what a run may do, in one place (cua's permission policies).

policy.toml at the repository's root, or the file CUSE_POLICY names. It holds
what was spread over config.py and loop.py: the sites a run may use, the apps
opened only after a yes and those never sent anywhere, the words on a control
that need the person's yes, the run's limits. And two things there was no
place for: an operation denied outright (never offered to Jev), and rules on a
control's words, "deny" or "ask".

[approval] says, per kind of consequential action (a purchase, a message, a
delete, opening an app...), whether cuse goes ahead, goes ahead when the goal
says so, asks, or never does it (docs/designs/panel.md). The words that need a
yes are made from it, unless the file gives its own [words].

Read once, at import. A missing file or entry keeps the default below, which
is what cuse did before the file: the file changes nothing until it is edited.

Free mode (docs/designs/free-mode.md): cuse/policy.py is the one reader of the
rule settings (`mode`, [approval] modes, [defences], [run]); load() asks it
whether the free preset is on and, when it is, starts from FREE, so explicit
keys in the file still win. Both modules read the same file: the home's.
"""
import os
import re
try:
    import tomllib
except ImportError:
    import tomli as tomllib
from pathlib import Path

DEFAULTS = {
    "sites": {"allowed": [], "blocked": []},
    "apps": {
        # The risky apps only (the owner, 27 Sept): browsers open unasked.
        "ask_before_opening": [
            "whatsapp",
            "file explorer",
            "visual studio", "code", "claude", "cursor", "pycharm", "intellij", "android studio", "windsurf",
            "cloudfare",
            "settings", "control panel", "registry editor", "task manager", "services",
            "device manager", "disk management", "computer management", "group policy"],
        "local_only": ["keepass", "keepassxc", "bitwarden", "1password", "lastpass", "dashlane",
                       "enpass", "credentialuibroker"]},
    # What cuse does before each kind of consequential action (MODES).
    "approval": {"purchase": "ask", "message": "goal", "delete": "ask", "account": "ask",
                 "risky_apps": "ask", "apps": "allow", "system": "ask", "files": "goal",
                 # free-mode.md: the harness's other rules, read by cuse/policy.py
                 "install": "ask", "download": "goal", "off_site": "goal", "real_folders": "goal",
                 "local_files": "ask", "unasked": "ask", "by_sight": "goal", "script_input": "ask",
                 "password": "goal", "secrets": "block", "captcha": "ask", "system_keys": "block",
                 "foreign_tabs": "block"},
    # The words on a control that make a click that kind.
    "approval_words": {
        "purchase": ["purchase", "buy", "pay", "checkout", "place order"],
        "message": ["send", "submit", "post", "publish", "confirm"],
        "delete": ["delete", "remove", "overwrite", "format", "rm"],
        "account": ["password", "2fa", "two.factor", "sign out", "log out", "reset", "revoke",
                    "deactivate", "disable", "turn off"]},
    "limits": {"navigate": 2, "advisor": 3, "run_seconds": 600, "tokens": 0, "dollars": 0},
    # Where hosted models' prices come from (agent/prices.py): LiteLLM's table,
    # as browser-use's calculate_cost reads it, and prices set by hand over it.
    "prices": {"table": "https://raw.githubusercontent.com/BerriAI/litellm/main/"
                        "model_prices_and_context_window.json",
               "refresh_hours": 24, "models": {}},
    # A question about one public page, read without a window (agent/reader.py):
    # the sources in the order tried, and the hidden browsers, first that starts.
    "reader": {"sources": ["api", "site", "hidden", "jina", "crawl"], "browsers": ["moli", "edge", "chrome"],
               "moli": ""},
    # More than one page of a site (agent/crawler.py): a list over its pages,
    # a question answered somewhere on the site.
    "crawler": {"max_pages": 20, "max_depth": 2, "delay_seconds": 1.0, "robots": True, "links_per_page": 3},
    "operations": {},
    "rule": [],
}
KIND_OPS = {"click": "CLICK", "fill": "TYPE_TEXT", "select": "SELECT"}


def _free_preset():
    """The free preset (free-mode.md): every [approval] kind allow, no risky-app list, the old
    engine's limits off. The file's own tables go over it."""
    data = {k: (dict(v) if isinstance(v, dict) else list(v)) for k, v in DEFAULTS.items()}
    data["approval"] = {k: "allow" for k in DEFAULTS["approval"]}
    data["apps"]["ask_before_opening"] = []
    data["limits"].update(navigate=0, advisor=0, run_seconds=0, tokens=0, dollars=0)
    return data

# allow: unasked; goal: unasked when the goal says it, else asked; ask: always
# asked; block: never done, not even offered.
MODES = ("allow", "goal", "ask", "block")
# What each kind is, for the panel's Approvals tab and the approval card.
KINDS = {
    "purchase": "Purchases: buy, pay, checkout, place order",
    "message": "Messages: send, submit, post, publish, confirm",
    "delete": "Deleting: delete, remove, overwrite, format; shell deletes",
    "account": "Account and security: passwords, 2FA, sign out, reset, revoke",
    "risky_apps": "Opening a risky app (the list below)",
    "apps": "Opening any other app",
    "system": "Shell: as administrator, scheduled tasks, closing programs",
    "files": "Shell: move, rename, copy, new files, start a program",
}
try:                                    # the harness's rule kinds (free-mode.md), one list for every panel
    from cuse.policy import RULE_KINDS as _RULES
    for _k, (_d, _text) in _RULES.items():
        KINDS.setdefault(_k, _text)
except Exception:                       # noqa: BLE001  (the device layer works without the harness)
    pass
# The kinds whose words are on controls; the rest are apps and shell commands.
WORD_KINDS = ("purchase", "message", "delete", "account")


def path():
    """CUSE_POLICY, else the home's policy.toml, the file the harness's gate reads (cuse.config.ROOT)."""
    try:
        from cuse.config import ROOT, override_file
        return Path(override_file("CUSE_POLICY", ROOT / "policy.toml"))   # run-job.md
    except Exception:                   # noqa: BLE001
        return Path(__file__).resolve().parent.parent / "policy.toml"


def free(file=None):
    """Is the free preset on for this file (cuse/policy.py decides, the organization's lock too)?"""
    try:
        from cuse import policy as rules
        return rules.settings(Path(file or path())).free
    except Exception:                   # noqa: BLE001  (unreadable: the defaults)
        return False


def load(file=None):
    """The policy: DEFAULTS, with what `file` sets over them, table by table."""
    data = _free_preset() if free(file) else {k: (dict(v) if isinstance(v, dict) else list(v)) for k, v in DEFAULTS.items()}
    try:
        with open(file or path(), "rb") as f:
            read = tomllib.load(f)
    except FileNotFoundError:
        read = {}
    if os.getenv("CUSE_POLICY_PIN") == "default":     # the bench's pinned defaults (cuse/policy.py)
        read.pop("approval", None)
    for key, value in read.items():
        if isinstance(data.get(key), dict) and isinstance(value, dict):
            data[key].update(value)
        else:
            data[key] = value
    if "words" not in read:
        data["words"] = derived_words(data)
    # A kind set to "block": its words deny the control outright.
    data["rule"] = list(data["rule"]) + [
        {"label": r"\b(" + "|".join(data["approval_words"][k]) + r")\b", "action": "deny",
         "why": f"[approval] {k} is set to block"}
        for k in WORD_KINDS if _mode(data, k) == "block" and data["approval_words"].get(k)]
    for rule in data["rule"]:
        rule["pattern"] = re.compile(rule["label"], re.I)
    return data



def _mode(data, kind):
    value = str(data["approval"].get(kind, DEFAULTS["approval"].get(kind, "ask"))).lower()
    return value if value in MODES else "ask"


def derived_words(data):
    """[words] made from [approval]: a kind that is allowed or blocked asks
    nothing; a message never asks on a tick box ("Send me offers")."""
    def said(*modes, skip=()):
        return [w for k in WORD_KINDS if k not in skip and _mode(data, k) in modes
                for w in data["approval_words"].get(k, ())]
    return {"ask": said("ask", "goal"), "goal_can_allow": said("goal"),
            "ask_on_a_tick": said("ask", "goal", skip=("message",))}


POLICY = load()


def mode(kind):
    """"allow", "goal", "ask" or "block" for approval kind `kind`."""
    return _mode(POLICY, kind)


def kind_of(text):
    """The approval kind whose words `text` has ("Place order" -> "purchase"), or None."""
    for kind in WORD_KINDS:
        found = POLICY["approval_words"].get(kind)
        if found and re.search(r"\b(" + "|".join(found) + r")\b", text or "", re.I):
            return kind
    return None


def launch(risky):
    """"allow", "ask" or "block" for opening an app; `risky`: it is on the
    ask_before_opening list. Opening an app the goal names is what "goal" means."""
    value = mode("risky_apps" if risky else "apps")
    return "allow" if value == "goal" else value


def words(key):
    """A regular expression for one of the word lists: whole words, any case.
    An empty list (every kind allowed) matches nothing."""
    found = POLICY["words"][key]
    return re.compile(r"\b(" + "|".join(found) + r")\b", re.I) if found else re.compile(r"(?!x)x")


# ------------------------------------------------ editing the file (the panel)

def _table(text, name):
    """(start, end) of table [name]'s body in `text`, or None."""
    head = re.search(rf"^\[{re.escape(name)}\][ \t]*(#.*)?$", text, re.M)
    if not head:
        return None
    nxt = re.search(r"^\[", text[head.end():], re.M)
    return head.end(), head.end() + nxt.start() if nxt else len(text)


def _write_key(key, value, table, file=None):
    """Set `key = value` (TOML text) in [table] of the policy file, keeping
    every comment and every other line as it is."""
    target = Path(file or path())
    text = target.read_text(encoding="utf-8") if target.exists() else ""
    span = _table(text, table)
    if span is None:
        text = text.rstrip("\n") + f"\n\n[{table}]\n{key} = {value}\n"
    else:
        start, end = span
        body = text[start:end]
        # One line, or an array over several lines: key = [ ... ]
        line = re.compile(rf"^{re.escape(key)}[ \t]*=[ \t]*(\[[^\]]*\]|[^\n#]*?)([ \t]*#[^\n]*)?$", re.M)
        if line.search(body):
            body = line.sub(lambda m: f"{key} = {value}" + (m.group(2) or ""), body, count=1)
        else:
            body = f"\n{key} = {value}" + body
        text = text[:start] + body + text[end:]
    target.write_text(text, encoding="utf-8")


def set_mode(kind, value, file=None):
    """Set approval kind `kind` to `value` in the file and in this run."""
    if kind not in KINDS or value not in MODES:
        raise ValueError(f"no approval {kind} = {value}")
    _write_key(kind, f'"{value}"', "approval", file)
    POLICY["approval"][kind] = value


def set_apps(names, file=None):
    """The risky apps list, ask_before_opening, in the file and in this run."""
    names = list(dict.fromkeys(" ".join(n.lower().split()) for n in names if n and n.strip()))
    _write_key("ask_before_opening", "[" + ", ".join(f'"{n}"' for n in names) + "]", "apps", file)
    POLICY["apps"]["ask_before_opening"] = names


def set_free(on, file=None):
    """The Free mode switch: mode = "free" or "default" above the first table, and this run."""
    target = Path(file or path())
    text = target.read_text(encoding="utf-8") if target.exists() else ""
    line = 'mode = "free"' if on else 'mode = "default"'
    first = re.search(r"^\[", text, re.M)
    at = first.start() if first else len(text)
    head, rest = text[:at], text[at:]
    found = re.compile(r'^mode[ \t]*=[ \t]*"[^"\n]*"', re.M)
    if found.search(head):
        head = found.sub(line, head, count=1)
    else:
        head = head + line + "   # default | free (docs/designs/free-mode.md)\n\n"
    target.write_text(head + rest, encoding="utf-8")
    if file is None or Path(file) == path():
        POLICY.clear()
        POLICY.update(load())


def set_defence(name, on, file=None):
    """[defences] `name` = true | false in the file."""
    from cuse.policy import DEFENCES
    if name not in DEFENCES:
        raise ValueError(f"no defence {name}")
    _write_key(name, "true" if on else "false", "defences", file)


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

"""Facts about the person the agent works for, kept in a local file.

    profile.json, in the project root and never committed:
    {"name": "Ana", "email": "ana@example.com", "phone": "555-0100",
     "marketing emails": "yes"}

A goal can then say "fill in this form with my details" instead of carrying
every value in the sentence. That is what filling a form you have never seen
needs: you know your own details, not the form's fields.

The facts go to the planner, which runs on the local Ollama host, and nowhere
else. Anything that looks like a secret is refused when the file is read —
passwords, card numbers and the like — because the agent types what it is given
into web pages, and not every page is what it claims to be.
"""
import json
import re
from contextlib import contextmanager

from . import config

_SECRET = re.compile(r"pass(word|code|phrase)?|\bpin\b|cvv|cvc|\bcard\b|iban|"
                     r"account.?number|sort.?code|routing|\bssn\b|social.?security|"
                     r"passport|licen[cs]e.?number|api.?key|token|secret|\botp\b",
                     re.I)

_override = None


def check(data):
    """Validate a profile and return it as {str: str}. Raises ValueError."""
    if not isinstance(data, dict):
        raise ValueError(f"{config.PROFILE_PATH.name} must hold one JSON object")
    facts = {}
    for key, value in data.items():
        if _SECRET.search(str(key)):
            raise ValueError(f"{config.PROFILE_PATH.name}: {key!r} looks like a "
                             f"secret, and secrets do not belong in the profile")
        facts[str(key)] = str(value)
    return facts


def load():
    """The facts, as {str: str}. Empty when there is no profile file."""
    if _override is not None:
        return dict(_override)
    path = config.PROFILE_PATH
    if not path.exists():
        return {}
    return check(json.loads(path.read_text(encoding="utf-8")))


@contextmanager
def use(facts):
    """Stand `facts` in for the file for as long as the block runs.

    The bench uses this so every run of a task sees the same details, whatever
    is in your own profile.
    """
    global _override
    previous, _override = _override, check(dict(facts))
    try:
        yield
    finally:
        _override = previous


def mask(obj, facts=None):
    """`obj` with every profile value in its strings replaced by a placeholder,
    "<your email>", for anything sent to a hosted model (Jev, DeepSeek).

    browser-use's `sensitive_data`: the model reads that a field holds the
    person's email, and never the email. The placeholder is enough to judge a
    field filled; the value itself is typed by cuse, not by the model. Values
    of two characters or fewer, and yes/no answers, are left: they are not
    details, and would match everywhere.
    """
    facts = load() if facts is None else facts
    pairs = sorted(((v, f"<your {k}>") for k, v in facts.items()
                    if len(v.strip()) > 2 and v.strip().lower() not in ("yes", "no")),
                   key=lambda p: -len(p[0]))
    if not pairs:
        return obj
    pattern = re.compile("|".join(re.escape(v) for v, _ in pairs), re.I)
    lookup = {v.lower(): p for v, p in pairs}

    def walk(o):
        if isinstance(o, str):
            return pattern.sub(lambda m: lookup[m.group(0).lower()], o)
        if isinstance(o, dict):
            return {k: walk(v) for k, v in o.items()}
        if isinstance(o, (list, tuple)):
            return type(o)(walk(v) for v in o)
        return o
    return walk(obj)


def as_prompt():
    """The facts as a prompt section, or "" when there are none."""
    facts = load()
    if not facts:
        return ""
    lines = "\n".join(f"- {key}: {value}" for key, value in facts.items())
    return ("FACTS ABOUT THE PERSON YOU ARE WORKING FOR — use one only where the "
            "task needs it, exactly as written, and never make up a value that "
            f"is not here:\n{lines}\n\n")

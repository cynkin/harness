"""A password typed by cuse, only when the goal says to sign in, log in or enter one.

The owner's rule (26 Sept 2026), replacing "the agent never types a password":
cuse types a password when the goal explicitly mentions entering a password,
signing in or logging in. Nothing else changes: one-time codes, card details
and security questions stay the person's.

Where the password comes from, in order:
  - the goal itself ("log in with password 'hunter2'"): taken out of the goal
    at the start of the run (take()), so the goal every model reads says
    "<your password>" instead;
  - else the person, asked at the terminal with the typing hidden (getpass),
    once a run, and only when a password field is about to be filled.

The value is never sent to Jev, DeepSeek, qwen or MAI-UI, never written to a
log, a trajectory, a lesson or the checklist: every model and every record
sees PLACEHOLDER, and engine.perform puts the real value in only for the
keystrokes. It lives in this process's memory for the run, and is forgotten
when the next run starts.
"""
import getpass
import re

PLACEHOLDER = "<your password>"
# The goal's own words that allow it.
ALLOWS = re.compile(r"\bpass\s?words?\b|\b(sign|log)\s*-?\s*(in|on)(to)?\b|\blogin\b|\bsignin\b|\blogon\b",
                    re.I)
# "password 'x'", "password: x", "password is x", "with the password "x"".
GIVEN = re.compile(r"""(\bpass\s?word\b(?:\s+is|\s*[:=]|\s+as)?\s*)(['"])(.+?)\2""", re.I)
GIVEN_BARE = re.compile(r"(\bpass\s?word\b(?:\s+is|\s*[:=]))\s*(\S+?)(?=[.,;]?(?:\s|$))", re.I)

_password = None


def allowed(goal):
    """Does the goal say to sign in, log in or enter a password?"""
    return bool(ALLOWS.search(goal or ""))


def take(goal):
    """The goal with the password it gives replaced by PLACEHOLDER; the
    password kept for this run. A new run forgets the last one's; a goal
    already taken (a plan's step, agent/planner.py) keeps it."""
    global _password
    if PLACEHOLDER in (goal or ""):
        return goal
    _password = None
    m = GIVEN.search(goal or "")
    if m:
        _password = m.group(3)
        return goal[:m.start()] + m.group(1) + f"'{PLACEHOLDER}'" + goal[m.end():]
    m = GIVEN_BARE.search(goal or "")
    if m and m.group(2) != f"'{PLACEHOLDER}'":
        _password = m.group(2)
        return goal[:m.start()] + m.group(1) + f" '{PLACEHOLDER}'" + goal[m.start() + len(m.group(0)):]
    return goal


def password(goal, someone_there):
    """The password to type, or None: the goal's, else asked once (hidden)."""
    global _password
    if not allowed(goal):
        return None
    if _password is None and someone_there:
        from agent import panel
        got = panel.put({"kind": "secret", "question": "The goal says to sign in: type the password"})
        if got is not panel.NOBODY:
            _password = got or None
            return _password
        typed = getpass.getpass("\n  ?? the goal says to sign in: type the password (hidden), "
                                "or leave it empty to sign in yourself > ")
        _password = typed or None
    return _password


def scrub(text):
    """`text` with this run's password replaced by PLACEHOLDER."""
    if _password and isinstance(text, str):
        return text.replace(_password, PLACEHOLDER)
    return text

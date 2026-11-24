"""CAPTCHAs and bot checks.

This edition of cuse does not solve them: a bot check always goes to the person, who solves it
and lets the task go on. The Settings switch and the new-task tick are not shown.
"""

AVAILABLE = False

REASON = "this edition of cuse hands bot checks to the person"


def may_solve(state: dict, switch: bool = False, locks: dict | None = None) -> str:
    """Never "" here: the reason the agent may not solve a bot check."""
    return REASON


def switch_on(config) -> bool:
    return False


def org_locks() -> dict:
    return {"bot_checks": False}

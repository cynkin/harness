"""The person's yes for a risky or high action (docs/designs/hands.md).

risky: a card in the cuse panel, the screen's edges running red while it waits.
high: the same card, then Windows Hello (PIN, fingerprint or face). The model
that asked can neither see nor answer either: the panel is left out of
captures and answered only with its page's token; Hello is Windows' own.
Anything but a clear yes is a no.
"""
import asyncio

from .. import panel
from .risk import HIGH

WAIT = 300              # seconds a card waits for the person


def ask(level, title, detail, why):
    """(allowed, how it was answered) for one action: `title` is what runs (a
    command, "write C:\\...\\x.txt"), `detail` the folder or a diff."""
    if not panel.connect(start=True):
        return False, "refused: no cuse panel to ask the person in"
    request = {"kind": "approval", "verb": "run", "arg": title, "category": "hands", "danger": True,
               "level": level, "hello": level == HIGH,
               "reason": "TERMINAL: " + "; ".join(why),
               "note": detail}
    got = panel.put(request, timeout=WAIT)
    if got is panel.NOBODY:
        return False, "refused: the cuse panel is not there to ask the person"
    if got is panel.TIMED_OUT:
        return False, f"refused: no answer in the cuse panel in {WAIT // 60} minutes"
    if not got:
        return False, "refused by the person in the cuse panel"
    if level != HIGH:
        return True, "allowed by the person in the cuse panel"
    ok, how = hello(f"cuse: allow this high-risk action?\n{title[:200]}")
    return ok, ("allowed by the person in the cuse panel and Windows Hello" if ok else how)


def hello(message):
    """(verified, why not) from Windows Hello."""
    try:
        from winrt.windows.security.credentials.ui import (UserConsentVerificationResult as R,
                                                           UserConsentVerifier as U,
                                                           UserConsentVerifierAvailability as A)
    except ImportError:
        return False, "refused: Windows Hello cannot be reached from cuse (winrt not installed)"

    async def verify():
        if await U.check_availability_async() != A.AVAILABLE:
            return False, "refused: Windows Hello is not set up on this PC"
        result = await U.request_verification_async(message)
        if result == R.VERIFIED:
            return True, ""
        return False, f"refused: Windows Hello said {result.name.lower().replace('_', ' ')}"
    try:
        return asyncio.run(verify())
    except Exception as e:
        return False, f"refused: Windows Hello failed ({str(e)[:80]})"

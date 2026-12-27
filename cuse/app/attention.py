"""A Windows notification, with a sound, when a run waits for the person and cuse is not in front
(docs/designs/app.md, "Notifications"). It only tells: nothing can be answered from it."""
from __future__ import annotations

import sys
import threading

CHARS = 200             # of the question or the action, as shown

TITLES = {"question": "cuse has a question", "approval": "cuse needs your permission"}


def cuse_in_front() -> bool:
    from agent.native import own
    return own.is_own(own.foreground(), panel=False)


def _alert(title: str, text: str) -> None:
    from agent import notify
    notify.alert(title, text)


class Attention:
    """`front` says whether cuse's own window has the focus; `alert(title, text)` tells the person."""

    def __init__(self, front=cuse_in_front, alert=_alert):
        self.front, self.alert = front, alert
        self._last: threading.Thread | None = None

    def request(self, body: dict) -> None:
        """A request opened. Returns at once: the sound and PowerShell take their time elsewhere."""
        self._last = threading.Thread(target=self._tell, args=(dict(body),), daemon=True)
        self._last.start()

    def _tell(self, body: dict) -> None:
        try:
            title = TITLES.get(body.get("kind"))
            if not title or self.front():
                return
            text = " ".join(str(body.get("question") or body.get("what") or "").split())
            self.alert(title, text if len(text) <= CHARS else text[:CHARS - 1] + "…")
        except Exception as e:  # noqa: BLE001  (a notification never breaks a run)
            print(f"cuse: no notification ({type(e).__name__})", file=sys.stderr)

    def wait(self, seconds: float) -> None:
        if self._last is not None:
            self._last.join(seconds)

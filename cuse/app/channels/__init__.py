"""Messaging channels (docs/designs/reach.md, section 2): Telegram, off by default, set at the PC.

A channel talks only to the owner's own account, outbound only (long polling: no webhook, no open
port), and answers only what the phone remote's rules allow (cuse/app/remote.py): never "always"
or "session", never a risky kind, and notes are tagged from_phone so they name no place.
"""
from __future__ import annotations

import sys
import threading

_made = threading.Lock()


def for_app(app):
    """The app's Telegram channel, made on first use."""
    from .telegram import Telegram
    with _made:
        if getattr(app, "telegram", None) is None:
            app.telegram = Telegram(app)
        return app.telegram


def start_if_on(app) -> None:
    """At the app's start: poll when the setting is on. A failure is written to stderr only."""
    channel = for_app(app)
    if channel.store.settings()["on"]:
        try:
            channel.start()
        except ValueError as e:
            sys.stderr.write(f"cuse.app: Telegram not started: {e}\n")


def stop(app) -> None:
    channel = getattr(app, "telegram", None)
    if channel is not None:
        channel.stop()

"""Messaging channels (docs/designs/reach.md, section 2; docs/designs/channels.md): each off by
default, set at the PC.

Telegram talks only to the owner's own account, outbound only (long polling: no webhook, no open
port), and answers only what the phone remote's rules allow (cuse/app/remote.py): never "always"
or "session", never a risky kind, and notes are tagged from_phone so they name no place.
Push (ntfy), Discord, Slack and e-mail only tell: they take no answer at all.

One interface: a channel has status(), start(), stop(), test() and configure(body), and lives in
the app's attribute of its name (app.telegram, app.push), made on first use by get().
"""
from __future__ import annotations

import importlib
import sys
import threading

_made = threading.Lock()

KINDS = {"telegram": ("telegram", "Telegram"), "push": ("push", "Push"),
         # watch-only notices (channels.md, step 2): no answers, the secret set only in a terminal
         "discord": ("discord", "Discord"), "slack": ("slack", "Slack"), "email": ("mail", "Mail")}


def get(app, name: str):
    """The app's channel of this kind, made on first use. KeyError for an unknown kind."""
    module, cls = KINDS[name]
    with _made:
        if getattr(app, name, None) is None:
            setattr(app, name, getattr(importlib.import_module(f"{__name__}.{module}"), cls)(app))
        return getattr(app, name)


def for_app(app):
    """The app's Telegram channel, made on first use."""
    return get(app, "telegram")


def start_if_on(app) -> None:
    """At the app's start: each channel whose setting is on starts. A failure goes to stderr only."""
    for name in KINDS:
        channel = get(app, name)
        if channel.store.settings()["on"]:
            try:
                channel.start()
            except ValueError as e:
                sys.stderr.write(f"cuse.app: the {name} channel did not start: {e}\n")


def stop(app) -> None:
    for name in KINDS:
        channel = getattr(app, name, None)
        if channel is not None:
            channel.stop()

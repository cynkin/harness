"""Settings › Automations (docs/designs/automations.md, "In the app"): what the app's routes read and
write through cuse/automations.py.

No stored secret leaves here: a row says that a mail password is saved, never what it is, and holds
no token hash. A webhook's token is in the answer to the call that made it, once, as `cuse automation
add` prints it once.
"""
from __future__ import annotations

import os
import threading
from cuse.compat import tomllib

from .. import automations as auto
from .. import schedule

KEPT_BACK = ("token_sha256", "started")
_lock = threading.RLock()               # one change of automations.toml at a time from this app


class NotThere(auto.AutomationError):
    """No automation of that id."""


def when(a: dict) -> str:
    """What sets it off, in words."""
    trigger = a.get("trigger") or "files"
    if trigger == "webhook":
        return f"when a webhook calls port {a.get('port')}"
    if trigger == "mail":
        return ("when a mail" + (f" from {a['from']}" if a.get("from") else "")
                + (f" about “{a['subject']}”" if a.get("subject") else "") + f" arrives for {a.get('imap_user')}")
    return f"when {a.get('pattern') or '*'} changes in {a.get('watch')}"


def _load(root) -> list[dict]:
    try:
        return auto.load(root)
    except (tomllib.TOMLDecodeError, UnicodeDecodeError, OSError) as e:
        raise auto.AutomationError(f"automations.toml cannot be read ({e}). Mend it by hand; nothing was changed.") from None


def _find(root, aid: str) -> dict:
    a = next((x for x in _load(root) if x.get("id") == aid), None)
    if a is None:
        raise NotThere("That automation is not there any more.")
    return a


def row(root, a: dict) -> dict:
    out = {k: v for k, v in a.items() if k not in KEPT_BACK}
    out.update({"trigger": a.get("trigger") or "files", "mode": a.get("mode") or "ask",
                "enabled": a.get("enabled", True) is not False, "when": when(a), "problem": ""})
    try:
        auto.validate(a)
    except auto.AutomationError as e:
        out["problem"] = str(e)
    if out["trigger"] == "webhook":
        out["url"] = f"http://127.0.0.1:{a.get('port')}/automation/{a.get('id')}"
    if out["trigger"] == "mail":
        out["problem"] = out["problem"] or auto.mail_problem(root, a)
        try:
            out["password_saved"] = bool(auto.mail_password(root, a))
        except auto.AutomationError as e:                   # not "none saved": it cannot be told now
            out["password_saved"], out["problem"] = None, out["problem"] or str(e)
    return out


def listing(root) -> dict:
    return {"automations": [row(root, a) for a in _load(root)], "paused": schedule.paused(root),
            "watching": auto.watched(root), "mail_passwords": os.name == "nt"}


def add(root, body: dict, workdir) -> dict:
    """A new automation: its id, and for a webhook the token, this once. `workdir` is the app's
    folder, for a trigger that watches none."""
    trigger = body.get("trigger") or "files"
    goal, mode = body.get("goal") or "", body.get("mode") or "ask"
    folder = body.get("workdir") or None
    with _lock:
        _load(root)
        if trigger == "webhook":
            aid, token = auto.add_webhook(root, goal, body.get("port"), mode=mode, workdir=folder or workdir)
            return {"id": aid, "token": token}
        if trigger == "mail":
            aid = auto.add_mail(root, goal, body.get("imap_host") or "", body.get("imap_user") or "",
                                port=body.get("imap_port") or 993, folder=body.get("folder") or "INBOX",
                                sender=body.get("from") or "", subject=body.get("subject") or "", mode=mode,
                                workdir=folder or workdir)
        elif trigger == "files":
            aid = auto.add(root, goal, body.get("watch") or "", pattern=body.get("pattern") or "*", mode=mode, workdir=folder)
        else:
            raise auto.AutomationError("The trigger must be one of " + ", ".join(auto.TRIGGERS) + ".")
        return {"id": aid}


def edit(root, aid: str, body: dict) -> dict:
    with _lock:
        _find(root, aid)
        return row(root, auto.update(root, aid, body))


def remove(root, aid: str) -> None:
    with _lock:
        _find(root, aid)
        auto.remove(root, aid)


def enable(root, aid: str, on: bool) -> None:
    with _lock:
        _find(root, aid)
        auto.set_enabled(root, aid, on)


def keep_password(root, aid: str, body: dict) -> dict:
    """{password, imap_host, imap_port, imap_user}: the mailbox it was typed for goes with it, since
    the automation may have been changed while the Windows prompt was open."""
    with _lock:
        _find(root, aid)
        if not body.get("imap_host") or not body.get("imap_user"):
            raise auto.AutomationError("The password was not saved: say which mail server, port and user it is for.")
        auto.keep_mail_password(root, aid, str(body.get("password") or ""), auto.mailbox(body))
        return row(root, _find(root, aid))


def see_watched(app) -> None:
    """The app starts its watcher at launch only when an automation is on (automations.start_in_app):
    the first one added or turned on here starts it now. A watcher once started sees every change."""
    begin = getattr(app, "automations_start", None)
    with _lock:
        if begin is not None and getattr(app, "automations_stop", None) is None:
            app.automations_stop = begin()

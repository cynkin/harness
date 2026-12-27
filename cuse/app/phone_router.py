"""The phone app's router: the desktop's own routes for a Full-level phone (docs/designs/phone-app.md).

One sealed message at a time comes in from the relay client (`Router.handle`); the router looks
the device up, runs the SAME handler the desktop server runs, cleans what comes back and gives it
to `send` (the caller adds the counter `n` and seals). This file decides what the phone may do,
so it is plain on purpose:

  - Only a device at level "full" is served. Anything else gets status 403.
  - Every route in server.ROUTES has a class in CLASSES: "open", "password" (needs a fresh proof
    of the phone password), "laptop" (never from the phone), or a function that picks open or
    password from the request. A route with no class is "laptop": a new desktop route is refused
    until someone decides on it (a test fails until then). Every /api/devices* route is "laptop".
  - Nothing that goes to the phone is left unclean: `clean` replaces every value under a name like
    key, token, secret or password with "saved" (or ""), and masks every known secret value inside
    all strings with the same masking the shell output uses (live_output.ShellStream).
  - A run started, resumed or followed up from here is marked from_phone through CURRENT_DEVICE
    (read in runs.from_full_phone), so the gate never takes a site, place or file from the phone's
    words. The marking does not limit the options: Full keeps all of them. The desktop server never
    sets CURRENT_DEVICE.

Replies. A JSON reply is {"id","status","data"}. A reply that is raw bytes (an artifact, a file)
is {"id","status","type","raw":<base64>}. When the base64 is over RAW_PIECE (48 KB), the "res" has
"parts": <count> and no "raw", and pieces {"id","i","of","raw"} follow, in order: the phone joins the
"raw" parts of one id (i from 0 to of-1), decodes the bytes, and reads them as the reply. A JSON
reply that is itself over 48 KB goes the same way, with type "application/json; charset=utf-8": the
phone parses the joined bytes as JSON. All base64 is url-safe without padding (devices.b64). A
request's "query" is the raw query string; big request bodies come in as `part` messages first.
"""
from __future__ import annotations

import contextvars
import json
import queue
import re
import sys
import threading
import time
from urllib.parse import parse_qs, urlsplit

from . import devices as devices_module

# The device id while a handler runs for a phone, else None. Only this router sets it.
CURRENT_DEVICE: contextvars.ContextVar = contextvars.ContextVar("cuse_phone_device", default=None)
# True while a handler runs for a request whose phone-password proof was good (or a grant was live).
# Set by this router only, after the check; runs.guard_full_phone reads it and refuses goal mode and
# the administrator and sign-ins ticks without it, however the options reached the run.
PROOF_CHECKED: contextvars.ContextVar = contextvars.ContextVar("cuse_phone_proof", default=False)

RAW_PIECE = 48 * 1024            # base64 characters in one reply piece, and bytes in one request piece
BODY_TOTAL = 20 * 1024 * 1024    # a request body put together from pieces: 20 MB at most
PART_SECONDS = 60.0              # an unfinished body is dropped after this
MAX_BODIES = 4                   # unfinished bodies per device
MAX_BUSY = 8                     # requests running at once per device
JOIN_SECONDS = 0.15              # events are joined over this long
EVENTS_FRAME = 60 * 1024         # one events message is split above this many characters
STRING_CAP = 40_000              # one string in an event (a frame to the relay is 96 KB at most)
FRAME_EVERY = 0.5                # browser-pane frames: 2 a second
GRANT_SECONDS = 300.0            # "remember": password-class actions pass without a proof this long
RESTART_EVERY = 1.0              # a sub or frames message restarts its stream at most this often per device
MASK_AGE = 2.0                   # how long a list of secret values is kept before it is read again

LEVEL = "full"
LAPTOP = {"error": "Only at the laptop.", "where": "laptop"}

# ---------------------------------------------------------------- what is open, password, laptop

OPEN, PASSWORD, LAPTOP_ONLY = "open", "password", "laptop"


def _folder_key(folder) -> str:
    import os
    from pathlib import Path
    return os.path.normcase(str(Path(str(folder)).resolve()))


def _workdir_outside(app, workdir) -> bool:
    """A working folder the phone names that is not the default folder or one of the PC's workspaces."""
    if workdir in (None, ""):
        return False
    if not isinstance(workdir, str):
        return True
    try:
        from . import remote
        known = {_folder_key(f["folder"]) for f in remote.start_folders(app)}
        return _folder_key(workdir) not in known
    except Exception:  # noqa: BLE001  (cannot tell: ask for the password)
        return True


def _kept_risk(app, sid) -> bool:
    """Did the run's saved options (app.json) have the admin or sign-ins tick, or goal mode?"""
    try:
        kept = app.runs._options(sid)
    except Exception:  # noqa: BLE001
        kept = {}
    return kept.get("sign_ins") is True or kept.get("admin") is True or kept.get("mode") == "goal"


def _from_prompt_class(app, body, did, rec, params=None) -> str:
    """Branch, retry and edit start or fork with the old run's saved options: password when those
    had the administrator or sign-ins tick or goal mode (whatever the action), else open."""
    sid = (params or {}).get("sid")
    return PASSWORD if sid and _kept_risk(app, sid) else OPEN


def _workspace_class(app, body, did, rec, params=None) -> str:
    """Adding a workspace makes its folder one a phone may start in without the password: a folder
    that is not already the default folder or a workspace is the password's to add."""
    body = body if isinstance(body, dict) else {}
    return PASSWORD if _workdir_outside(app, body.get("folder")) else OPEN


def _starts_with_risk(app, body, did, rec, params=None) -> str:
    """Starting, resuming or following up needs the password with the sign-ins or administrator
    tick, or in goal mode: from the request, and (resume and follow-up) from what the run kept;
    and when the working folder is neither the default folder nor one of the PC's workspaces.
    (runs.guard_full_phone checks the effective settings again; this gives the 428 early.)"""
    body = body if isinstance(body, dict) else {}
    if body.get("sign_ins") is True or body.get("admin") is True or body.get("mode") == "goal":
        return PASSWORD
    if _workdir_outside(app, body.get("workdir")):
        return PASSWORD
    sid = (params or {}).get("sid")
    if sid:
        if _kept_risk(app, sid):
            return PASSWORD
    return OPEN


def _settings_class(app, body, did, rec, params=None) -> str:
    """Settings need the password; a body that names `yolo` is the PC's only (yolo-mode.md: the
    person turns YOLO on at the PC, in the app or a real terminal)."""
    named = {str(k).strip().lower() for k in body} if isinstance(body, dict) else set()
    return LAPTOP_ONLY if "yolo" in named else PASSWORD


def _answer_class(app, body, did, rec, params=None) -> str:
    """Answering an approval: "always" needs the password; so does a yes for a decision that may
    hide a risky kind (remote.needs_password), judged from the pending request, not from the phone."""
    body = body if isinstance(body, dict) else {}
    answer = body.get("answer")
    if answer == "always":
        return PASSWORD
    if answer in ("once", "session"):
        from . import remote
        pending = app.runs.requests.body(str((params or {}).get("rid") or ""))
        if pending is not None and pending.get("kind") == "approval" and remote.needs_password(pending.get("decision", "")):
            return PASSWORD
    return OPEN


CLASSES: dict[tuple[str, str], object] = {
    # --- reading: open (replies are cleaned)
    ("GET", "/api/state"): OPEN,
    ("GET", "/api/sessions"): OPEN,
    ("GET", "/api/schedules"): OPEN,
    ("GET", "/api/update"): OPEN,
    ("GET", "/api/sessions/{sid}/events"): OPEN,
    ("GET", "/api/sessions/{sid}/tasks"): OPEN,
    ("GET", "/api/sessions/{sid}/changes"): OPEN,
    ("GET", "/api/sessions/{sid}/diff"): OPEN,          # the same files' lines, as /file shows them
    ("GET", "/api/sessions/{sid}/file"): OPEN,
    ("GET", "/api/sessions/{sid}/artifacts"): OPEN,
    ("GET", "/api/artifacts/{sid}/{name}"): OPEN,
    ("GET", "/api/sessions/{sid}/export"): OPEN,
    ("GET", "/api/sessions/{sid}/context"): OPEN,
    ("GET", "/api/sessions/{sid}/usage"): OPEN,         # numbers only, read: context, spend, limit (usage.md)
    ("GET", "/api/sessions/{sid}/aside"): OPEN,
    ("GET", "/api/sessions/{sid}/family"): OPEN,
    ("GET", "/api/sessions/{sid}/pane"): OPEN,
    ("GET", "/api/doctor"): OPEN,
    ("GET", "/api/doctor/security"): OPEN,
    ("GET", "/api/mcp"): OPEN,
    ("GET", "/api/hooks"): OPEN,
    ("GET", "/api/harness/overview"): OPEN,
    ("GET", "/api/harness/suites"): OPEN,
    ("GET", "/api/harness/runs"): OPEN,
    ("GET", "/api/harness/runs/{rid}"): OPEN,
    ("GET", "/api/harness/compare"): OPEN,
    ("GET", "/api/processes"): OPEN,
    ("GET", "/api/settings"): OPEN,
    ("GET", "/api/handover"): OPEN,
    ("GET", "/api/limits"): OPEN,
    ("GET", "/api/pricing"): OPEN,
    ("GET", "/api/sign_ins"): OPEN,
    ("GET", "/api/channels"): OPEN,
    ("GET", "/api/trust"): OPEN,
    ("GET", "/api/commands"): OPEN,
    # The composer's @ menu lists names in any folder the request names: laptop only,
    # until the deferred phone work decides otherwise (docs/designs/command-highlight.md).
    ("GET", "/api/complete/path"): LAPTOP_ONLY,
    ("GET", "/api/plugins"): OPEN,
    ("GET", "/api/plugins/defaults"): OPEN,
    ("GET", "/api/workspaces"): OPEN,
    ("GET", "/api/profiles"): OPEN,
    ("GET", "/api/memory"): OPEN,
    ("GET", "/api/skills"): OPEN,
    ("GET", "/api/skills/proposals"): OPEN,
    ("GET", "/api/skills/{name}"): OPEN,
    ("GET", "/api/policy"): OPEN,
    # --- running tasks: open (the tick, goal-mode and approval cases are the functions)
    ("POST", "/api/sessions"): _starts_with_risk,
    ("POST", "/api/sessions/{sid}/resume"): _starts_with_risk,
    ("POST", "/api/sessions/{sid}/follow_up"): _starts_with_risk,
    ("POST", "/api/requests/{rid}"): _answer_class,
    ("POST", "/api/sessions/{sid}/stop"): OPEN,
    ("POST", "/api/sessions/{sid}/calls/{call}/stop"): OPEN,
    ("POST", "/api/sessions/{sid}/message"): OPEN,
    ("DELETE", "/api/sessions/{sid}"): OPEN,
    ("POST", "/api/sessions/{sid}/tasks/{tid}/cancel"): OPEN,
    ("POST", "/api/sessions/{sid}/tasks/{tid}/message"): OPEN,
    ("POST", "/api/sessions/{sid}/undo"): OPEN,
    ("POST", "/api/sessions/{sid}/pause"): OPEN,
    ("POST", "/api/sessions/{sid}/unpause"): OPEN,
    ("POST", "/api/sessions/{sid}/mode"): LAPTOP_ONLY,       # a going run's permissions: never from a phone
    ("POST", "/api/sessions/{sid}/checkpoint"): OPEN,
    ("POST", "/api/sessions/{sid}/from-prompt"): _from_prompt_class,
    ("POST", "/api/sessions/{sid}/rewind"): OPEN,
    ("POST", "/api/sessions/{sid}/compact"): OPEN,
    ("POST", "/api/sessions/{sid}/aside"): OPEN,      # a no-tool model answer, like compact: cannot act
    ("POST", "/api/sessions/{sid}/drop"): OPEN,
    ("POST", "/api/sessions/{sid}/unpin"): OPEN,      # only what a later compaction may fold, like drop
    ("POST", "/api/sessions/{sid}/pane/take"): OPEN,
    ("POST", "/api/sessions/{sid}/pane/give"): OPEN,
    ("POST", "/api/sessions/{sid}/pane/input"): OPEN,
    # research-pane.md: the research pane's own routes stay at the laptop (no phone access).
    ("POST", "/api/sessions/{sid}/pane/open"): LAPTOP_ONLY,
    ("POST", "/api/sessions/{sid}/pane/close"): LAPTOP_ONLY,
    ("GET", "/api/sessions/{sid}/research"): LAPTOP_ONLY,
    ("GET", "/api/sessions/{sid}/research/export"): LAPTOP_ONLY,
    ("POST", "/api/sessions/{sid}/research/search"): LAPTOP_ONLY,
    ("POST", "/api/sessions/{sid}/research/crawl"): LAPTOP_ONLY,
    ("POST", "/api/sessions/{sid}/research/crawl/{cid}/{act}"): LAPTOP_ONLY,
    ("POST", "/api/harness/suites/{name}/run"): OPEN,
    ("POST", "/api/processes/{pid}/stop"): OPEN,
    ("POST", "/api/handover"): OPEN,
    ("POST", "/api/attachments"): OPEN,
    # multimodal.md 4 and reload.md (7 Dec): at the laptop until the owner says the phone may
    # use them (the cautious choice; asked).
    ("GET", "/api/voice"): LAPTOP_ONLY,
    ("POST", "/api/voice"): LAPTOP_ONLY,
    ("POST", "/api/reload"): LAPTOP_ONLY,
    ("POST", "/api/providers/{name}/test"): OPEN,
    ("POST", "/api/workspaces"): _workspace_class,
    ("POST", "/api/workspaces/remove"): OPEN,
    ("PUT", "/api/memory"): OPEN,
    ("POST", "/api/skills/proposals/{name}/keep"): OPEN,
    ("DELETE", "/api/skills/proposals/{name}"): OPEN,
    ("PUT", "/api/skills/{name}"): OPEN,
    ("DELETE", "/api/skills/{name}"): OPEN,
    # --- changes keys, sign-ins, policy, trust, limits, settings, channels, plugins, presets: password
    ("PUT", "/api/keys/{provider}"): PASSWORD,
    ("DELETE", "/api/keys/{provider}"): PASSWORD,
    ("POST", "/api/sign_ins"): PASSWORD,
    ("DELETE", "/api/sign_ins/{sid}"): PASSWORD,
    ("PUT", "/api/policy"): PASSWORD,
    # Free mode and the injection defences (free-mode.md): set only at this PC, never from a phone.
    ("PUT", "/api/policy/free"): LAPTOP_ONLY,
    ("PUT", "/api/settings"): _settings_class,
    ("PUT", "/api/limits"): PASSWORD,
    ("PUT", "/api/pricing"): PASSWORD,          # price-calendar.md: as Limits
    ("POST", "/api/trust"): PASSWORD,
    ("POST", "/api/trust/remove"): PASSWORD,
    ("PUT", "/api/channels/telegram"): PASSWORD,
    ("POST", "/api/channels/telegram/test"): PASSWORD,
    ("PUT", "/api/channels/push"): PASSWORD,
    ("POST", "/api/channels/push/test"): PASSWORD,
    ("PUT", "/api/channels/discord"): PASSWORD,         # watch-only notices (channels.md, step 2);
    ("POST", "/api/channels/discord/test"): PASSWORD,   # their secrets are set only in a terminal
    ("PUT", "/api/channels/slack"): PASSWORD,
    ("POST", "/api/channels/slack/test"): PASSWORD,
    ("PUT", "/api/channels/email"): PASSWORD,
    ("POST", "/api/channels/email/test"): PASSWORD,
    ("POST", "/api/plugins"): PASSWORD,
    ("POST", "/api/presets"): PASSWORD,
    # --- the laptop's own: never from the phone
    ("POST", "/api/pick-folder"): LAPTOP_ONLY,
    # Making and changing schedules: at the laptop only (scheduled-app.md); a phone reads the list.
    ("POST", "/api/schedules"): LAPTOP_ONLY,
    ("PUT", "/api/schedules/{sid}"): LAPTOP_ONLY,
    ("DELETE", "/api/schedules/{sid}"): LAPTOP_ONLY,
    ("POST", "/api/schedules/{sid}/enabled"): LAPTOP_ONLY,
    # Automations hold folders, ports and a mail server, and a new webhook's token: at the laptop only, the list too.
    ("GET", "/api/automations"): LAPTOP_ONLY,
    ("POST", "/api/automations"): LAPTOP_ONLY,
    ("PUT", "/api/automations/{aid}"): LAPTOP_ONLY,
    ("DELETE", "/api/automations/{aid}"): LAPTOP_ONLY,
    ("POST", "/api/automations/{aid}/enabled"): LAPTOP_ONLY,
    ("PUT", "/api/automations/{aid}/password"): LAPTOP_ONLY,
    ("GET", "/api/schedule-pause"): LAPTOP_ONLY,
    ("PUT", "/api/schedule-pause"): LAPTOP_ONLY,
    ("GET", "/api/schedule-history"): LAPTOP_ONLY,   # scheduled-history.md: at the laptop only
    ("POST", "/api/reveal"): LAPTOP_ONLY,
    # Profiles, hooks and MCP servers edited in Settings (profiles-app.md): at the laptop only. A
    # hook or a server runs a program on this PC; an MCP entry may carry environment values.
    ("GET", "/api/profiles/{name}"): LAPTOP_ONLY,
    ("PUT", "/api/profiles/{name}"): LAPTOP_ONLY,
    ("DELETE", "/api/profiles/{name}"): LAPTOP_ONLY,
    ("PUT", "/api/hooks"): LAPTOP_ONLY,
    ("GET", "/api/mcp/{name}"): LAPTOP_ONLY,
    ("PUT", "/api/mcp/{name}"): LAPTOP_ONLY,
    ("DELETE", "/api/mcp/{name}"): LAPTOP_ONLY,
}


def route_class(method: str, pattern: str):
    """The class of a route: a string, or a function(app, body, did, rec, params) giving one.
    Every /api/devices* route is laptop-only by rule; a route nobody classified is laptop-only too."""
    if pattern.startswith("/api/devices"):
        return LAPTOP_ONLY
    return CLASSES.get((method, pattern), LAPTOP_ONLY)


# ---------------------------------------------------------------- the cleaner (phone-app.md, 4)

_NAME = re.compile(r"(?i)key|token|secret|password|passphrase|cookie|credential")
# The name of an environment variable; the shortcut's keys; a key press in a tool's arguments ("key":
# "Enter"). A provider's key under a bare "key" is still masked by its value (Masker).
_NOT_SECRETS = {"key_env", "handover_key", "key", "keys"}
_KEY = re.compile(r"(?i)\b(bearer\s+|sk-)[A-Za-z0-9._\-]{6,}")     # live_output.KEY, but only at a word start
_BLOB = re.compile(r"[A-Za-z0-9+/=_\-\r\n]+")


def secret_name(name) -> bool:
    """Is a field called this the kind that holds a secret? "tokens" and "context_tokens" (counts) are not."""
    low = str(name).lower()
    if low in _NOT_SECRETS:
        return False
    return bool(_NAME.search(low.replace("tokens", "")))


# Secrets inside command lines, env assignments and URLs (an MCP server's command, a hook's run line).
_HINT = re.compile(r"(?i)key|token|secret|pass|pwd|://")
_FLAG = re.compile(r"(?i)(?<![\w-])(--?[\w-]*(?:key|token|secret|password|passwd|pwd)[\w-]*)"
                   r"(=|[ \t]+)(\"[^\"]*\"|'[^']*'|[^\s\"'&;]+)")
_ENV = re.compile(r"(?<![\w\-.])([A-Za-z_][A-Za-z0-9_]*)=(\"[^\"]*\"|'[^']*'|[^\s\"'&;]+)")
_USERINFO = re.compile(r"(?i)\b([a-z][a-z0-9+.\-]*://)[^\s/@\"'<>]+@")


def scrub(text: str) -> str:
    """Secrets in a command line or a URL masked: the value after a --...key/token/secret/password
    flag ("--x v" and "--x=v"), NAME=value where NAME is a secret name, URL query values with such a
    name, and URL user:password@ parts. Cheap: skipped when the text has no hint."""
    if not _HINT.search(text):
        return text
    from ..live_output import MASK
    text = _USERINFO.sub(lambda m: m.group(1) + MASK + "@", text)

    def flag(m):
        if m.group(2) != "=" and m.group(3).startswith("-"):      # "--password --verbose": no value here
            return m.group(0)
        return m.group(1) + m.group(2) + MASK

    def env(m):
        return m.group(1) + "=" + MASK if secret_name(m.group(1)) else m.group(0)
    return _ENV.sub(env, _FLAG.sub(flag, text))


class Masker:
    """Known secret values (the providers' keys, saved sign-ins, secrets a run typed) masked inside
    strings, with the shell output's own helper (live_output.ShellStream.mask)."""

    def __init__(self, app):
        self.app = app
        self.lock = threading.Lock()
        self.at = -1e9
        self.stream = None

    def refresh(self) -> None:
        with self.lock:
            self.at = -1e9

    def _build(self):
        from ..live_output import ShellStream, known_keys
        extra: list[str] = []
        keys: list[str] = []
        try:
            cfg = self.app.config()
            keys = known_keys(cfg)
            from .. import vault
            for entry in vault._read(cfg.root):
                for field in ("password", "totp", "code", "secret"):
                    value = entry.get(field)
                    if isinstance(value, str) and len(value) >= 4:
                        extra.append(value)
        except Exception:  # noqa: BLE001  (an unreadable store masks what it could read)
            pass
        try:
            for live in list(self.app.runs.live.values()):
                extra += [s for s in list(live.secrets) if isinstance(s, str)]
        except Exception:  # noqa: BLE001
            pass
        return ShellStream(lambda m: None, secrets=extra, keys=keys)

    def mask(self, text: str) -> str:
        with self.lock:
            if self.stream is None or time.monotonic() - self.at > MASK_AGE:
                self.stream, self.at = self._build(), time.monotonic()
            stream = self.stream
        from ..live_output import MASK
        for value in sorted(stream._values(), key=len, reverse=True):
            text = text.replace(value, MASK)
        return scrub(_KEY.sub(lambda m: m.group(1) + MASK, text))


def _hide_secret_approval(value: dict) -> dict:
    """An approval of a decision that may carry a password, token or code: its arguments and its
    "what" are replaced exactly as remote.phone_request does."""
    from . import remote
    out = dict(value)
    out["args"] = {k: (v if str(k).lower() in remote.SHOWN_ARGS else "(hidden on the phone)")
                   for k, v in ((value.get("args") if isinstance(value.get("args"), dict) else None) or {}).items()}
    out["what"] = str(value.get("tool") or "").replace("_", " ") + " (details hidden on the phone)"
    return out


def clean(value, masker: Masker, _name=None):
    """A reply or an event as the phone may see it. A string under a secret-looking name becomes
    "saved" ("" when empty); numbers and booleans stay; every known secret is masked in every string."""
    if isinstance(value, dict):
        if value.get("kind") == "approval":
            from . import remote
            if value.get("decision") in remote.SECRET_DECISIONS:
                value = _hide_secret_approval(value)
        return {str(k): clean(v, masker, str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v, masker, _name) for v in value]
    if isinstance(value, str):
        if _name is not None and secret_name(_name):
            return "saved" if value else ""
        return masker.mask(value)
    return value


def _fit(value):
    """One string of an event is cut to STRING_CAP (an image to "[image]"), so a frame stays small."""
    if isinstance(value, dict):
        return {k: _fit(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_fit(v) for v in value]
    if isinstance(value, str) and len(value) > STRING_CAP:
        if value.startswith("data:image/") or _BLOB.fullmatch(value[:2000]):
            return "[image]"
        return value[:STRING_CAP] + "…"
    return value


# ---------------------------------------------------------------- the router

class _Device:
    """What the router keeps for one device."""

    def __init__(self):
        self.lock = threading.Lock()            # one send at a time to this device
        self.parts: dict[str, dict] = {}        # body id -> {"of", "pieces", "bytes", "t"}
        self.sub = None                         # (thread, stop event)
        self.frames = None
        self.busy = 0
        self.started = {"sub": None, "frames": None}     # when each stream was last (re)started


def _nonce(msg: dict):
    """The phone's "c" for a subscription: a string of 1 to 64 characters, else None (an older phone)."""
    c = msg.get("c")
    return c if isinstance(c, str) and 0 < len(c) <= 64 else None


class Router:
    def __init__(self, app, devices, threaded: bool = True, clock=time.monotonic):
        self.app, self.devices = app, devices
        self.threaded = threaded                # a request runs on its own thread (tests may turn it off)
        self.clock = clock
        self.masker = Masker(app)
        self.lock = threading.Lock()
        self.dev: dict[str, _Device] = {}
        # Password grants: device id -> (end time on self.clock, password stamp). In memory only.
        self.grants: dict[str, tuple[float, object]] = {}
        watchers = getattr(devices, "watchers", None)
        if isinstance(watchers, list):
            watchers.append(self._devices_changed)

    def detach(self) -> None:
        """Stop listening to the devices (the relay client calls it when this router is replaced)."""
        try:
            self.devices.watchers.remove(self._devices_changed)
        except (AttributeError, ValueError):
            pass
        with self.lock:
            self.grants.clear()

    # ---- the "remember" grant (a good proof plus "grant": true, GRANT_SECONDS long)

    def _stamp(self, did: str):
        pw = (self.devices.get(did) or {}).get("password")
        return pw.get("salt2") if isinstance(pw, dict) else None

    def _grant_live(self, did: str) -> bool:
        with self.lock:
            g = self.grants.get(did)
        if g is None:
            return False
        rec = self.devices.get(did) or {}
        if self.clock() >= g[0] or g[1] != self._stamp(did) or rec.get("level") != LEVEL or not self.devices.active(did):
            self.revoke(did)
            return False
        return True

    def revoke(self, did: str) -> None:
        with self.lock:
            self.grants.pop(did, None)

    def _devices_changed(self) -> None:
        """Unpaired, level changed, locked: its grant ends at once."""
        for did in list(self.grants):
            rec = self.devices.get(did)
            if rec is None or rec.get("level") != LEVEL or not self.devices.active(did):
                self.revoke(did)

    # ---- plumbing

    def _device(self, did: str) -> _Device:
        with self.lock:
            return self.dev.setdefault(did, _Device())

    def _send(self, did: str, send, message: dict) -> None:
        d = self._device(did)
        with d.lock:
            try:
                send(message)
            except Exception:  # noqa: BLE001  (the socket went away: the relay client's concern)
                pass

    def handle(self, did: str, rec: dict, msg: dict, send) -> None:
        """One opened, freshness-checked message from device `did` (rec is its record)."""
        if not isinstance(msg, dict):
            return
        kind = msg.get("k")
        fresh = self.devices.get(did) or {}
        if fresh.get("level") != LEVEL or not self.devices.active(did):
            self.revoke(did)
            if kind == "req":
                self._reply(did, send, msg.get("id"), 403, {"error": "This phone is not allowed to do that."})
            return
        rec = fresh
        if kind == "req":
            self._start_req(did, rec, msg, send)
        elif kind == "part":
            self._part(did, msg)
        elif kind == "sub":
            self._sub(did, send, _nonce(msg))
        elif kind == "unsub":
            self._stop(did, "sub")
            self._device(did).started["sub"] = None          # an explicit off, then on, is not a repeat
        elif kind == "frames":
            self._frames(did, str(msg.get("sid") or ""), send, _nonce(msg))
        elif kind == "frames_stop":
            self._stop(did, "frames")
            self._device(did).started["frames"] = None

    def closed(self, did: str) -> None:
        """The device's socket went: stop its threads and forget its unfinished bodies."""
        self._stop(did, "sub")
        self._stop(did, "frames")
        with self.lock:
            self.dev.pop(did, None)
            self.grants.pop(did, None)

    def _stop(self, did: str, which: str) -> None:
        d = self._device(did)
        with self.lock:
            running = getattr(d, which)
            setattr(d, which, None)
        if running:
            running[1].set()

    # ---- replies

    def _reply(self, did: str, send, rid, status: int, data=None, raw: bytes | None = None, kind: str = "") -> None:
        if raw is None:
            text = json.dumps(clean(json.loads(json.dumps(data, default=str)), self.masker),
                              ensure_ascii=False, default=str)
            if len(text) <= RAW_PIECE:
                return self._send(did, send, {"k": "res", "id": rid, "status": status, "data": json.loads(text)})
            raw, kind = text.encode("utf-8"), "application/json; charset=utf-8"
        else:
            raw = self._mask_bytes(raw, kind)
        encoded = devices_module.b64(raw)               # url-safe, no padding
        if len(encoded) <= RAW_PIECE:
            return self._send(did, send, {"k": "res", "id": rid, "status": status, "raw": encoded, "type": kind})
        pieces = [encoded[i:i + RAW_PIECE] for i in range(0, len(encoded), RAW_PIECE)]
        self._send(did, send, {"k": "res", "id": rid, "status": status, "type": kind, "parts": len(pieces)})
        for i, piece in enumerate(pieces):
            self._send(did, send, {"k": "res_part", "id": rid, "i": i, "of": len(pieces), "raw": piece})

    def _mask_bytes(self, raw: bytes, kind: str) -> bytes:
        """A text reply (a page, a file) with known secrets masked; other bytes pass as they are."""
        low = (kind or "").lower()
        if not (low.startswith("text/") or "json" in low or "xml" in low or "javascript" in low):
            return raw
        try:
            return self.masker.mask(raw.decode("utf-8")).encode("utf-8")
        except UnicodeDecodeError:
            return raw

    # ---- a request

    def _start_req(self, did: str, rec: dict, msg: dict, send) -> None:
        d = self._device(did)
        with self.lock:
            if d.busy >= MAX_BUSY:
                full = True
            else:
                d.busy += 1
                full = False
        if full:
            return self._reply(did, send, msg.get("id"), 429, {"error": "Too many requests at once."})

        def work():
            try:
                self._req(did, rec, msg, send)
            except Exception as e:  # noqa: BLE001  (never a trace to the phone: the kind of failure only)
                sys.stderr.write(f"cuse.app: phone request failed: {type(e).__name__}\n")
                try:
                    self._reply(did, send, msg.get("id"), 500, {"error": f"The server failed ({type(e).__name__})."})
                except Exception:  # noqa: BLE001
                    pass
            finally:
                with self.lock:
                    d.busy -= 1
        if self.threaded:
            threading.Thread(target=work, daemon=True, name="cuse-phone-req").start()
        else:
            work()

    def _body(self, did: str, msg: dict, method: str):
        """The request's JSON body: from its pieces, from "body", or {} (the desktop reads none for GET)."""
        if method not in ("POST", "PUT"):
            return {}
        if msg.get("body_parts") is not None:
            d = self._device(did)
            rid = str(msg.get("id"))
            with self.lock:
                got = d.parts.pop(rid, None)
            try:
                of = int(msg["body_parts"])
            except (TypeError, ValueError):
                of = -1
            if got is None or got["of"] != of or sorted(got["pieces"]) != list(range(of)):
                raise _Bad(400, "The request's pieces did not all arrive.")
            raw = b"".join(got["pieces"][i] for i in range(of))
            try:
                body = json.loads(raw) if raw.strip() else {}
            except ValueError:
                raise _Bad(400, "The body is not JSON.") from None
        else:
            body = msg.get("body")
            body = {} if body is None else body
        if not isinstance(body, dict):
            raise _Bad(400, "The body must be a JSON object.")
        return body

    def _req(self, did: str, rec: dict, msg: dict, send) -> None:
        from . import server
        rid = msg.get("id")
        method = str(msg.get("method") or "").upper()
        try:
            url = urlsplit(str(msg.get("path") or ""))
            query = parse_qs(url.query, keep_blank_values=True)
            given = msg.get("query")
            if isinstance(given, str):
                given = parse_qs(given.lstrip("?"), keep_blank_values=True)
            if isinstance(given, dict):
                for k, v in given.items():
                    query.setdefault(str(k), [str(x) for x in (v if isinstance(v, list) else [v])])
            if not url.path.startswith("/api/") or url.path == "/api/stream":
                return self._reply(did, send, rid, 404, {"error": f"No such route: {method} {url.path}"})
            found = server.ROUTES.match_full(method, url.path)
            if found is None:
                return self._reply(did, send, rid, 404, {"error": f"No such route: {method} {url.path}"})
            fn, params, pattern = found
            body = self._body(did, msg, method)
            cls = route_class(method, pattern)
            judged = callable(cls)
            if judged:
                cls = cls(self.app, body, did, rec, params)
            proved = False
            if method != "GET":
                self._log(did, rec, f"{method} {pattern}", path=url.path, method=method,
                          **({"refused": "laptop"} if cls != OPEN and cls != PASSWORD else {}))
            if cls == OPEN and judged and (msg.get("proof") not in (None, "") or self._grant_live(did)):
                # An open start (a profile or the settings may still give goal mode): a proof the
                # phone sent, or a live grant, is checked so runs.guard_full_phone can let it through.
                cls = PASSWORD
            if cls == OPEN:
                pass
            elif cls == PASSWORD:
                refusal = self._password(did, msg)
                if refusal is not None:
                    if method != "GET":
                        self._log(did, rec, f"refused: {refusal[1].get('error')}", path=url.path, method=method)
                    return self._reply(did, send, rid, *refusal)
                proved = True
            else:
                return self._reply(did, send, rid, 403, dict(LAPTOP))
            token = CURRENT_DEVICE.set(did)
            checked = PROOF_CHECKED.set(proved)
            try:
                result = fn(self.app, body=body, query=query, **params)
            finally:
                PROOF_CHECKED.reset(checked)
                CURRENT_DEVICE.reset(token)
            if method != "GET":
                self.masker.refresh()           # a key or a sign-in may have just been saved
            if isinstance(result, server.Raw):
                return self._reply(did, send, rid, 200, raw=result.body, kind=result.kind)
            status, data = result if isinstance(result, tuple) else (200, result)
            self._reply(did, send, rid, status, data)
        except _Bad as e:
            self._reply(did, send, rid, e.status, {"error": str(e)})
        except server.ApiError as e:
            self._reply(did, send, rid, e.status, {"error": str(e)})
        except server.Refused as e:
            if e.status == 428:                 # runs.guard_full_phone: this run needs the phone password
                need = self._password(did, {}) or (428, {"error": "This needs the phone password.", "need": "password"})
                return self._reply(did, send, rid, *need)
            self._reply(did, send, rid, e.status, {"error": str(e)})
        except ValueError as e:
            self._reply(did, send, rid, 400, {"error": str(e)})
        except Exception as e:  # noqa: BLE001  (never a trace: the kind of failure only)
            sys.stderr.write(f"cuse.app: phone {method} failed: {type(e).__name__}\n")
            self._reply(did, send, rid, 500, {"error": f"The server failed ({type(e).__name__})."})

    def _password(self, did: str, msg: dict):
        """None when the proof is right (or a grant is live and no proof came), else (status, data)
        for the phone. A good proof with "grant": true starts a grant (GRANT_SECONDS, in memory);
        a wrong proof, a lock or a missing password ends it."""
        info = self.devices.password_info(did)
        if not info.get("set"):
            self.revoke(did)
            return 423, {"error": "Set a phone password for this phone at the laptop first.",
                         "need": "password", "locked": True}
        if info.get("locked"):
            self.revoke(did)
            return 423, {"error": "Five wrong phone passwords: password actions from this phone are off until you "
                                  "turn them on at the laptop.", "need": "password", "locked": True}
        proof = msg.get("proof")
        if proof in (None, ""):
            if self._grant_live(did):
                return None
            return 428, {"error": "This needs the phone password.", "need": "password",
                         "salt": info.get("salt"), "iterations": info.get("iterations")}
        try:
            h = devices_module.unb64(proof)
        except (ValueError, TypeError):
            h = b""
        if self.devices.check_proof(did, h):
            if msg.get("grant") is True:
                with self.lock:
                    self.grants[did] = (self.clock() + GRANT_SECONDS, self._stamp(did))
            return None
        self.revoke(did)
        after = self.devices.password_info(did)
        if after.get("locked"):
            return 423, {"error": "Five wrong phone passwords: password actions from this phone are off until you "
                                  "turn them on at the laptop.", "need": "password", "locked": True}
        return 403, {"error": "Wrong phone password.", "need": "password", "wrong": True,
                     "salt": after.get("salt"), "iterations": after.get("iterations")}

    def _log(self, did: str, rec: dict, action: str, **more) -> None:
        """The remote log, as remote.py writes a phone's actions (never a body)."""
        from .devices import log
        log(self.devices.root, {"by": "phone", "device": did, "name": rec.get("name"), "action": action, **more})

    # ---- a large body, in pieces

    def _part(self, did: str, msg: dict) -> None:
        d = self._device(did)
        now = self.clock()
        rid = str(msg.get("id"))
        try:
            i, of = int(msg["i"]), int(msg["of"])
            data = devices_module.unb64(msg.get("data"))
        except (KeyError, TypeError, ValueError):
            return
        most = BODY_TOTAL // RAW_PIECE + 1
        if len(rid) > 64 or not (0 <= i < of <= most) or len(data) > RAW_PIECE:
            return
        with self.lock:
            for k in [k for k, p in d.parts.items() if now - p["t"] > PART_SECONDS]:
                del d.parts[k]
            got = d.parts.get(rid)
            if got is None:
                if len(d.parts) >= MAX_BODIES:
                    return
                got = d.parts[rid] = {"of": of, "pieces": {}, "bytes": 0, "t": now}
            if got["of"] != of:
                del d.parts[rid]
                return
            if i in got["pieces"]:
                got["bytes"] -= len(got["pieces"][i])
            if got["bytes"] + len(data) > BODY_TOTAL:
                del d.parts[rid]
                return
            got["pieces"][i] = data
            got["bytes"] += len(data)

    # ---- the event stream

    def _debounced(self, did: str, which: str) -> bool:
        """True when this device's `which` stream was (re)started less than RESTART_EVERY ago: the
        message is ignored and the current stream stays. Otherwise the time is noted."""
        d = self._device(did)
        now = self.clock()
        with self.lock:
            last = d.started.get(which)
            if last is not None and now - last < RESTART_EVERY:
                return True
            d.started[which] = now
            return False

    def _sub(self, did: str, send, c=None) -> None:
        if self._debounced(did, "sub"):
            return
        self._stop(did, "sub")
        stop = threading.Event()
        thread = threading.Thread(target=self._events, args=(did, send, stop, c), daemon=True, name="cuse-phone-events")
        d = self._device(did)
        with self.lock:
            d.sub = (thread, stop)
        thread.start()

    def _events(self, did: str, send, stop: threading.Event, c=None) -> None:
        hub = self.app.hub
        q = hub.subscribe()
        try:
            self._push(did, send, list(self.app.runs.hello()), c)
            while not stop.is_set() and not self.app.closing.is_set():
                try:
                    first = q.get(timeout=0.25)
                except queue.Empty:
                    continue
                if first is None:
                    break
                batch, end, ended = [first], time.monotonic() + JOIN_SECONDS, False
                while True:
                    left = end - time.monotonic()
                    if left <= 0:
                        break
                    try:
                        more = q.get(timeout=left)
                    except queue.Empty:
                        break
                    if more is None:
                        ended = True
                        break
                    batch.append(more)
                self._push(did, send, batch, c)
                if ended:
                    break
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"cuse.app: phone events stopped: {type(e).__name__}\n")
        finally:
            hub.unsubscribe(q)

    def _push(self, did: str, send, messages: list, c=None) -> None:
        """Cleaned events as {"k":"events","list":[...]} (with the subscription's "c" when the phone
        sent one), split so no message is too big for a frame."""
        if not messages:
            return
        tag = {"c": c} if c else {}
        items = [_fit(clean(json.loads(json.dumps(m, default=str)), self.masker)) for m in messages]
        group, size = [], 0
        for item in items:
            n = len(json.dumps(item, ensure_ascii=False))
            if group and size + n > EVENTS_FRAME:
                self._send(did, send, {"k": "events", "list": group, **tag})
                group, size = [], 0
            group.append(item)
            size += n
        if group:
            self._send(did, send, {"k": "events", "list": group, **tag})

    # ---- the browser pane's frames

    def _frames(self, did: str, sid: str, send, c=None) -> None:
        from . import server
        if self._debounced(did, "frames"):
            return
        tag = {"c": c} if c else {}
        self._stop(did, "frames")
        try:
            self.app.runs.dir(sid)
        except Exception:  # noqa: BLE001  (no such run)
            return self._send(did, send, {"k": "frame", "sid": sid, "end": True, **tag})
        stop = threading.Event()
        thread = threading.Thread(target=self._pane, args=(did, sid, send, stop, server, tag), daemon=True,
                                  name="cuse-phone-frames")
        d = self._device(did)
        with self.lock:
            d.frames = (thread, stop)
        thread.start()

    def _pane(self, did: str, sid: str, send, stop: threading.Event, server, tag: dict | None = None) -> None:
        """The same frame generator the desktop's pane stream uses; at most 2 frames a second, and
        after a pause the newest frame, never a queue of old ones."""
        frames = None
        try:
            frames = server._panes(self.app).frames(sid, closing=self.app.closing, keepalive=1.0)     # a quiet pane still wakes us, to see a stop
            last = 0.0
            for frame in frames:
                if stop.is_set():
                    break
                if frame is None:
                    continue
                self._send(did, send, {"k": "frame", "sid": sid, "seq": frame["seq"], "w": frame["w"],
                                       "h": frame["h"], "jpeg": frame["jpeg"], **(tag or {})})
                last = time.monotonic()
                if stop.wait(max(0.0, FRAME_EVERY - (time.monotonic() - last))):
                    break
            if not stop.is_set():
                self._send(did, send, {"k": "frame", "sid": sid, "end": True, **(tag or {})})
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"cuse.app: phone frames stopped: {type(e).__name__}\n")
        finally:
            if frames is not None:
                frames.close()


class _Bad(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status

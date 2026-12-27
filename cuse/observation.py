"""Bounded per-run observations and recovery. Never repeat an action on a guess."""
from __future__ import annotations

import time
from collections import Counter
from dataclasses import dataclass

from .strategy import digest


@dataclass(frozen=True)
class Observation:
    revision: int
    observed: float
    signature: str
    identities: frozenset[str]


def update(ctx, tool, args, result):
    state = ctx.state
    family = tool.toolset
    surface = (state.get("browser_seen") if family == "browser" else
               state.get("app_seen") if family == "app" else None) or {}
    if not isinstance(surface, dict):
        surface = {}
    place = (family, args.get("device") or args.get("host") or state.get("device_id"),
             state.get("app_current") if family in {"app", "screen"} else None,
             surface.get("tab"), surface.get("url"), args.get("path"))
    key = digest(place)
    seen = state.setdefault("observations", {})
    old = seen.pop(key, None)
    signature = digest(result.signature or (result.data or {}).get("file_evidence") or result.text)
    # A semantic target must be unique on this surface. IDs and coordinates may change.
    controls = surface.get("controls") or []
    if isinstance(controls, dict):
        controls = list(controls.values())
    names = Counter(digest([key, c.get("frame"), c.get("role"), c.get("kind"),
                            c.get("label") or c.get("name") or c.get("text")])
                    for c in controls[:512] if isinstance(c, dict)
                    and (c.get("label") or c.get("name") or c.get("text")))
    ids = frozenset(n for n, count in names.items() if count == 1)
    changed = old is None or old.signature != signature or ids != old.identities
    rev = (old.revision if old else 0) + int(changed)
    if result.ok:
        seen[key] = Observation(rev, time.time(), signature, ids)
    if len(seen) > 64:
        seen.pop(next(iter(seen)))
    return dict(revision=rev, changed=changed, invalidated=len(old.identities - ids) if old else 0)


ADVICE = {
    "missing": "Read the surface again and locate a unique control.",
    "stale": "Discard old control numbers. Read the current view before continuing.",
    "changed": "Check the window, tab and target again.",
    "network": "Wait for connectivity before a fresh read.",
    "lost_ack": "Check for a receipt before doing anything else. Do not resend.",
    "crash": "Check the last verified checkpoint before resuming.",
    "timeout": "Wait for an observable condition, then check the current state.",
    "parameters": "Check the arguments against the tool schema.",
    "permission": "Stop this operation. Respect the restriction.",
    "unsupported": "Choose a supported method for the requested operation.",
    "partial": "Reconcile completed steps. Replan only unfinished work.",
    "uncertain": "Check existing effects. Do not resend.",
    "conflict": "Wait for the owner of the resource to finish.",
    "repeated": "Stop repeating this strategy and revise the affected step.",
}


def failure(result):
    d = result.data or {}
    if result.uncertain:
        return "lost_ack" if d.get("transport_error") or "acknowledg" in result.text.lower() else "uncertain"
    if d.get("partial"):
        return "partial"
    if d.get("refused") or d.get("refusal") or not result.dispatched:
        return "permission"
    text = result.text.lower()
    for category, words in (
        ("permission", ("denied", "refused", "permission", "blocked", "not allowed", "approval")),
        ("stale", ("stale", "changed since", "last read")),
        ("missing", ("no control", "not found", "does not exist", "missing element")),
        ("changed", ("page changed", "window changed", "another window")),
        ("conflict", ("busy", "resource", "in use")),
        ("timeout", ("timed out", "timeout")),
        ("network", ("network", "connection", "offline")),
        ("crash", ("crashed", "window has closed")),
        ("unsupported", ("unsupported", "not supported", "unavailable")),
    ):
        if any(w in text for w in words):
            return category
    return "parameters"


def record(run, call, result):
    tool = run.tools.get(call.name)
    if not tool or tool.toolset == "core":
        return
    ctx = run.ctx
    resolver = ctx.state["resolver"]
    opt, elapsed = ctx.state.get("method_times", {}).pop(call.id, (None, 0))
    if not opt:
        return
    data = result.data or {}
    changes = update(ctx, tool, call.args, result)
    if not result.cancelled:
        success = (True if result.ok and result.confidence == "verified" else
                   False if not result.ok and result.dispatched else None)
        if result.ok and tool.name == "read_file" and tool.toolset == "files":
            version = ctx.state.get("file_versions", {}).get(data.get("path"))
            if version and version.get("sha256") and data.get("lines"):
                success = True
        resolver.observe(opt, success, elapsed, data.get("cost", 0))
    kind = "" if result.ok or result.cancelled else failure(result)
    if kind and kind not in {"permission", "partial", "uncertain", "lost_ack"} and resolver.failed.get(opt.key, 0) >= 2:
        kind = "repeated"
    method = data.get("engine") if tool.name == "search_text" else opt.method
    run.session.append("strategy", method=method or opt.method, failure=kind, **changes)
    if kind:
        run.remind("recovery", ADVICE[kind])
        # Only a known stale/missing DOM target may request an extra read. No
        # action is reissued. The driver sees the new ids through normal tool history.
        if (kind in ("missing", "stale") and call.name in ("browser_click", "browser_fill")
                and result.changed is False and ctx.state.get("browser_seen")):
            ctx.state["refresh_browser"] = True
    elif tool.toolset == "browser":
        ctx.state.pop("refresh_browser", None)


def refresh(run):
    state = run.ctx.state
    if not state.pop("refresh_browser", False):
        return
    if ("browser_read" not in run.offered or run.interrupted() or run.person_waiting()
            or run.ctx.cancel.is_set() or run.budget() or run.journal.unsettled(current=True)):
        return
    run.harness_call("browser_read", {"mode": "controls"}, "recovery",
                     f"refresh_{len(run.session.events())}")

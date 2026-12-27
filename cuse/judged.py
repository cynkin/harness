"""What the gate judged, kept until the call runs. Tools that act on whatever is at a place or has the keyboard name no control,
so another one can be there by the time the person has answered. The gate reads their facts once per call (`once`): every
later look of the gate uses the same ones, and the tool compares what it is about to press with them (`changed`)."""
from __future__ import annotations

import json
import zlib

TOOLS = {"browser_point", "browser_key", "app_key", "app_type", "app_click_at", "screen_key", "screen_type"}
KEPT = 8                    # calls judged and not run: ones the person refused, mostly
SHOWN = 200                 # characters of a list of keys in a question


def _key(name: str, args: dict) -> str:
    return json.dumps([name, args or {}], sort_keys=True, default=str)


def begin(tool, args: dict, ctx) -> None:
    """The gate starts to judge this call: what was read for an earlier one like it is over."""
    if getattr(tool, "name", "") in TOOLS and getattr(ctx, "state", None) is not None:
        kept, key = ctx.state.setdefault("judged", {}), _key(tool.name, args)
        kept.pop(key, None)
        for old in list(kept)[:max(0, len(kept) - KEPT + 1)]:
            del kept[old]
        kept[key] = None


def once(tool, args: dict, ctx) -> dict | None:
    """tool.facts, read once from `begin` until the call runs."""
    kept = (getattr(ctx, "state", None) or {}).get("judged") or {}
    key = _key(tool.name, args) if getattr(tool, "name", "") in TOOLS else None
    if key not in kept:
        return tool.facts(args, ctx)
    if kept[key] is None:
        kept[key] = tool.facts(args, ctx) or {}
    return dict(kept[key])


def take(name: str, args: dict, ctx) -> dict | None:
    """The facts this call was judged by, once; None when no gate judged it."""
    return (ctx.state.get("judged") or {}).pop(_key(name, args), None)


def pressed(facts: dict) -> tuple | None:
    """What tells one press from another: the words the gate's question says it in. None: nothing is pressed or sent."""
    f = {**facts, **(facts.get("press") or {})}
    if not facts.get("press") and not f.get("submits"):
        return None
    return (f.get("role"), f.get("label"), f.get("url"), bool(f.get("submits")), f.get("form"), bool(f.get("unsure")),
            f.get("checked"))


def changed(before: dict | None, now: dict) -> str:
    """"" when `now` presses what was judged, else what to tell the model."""
    if before is None or pressed(before) == pressed(now):
        return ""
    what = pressed(now)
    if what is None:
        said = "Nothing would be pressed there now."
    elif what[5]:
        said = "What it would press now cannot be told."
    else:
        said = f"It would be {what[0]} \"{str(what[1])[:80]}\" now" + ("." if what[6] is None else ", which is on." if what[6] else ", which is off.")
    return f"Nothing was pressed: what this call presses changed since it was judged. {said} Read again, then decide."


def keys(names: list[str]) -> str:
    """Keys for a question, whole or by both ends; a mark tells long lists apart, since one answer is kept per question."""
    text = " ".join(names)
    if len(text) <= SHOWN:
        return text
    return f"{text[:SHOWN // 2]} … {text[-SHOWN // 2:]} ({len(names)} keys, {zlib.crc32(text.encode('utf-8', 'replace')):08x})"

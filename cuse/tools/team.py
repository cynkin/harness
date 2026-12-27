"""A shared board of work items for one session (docs/designs/agents-next.md, item 2).

The lead (the top-level run) and the tasks it starts with task_start share one TeamBoard: it
lives in the lead's ctx.state["team"] and task_start hands the same object to each child. Every
change is appended to <lead session>/team.jsonl, so the app can draw the board later.

- An item: id, revision, subject (200), detail (8000), state pending|claimed|done|dropped,
  owner (a task's label or "lead"), after (ids that must be done first), result (4000).
- Claims are compare-and-set on `revision` under the board lock. A claim needs `pending` and
  every `after` item done; a stale revision is refused with the current one.
- Only the owner or the lead may release or mark done; only the lead drops. No time-out
  reclaim: a task that ends releases what it still holds (tasks.py calls release_owner).
- At most 200 items a session. Nothing calls these tools unless the model does.
"""
from __future__ import annotations

import json
import threading
import time

from ..types import Context, Tool, ToolResult
from .registry import params, register

MAX_ITEMS = 200
SUBJECT, DETAIL, RESULT = 200, 8000, 4000
STATES = ("pending", "claimed", "done", "dropped")
LEAD = "lead"


class TeamBoard:
    def __init__(self, folder):
        self.lock = threading.Lock()
        self.items: dict[int, dict] = {}
        self.file = folder / "team.jsonl"

    def _log(self, item: dict, by: str, action: str) -> None:
        """Called with the lock held."""
        row = {"t": round(time.time(), 3), "action": action, "by": by, **item}
        try:
            with self.file.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _blocked(self, item: dict) -> list[int]:
        return [a for a in item["after"] if self.items.get(a, {}).get("state") != "done"]

    def add(self, subject: str, detail: str, after: list[int], by: str) -> dict | str:
        with self.lock:
            cap = getattr(self, "max_items", MAX_ITEMS)
            if len(self.items) >= cap:
                return f"The board holds its {cap} items ([limits] team.max_items); mark some done or drop them."
            missing = [a for a in after if a not in self.items]
            if missing:
                return f"No item {missing[0]} to come after."
            iid = len(self.items) + 1
            item = {"id": iid, "revision": 1, "subject": subject[:SUBJECT], "detail": detail[:DETAIL],
                    "state": "pending", "owner": "", "after": list(dict.fromkeys(after)), "result": ""}
            self.items[iid] = item
            self._log(item, by, "add")
            return dict(item)

    def change(self, iid: int, revision: int, by: str, action: str, result: str = "") -> dict | str:
        """claim, done, release or drop one item, if its revision is still `revision`."""
        with self.lock:
            item = self.items.get(iid)
            if item is None:
                return f"No item {iid}."
            if revision != item["revision"]:
                return (f"Item {iid} has changed since you read it: its revision is now {item['revision']} "
                        f"({item['state']}{', ' + item['owner'] if item['owner'] else ''}). Read it again.")
            lead, mine = by == LEAD, item["owner"] == by
            if action == "claim":
                if item["state"] != "pending":
                    return f"Item {iid} is {item['state']}" + (f" by {item['owner']}" if item["owner"] else "") + "."
                waiting = self._blocked(item)
                if waiting:
                    return f"Item {iid} comes after {', '.join(map(str, waiting))}, not done yet."
                item.update(state="claimed", owner=by)
            elif action == "done":
                if item["state"] not in ("pending", "claimed"):
                    return f"Item {iid} is already {item['state']}."
                if not (lead or (item["state"] == "claimed" and mine)):
                    return f"Only the item's owner or the lead may mark item {iid} done; claim it first."
                item.update(state="done", result=result[:RESULT], owner=item["owner"] or by)
            elif action == "release":
                if item["state"] != "claimed":
                    return f"Item {iid} is {item['state']}, not claimed."
                if not (lead or mine):
                    return f"Item {iid} is {item['owner']}'s; only it or the lead may release it."
                item.update(state="pending", owner="")
            elif action == "drop":
                if not lead:
                    return "Only the lead may drop an item."
                if item["state"] in ("done", "dropped"):
                    return f"Item {iid} is already {item['state']}."
                item.update(state="dropped")
            else:
                return f"Unknown action {action!r}."
            item["revision"] += 1
            self._log(item, by, action)
            return dict(item)

    def release_owner(self, owner: str) -> list[int]:
        """A task ended: what it still holds goes back to pending."""
        out = []
        with self.lock:
            for item in self.items.values():
                if item["state"] == "claimed" and item["owner"] == owner:
                    item.update(state="pending", owner="")
                    item["revision"] += 1
                    self._log(item, owner, "released_at_end")
                    out.append(item["id"])
        return out

    def view(self, state: str = "", mine: str = "", ready: bool = False) -> list[dict]:
        with self.lock:
            out = []
            for item in self.items.values():
                if state and item["state"] != state:
                    continue
                if mine and item["owner"] != mine:
                    continue
                if ready and (item["state"] != "pending" or self._blocked(item)):
                    continue
                out.append(dict(item))
            return out


_lock = threading.Lock()


def team(ctx: Context) -> TeamBoard:
    """The session's board: the lead's own, or the one task_start handed this task."""
    with _lock:
        t = ctx.state.get("team")
        if t is None:
            t = ctx.state["team"] = TeamBoard(ctx.session.dir)
            from .. import limits as catalogue
            t.max_items = int(catalogue.value(ctx.config, "team.max_items") or MAX_ITEMS)
        return t


def who(ctx: Context) -> str:
    if ctx.depth == 0:
        return LEAD
    to = ctx.state.get("report_to")
    return to[1] if to else f"agent {ctx.depth}"


def _line(item: dict) -> str:
    line = f"{item['id']}. [{item['state']}{': ' + item['owner'] if item['owner'] else ''}] {item['subject']} (rev {item['revision']})"
    if item["after"]:
        line += f", after {', '.join(map(str, item['after']))}"
    if item["detail"]:
        line += f"\n   {item['detail'][:600]}"
    if item["result"]:
        line += f"\n   Result: {item['result']}"
    return line


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def team_add(args: dict, ctx: Context) -> ToolResult:
    subject = str(args.get("subject") or "").strip()
    if not subject:
        return ToolResult("Give the item a subject.", ok=False)
    after = [a for a in (_int(x) for x in args.get("after") or []) if a is not None]
    out = team(ctx).add(subject, str(args.get("detail") or ""), after, who(ctx))
    if isinstance(out, str):
        return ToolResult(out, ok=False)
    return ToolResult(f"Added item {out['id']} (rev {out['revision']}).", data=out)


def team_list(args: dict, ctx: Context) -> ToolResult:
    state = str(args.get("state") or "").strip()
    if state and state not in STATES:
        return ToolResult(f"state must be one of: {', '.join(STATES)}.", ok=False)
    rows = team(ctx).view(state, who(ctx) if args.get("mine") else "", bool(args.get("ready")))
    if not rows:
        return ToolResult("No items" + (" match." if state or args.get("mine") or args.get("ready") else " on the board."))
    return ToolResult("\n".join(_line(r) for r in rows), data={"items": rows})


def _change(action: str):
    def run(args: dict, ctx: Context) -> ToolResult:
        iid, rev = _int(args.get("id")), _int(args.get("revision"))
        if iid is None or rev is None:
            return ToolResult("Give the item's id and the revision you read.", ok=False)
        out = team(ctx).change(iid, rev, who(ctx), action, str(args.get("result") or ""))
        if isinstance(out, str):
            return ToolResult(out, ok=False)
        return ToolResult(f"Item {iid} is {out['state']} (rev {out['revision']}).", data=out)
    return run


team_claim, team_done = _change("claim"), _change("done")
team_release, team_drop = _change("release"), _change("drop")

_REV = {"id": {"type": "integer"}, "revision": {"type": "integer"}}
register(Tool(name="team_add",
              description=("Add a work item to the shared board you and your tasks use. after: ids that must be "
                           "done first."),
              parameters=params({"subject": {"type": "string"}, "detail": {"type": "string"},
                                 "after": {"type": "array", "items": {"type": "integer"}}},
                                optional=("detail", "after")),
              run=team_add, toolset="agents"))
register(Tool(name="team_list",
              description="The shared board's items. ready=true: pending items whose 'after' items are done.",
              parameters=params({"state": {"type": "string", "enum": list(STATES)}, "mine": {"type": "boolean"},
                                 "ready": {"type": "boolean"}}, optional=("state", "mine", "ready")),
              run=team_list, toolset="agents", effect="read"))
register(Tool(name="team_claim",
              description="Claim a ready item to work on it; give the revision you read (a stale one is refused).",
              parameters=params(_REV), run=team_claim, toolset="agents", parallel_safe=True))
register(Tool(name="team_done",
              description="Mark your claimed item done with its result (later items can read it).",
              parameters=params({**_REV, "result": {"type": "string"}}), run=team_done,
              toolset="agents", parallel_safe=True))
register(Tool(name="team_release", description="Give back an item you claimed, unfinished.",
              parameters=params(_REV), run=team_release, toolset="agents", parallel_safe=True))
register(Tool(name="team_drop", description="The lead only: drop an item nobody should do.",
              parameters=params(_REV), run=team_drop, toolset="agents", parallel_safe=True))

CHILD_TOOLS = ("team_add", "team_list", "team_claim", "team_done", "team_release")

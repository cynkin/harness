"""Admission, dispatch and settlement shared by the model loop and MCP device."""
from __future__ import annotations

import hashlib
import json
import os

from . import journal, postconditions, resources, undo
from .types import ToolResult


def cancelled(text="Stopped before dispatch."):
    return ToolResult(text, cancelled=True)


def operation(tool, args, ctx, once):
    # Preserve existing outside-action keys. For repeatable writes, whitespace in a
    # command or file matters. Call IDs and ephemeral connection IDs do not survive resume.
    if once:
        return journal.key(tool.name, args)
    values = dict(args)
    if tool.toolset in {"files", "documents", "web"}:
        for name in resources.PATH_ARGS & values.keys():
            if isinstance(values[name], str):
                from .tools.files import resolve
                values[name] = os.path.normcase(str(resolve(values[name], ctx)))
    if tool.toolset in {"shell", "remote", "terminal"}:
        for name in ("timeout", "background", "timeout_s", "wait"):
            values.pop(name, None)
    payload = [tool.name, os.path.normcase(str(ctx.workdir)), values]
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str, separators=(",", ":")).encode()).hexdigest()[:24]


def observe(tool, args, ctx, result, once):
    """Verification describes only the effect actually observed. It never logs field values."""
    if not isinstance(result, ToolResult):
        result = ToolResult(str(result))
    result.dispatched = True
    if result.uncertain:
        result.mark_uncertain()
    elif result.ok and tool.postcondition:
        try:
            verified = tool.postcondition(args, ctx, result)
        except Exception:
            verified = False
        if verified is False or (verified is None and tool.postcondition not in postconditions.CHECKS.values()):
            result.mark_uncertain("The action's postcondition could not be verified.")
        elif verified is True:
            result.confidence = "verified"
            result.evidence = result.evidence or "postcondition satisfied"
    if result.ok and once and result.changed is False and result.confidence != "verified":
        result.mark_uncertain("No change was observed.")
    if resources.mutates(tool):
        command_failed = (tool.toolset in {"shell", "remote", "terminal"}
                          and not result.data.get("launch_failed")
                          and ("ended" in result.data or "exit" in result.data and result.data["exit"] != 0))
        if not result.uncertain and (result.data.get("partial") or command_failed or
                not result.ok and tool.name not in resources.STEP_LISTS
                and (ctx.cancel.is_set() or result.changed is True or result.data.get("transport_error"))):
            result.mark_uncertain("The operation may have completed in part.")
        if result.ok and result.signature and result.confidence == "unknown":
            result.confidence, result.evidence = "observed", "surface fingerprint"
        if result.ok and tool.toolset == "mcp" and result.confidence == "unknown":
            result.confidence, result.evidence = "observed", "server response only"
    return result


class Actions:
    def __init__(self, ctx):
        self.ctx = ctx
        self.book = journal.Journal(ctx.state.setdefault("journal_root", ctx.session.dir))
        self.step = 0
        self.keys = {}
        self.once = set()
        self.alternates = {}

    def prepare(self, tool, args, call_id, kinds):
        if not resources.mutates(tool):
            return
        once = journal.needs(kinds, tool.effect, outside_delete={"delete", "outside_workdir"} <= kinds)
        if once:
            self.once.add(call_id)
        self.keys[call_id] = operation(tool, args, self.ctx, once)
        self.alternates[call_id] = operation(tool, args, self.ctx, not once)

    def discard(self, call_id):
        self.keys.pop(call_id, None)
        self.alternates.pop(call_id, None)
        self.once.discard(call_id)
        undo.discard(self.ctx, call_id)

    def invoke(self, tool, args, call_id, stopped, run):
        """Preparation has no durable reservation. Only an admitted worker may claim."""
        ctx = self.ctx
        try:
            terminal = (ctx.state.get("terminals", {}).get(str(args.get("id", "")).strip())
                        if tool.toolset == "terminal" else None)
            with resources.acquire(resources.demand(tool, args, ctx), stopped, continuing=terminal) as lease:
                if stopped():
                    return cancelled()
                try:
                    undo.validate(ctx, call_id, tool, args)
                except (ValueError, OSError) as exc:
                    return ToolResult(f"Not run: {exc}", ok=False)
                if stopped():
                    return cancelled()
                key = self.keys.get(call_id)
                once = call_id in self.once
                if key:
                    try:
                        verdict, text = self.book.claim(key, tool.name, f"{tool.name} operation", self.step,
                                                        repeatable=not once, alternate=self.alternates.get(call_id))
                    except OSError:
                        return ToolResult("Not run: could not reserve the action in the session journal.", ok=False)
                    if verdict != "run":
                        return ToolResult(text, ok=False, uncertain=verdict == "maybe", data={"duplicate": True})
                if stopped():
                    if key:
                        self.book.failed(key)
                    return cancelled()
                try:
                    if tool.toolset == "browser":
                        from agent.web.cdp import cancellable
                        with cancellable(stopped):
                            result = run()
                    else:
                        result = run()
                except Exception as exc:
                    result = ToolResult(f"{tool.name} failed: {type(exc).__name__}: {exc}", ok=False,
                                        uncertain=bool(key))
                if isinstance(result, ToolResult) and result.cancelled:
                    if key:
                        self.book.failed(key)
                    return result
                result = observe(tool, args, ctx, result, once)
                job = ctx.state.get("shells", {}).get(result.data.get("id")) if tool.toolset == "shell" else None
                if key and tool.name in {"delegate", "task_start"} and result.ok and result.data.get("id"):
                    # A child can finish before its launch returns. Board handles either order.
                    self.discard(call_id)
                    result.confidence, result.evidence = "observed", "task accepted by board"

                    def child_done(task):
                        if task["state"] == "cancelled" and task.get("result") == "cancelled before it started":
                            self._save(key, cancelled())
                            return
                        completed = task["state"] == "done" and task.get("status", "done") == "done"
                        self._save(key, ToolResult("child ended", uncertain=not completed,
                                                   evidence="observed child terminal status"))
                    ctx.state["board"].when_done(result.data["id"], child_done)
                elif key and (job is not None or terminal is not None and result.data.get("busy")):
                    # A launch is not a command outcome. The reader owns settlement now.
                    backup = undo.discard(ctx, call_id)
                    self.discard(call_id)

                    def finished():
                        if job is not None:
                            failed = job.stopped or job.proc.poll() != 0
                        else:
                            failed = terminal.closed or terminal.status != 0
                        final = ToolResult("background command", uncertain=failed,
                                           evidence="observed command exit" if not failed else "")
                        undo.finish_backup(ctx, backup, final)
                        self._save(key, final)
                    running = job if job is not None else terminal
                    running.when_done(finished)
                    lease.background(running)
                else:
                    undo.settle(ctx, call_id, result)
                return result
        except InterruptedError:
            return cancelled()
        except resources.Busy as exc:
            return ToolResult(f"Not run: {exc}", ok=False)

    def settle(self, call_id, result):
        key = self.keys.get(call_id)
        if key and result.dispatched:
            self._save(key, result)
        if key or not result.dispatched:
            self.discard(call_id)

    def _save(self, key, result):
        try:
            if result.ok or result.uncertain:
                self.book.done(key, confirmed=result.ok, note=result.evidence)
            else:
                self.book.failed(key)
        except OSError:
            result.mark_uncertain("Could not persist the final action status.")

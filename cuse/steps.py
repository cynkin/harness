"""Several actions per reply, and replay of repeated work (docs/designs/bridge.md, section 3).

do_steps([...]) runs a list of ordinary tool calls one after another inside one reply. Each
goes through the loop's own path, exactly as if the model had sent it alone, just before it
runs: Run.prepare (the arguments, then Run.permit: the gate, the person when it asks, the
before_tool hooks), then Run.call_tool, then the after_tool hooks. There is no second way to
the gate here. The list stops at the first refusal, the first failure, the first action that
changed nothing, and the first surprise (a tool's result.data["surprise"]: a dialog, a new
tab, another site) or `expect` not met. A gate question is put to the person as usual; on a
yes the list goes on, on a no it stops.

Replay: when two do_steps lists in a row ran to the end with the same tools and the same
arguments except some values, the harness offers a macro: the list with those values as
parameters. replay(macro, rows) runs it once per row with no model call: each step is first
checked against its signature (the tool's own facts that were the same in both recordings:
the control's role and label, the page), then goes through the same path as a do_steps step.
The first mismatch, refusal, failure or surprise hands back to the model with what happened.
"""
from __future__ import annotations

import copy
import json
import re
import time
from dataclasses import dataclass, field

from . import limits, prompts
from .types import ToolCall, ToolResult

STEP_TOOLS = ("do_steps", "replay", "run_plan", "run_code", "plan_words")
IN_A_LIST = ("wait",)               # the only core tool a list may hold
MAX_STEPS = 25
MAX_ROWS = 200
LINE = 160                          # characters of a step's result kept in the summary line


@dataclass
class Macro:
    name: str
    steps: list[dict]               # {"tool", "args", "expect"}: args hold "{pN}" leaves where a row goes
    params: dict[str, dict]         # pN -> {"step", "path", "type", "was": [a, b]}
    signatures: list[dict]          # per step: the facts both recordings agreed on
    expects: list[str] = field(default_factory=list)


def _leaves(value, path=()):
    """(path, leaf) for every leaf of nested dicts and lists, in order."""
    if isinstance(value, dict):
        for k in value:
            yield from _leaves(value[k], path + (k,))
    elif isinstance(value, list):
        for n, v in enumerate(value):
            yield from _leaves(v, path + (n,))
    else:
        yield path, value


def _shape(value):
    return [p for p, _ in _leaves(value)]


def _put(value, path, leaf):
    for k in path[:-1]:
        value = value[k]
    value[path[-1]] = leaf


# Digit grouping between digits (1,234 / 70,06,561 / 1 234 / 1'234): an expect of "1234" is met
# by a window that groups it, whatever the locale (10 Dec: lists stopped on "1,234").
_GROUPING = re.compile(r"(?<=\d)[,'’   ](?=\d)")


def _norm(text: str) -> str:
    return " ".join(_GROUPING.sub("", str(text)).lower().split())


def _kind(value) -> str:
    return "boolean" if isinstance(value, bool) else "integer" if isinstance(value, int) else \
        "number" if isinstance(value, float) else "string" if isinstance(value, str) else type(value).__name__


def learn(name: str, a: dict, b: dict) -> Macro | None:
    """A macro from two finished lists {"steps", "facts"}, or None when they are not the same
    work with different data: other tools, other argument shapes, or nothing that changed."""
    sa, sb = a["steps"], b["steps"]
    if len(sa) != len(sb) or not sa:
        return None
    params: dict[str, dict] = {}
    steps, signatures, expects = [], [], []
    for n, (x, y) in enumerate(zip(sa, sb)):
        if x["tool"] != y["tool"] or _shape(x["args"]) != _shape(y["args"]):
            return None
        args = copy.deepcopy(x["args"])
        for (path, va), (_, vb) in zip(_leaves(x["args"]), _leaves(y["args"])):
            if va != vb:
                if type(va) is not type(vb):
                    return None
                p = f"p{len(params) + 1}"
                params[p] = {"step": n + 1, "tool": x["tool"], "path": list(path), "type": _kind(va), "was": [va, vb]}
                _put(args, path, {"$param": p})
        ea, eb = x.get("expect", ""), y.get("expect", "")
        if ea != eb:                    # the same words once each record's values are taken out
            ta, tb = ea, eb
            for p, info in sorted(params.items(), key=lambda kv: -len(str(kv[1]["was"][0]))):
                va, vb = info["was"]
                if isinstance(va, str) and va and isinstance(vb, str) and vb:
                    ta, tb = ta.replace(va, "{" + p + "}"), tb.replace(vb, "{" + p + "}")
            # Words that differ in more than the values (a running number, an expect given only
            # once) are not checked in a replay; the signature and the stop rules still are.
            ea = ta if ta == tb else ""
        fa, fb = a["facts"][n] or {}, b["facts"][n] or {}
        signatures.append({k: v for k, v in fa.items() if k in fb and fb[k] == v})
        steps.append({"tool": x["tool"], "args": args, "expect": ea})
        expects.append(ea)
    if not params:
        return None                     # the same list twice: nothing to fill in per row
    return Macro(name, steps, params, signatures, expects)


def _fill(value, row: dict):
    if isinstance(value, dict):
        if set(value) == {"$param"}:
            return row[value["$param"]]
        return {k: _fill(v, row) for k, v in value.items()}
    if isinstance(value, list):
        return [_fill(v, row) for v in value]
    return value


def _expect(template: str, row: dict) -> str:
    return re.sub(r"\{(p\d+)\}", lambda m: str(row.get(m.group(1), m.group(0))), template or "")


class Steps:
    """Lives in ctx.state["steps"]; the core tools do_steps and replay call it."""

    def __init__(self, run):
        self.run = run
        # The calls that went as planned since the last one that did not (do_steps steps and
        # single calls alike): {"tool", "args", "expect", "facts"}. A macro is two equal blocks at its end.
        self.history: list[dict] = []
        self.macros: dict[str, Macro] = {}
        self.outer_args: dict = {}      # the do_steps or replay call under way, for masking its log

    def cut(self) -> str:
        """Why no further step may begin: the run was stopped, or the person took the PC (island.md). "" when one may."""
        if self.run.ctx.cancel.is_set():
            return "the run was stopped"
        return "the person took the PC" if self.run.interrupted() else ""

    # ---- one list -------------------------------------------------------------------------

    def do(self, args: dict, outer: str) -> ToolResult:
        self.outer_args = args
        steps = args.get("steps")
        fault = self._check_list(steps)
        if fault:
            return ToolResult(fault, ok=False)
        steps = [{"tool": s["tool"], "args": s.get("args") or {}, "expect": str(s.get("expect") or "")}
                 for s in steps]
        read_after = bool(args.get("read_after"))
        done, facts, out = self._run_list(outer, steps, f"{outer}.", read_after=read_after)
        for step, seen in zip(steps[:done], facts):
            self._add(dict(step, facts=seen))
        if done < len(steps):
            self.history.clear()        # the work went off its pattern here
        else:
            self._look()
        return out

    # ---- a plan (cuse/plan.py): rows and steps, run by the harness --------------------------

    def plan(self, args: dict, outer: str) -> ToolResult:
        """run_plan: the interpreter, with every call going through the loop's own path (gate,
        person, hooks, journal) exactly as a single call would. The first refusal, failure or
        surprise stops the plan and comes back to the model."""
        from . import plan as plans
        run, ctx = self.run, self.run.ctx
        self.outer_args = args
        lines: list[str] = []
        n = 0
        uncertain = False

        def call(name: str, a: dict):
            nonlocal n, uncertain
            n += 1
            result, _ = self.inner(outer, f"{outer}.{n}", name, a)
            uncertain |= result.uncertain
            if len(lines) < 40:
                lines.append(f"{n}. {name}: {'ok' if result.ok else 'failed'}: {' '.join(result.text.split())[:limits.get(None, 'steps.line_chars')]}")
            return result

        offered = [t for t in run.offered if t in run.tools
                   and (run.tools[t].toolset != "core" or t in IN_A_LIST)]   # no plan, finish or note from a plan
        resolver = ctx.state.get("resolver")
        def select_read(choices):
            from . import resources
            # An explicit alternative can only select an offered read. A write must
            # name its exact method, destination and other arguments for approval.
            if any(resources.mutates(run.tools[c["call"]]) for c in choices):
                raise plans.PlanError("choose accepts read-only methods")
            return resolver.select_read(choices, run.tools)

        def retryable(name):
            from . import resources
            return not resources.mutates(run.tools[name])

        ctx.state["fast_steps"] = True
        try:
            report = plans.run(args.get("plan"), call, ctx.workdir, offered, check=bool(args.get("check")),
                               cancelled=self.cut, select_read=select_read if resolver else None,
                               retryable=retryable if resolver else None)
        except plans.PlanError as e:
            return ToolResult(f"The plan was not run: {e}", ok=False)
        finally:
            ctx.state.pop("fast_steps", None)
        if args.get("check"):
            return ToolResult("Nothing was run. The first rows would make these calls:\n"
                              + json.dumps(report.get("would"), ensure_ascii=False, indent=1)[:4000],
                              data=report)
        head = (f"The plan ran over all {report['rows']} rows ({report['calls']} calls)." if not report["stopped"]
                else f"Stopped at row {report['at']} of {report['rows']}: {report['stopped']}. "
                     f"{report['done']} rows were done before it; rows from {report['at']} on were not finished.")
        body = [head]
        if report["vars"]:
            body.append("Values set: " + json.dumps(report["vars"], ensure_ascii=False)[:600])
        body += ["", "Calls (first 40):", *lines]
        if report["last"]:
            body += ["", "The last call's result:", prompts.wrap(report["last"])]
        return ToolResult("\n".join(body), ok=not report["stopped"], changed=report["calls"] > 0,
                          uncertain=uncertain, data=report)

    def inner(self, outer: str, call_id: str, name: str, a: dict) -> tuple[ToolResult, float]:
        """One call from inside run_plan or run_code, through the loop's own path: Run.prepare
        (arguments, the gate, the person, before_tool hooks), Run.call_tool, the substep log with
        its provenance label, watch, the after_tool hooks. (result, seconds spent in prepare:
        the gate and the person.) A refusal comes back as ok=False with data["refused"]."""
        run = self.run
        tc = ToolCall(call_id, name, a)
        began = time.monotonic()
        prep = run.prepare(tc, "")
        waited = time.monotonic() - began
        if not hasattr(prep, "run"):
            self._log(outer, tc, prep, 0.0, ran=False)
            return ToolResult(prep.text, ok=False, uncertain=prep.uncertain, data={"refused": True}), waited
        result, seconds = run.call_tool(prep, a, tc.id)
        run.allowed_notes.pop(tc.id, None)
        self._log(outer, tc, result, seconds, ran=True)
        run.watch(tc, result)
        run.hook("after_tool", tool=name, args=a, result=result)
        return result, waited

    # ---- calls sent on their own (the loop reports them) ----------------------------------

    def facts_before(self, tool, args: dict) -> dict | None:
        """A single call's facts, read before it runs; None for what never joins a macro."""
        if tool is None or tool.toolset == "core":
            return None
        return self._facts(tool, args)

    def saw(self, call: ToolCall, tool, result: ToolResult, facts: dict | None) -> None:
        if facts is None or tool is None or tool.toolset == "core":
            return
        if not result.ok or (tool.effect != "read" and result.changed is False) or (result.data or {}).get("surprise"):
            self.history.clear()
            return
        self._add({"tool": call.name, "args": call.args, "expect": "", "facts": facts})
        self._look()

    def _add(self, entry: dict) -> None:
        self.history.append(entry)
        del self.history[:-4 * limits.get(None, "steps.max_steps")]

    def _check_list(self, steps) -> str:
        if not isinstance(steps, list) or not steps:
            return "steps must be a list of at least one {tool, args, expect}."
        if len(steps) > limits.get(None, "steps.max_steps"):
            return f"At most {limits.get(None, 'steps.max_steps')} steps in one list."
        tools = self.run.tools
        for n, s in enumerate(steps, 1):
            if not isinstance(s, dict) or not isinstance(s.get("tool"), str) or not isinstance(s.get("args", {}), dict):
                return f"step {n} must be {{tool, args, expect}} with args an object."
            t = tools.get(s["tool"])
            if t is not None and t.toolset == "core" and t.name not in IN_A_LIST:
                return f"step {n}: {s['tool']} cannot be a step of a list; call it on its own."
        return ""

    def _run_list(self, outer: str, steps: list[dict], prefix: str,
                  signatures: list[dict] | None = None, read_after: bool = False) -> tuple[int, list, ToolResult]:
        """Run `steps` in order through the loop's own path. Returns (steps that ran to the
        end, the facts seen before each, the combined observation). With `read_after`, each step
        says one line and the surface the last step worked on is read once at the end, that
        read too through the loop's own path (computer-use-next.md 8)."""
        run, ctx = self.run, self.run.ctx
        lines, facts, last_text, stop = [], [], "", ""
        uncertain = False
        last_family = ""
        changed, done, n = False, 0, 0
        ctx.state["fast_steps"] = True      # the pointer glides fast through a list
        # FF-002: every step's gate question started together; decided in order as before.
        early = run.gate_early([(run.tools.get(s["tool"]), ToolCall(f"{prefix}{k}", s["tool"], s["args"]))
                                for k, s in enumerate(steps, 1)]) if hasattr(run, "gate_early") else []
        try:
            for n, step in enumerate(steps, 1):
                if why := self.cut():
                    stop = f"step {n} was not run: {why}"
                    break
                call = ToolCall(f"{prefix}{n}", step["tool"], step["args"])
                tool = run.tools.get(call.name)
                seen = self._facts(tool, call.args)
                if signatures is not None and tool is not None:
                    wrong = {k: (v, seen.get(k)) for k, v in signatures[n - 1].items() if seen.get(k) != v}
                    if wrong:
                        k, (was, now) = next(iter(wrong.items()))
                        stop = (f"step {n} ({call.name}) is not on the surface it was recorded on: its {k} "
                                f"was {json.dumps(was, ensure_ascii=False)[:80]}, now "
                                f"{json.dumps(now, ensure_ascii=False)[:80]}; it was not run")
                        break
                prep = run.prepare(call, "")
                if not hasattr(prep, "run"):            # a ToolResult: refused, unknown, bad arguments
                    self._log(outer, call, prep, 0.0, ran=False)
                    lines.append(f"{n}. {call.name}: not run: {prep.text[:limits.get(None, 'steps.line_chars')]}")
                    uncertain = prep.uncertain
                    last_text = prep.text
                    stop = f"step {n} ({call.name}) was not run"
                    break
                result, seconds = run.call_tool(prep, call.args, call.id)
                missed = result.ok and step.get("expect") and not self._seen(step["expect"], result)
                if missed and prep.effect != "read":
                    result.mark_uncertain("The expected effect was not seen.")
                last_family = call.name.split("_")[0]
                note = run.allowed_notes.pop(call.id, "")
                self._log(outer, call, result, seconds, ran=True)
                uncertain = result.uncertain
                run.watch(call, result)
                run.hook("after_tool", tool=call.name, args=call.args, result=result)
                facts.append(seen)
                changed = changed or bool(result.changed)
                text = result.text if prep.toolset == "core" else prompts.wrap(result.text)
                last_text = f"{note}\n{text}" if note else text
                first = " ".join(result.text.split())[:limits.get(None, 'steps.line_chars')]
                lines.append(f"{n}. {call.name}: {'ok' if result.ok else 'failed'}: {first}")
                if prep.effect == "read" and n < len(steps) and not read_after:
                    lines.append(text)                  # a read in the middle is kept whole
                if missed:
                    stop = f"step {n} ({call.name}): {json.dumps(step['expect'], ensure_ascii=False)} was not seen after it"
                elif not result.ok:
                    stop = f"step {n} ({call.name}) {result.outcome}"
                elif prep.effect != "read" and result.changed is False:
                    if self._goes_on(step, n, len(steps), signatures, outer):
                        lines[-1] += " (it changed nothing: the list went on)"
                    else:
                        stop = f"step {n} ({call.name}) changed nothing"
                elif (result.data or {}).get("surprise") and not self._into_dialog(result, steps, n):
                    stop = f"step {n} ({call.name}): {result.data['surprise']}"
                if stop:
                    break
                done += 1
        finally:
            ctx.state.pop("fast_steps", None)
            if early:
                run.gate_drop(early)
        total = len(steps)
        if not stop:
            head = f"All {total} steps ran."
        else:
            head = f"Stopped: {stop}. {done} of {total} steps ran as planned"
            head += f"; steps {n + 1}-{total} were not run." if n < total else "."
        body = [head, *lines]
        final = None
        if read_after and not self.cut():
            # Reuse only the exact successful observation we would request here.
            end_name, end_args = self.END_READS.get(last_family, (None, None))
            if not stop and done and call.name == end_name and call.args == end_args:
                final = last_text
            else:
                final = self._read_at_end(outer, prefix, last_family)
        if final is not None:
            body += ["", "The surface after the last step:", final,
                     "This is the check: no need to read again."]
        elif last_text:
            body += ["", "The last step's result:", last_text]
        return done, facts, ToolResult("\n".join(body), ok=not stop, changed=changed, uncertain=uncertain,
                                       data={"ran": done, "of": total, "stopped": stop})

    @staticmethod
    def _into_dialog(result: ToolResult, steps: list, n: int) -> bool:
        """A step that opened a dialog does not stop the list when the next step is an app step that
        names no control by number and no other window: one by `label`, or one that works on the
        window worked in as a whole (app_file_dialog, app_key). The dialog is that window and the
        step resolves against its read (speed-screen.md 13, part 3; 14)."""
        if (result.data or {}).get("surprise") != "it opened a dialog" or n >= len(steps):
            return False
        nxt = steps[n].get("args") or {}
        return (str(steps[n].get("tool") or "").startswith("app_") and nxt.get("id") in (None, "")
                and not nxt.get("window"))

    END_READS = {"app": ("app_read", {"window": 0, "mode": "both"}),
                 "screen": ("screen_find", {"window": 0, "target": ""}),
                 "browser": ("browser_read", {"mode": "controls"})}

    def _read_at_end(self, outer: str, prefix: str, family: str) -> str | None:
        """One read of the surface family `family` last worked on, through prepare (the gate)
        and call_tool, logged like a step; None when there is no such read here."""
        name, args = self.END_READS.get(family, (None, None))
        run = self.run
        if not name or name not in run.tools:
            return None
        call = ToolCall(f"{prefix}read", name, dict(args))
        prep = run.prepare(call, "")
        if not hasattr(prep, "run"):
            self._log(outer, call, prep, 0.0, ran=False)
            return f"(the read at the end was not run: {prep.text[:limits.get(None, 'steps.line_chars')]})"
        result, seconds = run.call_tool(prep, call.args, call.id)
        self._log(outer, call, result, seconds, ran=True)
        return prompts.wrap(result.text)

    def _facts(self, tool, args: dict) -> dict:
        if tool is None or tool.facts is None:
            return {}
        from .gate import args_network_path
        if args_network_path(args, self.run.ctx):                 # FF-064: a path on another machine is never looked at
            return {}
        try:
            return dict(tool.facts(args, self.run.ctx) or {})
        except Exception:
            return {}

    def _goes_on(self, step: dict, n: int, total: int, signatures, outer: str) -> bool:
        """speed-screen.md 16: a step of the driver's own list that changed nothing does not stop
        the list (steps.unchanged_goes_on) when it asked for nothing (no expect) and is not the
        last: the window may already have been as the step would leave it (a display already
        clear, a tab already chosen). A replayed step always stops: it is the sign of another
        surface. A later step that fails, or an expect not seen, still stops the list."""
        return bool(limits.get(self.run.ctx.config, "steps.unchanged_goes_on")) and signatures is None \
            and not outer.startswith("replay") and n < total and not step.get("expect")

    def _seen(self, expect: str, result: ToolResult) -> bool:
        """`expect` in the step's result, else on the surface read now."""
        want = _norm(expect)
        if want in _norm(result.text):
            return True
        read = self.run.ctx.state.get("surface_read")
        surface = ""
        if read is not None:
            try:
                surface = read()
            except Exception:
                surface = ""
            if want in _norm(surface):
                return True
        # Not there word for word: the decision model judges whether it is there in meaning
        # (speed-screen.md part 10; 0.26 s, where stopping the list costs a model reply). Only
        # a yes at steps.expect_sure counts: an unsure answer stops the list, as before.
        jev_p = getattr(self.run.checker, "jev_p", None)
        if jev_p is None:
            return False
        try:
            p = jev_p(f"After this step, does the window show this: {expect}?",
                      f"The step's result:\n{result.text[:3000]}\n\nThe window now:\n{surface[:6000]}")
        except Exception:
            return False
        return p is not None and p >= float(limits.get(self.run.ctx.config, "steps.expect_sure"))

    def _log(self, outer: str, call: ToolCall, result: ToolResult, seconds: float, ran: bool) -> None:
        run = self.run
        if ran and hasattr(run, "settle"):
            run.settle(call, result)
        if ran and hasattr(run, "label"):
            run.label(call, result)     # provenance, as for a call sent alone
        if hasattr(run, "reads"):
            run.reads.saw(run.tools.get(call.name), result.ok)
        if hasattr(run, "blocker"):
            run.saw_try(call, result)
        masked = call.id in run.masked
        if masked:
            run.log_args[outer] = self._masked_outer(outer, call)
        args = {k: ("•••" if k == "text" and v else v) for k, v in call.args.items()} if masked else call.args
        if hasattr(run, "typed_log"):
            args = run.typed_log(call, args)        # FF-078: what a step typed is not logged
        extra = {k: v for k, v in (("gate", run.gate_seconds.pop(call.id, None)),
                                   ("split", run.splits.pop(call.id, None))) if v}
        run.session.append("substep", within=outer, call_id=call.id, name=call.name, args=args,
                           ok=result.ok, outcome=result.outcome, uncertain=result.uncertain,
                           changed=result.changed, ran=ran and not result.cancelled, seconds=seconds,
                           dispatched=result.dispatched, confidence=result.confidence, evidence=result.evidence,
                           content=result.text[:600], data=result.data, **extra)

    def _masked_outer(self, outer: str, call: ToolCall) -> dict:
        """The do_steps or replay call's arguments for the log, with this step's typed text hidden."""
        base = self.run.log_args.get(outer) or copy.deepcopy(self.outer_args)
        n = int(call.id.rsplit(".", 1)[-1]) - 1
        steps = base.get("steps")
        if isinstance(steps, list) and 0 <= n < len(steps) and isinstance(steps[n].get("args"), dict):
            if steps[n]["args"].get("text"):
                steps[n]["args"]["text"] = "•••"
        for row in base.get("rows") or []:         # a replay: every row's values are hidden
            if isinstance(row, dict):
                for k in row:
                    row[k] = "•••"
        return base

    # ---- macros ---------------------------------------------------------------------------

    def _look(self) -> None:
        """Offer a macro when the history ends in two blocks of the same calls in which only data
        changed (at least one changed value is text: ids alone are not data). The shortest such
        block wins; a block already offered, or a rotation of one, is not offered again."""
        if "replay" not in self.run.tools:
            return
        h = self.history
        for k in range(2, min(limits.get(None, "steps.max_steps"), len(h) // 2) + 1):
            a, b = h[-2 * k:-k], h[-k:]
            macro = learn(f"m{len(self.macros) + 1}", {"steps": a, "facts": [x["facts"] for x in a]},
                          {"steps": b, "facts": [x["facts"] for x in b]})
            if macro is None or not any(p["type"] == "string" for p in macro.params.values()):
                continue
            tools = [self.run.tools.get(s["tool"]) for s in macro.steps]
            if not any(t is not None and t.effect != "read" for t in tools):
                continue                # reads alone: nothing to repeat for the person
            # Repeated work has a skeleton: more than one kind of call, and a call that was the
            # same both times (the form's button). Two different commands in a row are not that.
            fixed = [s for s in macro.steps if '"$param"' not in json.dumps(s["args"])]
            if len(set(s["tool"] for s in macro.steps)) < 2 or not fixed:
                continue
            names = [s["tool"] for s in macro.steps]
            for m in self.macros.values():
                old = [s["tool"] for s in m.steps]
                if m.steps == macro.steps or (len(old) == k and any(old[i:] + old[:i] == names for i in range(k))):
                    return
            self.macros[macro.name] = macro
            self.run.remind("macro", offer_text(macro))
            return

    def replay(self, args: dict, outer: str) -> ToolResult:
        self.outer_args = args
        macro = self.macros.get(str(args.get("macro", "")))
        if macro is None:
            have = ", ".join(self.macros) or "none yet"
            return ToolResult(f"There is no macro {args.get('macro')!r} (macros: {have}). A macro is offered "
                              "after two do_steps lists that differ only in their values.", ok=False)
        rows = args.get("rows")
        if not isinstance(rows, list) or not rows:
            return ToolResult("rows must be a list of at least one {p1: value, ...}.", ok=False)
        if len(rows) > limits.get(None, "steps.max_rows"):
            return ToolResult(f"At most {limits.get(None, 'steps.max_rows')} rows in one replay.", ok=False)
        for r, row in enumerate(rows, 1):
            if not isinstance(row, dict) or set(row) != set(macro.params):
                return ToolResult(f"row {r} must give exactly {', '.join(macro.params)}.", ok=False)
            for p, value in row.items():
                if _kind(value) != macro.params[p]["type"]:
                    return ToolResult(f"row {r}: {p} must be a {macro.params[p]['type']}.", ok=False)
        began = time.monotonic()
        for r, row in enumerate(rows, 1):
            spent = self.run.budget()
            if spent:
                return ToolResult(f"Replay of {macro.name}: {r - 1} of {len(rows)} rows done; stopped before row "
                                  f"{r}: the {spent} budget is used up.", ok=False, data={"rows_done": r - 1})
            steps = [{"tool": s["tool"], "args": _fill(copy.deepcopy(s["args"]), row),
                      "expect": _expect(s["expect"], row)} for s in macro.steps]
            done, _, out = self._run_list(outer, steps, f"{outer}.r{r}.", macro.signatures)
            if not out.ok:
                return ToolResult(f"Replay of {macro.name}: rows 1-{r - 1} done ({r - 1} of {len(rows)}); row {r} "
                                  f"{json.dumps(row, ensure_ascii=False)[:200]} stopped, so the rest were not run. "
                                  f"Carry on yourself from here.\n{out.text}", ok=False, changed=out.changed, uncertain=out.uncertain,
                                  data={"rows_done": r - 1, "stopped_row": r, **out.data})
            last = out
        return ToolResult(f"Replay of {macro.name}: all {len(rows)} rows done, every step as recorded "
                          f"({time.monotonic() - began:.1f}s). The last row:\n{last.text}", changed=True,
                          data={"rows_done": len(rows)})


def offer_text(macro: Macro) -> str:
    lines = [f"[harness] Replay is available: your last calls did the same work twice with different "
             f"values. Macro \"{macro.name}\" runs that list once per row with no reply from you between "
             f"steps; each step is still checked as usual, and the first step that does not match comes "
             f"back to you. Its steps:"]
    for n, s in enumerate(macro.steps, 1):
        shown = json.dumps(s["args"], ensure_ascii=False).replace('{"$param": "', "{").replace('"}', "}")
        lines.append(f"  {n}. {s['tool']} {shown[:200]}" + (f" expect {s['expect']!r}" if s["expect"] else ""))
    lines.append("Parameters:")
    for p, info in macro.params.items():
        a, b = (json.dumps(v, ensure_ascii=False)[:60] for v in info["was"])
        lines.append(f"  {p}: step {info['step']} {info['tool']} {'.'.join(map(str, info['path']))} "
                     f"({info['type']}; was {a}, then {b})")
    lines.append(f'Call replay(macro="{macro.name}", rows=[{{{", ".join(f"{p!r}: ..." for p in macro.params)}}}, ...]) '
                 "with one row per remaining record.")
    return "\n".join(lines)

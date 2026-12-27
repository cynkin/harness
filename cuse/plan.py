"""Plans as programs (docs/designs/core-next.md, A): the interpreter.

A plan is data: rows to go over and a short list of steps. The harness runs it; the model is
called once for the whole of it. Nothing here runs a tool itself: `run` is given a `call`
function, which must be the loop's own path (gate, person, hooks, journal), exactly as for a
single tool call. A plan can therefore do nothing a single call could not.

Steps.plan supplies the gated callback and, when enabled, a method selector.
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
from pathlib import Path

from . import limits, platform_paths

MAX_ROWS = 500
MAX_INLINE = 20
MAX_STEPS = 30
MAX_DEPTH = 3
MAX_CALLS = 3000
PATTERN_CHARS = 200
SEARCH_CHARS = 20000
SLOT = re.compile(r"\{(row\.[A-Za-z_][\w ]*|index|[A-Za-z_]\w*)\}")
THEN = ("stop", "skip_row")


class PlanError(ValueError):
    """The plan is not one the harness will run. The message is for the model."""


# ---------------------------------------------------------------- checking a plan before anything runs

def validate(plan, offered, *, eligible=None) -> None:
    """Raise PlanError unless `plan` is in the language and names only offered tools."""
    if not isinstance(plan, dict):
        raise PlanError("a plan is an object with `steps` and, optionally, `rows`")
    unknown = set(plan) - {"rows", "steps", "on_surprise", "max_rows"}
    if unknown:
        raise PlanError(f"unknown keys in the plan: {', '.join(sorted(unknown))}")
    if plan.get("on_surprise", "stop") != "stop":
        raise PlanError("on_surprise can only be \"stop\"")
    cap = plan.get("max_rows", 100)
    if not isinstance(cap, int) or isinstance(cap, bool) or not 0 < cap <= limits.get(None, "plan.max_rows"):
        raise PlanError(f"max_rows must be a whole number from 1 to {limits.get(None, 'plan.max_rows')}")
    rows = plan.get("rows")
    if rows is not None:
        if isinstance(rows, list):
            if len(rows) > limits.get(None, "plan.max_inline"):
                raise PlanError(f"at most {limits.get(None, 'plan.max_inline')} rows may be written in the plan; put more in a file "
                                f"and use {{\"file\": \"name.csv\"}}")
        elif not (isinstance(rows, dict) and len(rows) == 1 and next(iter(rows)) in ("file", "from_call")):
            raise PlanError("rows is a list, {\"file\": \"...\"} or {\"from_call\": {\"call\": ..., \"args\": ...}}")
        if isinstance(rows, dict) and "from_call" in rows:
            fc = rows["from_call"]
            if not isinstance(fc, dict) or fc.get("call") not in offered:
                raise PlanError("rows.from_call names a tool that is not offered")
    _steps(plan.get("steps"), set(offered), 1, eligible)


def _steps(steps, offered: set, depth: int, eligible=None) -> None:
    if not isinstance(steps, list) or not steps:
        raise PlanError("steps is a list with at least one step")
    if len(steps) > limits.get(None, "plan.max_steps"):
        raise PlanError(f"at most {limits.get(None, 'plan.max_steps')} steps in one list")
    if depth > limits.get(None, "plan.max_depth"):
        raise PlanError("steps are nested too deeply")
    for s in steps:
        if not isinstance(s, dict):
            raise PlanError("each step is an object")
        if "choose" in s:
            choices = s["choose"]
            if (set(s) - {"choose", "expect"} or not isinstance(choices, list)
                    or not 1 <= len(choices) <= 8 or not isinstance(s.get("expect"), str)
                    or not s["expect"].strip()
                    or any(not isinstance(c, dict) or "call" not in c or
                           set(c) - {"call", "args"} for c in choices)):
                raise PlanError("choose needs 1-8 call objects and a nonempty shared expect")
            _steps(choices, offered, depth, eligible)
            if not eligible or not all(eligible(c["call"]) for c in choices):
                raise PlanError("choose requires enabled selection and read-only methods")
        elif "call" in s:
            if set(s) - {"call", "args", "expect", "retry"}:
                raise PlanError(f"unknown keys in a call step: {', '.join(sorted(set(s) - {'call', 'args', 'expect', 'retry'}))}")
            if s["call"] not in offered:
                raise PlanError(f"{s['call']!r} is not a tool this run is offered")
            if s["call"] in ("run_plan", "do_steps", "replay", "delegate", "task_start"):
                raise PlanError(f"{s['call']} cannot be called from inside a plan")
            if not isinstance(s.get("args", {}), dict):
                raise PlanError("args is an object")
            if not isinstance(s.get("retry", 0), int) or not 0 <= s.get("retry", 0) <= 2:
                raise PlanError("retry is 0, 1 or 2")
        elif "set" in s:
            if set(s) - {"set", "from", "match", "path"} or s.get("from", "last") != "last":
                raise PlanError("a set step is {\"set\": name, \"from\": \"last\", \"match\": regex} or with \"path\"")
            if not re.fullmatch(r"[A-Za-z_]\w*", str(s["set"])) or s["set"] in ("row", "index"):
                raise PlanError("a variable name is letters, digits and _ , and not `row` or `index`")
            if ("match" in s) == ("path" in s):
                raise PlanError("a set step has exactly one of `match` and `path`")
            if "match" in s:
                _pattern(s["match"])
        elif "if" in s:
            cond = s["if"]
            if not isinstance(cond, dict) or len(cond) != 1 or next(iter(cond)) not in ("missing", "equals", "contains"):
                raise PlanError("an if is {\"missing\": name}, {\"equals\": [a, b]} or {\"contains\": [a, b]}")
            then = s.get("then")
            if isinstance(then, list):
                _steps(then, offered, depth + 1, eligible)
            elif then not in THEN:
                raise PlanError("then is \"stop\", \"skip_row\" or a list of steps")
        else:
            raise PlanError("a step has `call`, `set` or `if`")


def _pattern(text) -> re.Pattern:
    if not isinstance(text, str) or len(text) > limits.get(None, "plan.pattern_chars"):
        raise PlanError(f"a match pattern is text of at most {limits.get(None, 'plan.pattern_chars')} characters")
    if re.search(r"\([^)]*[+*][^)]*\)[+*]", text):          # (a+)+ and its kin can take for ever
        raise PlanError("that pattern can take too long to run; write a simpler one")
    try:
        return re.compile(text)
    except re.error as e:
        raise PlanError(f"the match pattern is not valid: {e}") from None


# ---------------------------------------------------------------- rows

def load_rows(spec, workdir, call=None, cap: int = 100) -> list[dict]:
    """The rows of a plan as a list of {column: text}. Read by the harness, never retyped."""
    if spec is None:
        return [{}]
    if isinstance(spec, list):
        rows = spec
    elif "file" in spec:
        root = os.path.realpath(str(workdir))
        path = str(platform_paths.resolved(os.path.join(root, str(spec["file"]))))
        if os.path.commonpath([root, path]) != root:        # a link or ../ out of the working folder
            raise PlanError("the rows file must be inside the working folder")
        try:
            text = Path(path).read_text(encoding="utf-8-sig")
        except OSError as e:
            raise PlanError(f"the rows file cannot be read: {type(e).__name__}") from None
        rows = _parse(text, path)
    else:
        if call is None:
            raise PlanError("rows.from_call needs the loop")
        result = call(spec["from_call"]["call"], spec["from_call"].get("args") or {})
        if not getattr(result, "ok", False):
            raise PlanError(f"the call for the rows failed: {str(getattr(result, 'text', ''))[:200]}")
        rows = _parse(str(getattr(result, "text", "")), "")
    out = []
    for r in rows:
        if isinstance(r, dict):
            out.append({str(k).strip(): "" if v is None else str(v) for k, v in r.items()})
        else:
            out.append({"value": str(r)})
    if len(out) > cap:
        raise PlanError(f"{len(out)} rows, and max_rows is {cap}: raise max_rows (up to {limits.get(None, 'plan.max_rows')}) or split the file")
    return out


def _parse(text: str, name: str) -> list:
    stripped = text.lstrip()
    if name.lower().endswith(".json") or stripped[:1] in "[{":
        try:
            data = json.loads(stripped)
        except ValueError:
            raise PlanError("the rows are not valid JSON") from None
        if isinstance(data, dict):                  # {"items": [...]}: the one list in it
            lists = [v for v in data.values() if isinstance(v, list)]
            data = lists[0] if len(lists) == 1 else None
        if not isinstance(data, list):
            raise PlanError("the rows JSON must be a list (or an object holding one list)")
        return data
    try:
        dialect = csv.Sniffer().sniff(text[:4000], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    return list(csv.DictReader(io.StringIO(text), dialect=dialect))


# ---------------------------------------------------------------- filling

def fill(value, env: dict):
    """`value` with {row.x}, {name} and {index} filled in. Only text inside strings is filled:
    a filled value is never read as a slot again, never becomes a key, a tool or a step."""
    if isinstance(value, str):
        def one(m):
            name = m.group(1)
            if name.startswith("row."):
                row = env.get("row") or {}
                col = name[4:]
                if col not in row:
                    raise PlanError(f"the rows have no column {col!r}; they have: {', '.join(row) or 'none'}")
                return row[col]
            if name not in env:
                raise PlanError(f"{{{name}}} is used before it is set")
            return str(env[name])
        return SLOT.sub(one, value)
    if isinstance(value, list):
        return [fill(v, env) for v in value]
    if isinstance(value, dict):
        return {k: fill(v, env) for k, v in value.items()}
    return value


def _path(text: str, path: str):
    try:
        node = json.loads(text[text.index("{"):] if not text.lstrip().startswith(("{", "[")) else text)
    except ValueError:
        return None
    for part in str(path).split("."):
        if isinstance(node, list) and part.isdigit() and int(part) < len(node):
            node = node[int(part)]
        elif isinstance(node, dict) and part in node:
            node = node[part]
        else:
            return None
    return node if isinstance(node, (str, int, float, bool)) else None


# ---------------------------------------------------------------- running

class _Stop(Exception):
    def __init__(self, why: str):
        self.why = why


class _Skip(Exception):
    pass


def run(plan: dict, call, workdir, offered, check: bool = False, cancelled=lambda: False,
        select_read=None, retryable=None) -> dict:
    """Run `plan`. `call(name, args)` is the loop's own path and returns a result with `.ok`,
    `.text` and `.data` (a dict; `data["surprise"]` and `data["refused"]` stop the plan).

    Returns {"rows", "done", "calls", "stopped": why or "", "at": row index or None, "last": text,
    "vars": {...}}; with check=True nothing is run and "would" lists the first two rows' calls.
    """
    validate(plan, offered, eligible=retryable if select_read else None)
    # A preview runs nothing, so max_rows (a guard on what runs) never refuses it.
    rows = load_rows(plan.get("rows"), workdir, call, limits.get(None, "plan.max_rows") if check else plan.get("max_rows", 100))
    report = {"rows": len(rows), "done": 0, "calls": 0, "stopped": "", "at": None, "last": "", "vars": {}}
    would = []
    for index, row in enumerate(rows, 1):
        env = {"row": row, "index": index}
        state = {"last": "", "choose": select_read, "retryable": retryable, "cancel": cancelled}
        if cancelled():
            report.update(stopped="stopped by the person", at=index)
            break
        try:
            _run_steps(plan["steps"], env, state, call, report, would if check else None)
        except _Skip:
            continue
        except _Stop as e:
            report.update(stopped=e.why, at=index, last=state["last"][:600])
            break
        except PlanError as e:
            report.update(stopped=str(e), at=index, last=state["last"][:600])
            break
        report["done"] += 1
        report["last"] = state["last"][:600]
        report["vars"] = {k: v for k, v in env.items() if k not in ("row", "index")}
        if check and index >= 2:
            break
    if check:
        report["would"] = would
        report["done"] = 0
    return report


def _run_steps(steps, env, state, call, report, would) -> None:
    for s in steps:
        if "choose" in s:
            if state["choose"] is None:
                raise _Stop("method selection is disabled")
            choices = [{"call": c["call"], "args": fill(c.get("args", {}), env)} for c in s["choose"]]
            chosen = state["choose"](choices)
            if not chosen:
                raise _Stop("no eligible method remains for this step")
            s = {**chosen, "expect": s["expect"]}
            args = chosen["args"]   # inserted values are data, never expand them twice
        elif "call" in s:
            args = fill(s.get("args") or {}, env)
        if "call" in s:
            if would is not None:
                would.append({"call": s["call"], "args": args})
                continue
            expect = fill(s["expect"], env) if isinstance(s.get("expect"), str) else ""
            for attempt in range(s.get("retry", 0) + 1):
                if reason := state["cancel"]():
                    raise _Stop(reason if isinstance(reason, str) else "stopped before dispatch")
                if report["calls"] >= limits.get(None, "plan.max_calls"):
                    raise _Stop(f"the plan reached {limits.get(None, 'plan.max_calls')} calls")
                report["calls"] += 1
                result = call(s["call"], args)
                text, data = str(getattr(result, "text", "")), (getattr(result, "data", None) or {})
                state["last"] = text
                if getattr(result, "uncertain", False) or getattr(result, "cancelled", False):
                    raise _Stop("check the previous outcome before continuing")
                if data.get("refused") or data.get("refusal"):
                    raise _Stop(f"{s['call']} was not allowed: {text[:200]}")
                if data.get("surprise"):
                    raise _Stop(f"something unexpected after {s['call']}: {str(data['surprise'])[:200]}")
                if getattr(result, "ok", False) and (not expect or expect.lower() in text.lower()):
                    break
                if attempt == s.get("retry", 0) or (state["retryable"] and not state["retryable"](s["call"])):
                    why = "failed" if not getattr(result, "ok", False) else f"did not show {expect!r}"
                    raise _Stop(f"{s['call']} {why}: {text[:200]}")
        elif "set" in s:
            if would is not None:
                env.setdefault(s["set"], f"<{s['set']}>")
                continue
            text = state["last"][:limits.get(None, "plan.search_chars")]
            if "match" in s:
                m = _pattern(s["match"]).search(text)
                value = (m.group(1) if m.groups() else m.group(0)) if m else None
            else:
                value = _path(text, s["path"])
            if value is None:
                env.pop(s["set"], None)
            else:
                env[s["set"]] = str(value)
        else:
            kind, operand = next(iter(s["if"].items()))
            if kind == "missing":
                hit = str(operand) not in env
            else:
                a, b = (fill(str(x), env) for x in (list(operand) + ["", ""])[:2])
                hit = a == b if kind == "equals" else b.lower() in a.lower()
            if not hit or would is not None:
                continue
            then = s.get("then")
            if then == "stop":
                raise _Stop("a step's condition said to stop")
            if then == "skip_row":
                raise _Skip()
            _run_steps(then, env, state, call, report, would)

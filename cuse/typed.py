"""Typed text kept out of the log (internal notes, FF-078).

What a typing tool types (`app_fill`, `app_type`, `browser_fill`, `browser_fill_form`, `screen_type`, a
page prompt's `browser_dialog` text) is written to the session's events, the approval events
and the journal as "••• (typed, N characters)", never as the text. Inside a `do_steps` or
`replay` call the typing steps are hidden the same way, and a replay's row values with them; in a
`run_plan` call its typing steps and its rows. A `plan_words` call's words lose each text one of
its steps typed (jev_steps._mask_log).

The assistant event (the model's own reply) is written to disk with each typing call's
arguments hidden the same way (`scrub_message`, from `Session.append`), while the session keeps
the reply as the model wrote it in memory (`Session.real`), so the next request is built from
the real call. A resumed run reads the log, so the model sees its earlier typing calls masked;
it never retypes from them (`Run.replay_cut` reruns read calls only).

What is not touched:
- a tool result, which keeps what the tool said: the model reads its results as they were.
- the text of the model's reply, its reasoning and a call that types nothing.
- memory. The loop keeps each hidden call's arguments in `Run.typed_args` (memory only, never
  written) for the one feature that needs the text: a checked finish kept as a replay
  (`Run.keep_replay`). A resumed run has no such copy, so its typing steps are not kept.
- the person's own hooks (hooks.py), which get the call as it is.

The mask holds "•••", so replay_runs never keeps a hidden value as text to type.
"""
from __future__ import annotations

import ast
import copy
import json
import re

MASK = "•••"
# tool -> the arguments it types
FIELDS = {"app_fill": ("text",), "app_type": ("text",), "browser_fill": ("text",), "screen_type": ("text",),
          "browser_dialog": ("text",)}
# tool -> (the list of fields, the argument each field types)
FORMS = {"browser_fill_form": ("fields", "text")}
LISTS = ("do_steps", "replay")
PLANS = ("run_plan",)             # args.plan: steps of {"call", "args"} over rows


def hidden(value: str) -> str:
    """The log's stand-in for a typed value."""
    return f"{MASK} (typed, {len(value)} characters)"


# How the gate's reasons quote a typed line (gate._judge_line): "it types the command line 'x' where ...".
# gate.plain cuts a reason at its first `;`, so the closing quote may be gone: then all to the end is hidden.
_QUOTED = re.compile(r"""(\b(?:types|edits)(?: the command(?:-shaped)? line)? )(?:'(?:[^'\\]|\\.)*(?:'|\\?\Z)|"(?:[^"\\]|\\.)*(?:"|\\?\Z))""", re.I)


def reason(name: str, args, text: str) -> str:
    """A gate reason as the log keeps it: the typed line it quotes, and the call's typed values, hidden. Not by the
    tool alone: the Enter that sends a line quotes what an earlier call typed. The person is shown the reason as it is."""
    text = _QUOTED.sub(rf"\1{MASK}", str(text or ""))
    if isinstance(args, dict):
        for key in FIELDS.get(name, ()):
            v = args.get(key)
            if isinstance(v, str) and len(v) > 3:
                text = text.replace(v, MASK)
    return text


def holds_mask(value) -> bool:
    """Is a hidden value anywhere in these logged arguments? Such a call cannot be made again from the log."""
    if isinstance(value, dict):
        return any(holds_mask(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(holds_mask(v) for v in value)
    return _masked(value)


def _masked(value) -> bool:
    return isinstance(value, str) and value.startswith(MASK)


def typing(name: str) -> bool:
    """Does the tool `name` type text (or run steps that may)?"""
    return name in FIELDS or name in FORMS or name in LISTS or name in PLANS


def scrub(name: str, args):
    """`args` of a call of `name` as the log keeps them: each typed value hidden. The same
    object when nothing was hidden, else a copy (the call's own arguments are never changed)."""
    if not isinstance(args, dict) or not typing(name):
        return args
    out = None

    def mine():
        nonlocal out
        if out is None:
            out = copy.deepcopy(args)
        return out
    for key in FIELDS.get(name, ()):
        v = args.get(key)
        if isinstance(v, str) and v and not _masked(v):
            mine()[key] = hidden(v)
    if name in FORMS:
        group, key = FORMS[name]
        for n, field in enumerate(args.get(group) or ()):
            if isinstance(field, dict) and isinstance(field.get(key), str) and field[key] \
                    and not _masked(field[key]):
                mine()[group][n][key] = hidden(field[key])
    if name in LISTS:
        _steps(args, lambda: mine(), "tool")
    if name in PLANS and isinstance(args.get("plan"), dict):
        _steps(args["plan"], lambda: mine()["plan"], "call")
    return args if out is None else out


def _steps(holder: dict, copied, tool_key: str) -> None:
    """Hide the typing steps of `holder["steps"]` and every value of `holder["rows"]`, in the
    copy `copied()` gives (made on the first change)."""
    for n, step in enumerate(holder.get("steps") or ()):
        if isinstance(step, dict) and isinstance(step.get("args"), dict):
            inner = scrub(str(step.get(tool_key) or ""), step["args"])
            if inner is not step["args"]:
                copied()["steps"][n]["args"] = inner
    for n, row in enumerate(holder.get("rows") or ()):
        if isinstance(row, dict) and any(isinstance(v, str) and v and not _masked(v) for v in row.values()):
            copied()["rows"][n] = {k: hidden(v) if isinstance(v, str) and v and not _masked(v) else v
                                   for k, v in row.items()}


def texts(name: str, args) -> list[str]:
    """What a call of `name` types, each distinct text once: its typing fields, a form's fields
    and the typing steps of a `do_steps` or `replay` list (not a replay's rows or a plan's, whose
    values are filled in per row). Held only in memory by the caller (loop.Run.repeats)."""
    if not isinstance(args, dict) or not typing(name):
        return []
    out: list[str] = []
    for key in FIELDS.get(name, ()):
        out.append(args.get(key))
    if name in FORMS:
        group, key = FORMS[name]
        out += [f.get(key) for f in args.get(group) or () if isinstance(f, dict)]
    if name in LISTS:
        for step in args.get("steps") or ():
            if isinstance(step, dict):
                out += texts(str(step.get("tool") or ""), step.get("args"))
    seen: list[str] = []
    for v in out:
        if isinstance(v, str) and v and not _masked(v) and v not in seen:
            seen.append(v)
    return seen


def _parsed(raw):
    """A call's arguments as written on the wire (JSON, or the Python-literal form some
    fallbacks write), as a dict; None when they do not read."""
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str):
        return None
    try:
        out = json.loads(raw or "{}")
    except (TypeError, ValueError):
        try:
            out = ast.literal_eval(raw)
        except (ValueError, SyntaxError, MemoryError, RecursionError):
            return None
    return out if isinstance(out, dict) else None


def scrub_message(message):
    """An assistant `message` as the log file keeps it: each typing call's arguments passed
    through `scrub` and written back as JSON. Arguments of a typing call that do not read are
    kept as one hidden value, `{"arguments": "••• (typed, N characters)"}`, since they may hold
    the text. The same object when nothing was hidden, else a copy."""
    if not isinstance(message, dict) or not isinstance(message.get("tool_calls"), list):
        return message
    calls = None
    for n, call in enumerate(message["tool_calls"]):
        fn = call.get("function") if isinstance(call, dict) else None
        if not isinstance(fn, dict) or not typing(str(fn.get("name") or "")):
            continue
        raw = fn.get("arguments")
        args = _parsed(raw)
        if args is None:
            if not raw:
                continue
            shown = json.dumps({"arguments": hidden(str(raw))}, ensure_ascii=False)
        else:
            out = scrub(str(fn["name"]), args)
            if out is args:
                continue
            shown = out if isinstance(raw, dict) else json.dumps(out, ensure_ascii=False)
        if calls is None:
            calls = copy.deepcopy(message["tool_calls"])
        calls[n]["function"]["arguments"] = shown
    return message if calls is None else {**message, "tool_calls": calls}

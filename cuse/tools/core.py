"""The tools every run has: update_plan, note, ask_user, wait, finish (and use_tools,
tool_search while tools load lazily: docs/designs/local-harness.md section 3).

They touch nothing outside the run, so their effect is "read". The loop treats two of
them specially: the first call of a run must be update_plan, and finish goes through the
verifier (this module only checks finish's arguments).
"""
from __future__ import annotations

from .. import limits
from ..types import Context, Tool, ToolResult
from .registry import params, register

STATUSES = ("pending", "in_progress", "done")
MARKS = {"pending": "[ ]", "in_progress": "[>]", "done": "[x]"}


def render_plan(plan: list[dict]) -> str:
    """The plan as the model reads it: one line per step."""
    return "\n".join(f"{MARKS.get(s.get('status'), '[ ]')} {s.get('text', '')}" for s in plan) or "(no plan)"


def update_plan(args: dict, ctx: Context) -> ToolResult:
    steps = [{"text": str(s.get("text", "")).strip(), "status": s.get("status"),
              **({"done_when": str(s["done_when"]).strip()} if str(s.get("done_when") or "").strip() else {})}
             for s in args.get("steps") or [] if isinstance(s, dict)]
    if not steps:
        return ToolResult("The plan needs at least one step.", ok=False)
    if any(not s["text"] for s in steps):
        return ToolResult("Every step needs a text.", ok=False)
    if any(s["status"] not in STATUSES for s in steps):
        return ToolResult(f"A step's status must be one of {', '.join(STATUSES)}.", ok=False)
    active = sum(s["status"] == "in_progress" for s in steps)
    if active != 1 and not all(s["status"] == "done" for s in steps):
        return ToolResult(f"Exactly one step must be in_progress (this plan has {active}), "
                          "unless every step is done.", ok=False)
    ctx.state["plan"] = steps
    return ToolResult("Plan saved:\n" + render_plan(steps))


def note(args: dict, ctx: Context) -> ToolResult:
    text = str(args.get("text", "")).strip()
    if not text:
        return ToolResult("A note needs some text.", ok=False)
    ctx.state.setdefault("notes", []).append(text)
    return ToolResult(f"Noted ({len(ctx.state['notes'])} notes kept).")


# Said whenever no answer comes back. A model told only "decide on your own" once went looking
# for the person's saved logins on the PC; what only the person has cannot be decided or found.
NO_ANSWER = ("If the question is about something only the person has (a password, a code, a key, "
             "a payment, a personal choice), there is nothing to decide on your own: finish with "
             "status \"cannot\" and say what is needed. Never look for it on this PC or anywhere "
             "else. Otherwise decide on your own and go on.")


MAX_OPTIONS = 6


def chosen(answer: str, options: list[str]) -> str:
    """The person's answer to a question with options: "2" or "1, 3" become those options'
    words; anything else (their own words) is kept as typed."""
    answer = str(answer or "").strip()
    picks = [p.strip() for p in answer.replace(";", ",").split(",") if p.strip()]
    if options and picks and all(p.isdigit() and 1 <= int(p) <= len(options) for p in picks):
        return ", ".join(options[int(p) - 1] for p in picks)
    return answer


def options_text(options: list[str], multi: bool) -> str:
    """The options as numbered lines, for a surface that shows plain text."""
    lines = [f"  {n}. {o}" for n, o in enumerate(options, 1)]
    hint = "numbers, comma-separated, or" if multi else "a number, or"
    return "\n".join(lines) + f"\n  ({hint} your own answer)"


def ask_user(args: dict, ctx: Context) -> ToolResult:
    question = str(args.get("question", "")).strip()
    if not question:
        return ToolResult("Ask a question.", ok=False)
    options = [str(o).strip()[:200] for o in args.get("options") or [] if str(o).strip()]
    most = limits.get(getattr(ctx, "config", None), "run.ask_options")
    if len(options) > most or len(options) == 1:
        return ToolResult(f"Give 2 to {most} options, or none for an open question.", ok=False)
    multi = bool(args.get("multi")) and bool(options)
    ask = ctx.state.get("ask_user")
    if ask is None:
        return ToolResult("No person is available to answer. " + NO_ANSWER, ok=False)
    if options:
        try:
            raw = ask(question, options=options, multi=multi)
        except TypeError:                   # a surface that takes text only: the options as lines
            raw = ask(question + "\n" + options_text(options, multi))
        answer = chosen(str(raw or ""), options)
    else:
        answer = str(ask(question) or "").strip()
    return ToolResult(f"The person answered: {answer}" if answer else "The person gave no answer. " + NO_ANSWER)


def wait(args: dict, ctx: Context) -> ToolResult:
    """For a page or window still loading: re-reading at once only sees the same thing."""
    seconds = args.get("seconds")
    if not isinstance(seconds, int) or isinstance(seconds, bool) or not 1 <= seconds <= 30:
        return ToolResult("seconds must be a whole number from 1 to 30.", ok=False)
    if ctx.cancel.wait(seconds):
        return ToolResult("Not finished waiting: the run was stopped.", ok=False)
    return ToolResult(f"Waited {seconds} s; read the surface again.")


def finish(args: dict, ctx: Context) -> ToolResult:
    status, answer, evidence = args.get("status"), str(args.get("answer", "")).strip(), str(args.get("evidence", "")).strip()
    if status == "plan" and not ctx.state.get("plan_mode"):
        return ToolResult('status "plan" is only for a run in plan mode; use "done" or "cannot".', ok=False)
    if status not in ("done", "cannot", "plan"):
        return ToolResult('status must be "done" or "cannot".', ok=False)
    if not answer:
        return ToolResult("Give the answer: what was done or found, or what blocked the goal.", ok=False)
    if status == "done" and not evidence:
        return ToolResult("Give the evidence: what the tool results showed that proves the goal is met.", ok=False)
    return ToolResult("Finish requested.")


def use_tools(args: dict, ctx: Context) -> ToolResult:
    """Offer a tool set's tools for the rest of the run (the loop's Loader does the work)."""
    loader = ctx.state.get("loader")
    if loader is None:
        return ToolResult("Every tool is already offered.")
    return loader.open(str(args.get("set", "")).strip())


def tool_search(args: dict, ctx: Context) -> ToolResult:
    """Up to five matching tools, which are then offered."""
    loader = ctx.state.get("loader")
    if loader is None:
        return ToolResult("Every tool is already offered.")
    return loader.find(str(args.get("words", "")).strip())


def do_steps(args: dict, ctx: Context) -> ToolResult:
    """Several calls in one reply (cuse/steps.py; the loop checks each as if sent alone)."""
    steps = ctx.state.get("steps")
    if steps is None:
        return ToolResult("do_steps is not available in this run: send the calls themselves.", ok=False)
    return steps.do(args, str(ctx.state.get("outer_call") or "steps"))


def replay(args: dict, ctx: Context) -> ToolResult:
    steps = ctx.state.get("steps")
    if steps is None:
        return ToolResult("replay is not available in this run.", ok=False)
    return steps.replay(args, str(ctx.state.get("outer_call") or "replay"))


register(Tool(
    name="do_steps",
    description=("Run several tool calls in order in one reply, e.g. fill a form's fields and click its "
                 "button. Each step is {tool, args, expect}: args are that tool's own arguments, expect "
                 "is words that must be seen after the step (\"\" for none). Each step is checked as if "
                 "sent alone. The list stops at the first step that is refused, fails, changes nothing, "
                 "opens a dialog, a new tab or another site, or whose expect is not seen; one result "
                 "comes back for the whole list. Use ids from your last read. For the same work on "
                 "many records, do one record per list: after two, a replay is offered. "
                 "read_after=true: one line per step and one read of the window at the end."),
    parameters=params({"steps": {
        "type": "array", "description": "The calls, in order.",
        "items": params({"tool": {"type": "string"},
                         "args": {"type": "object", "description": "the tool's own arguments"},
                         "expect": {"type": "string", "description": "words seen after it, or \"\""}})},
        "read_after": {"type": "boolean", "description": "read the surface once after the last step"}},
        optional=("read_after",)),
    run=do_steps, toolset="core"))

register(Tool(
    name="replay",
    description=("Run a macro the harness offered (after two do_steps lists that differed only in their "
                 "values) once per row, with no reply from you between steps: rows=[{p1: ..., p2: ...}, "
                 "...]. Every step is checked as usual; the first step that does not match what was "
                 "recorded stops the replay and comes back to you."),
    parameters=params({"macro": {"type": "string"},
                       "rows": {"type": "array", "items": {"type": "object"}}}),
    run=replay, toolset="core"))

def run_plan(args: dict, ctx: Context) -> ToolResult:
    steps = ctx.state.get("steps")
    if steps is None:
        return ToolResult("run_plan is not available in this run.", ok=False)
    return steps.plan(args, str(ctx.state.get("outer_call") or "plan"))


register(Tool(
    name="run_plan",
    description=(
        "Do the same work for many records with one call: the harness runs your plan, each call "
        "checked as if sent alone, and stops at the first refusal, failure, surprise or missing "
        "expect. plan = {rows, steps, max_rows?}. rows: a list (at most 20), {\"file\": \"x.csv\"} "
        "(csv or json in the working folder, read by the harness: never retype data) or "
        "{\"from_call\": {\"call\", \"args\"}}. steps: [{\"call\": tool, \"args\": {...}, "
        "\"expect\"?: words, \"retry\"?: 0-2}, {\"set\": name, \"from\": \"last\", \"match\": regex} "
        "or with \"path\": \"a.b.0\", {\"if\": {\"missing\": name} | {\"equals\": [a, b]} | "
        "{\"contains\": [a, b]}, \"then\": \"stop\" | \"skip_row\" | [steps]}]. In text, {row.col}, "
        "{name} and {index} are filled in. check=true runs nothing and shows the first two rows' "
        "calls (whatever max_rows says): use it instead of doing a record by hand first, since a record done "
        "by hand and then again by the plan is entered twice. A file of rows is used as it is: never copy or "
        "split it. Prefer browser_fill_form for a form's fields in one step. Prefer this over many single calls or do_steps lists when records are more than 3."),
    parameters={"type": "object", "properties": {
        "plan": {"type": "object", "description": "{rows, steps, max_rows?}"},
        "check": {"type": "boolean", "description": "true: run nothing, show the calls of the first two rows"}},
        "required": ["plan"]},
    run=run_plan, toolset="core"))

def run_code(args: dict, ctx: Context) -> ToolResult:
    """A program that calls tools (cuse/code.py; docs/designs/run-code.md)."""
    steps = ctx.state.get("steps")
    if steps is None:
        return ToolResult("run_code is not available in this run.", ok=False)
    from .. import code
    return code.run(steps.run, args, str(ctx.state.get("outer_call") or "code"))


# Fixed text: no per-run tool listing, so the prompt prefix stays cached (cache-forks.md B3).
register(Tool(
    name="run_code",
    description=(
        "Run a short Python 3 program (standard library only) that calls tools: tools.<name>(**args) or "
        "tools.call(name, args) returns a Result with .ok, .text and .data; a refused or failed call gives "
        "ok=False with the reason and does not raise; tools.stop(why) ends the program. Every call is checked "
        "as if sent alone. Only what the program prints comes back, with one line per call. For computing "
        "over many results, following links until a condition, or reducing many reads to one answer; for a "
        "fixed list of calls use do_steps, for the same steps over records use run_plan. The program runs in "
        "a sandbox: no network (use the web tools), the working folder read only (write with write_file), "
        "no other programs; at most 200 calls and 300 s. It can call the tools you have opened, and wait; "
        "not finish, update_plan, note, ask_user, delegate or the list tools."),
    parameters=params({"code": {"type": "string", "description": "The program."},
                       "purpose": {"type": "string", "description": "What it is for, in a few words."}},
                      optional=("purpose",)),
    run=run_code, toolset="core"))

register(Tool(
    name="use_tools",
    description=("Open a tool set: its tools are offered from your next reply for the rest of the "
                 "run. The sets are listed in the first message."),
    parameters=params({"set": {"type": "string"}}),
    run=use_tools, toolset="core"))

register(Tool(
    name="tool_search",
    description=("Find tools by words in their name or description; up to five matches are "
                 "offered from your next reply."),
    parameters=params({"words": {"type": "string"}}),
    run=tool_search, toolset="core"))

register(Tool(
    name="update_plan",
    description=("Write or rewrite your plan: a few short steps, exactly one in_progress (or all "
                 "done). Your first call must be this; call it again whenever the plan changes. "
                 "Send it in the same reply as your next action, never alone."),
    parameters=params({"steps": {
        "type": "array", "description": "The whole plan, in order.",
        "items": params({"text": {"type": "string"},
                         "status": {"type": "string", "enum": list(STATUSES)},
                         "done_when": {"type": "string", "description":
                                       "a file this step must leave in the working folder (\"out.csv\", or "
                                       "\"out.csv contains Total\"), checked before the step counts as done; "
                                       "\"\" when there is none"}},
                        optional=("done_when",))}}),
    run=update_plan, toolset="core"))

register(Tool(
    name="note",
    description=("Keep a fact you will need later (a value, a path, a name). Notes survive when "
                 "older tool results are shortened."),
    parameters=params({"text": {"type": "string"}}),
    run=note, toolset="core"))

register(Tool(
    name="ask_user",
    description=("Ask the person something only they know or can do: sign in, solve a CAPTCHA, "
                 "pay, or choose where the goal leaves a choice open. When the likely answers are "
                 "known, give them as options (2 to 6 short choices, best first); the person can "
                 "still answer in their own words (options [] for an open question). multi=true lets them pick several."),
    parameters=params({"question": {"type": "string"},
                       "options": {"type": "array", "items": {"type": "string"},
                                   "description": "2 to 6 choices, or [] for an open question"},
                       "multi": {"type": "boolean", "description": "true: several may be picked"}}),
    run=ask_user, toolset="core"))

register(Tool(
    name="wait",
    description=("Wait 1 to 30 seconds for something still loading or changing on its own, then "
                 "read the surface again."),
    parameters=params({"seconds": {"type": "integer", "minimum": 1, "maximum": 30}}),
    run=wait, toolset="core"))

register(Tool(
    name="finish",
    description=('End the run. status "done" with the answer and the evidence from tool results, '
                 'or "cannot" with what blocked the goal. The answer is checked against the goal.'),
    parameters=params({"status": {"type": "string", "enum": ["done", "cannot"]},
                       "answer": {"type": "string", "description":
                                  "clean markdown: a short result line first; then \"- \" bullets of what "
                                  "changed; then the files (`path`) and commands run, if any. No "
                                  "preamble, no restating the goal"},
                       "evidence": {"type": "string"}}),
    run=finish, toolset="core"))


# ------------------------------------------------------------------ held processes

def process_list(args: dict, ctx: Context) -> ToolResult:
    from .. import processes
    rows = processes.listing(ctx)
    if not rows:
        return ToolResult("This run has started no processes.")
    return ToolResult("\n".join(f"pid {e['pid']} [{e['state']}] {e['kind']}: {e['command'][:120]}" for e in rows),
                      data={"processes": rows})


def process_stop(args: dict, ctx: Context) -> ToolResult:
    from .. import processes
    try:
        pid = int(args.get("pid"))
    except (TypeError, ValueError):
        return ToolResult("pid must be a number from process_list.", ok=False)
    ok, text = processes.stop(ctx, pid)
    return ToolResult(text, ok=ok, changed=ok)


register(Tool(
    name="process_list",
    description="The processes this run started (background shell commands, apps it opened): pid, state, command.",
    parameters=params({}),
    run=process_list, toolset="core"))

register(Tool(
    name="process_stop",
    description=("Stop a process this run started, by its pid from process_list (and what it started). "
                 "Any other pid is refused."),
    parameters=params({"pid": {"type": "integer"}}),
    run=process_stop, toolset="core", effect="act"))

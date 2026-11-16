"""The tools every run has: update_plan, note, ask_user, wait, finish (and use_tools,
tool_search while tools load lazily: docs/designs/local-harness.md section 3).

They touch nothing outside the run, so their effect is "read". The loop treats two of
them specially: the first call of a run must be update_plan, and finish goes through the
verifier (this module only checks finish's arguments).
"""
from __future__ import annotations

from ..types import Context, Tool, ToolResult
from .registry import params, register

STATUSES = ("pending", "in_progress", "done")
MARKS = {"pending": "[ ]", "in_progress": "[>]", "done": "[x]"}


def render_plan(plan: list[dict]) -> str:
    """The plan as the model reads it: one line per step."""
    return "\n".join(f"{MARKS.get(s.get('status'), '[ ]')} {s.get('text', '')}" for s in plan) or "(no plan)"


def update_plan(args: dict, ctx: Context) -> ToolResult:
    steps = [{"text": str(s.get("text", "")).strip(), "status": s.get("status")}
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


def ask_user(args: dict, ctx: Context) -> ToolResult:
    question = str(args.get("question", "")).strip()
    if not question:
        return ToolResult("Ask a question.", ok=False)
    ask = ctx.state.get("ask_user")
    if ask is None:
        return ToolResult("No person is available to answer. " + NO_ANSWER, ok=False)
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
    if status not in ("done", "cannot"):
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
                         "status": {"type": "string", "enum": list(STATUSES)}})}}),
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
                 "pay, or choose where the goal leaves a choice open."),
    parameters=params({"question": {"type": "string"}}),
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
                       "answer": {"type": "string"},
                       "evidence": {"type": "string"}}),
    run=finish, toolset="core"))

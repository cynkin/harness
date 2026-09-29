"""Steering: what the person tells a run while it works, typed in the panel.

    "Use the Downloads folder instead"   said while a run saves to Documents

browser-use's add_new_task: the new instruction joins the task and the agent
carries on from where it is, with no restart. Here the text model (qwen3:4b,
DeepSeek when qwen fails: a light language task) writes the goal again, or the
plan's steps still to do, so that everything cuse reads from the goal's words
(values, file names, folders, apps) follows the note. Jev goes on deciding
every move against the new goal; the note never picks a move itself.

Read at the top of each move (agent/engine.py) and before each plan step
(agent/planner.py): a note lands within one move.
"""
import json

from . import advisor

GOAL_SCHEMA = {"type": "object", "properties": {"goal": {"type": "string"}}, "required": ["goal"]}
GOAL_PROMPT = """A computer-use agent is part way through a person's goal. While it worked,
the person told it something new. Write the goal again so that it follows what the
person said, as one instruction the agent can carry out from where it is now.

Keep every part the person did not change, in the goal's own words: names, quoted
text, file names, sites, apps. Change only what the note changes. When the note adds
something, add it. When it undoes something, take it out. Do not add anything else.

Goal: {goal}
The person, while the agent worked: {notes}

Answer as JSON: {{"goal": "the goal, written again"}}"""

STEPS_SCHEMA = {"type": "object", "properties": {
    "goal": {"type": "string"},
    "steps": {"type": "array", "items": {"type": "object", "properties": {
        "tool": {"type": "string"}, "do": {"type": "string"}, "keep": {"type": ["string", "null"]},
        "file": {"type": ["string", "null"]}},
        "required": ["tool", "do", "keep", "file"]}}},
    "required": ["goal", "steps"]}
STEPS_PROMPT = """A computer-use agent is part way through a plan for a person's goal. While it
worked, the person told it something new. Write the goal again, and the plan's steps
still to do, so that they follow what the person said.

Keep every step and every word the note does not change: each step's "tool", its
"keep" name, and every {{name}} in "do" (a value an earlier step read) exactly as they
are. Change only what the note changes; add or take out a step only if the note asks
for it. The steps already done are done: do not repeat them.

Goal: {goal}
Steps still to do (JSON): {steps}
The person, while the agent worked: {notes}

Answer as JSON: {{"goal": "the goal, written again", "steps": [the steps still to do, written again]}}"""


def said(notes):
    return "; ".join(n.strip() for n in notes if n.strip())


def goal(goal, notes):
    """The goal written again to follow the person's notes. Should the models not
    answer, the notes are added to it as they are, for Jev to read."""
    try:
        reply = json.loads(advisor._ask(advisor.name(), GOAL_PROMPT.format(goal=goal, notes=said(notes)),
                                        GOAL_SCHEMA, "steering", num_predict=400))
        new = (reply.get("goal") or "").strip()
        if new:
            return new
    except Exception:
        pass
    return f"{goal} (The person has since said: {said(notes)})"


def plan(goal, steps, notes):
    """(goal, steps still to do), written again to follow the notes. As they
    were, with the goal noting what was said, should the models not answer."""
    try:
        reply = json.loads(advisor._ask(advisor.name(), STEPS_PROMPT.format(
            goal=goal, steps=json.dumps(steps, ensure_ascii=False), notes=said(notes)),
            STEPS_SCHEMA, "steering", num_predict=900))
        from .planner import TOOLS, tidy
        new = tidy(reply)["steps"]
        if new and all(s["tool"] in TOOLS and s["do"] for s in new):
            return (reply.get("goal") or goal).strip(), new
    except Exception:
        pass
    return f"{goal} (The person has since said: {said(notes)})", steps

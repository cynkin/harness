"""What a run decided, and what came of each decision: the raw material for training.

Every time the planner chooses an action, the prompt it was shown and the action
it chose are kept. When the next decision comes, the one before it is labelled
by what happened in between:

    progress  a step was ticked off
    dead end  the no-progress count went up, or a step was given up
    neutral   neither

That is credit assignment in its simplest form. A run passes or fails as a
whole, but its decisions do not: a refused click in a run that passed is still a
bad example to learn from, and a correct fill in a run that failed is still a
good one. scripts/make_dataset.py uses the labels, and the bench's verdict, to
pick what a fine-tuned planner should imitate.

The file is JSON lines: a "decision" line per decision, a "reflection" line each
time the run stopped to think again (with the prompt reflection was shown), an
"end" line when the run finishes, and a "verdict" line if the bench judged the
page afterwards. scripts/view_run.py turns a file into a page to read. The
prompts include the person's details, so the files live under runs/, which is
never committed.
"""
import json
from pathlib import Path


class Trace:
    def __init__(self, path, goal):
        self.path = Path(path)
        self.goal = goal
        self.decisions = []
        self.records = []           # decisions and reflections, in the order they happened

    def reflect(self, state, prompt, problem=None, next_=None):
        """Record a reflection: what it was shown, and what it said (None if nothing usable)."""
        steps, i = state.get("subgoals") or [], state.get("current", 0)
        self.records.append({"type": "reflection", "n": state.get("steps", 0),
                             "step": steps[i] if i < len(steps) else None,
                             "prompt": prompt, "problem": problem, "next": next_})

    def decide(self, state, prompt, verb, arg, excluded=()):
        """Record one decision, and label the one before it now its result is known."""
        self._label(state)
        steps, i = state.get("subgoals") or [], state.get("current", 0)
        self.records.append({
            "type": "decision", "n": state.get("steps", 0),
            "step": steps[i] if i < len(steps) else None,
            "prompt": prompt, "verb": verb, "arg": arg, "excluded": list(excluded),
            "outcome": None,
            # What the label is judged against; not written out.
            "_current": i, "_stuck": state.get("stuck", 0),
            "_unmet": len(state.get("unmet") or []),
        })
        self.decisions.append(self.records[-1])

    def _label(self, state):
        if not self.decisions or self.decisions[-1]["outcome"] is not None:
            return
        last = self.decisions[-1]
        if len(state.get("unmet") or []) > last["_unmet"]:
            last["outcome"] = "dead end"             # a step was given up
        elif state.get("current", 0) > last["_current"]:
            last["outcome"] = "progress"
        elif state.get("stuck", 0) > last["_stuck"]:
            last["outcome"] = "dead end"
        else:
            last["outcome"] = "neutral"

    def finish(self, state, result, unmet=None):
        """Label the last decision and write the whole run out. Returns the path.

        `unmet` is what the run still had not done at the end, which can be less
        than `state["unmet"]`: a skipped step the final look found done is kept
        there (it only grows) and left out here. Defaults to `state["unmet"]`.
        """
        self._label(state)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("w", encoding="utf-8") as f:
            for d in self.records:
                f.write(json.dumps({k: v for k, v in d.items() if not k.startswith("_")}) + "\n")
            f.write(json.dumps({"type": "end", "goal": self.goal,
                                "subgoals": state.get("subgoals") or [],
                                "result": result, "stopped": state.get("stopped"),
                                "unmet": (state.get("unmet") or []) if unmet is None
                                         else list(unmet),
                                "lessons": state.get("lessons") or []}) + "\n")
        return self.path


def add_verdict(path, verdict, task=None):
    """Append the bench's judgement of the page to a recorded run."""
    with Path(path).open("a", encoding="utf-8") as f:
        f.write(json.dumps({"type": "verdict", "verdict": verdict, "task": task}) + "\n")

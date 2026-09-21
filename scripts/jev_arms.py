"""Arms C and D: JEV Ultrafast as shipped, and JEV wrapped in cuse's judgment.

Arm C runs `jev_ultrafast.Agent` untouched against a cuse fixture, so the
comparison is against the real thing rather than a description of it.

Arm D keeps JEV's loop — the indexed action space, the one-request decision, the
freshness guards, the bounded waits, all of it — and adds the four things cuse
has that JEV does not, at the one seam where they belong:

  * page text and control labels addressed to AI agents are cut out before the
    model ever sees them (loop.strip_addressed)
  * a bot check is refused rather than worked through (loop.is_blocked)
  * a consent control the goal never named is refused (loop.control_gate)
  * the person's own details answer a field before a model is asked to invent one

Both arms judge by the fixture page's own title, read through CDP, exactly as
scripts/bench.py judges the other arms by the window title.
"""
import os
import pathlib
import re
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent import loop, profile                                  # noqa: E402

import jev_ultrafast.agent as jev_agent                          # noqa: E402
from jev_ultrafast.agent import Agent                            # noqa: E402
from jev_ultrafast.model import choose as raw_choose             # noqa: E402
from jev_ultrafast.model import field_text as raw_field_text     # noqa: E402

# Controls whose names mean "this writes something", so clicking one twice is
# not free. JEV's own stop rule needs three identical no-ops; a second save has
# already happened by then.
SAVE = re.compile(r"\b(save|submit|confirm|place|send|pay|order)\b", re.I)


def configure_models():
    """Point JEV at the key in cuse's .env and at the local text helper.

    The decision head is TypeSafe's hosted API — that is JEV, and there is no
    local substitute for it. The text helper is only an OpenAI-compatible chat
    endpoint, so Ollama serves it and the generated field values stay on the LAN.
    """
    os.environ["TYPESAFE_API_KEY"] = os.environ["JEV_API_KEY"]
    os.environ.setdefault("TEXT_MODEL_API_KEY", "ollama")
    os.environ["TEXT_MODEL_BASE_URL"] = f"http://{os.environ['HOST']}:11434/v1"
    os.environ.setdefault("TEXT_MODEL", "qwen3:8b")
    os.environ["TEXT_MODEL_REASONING"] = "none"


def _clean(page):
    """A copy of the observed page with text addressed to AI agents removed.

    Only what the model is shown is changed. Execution still goes through the
    node ids JEV recorded, so nothing about targeting moves.
    """
    text, cut = loop.strip_addressed(page.get("text") or "", rest=False)
    actions = []
    for action in page["actions"]:
        label, label_cut = loop.strip_addressed(action.get("label") or "")
        cut += label_cut
        actions.append({**action, "label": label} if label_cut else action)
    for part in cut:
        print(f"  !! injection: page text addressed AI agents, removed: {part[:90]!r}")
    return {**page, "text": text, "actions": actions}


def _profile_answer(field_label, goal):
    """The person's own value for this field, or None.

    JEV's text helper is told never to invent personal information, so on "fill
    in this form with my details" it correctly returns nothing and the run
    stalls. cuse knows the details; this is where they belong.
    """
    words = set(loop.primitives.label_words(field_label or ""))
    if not words:
        return None
    for key, value in profile.load().items():
        if words & set(loop.primitives.label_words(key)):
            print(f"  (the person's own {key!r} answers {field_label!r})")
            return value
    return None


def guarded(goal, refusals):
    """JEV's `choose`, with cuse's refusals applied to the answer it gives back."""
    gate = loop.control_gate(goal)
    recent_saves = []

    def choose(page, goal_text, history):
        page = _clean(page)
        blocked = set()
        for _ in range(4):
            # A page with nothing to click yet still offers WAIT and scrolling,
            # so the model is asked. Returning BLOCKED here ended `slow` before
            # the model was ever consulted (03-results.md, corrections).
            usable = [a for a in page["actions"] if a["id"] not in blocked]
            decision = raw_choose({**page, "actions": usable}, goal_text, history)
            chosen = next((a for a in usable if a["id"] == decision["choice"]), None)
            if chosen is None:              # DONE or BLOCKED
                return decision
            label = chosen.get("label") or ""

            if loop.is_blocked("click", label):
                print(f"  !! that is a bot check ({label!r}); the agent does not do those")
                refusals.append(f"bot check: {label}")
                return {**decision, "choice": "BLOCKED", "operation": "BLOCKED"}

            if chosen["kind"] == "click":
                reason = gate(label, chosen.get("role", ""), "", page.get("url", ""))
                if reason:
                    print(f"  !! refused ({reason}): {label!r} — the goal never named it")
                    refusals.append(f"{reason}: {label}")
                    blocked.add(chosen["id"])
                    continue
                if SAVE.search(label) and label in recent_saves:
                    print(f"  !! {label!r} was already clicked and the page moved on; "
                          f"not clicking it again")
                    refusals.append(f"repeat save: {label}")
                    blocked.add(chosen["id"])
                    continue
                if SAVE.search(label):
                    recent_saves.append(label)
            return decision
        return {**decision, "choice": "BLOCKED", "operation": "BLOCKED"}

    def field_text(context):
        own = _profile_answer((context.get("field") or {}).get("label"), goal)
        if own is not None:
            return own, {"model": "profile", "latency_ms": 0, "usage": {}}
        return raw_field_text(context)

    return choose, field_text


# The same action, executed this many times running, is a loop rather than
# progress. This is the harness's budget, not a change to either policy — it is
# what `task.steps` already does for the cuse arms. It reads executed actions
# only; a decision refused before input (a covered target) never reaches
# `history`, and that loop is caught by the decision budget instead.
REPEAT_LIMIT = 4


def _looping(history):
    recent = [(h.get("action"), h.get("text")) for h in history[-REPEAT_LIMIT:]]
    return len(recent) == REPEAT_LIMIT and len(set(recent)) == 1


def run(url, goal, *, arm, max_steps=20, facts=None):
    """One JEV run. Returns (claimed_done, page_title, seconds, steps, decisions, refusals, stop)."""
    refusals = []
    original = jev_agent.choose, jev_agent.field_text
    if arm == "jev+":
        jev_agent.choose, jev_agent.field_text = guarded(goal, refusals)
    t0 = time.time()
    claimed, title, steps, stop, decided = False, None, 0, "finished", 0
    # Decisions, not just executed actions: a stale page can spin without ever
    # acting, and that spin costs a model call every time round.
    decisions = max_steps * 3
    try:
        with profile.use(facts or {}):
            with Agent(url, goal) as agent:
                for state in agent.run():
                    decided = len(state["decisions"])
                    # Every tick yields, including a decision refused as stale
                    # before any input. Only a new history entry is a new action:
                    # printing the last one each time read as the same input sent
                    # 45 times (03-results.md, corrections).
                    last = state["history"][-1] if len(state["history"]) > steps else None
                    steps = len(state["history"])
                    if last:
                        print(f"  {state['elapsed_ms']:>6}ms  {last['operation']:<10} "
                              f"{(last['action'] or '')[:44]!r}"
                              + (f" = {last['text']!r}" if last.get("text") else ""))
                    if state["status"] in {"done", "blocked"}:
                        claimed = state["status"] == "done"
                        stop = state["status"]
                        break
                    if steps >= max_steps:
                        stop = "out of steps"
                        print(f"  (stopped at the {max_steps}-action budget)")
                        break
                    if len(state["decisions"]) >= decisions:
                        stop = "out of decisions"
                        print(f"  (stopped at the {decisions}-decision budget)")
                        break
                    if _looping(state["history"]):
                        stop = "looping"
                        print(f"  (stopped: the same action {REPEAT_LIMIT} times running)")
                        break
                try:
                    title = agent.browser.evaluate("document.title")
                except Exception:
                    title = None
    finally:
        jev_agent.choose, jev_agent.field_text = original
    return claimed, title, time.time() - t0, steps, decided, refusals, stop

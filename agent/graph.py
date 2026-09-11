"""The same agent as loop.py, expressed as a LangGraph state machine.

loop.py stays exactly as it is. It is the reference version: a plain Python
while-loop you can read top to bottom. This module does the same work as a
graph, so the two can be put side by side to see what the framework buys.

What the graph adds that the loop cannot easily have:

  explicit state   the loop's local variables become a typed State that every
                   node reads and writes, so "what does the agent know" has one
                   answer instead of being spread across six locals
  checkpointing    state is saved after every node, so a run can be resumed,
                   replayed, or inspected a step at a time
  interrupts       approval stops meaning "block on input()". The graph pauses,
                   persists, and waits to be resumed with a decision, which can
                   come from a terminal, a web UI, or another process entirely
  a real diagram   routing is data rather than an if-chain, so it can be drawn

Beyond that, the graph tracks sub-goals, which the loop does not. Before acting
it splits the goal into ordered steps, each phrased as an outcome you can see on
screen ("results page 2 is showing"), and plans for one step at a time. A step
ends when the screen shows its outcome, checked either after an action the
planner flagged as finishing it, or when the planner reports it already done.
Without this the planner re-read the whole goal every turn and could not tell
which parts were behind it: it once reached page 2 of the results and kept
clicking Next.

The grounding, the risk gate and the change detection are reused unchanged
from loop.py, vision.py and primitives.py, as are the planner prompts.
"""
import operator
import time
from typing import Annotated, Optional, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from . import config, loop, primitives, vision


class State(TypedDict, total=False):
    goal: str
    dry: bool
    max_steps: int

    subgoals: list[str]         # the goal as ordered, checkable outcomes
    current: int                # index of the sub-goal being worked on
    challenged: Optional[int]   # a sub-goal whose "done" the screen did not confirm

    screen: Optional[str]       # the description; None means "go and look again"
    screen_fp: Optional[bytes]  # thumbnail of the frame it was written from
    verb: Optional[str]
    arg: Optional[str]
    completes: bool             # the planner says this action finishes the sub-goal

    history: Annotated[list[str], operator.add]
    recent: list[str]           # the last few actions taken, to catch repeats
    stuck: int                  # consecutive steps that changed nothing
    steps: int
    result: Optional[str]
    stopped: Optional[str]      # why the run ended early, when it did


def _remember(recent, action):
    return (list(recent) + [action])[-5:]


def _advance(state, how):
    """Mark the current sub-goal done and move to the next one.

    Repeat detection starts afresh, because the same action can be exactly right
    in two different steps — clicking a search box, say.
    """
    i, steps = state.get("current", 0), state["subgoals"]
    print(f"  [x] step {i + 1}/{len(steps)} done ({how}): {steps[i]}")
    return {"current": i + 1, "recent": [], "stuck": 0, "challenged": None,
            "history": [f"STEP {i + 1} DONE ({how}): {steps[i]}"]}


# --- nodes ---------------------------------------------------------------

def decompose(state: State) -> dict:
    """Split the goal into ordered sub-goals, unless the caller supplied them."""
    steps = state.get("subgoals") or loop.decompose(state["goal"])
    print("plan:")
    for i, step in enumerate(steps):
        print(f"  {i + 1}. {step}")
    return {"subgoals": steps, "current": state.get("current", 0)}


def perceive(state: State) -> dict:
    """Describe the screen, but only once it has actually moved on."""
    if state.get("screen"):
        return {}
    frame = primitives.screenshot()
    return {"screen": vision.describe(frame), "screen_fp": loop.fingerprint(frame)}


def plan(state: State) -> dict:
    """Choose the next action for the current sub-goal."""
    step = state.get("steps", 0)
    steps, current = state["subgoals"], state.get("current", 0)
    try:
        verb, arg, completes = loop.plan_step(state["goal"], steps, current,
                                              state["screen"], state.get("history", []))
    except ValueError as e:
        print(f"[{step}] {e}")
        return {"verb": None, "arg": None, "completes": False, "steps": step + 1,
                "history": ["your last reply was unparseable — "
                            "answer with exactly one action line"]}

    flag = "  (finishes this step)" if completes else ""
    print(f"[{step}] {verb}: {arg}   [step {current + 1}/{len(steps)}]{flag}")
    return {"verb": verb, "arg": arg, "completes": completes, "steps": step + 1}


def look(state: State) -> dict:
    """Ask a question about the screen the description was written from."""
    action = f"{state['verb']}: {state['arg']}"
    # The description is still current, so the screen has not moved: a fresh
    # local grab shows the same thing, and costs no network round trip.
    answer = vision.ask(primitives.screenshot(), state["arg"])
    print(f"  -> {answer}")
    return {"history": [f"looked: '{state['arg']}' -> {answer}"],
            "recent": _remember(state.get("recent", []), action),
            "stuck": 0}


def ask_human(state: State) -> dict:
    """Put a question to the person and wait for an answer.

    interrupt() suspends the graph and persists it. Nothing blocks on stdin, so
    the answer can arrive from anywhere able to resume the thread.
    """
    answer = interrupt({"kind": "question", "question": state["arg"]})
    return {"history": [f"asked '{state['arg']}', human said '{answer}'"],
            "screen": None}


def reject(state: State) -> dict:
    """Refuse an action that was already tried and led nowhere."""
    action = f"{state['verb']}: {state['arg']}"
    print("  (already tried — forcing a different approach)")
    return {"stuck": state.get("stuck", 0) + 1,
            "history": [f"FAILED: '{action}' was already tried and did not progress. "
                        f"Do NOT repeat it. Use a completely different method."]}


def throttle_look(state: State) -> dict:
    print("  (too many looks — take a real action)")
    return {"stuck": state.get("stuck", 0) + 1,
            "history": ["Too many look actions. Take a real action now, not another look."]}


def approve(state: State) -> dict:
    """Gate risky actions. Suspends the graph instead of blocking on input()."""
    verb, arg = state["verb"], state["arg"]
    if not loop.RISKY.search(f"{verb} {arg}"):
        return {}

    allowed = interrupt({"kind": "approval", "verb": verb, "arg": arg})
    if allowed:
        return {}
    return {"verb": None, "arg": None, "screen": None,
            "history": [f"human REFUSED: {verb}: {arg}"]}


def act(state: State) -> dict:
    """Carry the action out, judge whether it landed, and advance if it should."""
    verb, arg = state["verb"], state["arg"]
    action = f"{verb}: {arg}"
    update = {"recent": _remember(state.get("recent", []), action), "stuck": 0}

    if state.get("dry"):
        # Nothing on screen will change, so advancing on the planner's word is
        # the only way a dry run can walk through the whole plan.
        update["history"] = [action]
        return _maybe_advance(state, update, landed=True)

    before = primitives.screenshot()
    try:
        primitives.act(verb, arg, img=before)
    except TimeoutError as e:
        update["history"] = [f"wait failed: {e}"]
        return update
    except Exception as e:
        print(f"  !! {type(e).__name__}: {e}")
        update["history"] = [f"{action} — raised {type(e).__name__}: {e}"]
        return update

    time.sleep(config.STEP_PAUSE)
    after = primitives.screenshot()

    # The same two comparisons loop.py makes, answering two different questions:
    # did this action do anything, and is the description still true.
    moved_on = loop.differs(state.get("screen_fp"), loop.fingerprint(after))
    landed = True
    if verb == "click":
        landed = loop.changed(before, after)
        if landed:
            note = f"{action} — the screen changed, so this worked"
        else:
            print("  (screen did not change — click may have missed)")
            note = f"{action} — BUT the screen did not change, this may have failed"
    else:
        note = action

    update["history"] = [note]
    update["screen"] = None if moved_on else state["screen"]
    return _maybe_advance(state, update, landed, after)


def _maybe_advance(state, update, landed, frame=None):
    """Move on when the planner says this action finishes the step and the screen agrees.

    Cheapest check first. A click that changed nothing on screen cannot have
    finished anything, so it fails without asking the VLM. Otherwise the step
    is an outcome phrased to be visible, so look for it. Trusting the planner's
    flag on its own let an 8B model walk a whole plan on false claims in a live
    run: it flagged `clear` as filling "the search box contains 'hello world'",
    and flagged typing the word "enter" as submitting the search.

    A failed check here does not use up the step's one veto. That is kept for
    when the planner says `done`, so a mistaken verifier still has a way out.
    """
    if not (state.get("completes") and landed):
        return update

    i, steps = state.get("current", 0), state["subgoals"]
    how = "finished by this action"
    if not state.get("dry") and config.VERIFY_SUBGOALS:
        if not vision.is_true(frame or primitives.screenshot(), steps[i]):
            print(f"  (flagged as finishing the step, but the screen does not show it: {steps[i]})")
            update["history"] = update["history"] + [
                f"That did not finish step {i + 1}: the screen does not show "
                f"'{steps[i]}' yet."]
            return update
        how = "finished by this action, confirmed on screen"

    step = _advance(state, how)
    step["history"] = update["history"] + step["history"]
    return {**update, **step}


def check_subgoal(state: State) -> dict:
    """The planner says the current sub-goal is already done. Check before moving on.

    The screen gets one chance to disagree. If the planner then insists, its
    word is taken: the VLM can be wrong too, and a verifier that can veto
    forever would trade one kind of loop for another.
    """
    i, steps = state.get("current", 0), state["subgoals"]
    claim = steps[i]
    if state.get("dry") or not config.VERIFY_SUBGOALS:
        return _advance(state, "reported done")
    if state.get("challenged") == i:
        return _advance(state, "reported done twice")
    if vision.is_true(primitives.screenshot(), claim):
        return _advance(state, "confirmed on screen")

    print(f"  (not confirmed on screen: {claim})")
    return {"challenged": i, "stuck": state.get("stuck", 0) + 1,
            "history": [f"You said step {i + 1} is done, but the screen does not show "
                        f"it yet: '{claim}'. Work towards it, or answer done again "
                        f"only if you are certain it is already true."]}


def finish(state: State) -> dict:
    n = len(state.get("subgoals") or [])
    if state.get("verb") == "done" and state.get("arg"):
        summary = state["arg"]
    else:
        summary = f"all {n} step{'' if n == 1 else 's'} complete"
    print("FINISHED:", summary)
    return {"result": summary}


def blocked(state: State) -> dict:
    """Refuse outright and end the run: never solve a CAPTCHA.

    Not an interrupt asking for approval, because approving would be the same
    mistake. The person takes over from here.
    """
    print("  !! human-verification check on screen — the agent will not "
          "solve one; a person has to take over")
    return {"stopped": "captcha", "result": None,
            "history": [f"STOPPED: '{state['verb']}: {state['arg']}' "
                        f"would mean solving a CAPTCHA"]}


# --- routing -------------------------------------------------------------

def check_budget(state: State) -> str:
    """Should the run continue at all?

    Asked before planning rather than after, so the step cap counts actions
    taken rather than actions considered — which is what loop.py's
    `for n in range(max_steps)` means.
    """
    if state.get("stuck", 0) >= config.STUCK_LIMIT:
        return "give_up"
    if state.get("steps", 0) >= state.get("max_steps", 20):
        return "give_up"
    return "plan"


def route(state: State) -> str:
    """What happens after planning. This is loop.py's if-chain, as data."""
    verb, arg = state.get("verb"), state.get("arg")
    if verb is None:                        # the planner produced junk
        return "perceive"
    if verb == "done":
        return "check_subgoal"              # done with this step, not the whole task
    if verb == "ask":
        return "ask_human"
    if verb != "look" and loop.is_blocked(verb, arg, state.get("screen")):
        return "blocked"                    # looking at one is fine; acting is not
    if f"{verb}: {arg}" in state.get("recent", []):
        return "reject"
    if verb == "look":
        taken = sum(1 for a in state.get("recent", []) if a.startswith("look:"))
        return "throttle_look" if taken >= 2 else "look"
    return "approve"


def after_approve(state: State) -> str:
    """A refused action goes back to planning rather than being carried out."""
    return "perceive" if state.get("verb") is None else "act"


def after_progress(state: State) -> str:
    """Finished once every sub-goal is done; otherwise keep going."""
    if state.get("current", 0) >= len(state.get("subgoals") or []):
        return "finish"
    return "perceive"


def build(checkpointer=None):
    """Wire the graph and compile it into a runnable app."""
    g = StateGraph(State)
    for name, fn in [("decompose", decompose), ("perceive", perceive), ("plan", plan),
                     ("look", look), ("ask_human", ask_human), ("reject", reject),
                     ("throttle_look", throttle_look), ("approve", approve),
                     ("act", act), ("check_subgoal", check_subgoal),
                     ("finish", finish), ("blocked", blocked)]:
        g.add_node(name, fn)

    g.add_edge(START, "decompose")
    g.add_edge("decompose", "perceive")
    g.add_conditional_edges("perceive", check_budget, {"plan": "plan", "give_up": END})
    g.add_conditional_edges("plan", route, {
        "perceive": "perceive", "check_subgoal": "check_subgoal",
        "ask_human": "ask_human", "reject": "reject", "look": "look",
        "throttle_look": "throttle_look", "approve": "approve", "blocked": "blocked",
    })
    g.add_conditional_edges("approve", after_approve,
                            {"perceive": "perceive", "act": "act"})
    for node in ("act", "check_subgoal"):
        g.add_conditional_edges(node, after_progress,
                                {"finish": "finish", "perceive": "perceive"})
    for node in ("look", "ask_human", "reject", "throttle_look"):
        g.add_edge(node, "perceive")
    g.add_edge("finish", END)
    g.add_edge("blocked", END)

    return g.compile(checkpointer=checkpointer or MemorySaver())


def run(goal, max_steps=20, dry=False, thread_id=None, app=None, subgoals=None):
    """Terminal front end for the graph. Mirrors loop.run so the two can swap.

    Pass `subgoals` to supply the plan yourself and skip decomposition.
    Answering interrupts from stdin is the only part here that assumes a
    terminal. A web UI would replace this function and nothing else.
    """
    app = app or build()
    cfg = {"configurable": {"thread_id": thread_id or f"run-{int(time.time())}"},
           # Every step is several nodes, so the graph's own recursion guard has
           # to sit well above max_steps or it trips before the step cap does.
           "recursion_limit": max_steps * 8 + 20}

    payload = {"goal": goal, "dry": dry, "max_steps": max_steps,
               "subgoals": list(subgoals or []), "current": 0, "challenged": None,
               "completes": False, "history": [], "recent": [], "stuck": 0,
               "steps": 0, "screen": None, "screen_fp": None, "result": None}

    while True:
        state = app.invoke(payload, cfg)
        pending = state.get("__interrupt__")
        if not pending:
            break

        request = pending[0].value
        if request.get("kind") == "approval":
            print(f"\n  !! RISKY: {request['verb']}: {request['arg']}")
            answer = input("  allow? [y/N] > ").strip().lower() == "y"
        else:
            answer = input(f"  agent asks: {request['question']}\n  > ")
        payload = Command(resume=answer)

    result = state.get("result")
    if not result and not state.get("stopped"):
        steps, i = state.get("subgoals") or [], state.get("current", 0)
        where = f" at step {i + 1}/{len(steps)} ({steps[i]})" if i < len(steps) else ""
        if state.get("stuck", 0) >= config.STUCK_LIMIT:
            print(f"giving up{where}: {state['stuck']} steps in a row made no progress")
        else:
            print(f"hit step cap{where}")
    return result

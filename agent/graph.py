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

Everything underneath is reused unchanged: the planner prompt, the grounding,
the risk gate and the change detection still live in loop.py, vision.py and
primitives.py. Only the wiring is new.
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

    screen: Optional[str]       # the description; None means "go and look again"
    screen_fp: Optional[bytes]  # thumbnail of the frame it was written from
    verb: Optional[str]
    arg: Optional[str]

    history: Annotated[list[str], operator.add]
    recent: list[str]           # the last few actions taken, to catch repeats
    stuck: int                  # consecutive steps that changed nothing
    steps: int
    result: Optional[str]
    stopped: Optional[str]      # why the run ended early, when it did


def _remember(recent, action):
    return (list(recent) + [action])[-5:]


# --- nodes ---------------------------------------------------------------

def perceive(state: State) -> dict:
    """Describe the screen, but only once it has actually moved on."""
    if state.get("screen"):
        return {}
    frame = primitives.screenshot()
    return {"screen": vision.describe(frame), "screen_fp": loop.fingerprint(frame)}


def plan(state: State) -> dict:
    """Choose the next action."""
    step = state.get("steps", 0)
    try:
        verb, arg = loop.plan(state["goal"], state["screen"], state.get("history", []))
    except ValueError as e:
        print(f"[{step}] {e}")
        return {"verb": None, "arg": None, "steps": step + 1,
                "history": ["your last reply was unparseable — "
                            "answer with exactly one action line"]}

    print(f"[{step}] {verb}: {arg}")
    return {"verb": verb, "arg": arg, "steps": step + 1}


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
    """Carry the action out, then judge whether it landed."""
    verb, arg = state["verb"], state["arg"]
    action = f"{verb}: {arg}"
    recent = _remember(state.get("recent", []), action)

    if state.get("dry"):
        return {"history": [action], "recent": recent, "stuck": 0}

    before = primitives.screenshot()
    try:
        primitives.act(verb, arg, img=before)
    except TimeoutError as e:
        return {"history": [f"wait failed: {e}"], "recent": recent, "stuck": 0}
    except Exception as e:
        print(f"  !! {type(e).__name__}: {e}")
        return {"history": [f"{action} — raised {type(e).__name__}: {e}"],
                "recent": recent, "stuck": 0}

    time.sleep(config.STEP_PAUSE)
    after = primitives.screenshot()

    # The same two comparisons loop.py makes, answering two different questions:
    # did this action do anything, and is the description still true.
    moved_on = loop.differs(state.get("screen_fp"), loop.fingerprint(after))
    if verb == "click":
        if loop.changed(before, after):
            note = f"{action} — the screen changed, so this worked"
        else:
            print("  (screen did not change — click may have missed)")
            note = f"{action} — BUT the screen did not change, this may have failed"
    else:
        note = action

    return {"history": [note], "recent": recent, "stuck": 0,
            "screen": None if moved_on else state["screen"]}


def finish(state: State) -> dict:
    print("FINISHED:", state["arg"])
    return {"result": state["arg"] or "done"}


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
        return "finish"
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


def build(checkpointer=None):
    """Wire the graph and compile it into a runnable app."""
    g = StateGraph(State)
    for name, fn in [("perceive", perceive), ("plan", plan), ("look", look),
                     ("ask_human", ask_human), ("reject", reject),
                     ("throttle_look", throttle_look), ("approve", approve),
                     ("act", act), ("finish", finish), ("blocked", blocked)]:
        g.add_node(name, fn)

    g.add_edge(START, "perceive")
    g.add_conditional_edges("perceive", check_budget, {"plan": "plan", "give_up": END})
    g.add_conditional_edges("plan", route, {
        "perceive": "perceive", "finish": "finish", "ask_human": "ask_human",
        "reject": "reject", "look": "look", "throttle_look": "throttle_look",
        "approve": "approve", "blocked": "blocked",
    })
    g.add_conditional_edges("approve", after_approve,
                            {"perceive": "perceive", "act": "act"})
    for node in ("look", "ask_human", "reject", "throttle_look", "act"):
        g.add_edge(node, "perceive")
    g.add_edge("finish", END)
    g.add_edge("blocked", END)

    return g.compile(checkpointer=checkpointer or MemorySaver())


def run(goal, max_steps=20, dry=False, thread_id=None, app=None):
    """Terminal front end for the graph. Mirrors loop.run so the two can swap.

    Answering interrupts from stdin is the only part here that assumes a
    terminal. A web UI would replace this function and nothing else.
    """
    app = app or build()
    cfg = {"configurable": {"thread_id": thread_id or f"run-{int(time.time())}"},
           # Every step is several nodes, so the graph's own recursion guard has
           # to sit well above max_steps or it trips before the step cap does.
           "recursion_limit": max_steps * 8 + 20}

    payload = {"goal": goal, "dry": dry, "max_steps": max_steps,
               "history": [], "recent": [], "stuck": 0, "steps": 0,
               "screen": None, "screen_fp": None, "result": None}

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
        if state.get("stuck", 0) >= config.STUCK_LIMIT:
            print(f"giving up: {state['stuck']} steps in a row made no progress")
        else:
            print("hit step cap without finishing")
    return result

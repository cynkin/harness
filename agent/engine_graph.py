"""cuse's agent: the engine (agent/engine.py) as a LangGraph state machine.

graph.py plans in words with a local model and has a vision model find each
word on screen, describe the screen and check every step: about 30 model calls
and a minute a task. Here the controls are read, not seen — over CDP in cuse's
Chrome, through UI Automation in any app — and Jev chooses among them in one
request of about 300 ms. The vision model reads only what neither can (a gap in
the tree, agent/native/window.py) and the local model writes only a value the
goal does not state (engine.Run.value_for).

    attach ──> decide ──act──> gate ──> act ──┐
                 ▲ │                          │
                 │ ├──again───────────────────┤
                 │ ├──open_app──> open_app ───┤
                 │ ├──handover──> hand_over ──┘ (or finish)
                 │ └──stop──────> finish ──> END
                 └──────────────────────────────┘

What LangGraph is for here is what it was for in graph.py: a person's yes, a
handover and a question are interrupts, so the run pauses and persists instead
of blocking on input(), and anything can answer it — this terminal, the bench,
a web page. The engine's own objects (a CDP connection, UI Automation elements,
what was read and refused) live in the run's config beside the thread id, not in
the state: a checkpoint cannot hold a live connection. The state holds what the
graph routes on.
"""
import time
from typing import Optional, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from . import config, engine, loop, surface, timing


class State(TypedDict, total=False):
    goal: str
    move: str                   # what decide chose: act, again, open_app, handover, stop
    why: Optional[str]          # why the run ended, once it has
    claimed: bool               # the engine's claim, checked against the page before it is made
    working_in: list[str]       # every surface the run has worked in, in order


def _run(cfg):
    return cfg["configurable"]["run"]


# ------------------------------------------------------------------- nodes

def attach(state, config):
    """Work in what is in front of the person, unless the caller gave a surface."""
    run = _run(config)
    if run.page is None:
        page, what = surface.front()
        if page is None:
            return {"move": "stop", "why": what, "claimed": False}
        run.page = page
    else:
        what = f"the {type(run.page).__name__.lower()} given"
    print(f"working in {what}")
    # Apps the goal names, less one already in front: the goal goes on in them.
    title = (run.page.observe()["title"] or "").lower()
    run.apps = {name: app for name, app in surface.apps_named(state["goal"]).items()
                if name.lower() not in title}
    if run.apps:
        print(f"apps the goal names: {', '.join(run.apps)}")
    return {"working_in": [what]}


def decide(state, config):
    run = _run(config)
    if run.steps >= run.max_steps or run.decisions >= run.max_decisions:
        run.pending = (False, run.out_of())
        return {"move": "stop"}
    kind, value = run.next_move()
    run.pending = value
    return {"move": kind}


def gate(state, config):
    """A person's yes for a click that needs one. Resumed with True or False."""
    run = _run(config)
    decision = run.pending
    if decision["needs_yes"]:
        allowed = interrupt({"kind": "approval", "reason": decision["needs_yes"],
                             "verb": "click", "arg": decision["label"]})
        if not allowed:
            run.refuse(decision)
            return {"move": "again"}
    return {"move": "act"}


def act(state, config):
    run = _run(config)
    run.perform(run.pending)
    return {"move": "again"}


def hand_over(state, config):
    """The person does what the agent never does — a bot check — and hands back."""
    run = _run(config)
    done = interrupt({"kind": "handover", "why": run.pending})
    if run.handed_back(done):
        return {"move": "again"}
    run.pending = (False, "bot check")
    return {"move": "stop"}


def open_app(state, config):
    """Start an app the goal names and go on in it."""
    run = _run(config)
    name = run.pending
    app_id = run.apps.pop(name)
    reason = loop.needs_approval("launch", name, state["goal"])
    if reason and not interrupt({"kind": "approval", "reason": reason, "verb": "launch", "arg": name}):
        run.record("OPEN_APP", name, result="refused: the person did not allow it", step=False)
        return {"move": "again"}
    window = surface.open_app(app_id)
    if window is None:
        run.record("OPEN_APP", name, result="not done: no window of it appeared", step=False)
        return {"move": "again"}
    run.page = window
    run.record("OPEN_APP", name, result=f"opened {name}; working in it now", done=True)
    return {"move": "again", "working_in": state.get("working_in", []) + [name]}


def finish(state, config):
    run = _run(config)
    if state.get("why"):
        return {}
    claimed, why = run.pending
    return {"claimed": claimed, "why": why}


def route(state):
    return {"act": "gate", "again": "decide", "open_app": "open_app",
            "handover": "hand_over", "stop": "finish"}[state["move"]]


def build(checkpointer=None):
    g = StateGraph(State)
    for name, fn in [("attach", attach), ("decide", decide), ("gate", gate), ("act", act),
                     ("hand_over", hand_over), ("open_app", open_app), ("finish", finish)]:
        g.add_node(name, fn)
    g.add_edge(START, "attach")
    g.add_conditional_edges("attach", lambda s: "finish" if s.get("move") == "stop" else "decide",
                            {"decide": "decide", "finish": "finish"})
    g.add_conditional_edges("decide", route, {"gate": "gate", "decide": "decide",
                                              "open_app": "open_app", "hand_over": "hand_over",
                                              "finish": "finish"})
    g.add_conditional_edges("gate", lambda s: "act" if s["move"] == "act" else "decide",
                            {"act": "act", "decide": "decide"})
    for node in ("act", "open_app"):
        g.add_edge(node, "decide")
    g.add_conditional_edges("hand_over", lambda s: "finish" if s["move"] == "stop" else "decide",
                            {"decide": "decide", "finish": "finish"})
    g.add_edge("finish", END)
    return g.compile(checkpointer=checkpointer or MemorySaver())


# ------------------------------------------------------- the terminal front end

def _approve(request):
    """A person's yes at the terminal. Replaceable, like graph._choose."""
    print(f"\n  !! {request.get('reason', 'RISKY')}: {request['verb']}: {request['arg']}")
    if config.UNATTENDED:
        print("  (refused: this needs a person's yes and nobody is here to give it)")
        return False
    return input("  allow? [y/N] > ").strip().lower() == "y"


def _handover(request):
    """Give the person the screen until they hand back. True if they did.

    Replaceable: the bench stands in for the person here.
    """
    print(f"\n  !! handing over: {request['why']}")
    if config.UNATTENDED:
        print("  (nobody is here to take over)")
        return False
    input("  press Enter when you have handed back > ")
    return True


def run(goal, max_steps=20, page=None, app=None, thread_id=None, log=print):
    """Work `goal` in what is in front (or `page`). Returns (claimed, why, engine.Run).

    Answering interrupts is the only part that assumes a terminal: a web UI
    would replace this function and nothing else.
    """
    timing.reset()
    started = time.time()
    app = app or build()
    work = engine.Run(page, goal, max_steps=max_steps, log=log)
    cfg = {"configurable": {"thread_id": thread_id or f"run-{int(time.time())}", "run": work},
           "recursion_limit": max_steps * 6 + 40}
    payload = {"goal": goal}
    while True:
        state = app.invoke(payload, cfg)
        pending = state.get("__interrupt__")
        if not pending:
            break
        request = pending[0].value
        with timing.waiting():
            answer = _handover(request) if request["kind"] == "handover" else _approve(request)
        payload = Command(resume=answer)
    claimed, why = bool(state.get("claimed")), state.get("why") or "stopped"
    print(f"{'DONE' if claimed else 'NOT DONE'}: {why}"
          f"  ({work.decisions} decisions, {work.steps} steps, "
          f"in {', '.join(state.get('working_in') or ['nothing'])})")
    print(timing.report(total=time.time() - started))
    return claimed, why, work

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
                 │ ├──ask───────> ask ────────┤ (or gate, or finish)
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

import json

from agent import config as settings  # nodes take LangGraph's `config`
from agent import notify, panel, policy, primitives, surface, timing, usage
from . import advisor, engine, memory, passwords, reader


class State(TypedDict, total=False):
    goal: str
    move: str                   # what decide chose: act, again, open_app, handover, stop
    why: Optional[str]          # why the run ended, once it has
    claimed: bool               # the engine's claim, checked against the page before it is made
    working_in: list[str]       # every surface the run has worked in, in order
    unmet: list[str]            # parts of the goal nothing showed done, when not claimed
    answer: Optional[str]       # what the goal asked to know, read off the pages (advisor.answer)
    data: Optional[list]        # the rows it asked for, or the caller's shape (advisor.extract)


def _run(cfg):
    return cfg["configurable"]["run"]


# ------------------------------------------------------------------- nodes

def attach(state, config):
    """Work in what is in front of the person, unless the caller gave a surface."""
    run = _run(config)
    if run.page is None and (opened := _open_named_site(state["goal"], run)):
        run.page, what = opened
    elif run.page is None:
        page, what = surface.front()
        if page is None:
            return {"move": "stop", "why": what, "claimed": False}
        run.page = page
    else:
        what = f"the {type(run.page).__name__.lower()} given"
    if (kept := surface.local_only(run.page)):
        return {"move": "stop", "claimed": False,
                "why": f"{kept} is on the local-only list: its windows are never sent to TypeSafe"}
    print(f"working in {what}")
    if settings.MEMORY and (site := run.page.site()):
        run.lessons = memory.recall(site)
        for lesson in run.lessons:
            print(f"  memory: {lesson}")
    # Apps the goal names or mentions: the goal goes on in them. Kept whole, and
    # the one the run is working in at the time is the one left out of the
    # offer (Run.apps_elsewhere) — a run that started in Notepad had Notepad
    # dropped for good, moved to Edge, and had nowhere to paste the answer.
    run.apps = {**surface.apps_named(state["goal"]), **surface.apps_mentioned(state["goal"]),
                **surface.paths_named(state["goal"])}
    # A browser the Start menu list missed is still started by its program.
    for name, program in surface.browsers_named(state["goal"]).items():
        if not any(surface.browser_exe(n) == program for n in run.apps):
            run.apps[name] = program
    if run.apps:
        print(f"apps the goal names: {', '.join(run.apps)}")
    return {"working_in": [what]}


OPEN_NAMED_SITES = True        # off in the tests (conftest): nothing is opened from them


def _open_named_site(goal, run):
    """(the page, what it is) when the goal names a website and no browser is in
    front: the site opened in Edge first, in code. None to work in what is in front.

    A live run (28 Sept) was started with the Claude app in front for "open
    bing.com and search for weather in Bengaluru", and spent its 20 steps there.
    A browser the goal names is left to the engine (it opens that one); opening
    an app that [approval] asks about is left to it too, so the person is asked."""
    site = next_site(goal, [])
    if not OPEN_NAMED_SITES or getattr(run, "dry", False) or surface.browsers_named(goal) or surface.front_is_browser():
        return None
    if not site:
        # A goal done on the web that names no site ("find any image of Iron
        # Man and download it"): a search engine, the query left to Jev. Live,
        # 29 Sept, it began on the desktop and clicked Chrome's icon three times.
        from .planner import sort_goal
        if surface.apps_named(goal) or not sort_goal(goal).get("web"):
            return None
        site = "google.com"
    if policy.launch(False) != "allow" or not (program := surface.browser_exe("edge")):
        return None
    page = surface.open_app(program, name="Edge", url=f"https://{site}")
    if page is None:
        return None
    run.sites_opened.append(site)
    run.apps_opened.add("Edge")
    print(f"  opened {site} in Edge (the goal {'names it' if site in goal.lower() else 'is done on the web'}; "
          f"no browser was in front)")
    return page, f"Edge at {site}, opened for the goal"


def decide(state, config):
    run = _run(config)
    if run.steps >= run.max_steps or run.decisions >= run.max_decisions:
        run.pending = (False, run.out_of())
        return {"move": "stop"}
    # cua's budget callback: a run stops cleanly once its time is spent, rather
    # than going on for as long as its steps last.
    if settings.RUN_SECONDS and run.ms() / 1000 > settings.RUN_SECONDS:
        run.pending = (False, f"the run's time ({settings.RUN_SECONDS} s) is spent")
        return {"move": "stop"}
    if (budget := policy.POLICY["limits"].get("tokens")) and usage.spent() > budget:
        run.pending = (False, f"the run's tokens ({budget}) are spent")
        return {"move": "stop"}
    if (budget := policy.POLICY["limits"].get("dollars")) and usage.totals()["cost"] > budget:
        run.pending = (False, f"the run's money (${budget}) is spent")
        return {"move": "stop"}
    if panel.stopped():
        run.pending = (False, "stopped from the cuse panel")
        return {"move": "stop"}
    panel.now("DECIDING", "Choosing the next move")
    kind, value = run.next_move()
    run.pending = value
    return {"move": kind}


def ask(state, config):
    """A question for the person: which control, a value, a consent box, what next."""
    run = _run(config)
    reply = interrupt(run.pending)
    kind, value = run.answer(reply)
    run.pending = value
    return {"move": kind}


def gate(state, config):
    """A person's yes for a click that needs one. Resumed with True or False."""
    run = _run(config)
    decision = run.pending
    if decision["needs_yes"]:
        allowed = interrupt({"kind": "approval", "reason": decision["needs_yes"],
                             "verb": "run" if decision["op"] == "TYPE_TEXT" else "click",
                             "arg": decision["text"] if decision["op"] == "TYPE_TEXT" else decision["label"]})
        run.answered()
        if not allowed:
            run.refuse(decision)
            return {"move": "again"}
    return {"move": "act"}


def act(state, config):
    run = _run(config)
    try:
        run.perform(run.pending)
    except primitives.ScreenLocked:
        # It locked between the look and the input: nothing was sent. The next
        # look finds the lock and waits for the person (_wait_for_unlock).
        run.record("LOCKED", result="the screen locked: nothing was sent", step=False)
    return {"move": "again"}


def hand_over(state, config):
    """The person does what the agent never does — a bot check — and hands back."""
    run = _run(config)
    done = interrupt({"kind": "handover", "why": run.pending})
    if run.handed_back(done):
        return {"move": "again"}
    locked = run.pending in (engine.LOCKED_WHY, engine.ADMIN_PROMPT_WHY)
    run.pending = (False, "the screen stayed locked: cuse never signs in" if locked
                   else "needed a person, and nobody took over")
    return {"move": "stop"}


def open_app(state, config):
    """Start an app the goal names and go on in it."""
    run = _run(config)
    name = run.pending
    # Only an app on the list is asked about (config.ASK_BEFORE_OPENING): Notepad
    # for "into a new Notepad file" opens unasked. A yes holds for the run: going
    # back to Edge for Gmail after Notepad is the same app the person allowed.
    if name not in run.apps_opened and surface.launch_blocked(name):
        run.record("OPEN_APP", name, result="refused: [approval] in policy.toml blocks opening it",
                   step=False)
        return {"move": "again"}
    reason = None if name in run.apps_opened else surface.ask_before_opening(name)
    # Nothing is changed before the question: resumed, LangGraph runs this node
    # again from the top.
    # A browser is not risky to open (it opens at the goal's address or a blank
    # page): its question is taken as yes when unanswered (config.BROWSER_YES_SECONDS).
    request = {"kind": "approval", "reason": reason, "verb": "launch", "arg": name}
    if surface.browser_exe(name):
        request["yes_after"] = settings.BROWSER_YES_SECONDS
    allowed = not reason or interrupt(request)
    # Kept on the list: a goal can come back to an app ("... save it in Notepad,
    # then send it from gmail.com on Edge"). Run.apps_elsewhere leaves out the
    # one the run is in.
    app_id = run.apps[name]
    run.answered()
    if not allowed:
        run.record("OPEN_APP", name, result="refused: the person did not allow it", step=False)
        return {"move": "again"}
    # A browser opens at the address the goal names next, never at its own home page.
    site = next_site(state["goal"], run.sites_opened) if surface.browser_exe(name) else None
    url = f"https://{site}" if site else None
    # An app this run opened and that is still open is gone back to, not
    # started again: a second Notepad for the second half of the goal.
    if not url and (window := run.window_named(name)):
        run.switch_window(window)
        return {"move": "again"}
    # An app built on Chromium, not open yet, can be read as a web page if it
    # starts with a debugging port: only with the person's own yes, every time
    # (surface.CDP_REASON). Otherwise it opens as always, read through UIA.
    exe = surface.chromium_exe(name) if not url else None
    cdp = bool(exe) and not surface.running(exe) and bool(interrupt(
        {"kind": "approval", "reason": surface.CDP_REASON, "verb": "launch", "arg": name}))
    window = surface.open_app(app_id, name=name, url=url, cdp=cdp)
    if window is None:
        run.record("OPEN_APP", name, result="not done: no window of it appeared", step=False)
        return {"move": "again"}
    if surface.local_only(window):
        run.pending = (False, f"{name} is on the local-only list: its windows are never sent to TypeSafe")
        return {"move": "stop"}
    run.enter_window(name, window)
    run.apps_opened.add(name)
    if site:
        run.sites_opened.append(site)
    where = f" at {url}" if url else " as a web page, over its debugging port" \
        if cdp and hasattr(window, "navigate") else ""
    run.record("OPEN_APP", name, result=f"opened {name}{where}; working in it now", done=True)
    return {"move": "again", "working_in": state.get("working_in", []) + [name]}


def next_site(goal, opened):
    """The first website the goal names that this run has not opened yet, else None.

    "open chatgpt.com on edge ... then go to gmail.com on edge": the first time
    Edge opens it is ChatGPT, the second time Gmail. It used to be ChatGPT both times.
    """
    return next((s for s in engine.loop.SITE_IN_GOAL.findall(goal) if s.lower() not in
                 {o.lower() for o in opened}), None)


def finish(state, config):
    """What is left, what to remember, and the record of the run."""
    run = _run(config)
    if state.get("why"):
        return {}
    claimed, why = run.pending
    # An app kept in front for a menu it had open gives the person's window back
    # (docs/designs/background-input.md).
    if callable(give_back := getattr(run.page, "give_front_back", None)):
        give_back()
    unmet = [] if claimed else run.unmet()
    # "Find the number of stars": reaching the page is not the end; saying it is.
    # Whether the goal asks it, or for a list, Jev said once for the goal.
    try:
        traits = engine.goal_traits(state["goal"])
    except engine.decide.DecisionError:
        traits = {"asks_to_know": False, "wants_rows": False}
    run.found = advisor.answer(state["goal"], list(reversed(run.read)), asks=traits["asks_to_know"])
    # A list the goal asks for, or the shape the caller gave, as rows.
    if run.data is None:
        run.data = advisor.extract(state["goal"], list(reversed(run.read)),
                                   shape=config["configurable"].get("shape"), rows=traits["wants_rows"])
    run.outcome = outcome(claimed, why, run)
    if claimed and config["configurable"].get("learn") and run.page is not None \
            and (site := run.page.site()):
        kept = memory.learn(site, [l for l in run.lessons_learned() if memory.usable(l)],
                            state["goal"])
        if kept:
            print(f"memory: kept {len(kept)} lesson(s) for {site}")
    path = config["configurable"].get("trace")
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "run", "goal": state["goal"], "claimed": claimed,
                                "why": why, "unmet": unmet, "answer": run.found, "data": run.data,
                                "outcome": run.outcome}) + "\n")
            for entry in run.trace:
                f.write(json.dumps(entry, default=str) + "\n")
    return {"claimed": claimed, "why": why, "unmet": unmet, "answer": run.found, "data": run.data}


def outcome(claimed, why, run):
    """What the run came to, in cua's jev-use words, checked where cuse can check.

    verified          claimed, and a postcondition cuse checked holds: the file it
                      wrote is there with its text, or the answer it gives is
                      read off the pages (advisor.answer checks every number)
    refuted           claimed, and a postcondition it can check does not hold
    unknown           claimed, and nothing cuse can check: the page's word
    abstained         stopped on purpose: blocked, going round, unsure, a person needed
    budget_exhausted  out of steps or time
    """
    if not claimed:
        return "budget_exhausted" if why.startswith(("out of", "the run's time")) else "abstained"
    if run.written is not None:
        try:
            return "verified" if run.written.read_text(encoding="utf-8").strip() else "refuted"
        except OSError:
            return "refuted"
    if run.found:
        return "verified"
    return "unknown"


def route(state):
    return {"act": "gate", "again": "decide", "ask": "ask", "open_app": "open_app",
            "handover": "hand_over", "stop": "finish"}[state["move"]]


def build(checkpointer=None):
    g = StateGraph(State)
    for name, fn in [("attach", attach), ("decide", decide), ("ask", ask), ("gate", gate),
                     ("act", act), ("hand_over", hand_over), ("open_app", open_app),
                     ("finish", finish)]:
        g.add_node(name, fn)
    g.add_edge(START, "attach")
    g.add_conditional_edges("attach", lambda s: "finish" if s.get("move") == "stop" else "decide",
                            {"decide": "decide", "finish": "finish"})
    moves = {"gate": "gate", "decide": "decide", "ask": "ask", "open_app": "open_app",
             "hand_over": "hand_over", "finish": "finish"}
    # An answer can lead anywhere a decision can: to the input, another
    # question ("Type it myself" asks for the text), or the end.
    g.add_conditional_edges("decide", route, moves)
    g.add_conditional_edges("ask", route, moves)
    g.add_conditional_edges("gate", lambda s: "act" if s["move"] == "act" else "decide",
                            {"act": "act", "decide": "decide"})
    for node in ("act", "open_app"):
        g.add_edge(node, "decide")
    g.add_conditional_edges("hand_over", lambda s: "finish" if s["move"] == "stop" else "decide",
                            {"decide": "decide", "finish": "finish"})
    g.add_edge("finish", END)
    return g.compile(checkpointer=checkpointer or MemorySaver())


# ------------------------------------------------------- the terminal front end

def read_off(work, found, text, source, shape=None, started=None):
    """run()'s result for a goal reader.read answered: claimed, with the
    answer checked against the page it was read from, and nothing opened."""
    work.read, work.found, work.outcome = [text], found, "verified"
    work.data = advisor.extract(work.goal, [text], shape=shape)
    why = f"read off the page by {source}, without opening it"
    print(f"DONE: {why}")
    print(f"ANSWER: {found}")
    panel.answer(found)
    for row in work.data or ():
        print(f"  ROW: {json.dumps(row, ensure_ascii=False)}")
    if started is not None:
        print(timing.report(total=time.time() - started))
        print("\n".join(usage.cost_lines()))
    return True, why, work


def _notify():
    """Play a sound and put the terminal in front: the person is watching the app
    it is working in, where a question in this window goes unseen."""
    if settings.UNATTENDED:
        return
    notify.sound()
    window = engine.primitives.terminal_window()
    if window:
        engine.primitives.bring_back(window)


def _in_panel(request, timeout=None):
    """The person's answer in the cuse panel, or panel.NOBODY when there is no
    panel (then the terminal asks). The terminal says where it was answered."""
    got = panel.put(request, timeout=timeout)
    if got is not panel.NOBODY and got is not panel.TIMED_OUT:
        shown = "(typed)" if request["kind"] == "secret" else repr(got)
        print(f"  (answered in the cuse panel: {shown})")
    return got


def _approve(request):
    """A person's yes: in the cuse panel, else at the terminal. Replaceable, like graph._choose."""
    print(f"\n  !! {request.get('reason', 'RISKY')}: {request['verb']}: {request['arg']}")
    if panel.remembers(request):
        print(f"  (allowed: you said not to ask again about {panel.category(request)} this run)")
        return True
    seconds = request.get("yes_after")
    if not settings.UNATTENDED and (got := _in_panel(request, timeout=seconds)) is not panel.NOBODY:
        if got is panel.TIMED_OUT:
            print("  (allowed: no answer)")
            return True
        return bool(got)
    _notify()
    if seconds is not None:
        if settings.UNATTENDED:
            print("  (allowed: not risky, and nobody is here to say no)")
            return True
        said = _typed_within(f"  allow? [Y/n] (yes in {seconds} s) > ", seconds)
        if said is None:
            print("\n  (allowed: no answer)")
            return True
        return said.strip().lower() not in ("n", "no")
    if settings.UNATTENDED:
        print("  (refused: this needs a person's yes and nobody is here to give it)")
        return False
    return (_input("  allow? [y/N] > ") or "").strip().lower() == "y"


def _input(prompt):
    """A line typed at the terminal, or None when there is no terminal to type
    at (stdin closed: a run started by a script); the question's default then."""
    try:
        return input(prompt)
    except EOFError:
        print("(no terminal to answer at)")
        return None


def _typed_within(prompt, seconds):
    """A line typed at the terminal within `seconds`, or None when none was."""
    import msvcrt
    print(prompt, end="", flush=True)
    end, typed = time.time() + seconds, ""
    while time.time() < end:
        while msvcrt.kbhit():
            ch = msvcrt.getwche()
            if ch in "\r\n":
                print()
                return typed
            typed = typed[:-1] if ch == "\b" else typed + ch
        time.sleep(0.05)
    return typed or None


def _choose(request):
    """A numbered choice at the terminal. Replaceable: the bench answers here.

    Nobody there: the question's default, which never ticks, types or picks
    anything the person did not give.
    """
    if settings.UNATTENDED and not settings.STAND_IN:
        return request.get("default")
    if request.get("category") and panel.remembers(request):
        print(f"  (yes: you said not to ask again about {request['category']} this run)")
        return request["options"][0]
    seconds = _safe_seconds(request)
    if (got := _in_panel(request, timeout=seconds)) is not panel.NOBODY:
        return _defaulted(request) if got is panel.TIMED_OUT else got
    _notify()
    print(f"\n  ?? {request['question']}")
    if request.get("note"):
        print(f"     {request['note']}")
    for n, option in enumerate(request["options"], 1):
        print(f"     {n}. {option}")
    while True:
        picked = (_typed_within(f"  (\"{request.get('default')}\" in {seconds} s) > ", seconds)
                  if seconds else _input("  > "))
        if picked is None:
            return _defaulted(request) if seconds else request.get("default")
        picked = picked.strip()
        if picked.isdigit() and 1 <= int(picked) <= len(request["options"]):
            return request["options"][int(picked) - 1]
        print(f"  (type a number from 1 to {len(request['options'])})")


def _answer(request):
    """A typed answer at the terminal. Nobody there: the default, usually nothing."""
    if settings.UNATTENDED and not settings.STAND_IN:
        return request.get("default", "")
    seconds = _safe_seconds(request)
    if (got := _in_panel(request, timeout=seconds)) is not panel.NOBODY:
        if got is panel.TIMED_OUT:
            return _defaulted(request)
        return got if got else request.get("default", "")
    _notify()
    if seconds:
        typed = _typed_within(f"\n  ?? {request['question']}\n  (\"{request.get('default')}\" "
                              f"in {seconds} s) > ", seconds)
        return _defaulted(request) if typed is None else typed
    typed = _input(f"\n  ?? {request['question']}\n  > ")
    return request.get("default", "") if typed is None else typed


def _safe_seconds(request):
    """How long a question waits before taking its default: only one its asker
    marked `safe_default` (nothing typed, ticked or sent that the person did not
    give). Every other question waits for the person."""
    return settings.SAFE_DEFAULT_SECONDS if request.get("safe_default") else None


def _defaulted(request):
    print(f"  (no answer in {settings.SAFE_DEFAULT_SECONDS} s: taking \"{request.get('default')}\", "
          f"which is safe)")
    return request.get("default")


def _wait_for_unlock(poll=2.0):
    """The screen is locked (or Windows' secure screen is up): cuse never signs
    in, types a password or answers that screen. It says so, lets the person
    know, and waits; once they have unlocked, the run carries on by itself, no
    Enter needed. True then; False when it stayed locked LOCK_WAIT_SECONDS, or
    the panel's Stop was pressed. Unattended too: unlocking is the person's
    own, whenever they are back (8 Oct)."""
    seconds = settings.LOCK_WAIT_SECONDS
    print(f"  .. waiting for you to unlock the screen (up to {seconds // 60} min); "
          f"cuse never signs in. The run carries on by itself once you have.")
    panel.now("WAITING", "for you to unlock the screen", "cuse never signs in")
    _notify()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if panel.stopped():
            return False
        if not primitives.screen_locked():
            time.sleep(poll)                    # the desktop back, before the next read
            print("  .. unlocked: carrying on")
            return True
        time.sleep(poll)
    return False


def _handover(request):
    """Give the person the screen until they hand back. True if they did.

    Replaceable: the bench stands in for the person here.
    """
    print(f"\n  !! handing over: {request['why']}")
    if request["why"] in (engine.LOCKED_WHY, engine.ADMIN_PROMPT_WHY):
        return _wait_for_unlock()
    if settings.UNATTENDED:
        print("  (nobody is here to take over)")
        return False
    if (got := _in_panel(request)) is not panel.NOBODY:
        return bool(got)
    _notify()
    return _input("  press Enter when you have handed back > ") is not None


def run(goal, max_steps=20, page=None, app=None, thread_id=None, log=print, learn=True, dry=False,
        shape=None, carried=None):
    """Work `goal` (see _work), shown in the cuse panel when there is one."""
    outer = panel.begin(goal, "screen", max_steps=max_steps, max_seconds=settings.RUN_SECONDS or 0,
                        max_tokens=policy.POLICY["limits"].get("tokens") or 0)
    result = (False, "stopped", None)
    try:
        with primitives.awake():        # the display kept on: a lock mid-run stops every input
            result = _work(goal, max_steps, page, app, thread_id, log, learn, dry, shape, carried)
        return result
    finally:
        panel.end(outer, result[0], result[1])


def _work(goal, max_steps=20, page=None, app=None, thread_id=None, log=print, learn=True, dry=False,
          shape=None, carried=None):
    """Work `goal` in what is in front (or `page`). Returns (claimed, why, engine.Run).

    `dry`: decide once and say what it would do, sending no input at all.
    `shape`: a JSON schema for one row of what the run should return (browser-use's
    output_model_schema); the rows are in `engine.Run.data`.
    `carried`: text an earlier run copied, to paste here (a plan's step, agent/planner.py).

    Answering interrupts is the only part that assumes a terminal: a web UI
    would replace this function and nothing else.
    """
    timing.reset()
    started = time.time()
    # A password the goal gives is taken out before anything reads the goal:
    # every model, log and record sees "<your password>" (agent/passwords.py).
    goal = passwords.take(goal)
    work = engine.Run(page, goal, max_steps=max_steps, log=log)
    work.dry = dry                  # one decision, said and not done
    work.carried = carried
    # A question about one named page is read, not worked: nothing opens.
    if page is None and not dry and (read := reader.read(goal)):
        return read_off(work, *read, shape=shape, started=started)
    app = app or build()
    thread = thread_id or f"run-{int(time.time())}"
    cfg = {"configurable": {"thread_id": thread, "run": work, "learn": learn and settings.MEMORY,
                            "shape": shape,
                            "trace": settings.RUNS_DIR / "trajectories" / f"{thread}.jsonl"},
           "recursion_limit": max_steps * 8 + 40}
    payload = {"goal": goal}
    while True:
        state = app.invoke(payload, cfg)
        pending = state.get("__interrupt__")
        if not pending:
            break
        request = pending[0].value
        front = {"handover": _handover, "approval": _approve, "choice": _choose,
                 "question": _answer}[request["kind"]]
        with timing.waiting():
            answer = front(request)
        payload = Command(resume=answer)
    claimed, why = bool(state.get("claimed")), state.get("why") or "stopped"
    print(f"{'DONE' if claimed else 'NOT DONE'}: {why}"
          f"  ({work.decisions} decisions, {work.steps} steps, "
          f"in {', '.join(state.get('working_in') or ['nothing'])})")
    if state.get("answer"):
        print(f"ANSWER: {state['answer']}")
        panel.answer(state["answer"])
    panel.answer(rows=state.get("data"))
    for row in state.get("data") or ():
        print(f"  ROW: {json.dumps(row, ensure_ascii=False)}")
    if state.get("unmet"):
        print("  not done:")
        for part in state["unmet"]:
            print(f"    - {part}")
    print(timing.report(total=time.time() - started))
    print("\n".join(usage.cost_lines()))
    return claimed, why, work

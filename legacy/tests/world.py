"""A deterministic simulated computer, so the real engine loop runs end to end
with no browser, no app and no model (typesafe-computer-use's tests/world.py).

The engine is one loop over two seams: the page it reads and acts on, and the
decider (Jev) it asks. Every unit test covers one part; nothing ran the loop
itself, where the gates and the stop rules live. This module fakes only those
two seams, and leaves `engine.Run` exactly as it ships. A scenario is a graph
of screens plus a policy, and a failure is the architecture's, not the
harness's.

A screen (`Screen`) is a title, some text, and controls; `on` says what each
move does: "click:Save" or "type:Name" or "choose:Theme" -> the next screen's
name, or a callable(world) returning one, or None to stay. A move with no entry
changes nothing, which is the case the engine must cope with. The world keeps
what each field holds across screens, and every move it was sent.

The policy stands in for Jev: `policy(state, world)` returns (op, label) or
(op, label, value), read from the state the engine actually sends (its
controls, recent actions, text), so a gate that hides a control hides it from
the policy too.
"""
from __future__ import annotations

import dataclasses
from collections.abc import Callable
from dataclasses import dataclass

from agent import decide
from legacy.agent_engine import engine

KINDS = {"button": "click", "link": "click", "checkbox": "click", "radio": "click", "menuitem": "click",
         "listitem": "click", "textbox": "fill", "searchbox": "fill", "dropdown": "select"}


@dataclass
class Control:
    """One control of a screen. `role` sets its kind (KINDS)."""
    label: str
    role: str = "button"
    where: str = "in view"          # "below", "above", "off screen"
    options: tuple = ()             # a dropdown's
    href: str = ""                  # a link's address
    secret: str = ""                # "a password"
    covered_by: str = ""            # a layer in front of it eats its clicks
    inside: str = ""                # the layer it belongs to
    checked: bool | None = None     # a checkbox's or radio's state


@dataclass
class Screen:
    name: str
    title: str = ""
    text: str = ""
    controls: list = dataclasses.field(default_factory=list)
    url: str = "https://shop.example/"
    loads_in: int = 0               # reads before its controls appear ("Loading...")
    dialogs: tuple = ()
    popups: tuple = ()
    on: dict = dataclasses.field(default_factory=dict)


class World:
    """The page the engine works: the screens, the one in front, the fields' values."""
    os_input = False

    def __init__(self, screens, start=None, app="chrome"):
        self.screens = {s.name: s for s in screens}
        self.here = start or screens[0].name
        self.values, self.ticked, self.moves, self.reads = {}, {}, [], 0
        self._app = app

    @property
    def screen(self):
        return self.screens[self.here]

    # ------------------------------------------------ what the engine reads
    def observe(self, attempts=10):
        s = self.screen
        self.reads += 1
        loading = self.reads <= s.loads_in
        controls = []
        for n, c in enumerate([] if loading else s.controls, 1):
            row = {"id": str(n), "kind": KINDS[c.role], "role": c.role, "label": c.label,
                   "where": c.where, "guard": c.label}
            if KINDS[c.role] == "fill":
                row["value"] = self.values.get(c.label, "")
            if c.role == "dropdown":
                row["value"] = self.values.get(c.label, "")
                row["options"] = [{"label": o} for o in c.options]
            if c.role in ("checkbox", "radio"):
                row["checked"] = self.ticked.get(c.label, bool(c.checked))
            for key in ("href", "secret", "covered_by", "inside"):
                if getattr(c, key):
                    row[key] = getattr(c, key)
            controls.append(row)
        text = "Loading..." if loading else s.text
        state = {"url": s.url, "title": s.title or s.name, "text": text, "controls": controls,
                 "more_below": False, "more_above": False, "blocks": [], "dialogs": list(s.dialogs),
                 "popups": list(s.popups), "busy": loading, "passwords": 0, "passwords_in_layers": 0}
        state["fingerprint"] = repr((self.here, loading, sorted(self.values.items()), sorted(self.ticked.items())))
        return state

    def settle(self, *a, **k):
        pass

    def follow_new_tab(self):
        return False

    def app(self):
        return self._app

    def site(self):
        return "shop.example"

    def title(self):
        return self.screen.title or self.screen.name

    # ------------------------------------------------ what the engine does
    def act(self, control, text=None, option=None):
        c = next((c for c in self.screen.controls if c.label == control["label"]), None)
        if c is None:
            return False, {"why": "it is no longer there"}
        if c.covered_by:
            return False, {"why": "covered", "by": c.covered_by}
        kind = KINDS[c.role]
        if kind == "fill":
            self.values[c.label] = text or ""
            return self._go(f"type:{c.label}", text)
        if kind == "select":
            self.values[c.label] = option["label"]
            return self._go(f"choose:{c.label}", option["label"])
        if c.role in ("checkbox", "radio"):
            self.ticked[c.label] = not self.ticked.get(c.label, bool(c.checked)) if c.role == "checkbox" else True
        return self._go(f"click:{c.label}")

    def key(self, name):
        self._go(f"key:{name.lower()}")

    def scroll(self, direction):
        self._go(f"scroll:{direction}")

    def _go(self, move, value=None):
        self.moves.append(move if value is None else f"{move}={value}")
        nxt = self.screen.on.get(move)
        if callable(nxt):
            nxt = nxt(self)
        if nxt:
            self.here, self.reads = nxt, 0
        return True, {}


Policy = Callable[[dict, "World"], tuple]


def drive(world, goal, policy, max_steps=12, monkeypatch=None, judge=None):
    """The real engine on `world`, with `policy` answering for Jev. Returns
    (claimed, why, run). Every question but the move is answered no / the
    first option, as the bench's stand-ins do (tests/test_web.py _answer).
    `judge(label)`: Jev's word on whether a button makes a change the goal
    does not ask for (Run.unasked_change); without it that check stays off."""
    from test_web import _answer
    if judge is not None:
        import conftest
        monkeypatch.setattr(engine.Run, "unasked_change", conftest.REAL_UNASKED_CHANGE)

    def ask(state, questions):
        if set(questions) == {"unasked"}:
            label = questions["unasked"]["instructions"]["control"]["control"]
            return {"unasked": {"type": "noul", "noul": 0.9 if judge(label) else 0.1}}, {"seconds": 0.0}
        step = policy(state, world) if "operation" in questions else ("BLOCKED", None)
        op, label = step[0], step[1] if len(step) > 1 else None
        value = step[2] if len(step) > 2 else None
        if op == "SELECT" and label and "select_target" not in questions:
            op = "BLOCKED"
        done = op == "DONE"
        told = step[3] if len(step) > 3 else {}
        try:
            answers = _answer(questions, op, label, value, finished=done)
        except StopIteration:
            # The control the policy wants is not offered: what Jev would do
            # with nothing it can use.
            return _answer(questions, "BLOCKED", finished=False), {"seconds": 0.0}
        if told.get("parts") is False:
            # Finished, says the policy, while the parts are not: a decider
            # that contradicts itself within one request.
            for qid in answers:
                if qid.startswith("part_"):
                    answers[qid] = {"type": "noul", "noul": 0.1}
        return answers, {"seconds": 0.0}
    monkeypatch.setattr(decide, "ask", ask)
    return engine.run(world, goal, max_steps=max_steps, log=lambda *_: None)


def offered(state):
    """The labels the engine offered in `state`."""
    return [c["control"] for c in state["controls"]]

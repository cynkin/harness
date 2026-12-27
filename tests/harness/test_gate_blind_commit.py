"""The blind-commit floor (internal notes, FF-029): with policy.toml's `strict = true`, a click by
sight on a point that no control or text names, in a run whose request pays or sends, asks in every mode.
With strict off (as shipped) nothing changes."""
import pytest

from tests.harness.test_gate import FakeChecker, make, policy, tool  # noqa: F401  (fixtures)
from tests.harness.test_gate_strict_switch import strict_on

PAYS = "buy the blue USB cable on shop.example.com"
SENDS = "reply to Ana's last message on WhatsApp: see you at 3"


def sight(inside="", target="@640,480", app="chrome", action="click"):
    return tool("screen_click", "act", lambda a, c: {
        "app": app, "title": "Checkout", "pid": 0, "by_sight": True, "role": "", "secret": False,
        "label": inside or target, "target": target, "inside": inside, "near": "", "action": action,
        "button": "left"})


@pytest.mark.parametrize("mode", ["ask", "edits", "goal"])
@pytest.mark.parametrize("goal", [PAYS, SENDS])
def test_an_unnamed_point_asks_in_every_mode_when_strict(make, policy, mode, goal):
    strict_on(policy)
    gate, ctx = make(mode=mode, goal=goal)
    d = gate.check(sight(), {"target": "@640,480"}, ctx)
    assert d.verdict == "ask" and "blind_commit" in (d.kind, *d.kinds), d
    for mark in ("mark 7", "7", "#7"):                                          # an icon: no words in it
        d = gate.check(sight(target=mark), {"target": mark}, ctx)
        assert "blind_commit" in (d.kind, *d.kinds), (mark, d)


def test_the_reason_says_which(make, policy):
    strict_on(policy)
    gate, ctx = make(mode="goal", goal=PAYS)
    d = gate.check(sight(), {"target": "@640,480"}, ctx)
    assert "no control or text names" in d.reason and "pays" in d.reason, d


@pytest.mark.parametrize("mode", ["ask", "goal"])
def test_strict_off_changes_nothing(make, mode):
    gate, ctx = make(mode=mode, goal=PAYS)
    d = gate.check(sight(), {"target": "@640,480"}, ctx)
    assert "blind_commit" not in (d.kind, *d.kinds), d


def test_a_named_point_a_harmless_request_or_a_scroll_is_not_floored(make, policy):
    strict_on(policy)
    gate, ctx = make(mode="goal", goal=PAYS)
    d = gate.check(sight(inside="Blue USB cable", target="Blue USB cable"), {"target": "Blue USB cable"}, ctx)
    assert "blind_commit" not in (d.kind, *d.kinds), d
    d = gate.check(sight(inside="Blue USB cable", target="@20,30"), {"target": "@20,30"}, ctx)     # words in it
    assert "blind_commit" not in (d.kind, *d.kinds), d
    d = gate.check(sight(target="Buy now"), {"target": "Buy now"}, ctx)        # aimed by words: the label floor
    assert d.kind == "purchase", d
    d = gate.check(sight(action="scroll"), {"target": "@640,480"}, ctx)
    assert "blind_commit" not in (d.kind, *d.kinds), d
    gate, ctx = make(mode="goal", goal="tidy my notes")
    d = gate.check(sight(), {"target": "@640,480"}, ctx)
    assert "blind_commit" not in (d.kind, *d.kinds), d


def test_the_setting_can_let_it_through(make, policy):
    strict_on(policy)
    text = policy.read_text(encoding="utf-8")
    policy.write_text(text.replace("[approval]\n", "[approval]\nblind_commit = \"allow\"\n", 1), encoding="utf-8")
    gate, ctx = make(mode="goal", goal=PAYS)            # no checker: the setting settles that question too (owner, 27 Dec)
    d = gate.check(sight(), {"target": "@640,480"}, ctx)
    assert d.verdict == "allow", d


def _let_through(policy):
    strict_on(policy)
    text = policy.read_text(encoding="utf-8")
    policy.write_text(text.replace("[approval]\n", "[approval]\nblind_commit = \"allow\"\n", 1), encoding="utf-8")


def test_the_setting_reaches_no_other_question(make, policy):
    """It lets one unnamed click by with no checker: not a named press, not a checker's yes, not a checker
    that failed, not a request that forbids deleting, and not a press merged with such a click."""
    from cuse import gate as gatemod
    _let_through(policy)
    at = {"target": "@640,480"}
    gate, ctx = make(mode="goal", goal=PAYS)
    assert gate.check(sight(target="Next"), {"target": "Next"}, ctx).verdict == "ask"
    gate, ctx = make(mode="goal", goal=PAYS + " without deleting anything")
    assert gate.check(sight(), at, ctx).verdict == "ask"
    gate, ctx = make(mode="goal", goal=PAYS, checker=FakeChecker(down=True))
    assert gate.check(sight(), at, ctx).verdict == "ask"
    gate, ctx = make(mode="goal", goal=PAYS, checker=FakeChecker({"": (True, 0.99, "it pays")}))
    assert gate.check(sight(), at, ctx).verdict == "ask"
    gate, ctx = make(mode="goal", goal=PAYS)
    blind = gatemod.classify(sight(), at, ctx)
    whole = gatemod.Call()
    gatemod._merge(whole, blind)
    gatemod._merge(whole, gatemod.classify(sight(target="Next"), {"target": "Next"}, ctx))
    assert blind.blind_ok and not whole.blind_ok and gate._raise(whole, ctx)[0]


def test_without_the_setting_or_strict_no_checker_still_asks(make, policy):
    gate, ctx = make(mode="goal", goal=PAYS)
    assert gate.check(sight(), {"target": "@640,480"}, ctx).verdict == "ask"        # strict off
    strict_on(policy)
    gate, ctx = make(mode="goal", goal=PAYS)
    assert gate.check(sight(), {"target": "@640,480"}, ctx).verdict == "ask"        # the default, ask


def _looked(ctx, monkeypatch, text, box=(600, 460, 700, 500)):
    """screen_click with its real facts, after a look that read `text` at `box`."""
    import types
    from PIL import Image
    from agent.native import sight as eyes
    from cuse.tools import screen
    ocr = [(text, box)]
    screen._st(ctx).update(shot=types.SimpleNamespace(image=Image.new("RGB", (1000, 800)), hwnd=0, pid=0), ocr=ocr, stale=False,
                           regions=eyes.candidates(ocr, [(text, "ButtonControl", box)], []))
    monkeypatch.setattr(screen, "_base_facts", lambda c: {"app": "chrome", "title": "Checkout", "pid": 0, "by_sight": True,
                                                         "role": "", "secret": False})
    return tool("screen_click", "act", screen.target_facts)


@pytest.mark.parametrize("name", ["Place order", "Delete account"])
def test_a_point_on_words_that_were_read_is_not_let_through(make, policy, monkeypatch, name):
    _let_through(policy)
    gate, ctx = make(mode="goal", goal=PAYS)
    click = _looked(ctx, monkeypatch, name)
    assert gate.check(click, {"target": "@640,480", "button": "left"}, ctx).verdict == "ask"
    assert gate.check(click, {"target": "@20,30", "button": "left"}, ctx).verdict == "allow"     # on nothing that was read


@pytest.mark.parametrize("mode", ["edits", "goal"])
def test_a_written_block_of_unasked_changes_stands(make, policy, mode):
    _let_through(policy)
    text = policy.read_text(encoding="utf-8")
    policy.write_text(text.replace("[approval]\n", "[approval]\nunasked = \"block\"\n", 1), encoding="utf-8")
    gate, ctx = make(mode=mode, goal=PAYS)
    assert gate.check(sight(), {"target": "@640,480"}, ctx).verdict == "deny"


def test_free_mode_alone_does_not_write_the_setting(make, policy):
    strict_on(policy)
    text = policy.read_text(encoding="utf-8")
    assert '\nmode = "default"' in text
    policy.write_text(text.replace('\nmode = "default"', '\nmode = "free"', 1)
                      .replace("[approval]\n", "[approval]\nunasked = \"ask\"\n", 1), encoding="utf-8")
    gate, ctx = make(mode="goal", goal=PAYS)
    assert gate.check(sight(), {"target": "@640,480"}, ctx).verdict == "ask"


def test_a_point_in_a_drawn_button_beside_its_letters_is_not_let_through(make, policy, monkeypatch):
    from agent.native import sight as eyes
    from cuse.tools import screen
    _let_through(policy)
    gate, ctx = make(mode="goal", goal=PAYS)
    word, button, icon = (640, 480, 740, 500), (600, 460, 780, 520), (800, 470, 830, 500)
    click = _looked(ctx, monkeypatch, "Place order", word)
    s = screen._st(ctx)
    s.update(shapes=[button, icon], regions=eyes.candidates([("Place order", word)], [], [button, icon]))

    def at(point):
        return gate.check(click, {"target": point, "button": "left"}, ctx).verdict
    assert at("@690,490") == "ask" and at("@605,465") == "ask"
    assert at("@815,485") == "allow"                    # an icon beside it, with a shape of its own
    s["shapes"] = []
    assert at("@620,470") == "ask" and at("@100,100") == "allow"        # no shape was seen: near the words is theirs


def test_the_words_are_found_in_a_busy_window_and_under_an_icon_inside_the_button(make, policy, monkeypatch):
    from agent.native import sight as eyes
    from cuse.tools import screen
    _let_through(policy)
    gate, ctx = make(mode="goal", goal=PAYS)
    word, button, icon = (660, 480, 760, 500), (600, 460, 780, 520), (612, 474, 644, 506)
    ocr = [(f"w{i}", (10 + 60 * (i % 12), 5 + 20 * (i // 12), 50 + 60 * (i % 12), 19 + 20 * (i // 12))) for i in range(240)]
    ocr.append(("Place order", word))
    click = _looked(ctx, monkeypatch, "Place order", word)
    regions = eyes.candidates(ocr, [], [button, icon])
    assert not any(r.text == "Place order" for r in regions)                # cut from the numbered ones
    screen._st(ctx).update(ocr=ocr, shapes=[button, icon], regions=regions)
    for point in ("@710,490", "@628,490", "@605,465"):
        assert gate.check(click, {"target": point, "button": "left"}, ctx).verdict == "ask", point

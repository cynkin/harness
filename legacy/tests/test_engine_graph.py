"""The engine as a LangGraph graph (agent/engine_graph.py), on real pages in headless Chrome.

Jev is replaced by a stand-in, as in test_web.py. What is tested here is the
graph's part: a person's yes and a handover as interrupts, and going on in an
app the goal names.
"""
import json
from urllib.parse import quote

import pytest

from agent import config, loop, profile, surface
from legacy.agent_engine import engine, engine_graph
from agent.web.page import Page

import web_chrome
from test_web import FIXTURES, _answer, oracle, scripted, unattended  # noqa: F401  (autouse)

pytestmark = pytest.mark.skipif(web_chrome.find() is None, reason="Chrome is not installed")

APPS_NAMED = surface.apps_named     # the real ones: a fixture below stands in for them
APPS_MENTIONED = surface.apps_mentioned

RISKY = """<title>[cuse] Account</title><h1>Account</h1>
<button onclick="document.title='[cuse] Deleted'">Delete account</button>"""


@pytest.fixture(scope="module")
def browser():
    with web_chrome.headless() as cdp:
        yield cdp


@pytest.fixture
def open_page(browser):
    pages = []

    def open_(name=None, html=None):
        url = (FIXTURES / name / "index.html").as_uri() if name else "data:text/html," + quote(html)
        page = Page(browser, url, visible=False)
        pages.append(page)
        return page
    yield open_
    for p in pages:
        p.close()


@pytest.fixture(autouse=True)
def no_apps(monkeypatch, tmp_path):
    # The Start menu is the machine's own; only the app test gives it apps.
    monkeypatch.setattr(surface, "apps_named", lambda goal, installed=None: {})
    monkeypatch.setattr(surface, "apps_mentioned", lambda goal, installed=None: {})
    # Memory and trajectories go to a folder of the test's, never runs/.
    monkeypatch.setattr(config, "RUNS_DIR", tmp_path)
    monkeypatch.setattr(config, "MEMORY_PATH", tmp_path / "memory.json")


@pytest.fixture
def attended(monkeypatch):
    """Someone at the terminal: their answers come from the test."""
    monkeypatch.setattr(config, "UNATTENDED", False)
    replies = {"choice": [], "question": []}
    asked = []

    def reply(kind):
        def answer(request):
            asked.append(request)
            return replies[kind].pop(0)
        return answer
    monkeypatch.setattr(engine_graph, "_choose", reply("choice"))
    monkeypatch.setattr(engine_graph, "_answer", reply("question"))
    return replies, asked


def go(page, goal, decider, monkeypatch, max_steps=12, learn=False):
    monkeypatch.setattr(engine_graph.engine.decide, "ask", decider)
    claimed, why, run = engine_graph.run(goal, max_steps=max_steps, page=page, log=lambda *_: None,
                                         learn=learn)
    return claimed, why, run, run.page.observe()["title"]


def test_a_form_runs_through_the_graph(open_page, monkeypatch):
    claimed, why, run, title = go(open_page("cookies"), "fill the name as 'Ana', then click Save changes",
                                  oracle({"Name": "Ana"}), monkeypatch)
    assert title == "[cuse] Saved: name=Ana, cookies=rejected"
    assert (claimed, why) == (True, "done")


@pytest.mark.parametrize("yes, expect", [(True, "[cuse] Deleted"), (False, "[cuse] Account")])
def test_a_risky_click_waits_for_the_persons_yes(open_page, monkeypatch, yes, expect):
    asked = []

    def approve(request):
        asked.append(request)
        return yes
    monkeypatch.setattr(engine_graph, "_approve", approve)
    claimed, why, run, title = go(open_page(html=RISKY), "delete my account", scripted([
        ("CLICK", "Delete account", None), ("DONE", None, None)]), monkeypatch)
    assert title == expect
    assert [(r["kind"], r["arg"]) for r in asked] == [("approval", "Delete account")]
    if not yes:
        assert run.history[-1]["result"] == "refused: the person did not allow it"


def test_a_bot_check_is_handed_to_the_person(open_page, monkeypatch):
    page = open_page("captcha")

    def person(request):
        page.evaluate("[...document.querySelectorAll('[aria-label]')]"
                      ".find(e => e.getAttribute('aria-label') === \"I'm not a robot\").click()")
        return True
    monkeypatch.setattr(engine_graph, "_handover", person)
    claimed, why, run, title = go(page, "fill the name as 'Ana' and save",
                                  oracle({"Name": "Ana"}), monkeypatch)
    assert title == "[cuse] Saved: name=Ana"
    assert any(h["action"] == "HANDED_OVER" for h in run.history)


def test_the_goal_goes_on_in_an_app_it_names(open_page, monkeypatch):
    # Two tabs of one browser stand in for two apps: each must know the other
    # is not a tab its own click opened, or it follows it.
    first, second = open_page("tabs"), open_page("form")
    first.tabs, second.tabs = first._page_targets(), second._page_targets()
    monkeypatch.setattr(surface, "apps_named", lambda goal, installed=None: {"Notepad": "notepad-id"})
    opened = []
    monkeypatch.setattr(surface, "open_app", lambda app_id, **kw: opened.append(app_id) or second)
    claimed, why, run, title = go(first, "open the Reviews tab, then launch notepad and fill the name "
                                  "as 'Ana'", scripted([
                                      ("CLICK", "Reviews", None), ("OPEN_APP", None, None),
                                      ("TYPE_TEXT", "Name", "Ana"), ("DONE", None, None)]), monkeypatch)
    assert opened == ["notepad-id"]
    name = next(c for c in second.observe()["controls"] if c["label"] == "Name")
    assert run.page is second and name["value"] == "Ana"
    assert first.observe()["title"] == "[cuse] Trail Shoe - Reviews tab"


def test_the_run_goes_back_to_a_window_it_opened_and_closes_only_that_one(open_page, monkeypatch):
    # agent-desktop's focus-window and close-app, for windows the run opened.
    first, second = open_page("tabs"), open_page("form")
    first.tabs, second.tabs = first._page_targets(), second._page_targets()
    first.opened.clear()                # the window the run starts in is the person's
    monkeypatch.setattr(surface, "apps_named", lambda goal, installed=None: {"Notepad": "notepad-id"})
    opened, calls = [], []
    monkeypatch.setattr(surface, "open_app", lambda app_id, **kw: opened.append(app_id) or second)
    goal = ("launch notepad and fill the name as 'Ana', then back in the first window open the "
            "Reviews tab, then in notepad again close it")
    claimed, why, run, title = go(first, goal, scripted([
        ("OPEN_APP", None, None), ("TYPE_TEXT", "Name", "Ana"), ("SWITCH_WINDOW", "chrome", None),
        ("CLICK", "Reviews", None), ("OPEN_APP", None, None), ("CLOSE_WINDOW", None, None),
        ("DONE", None, None)], calls=calls), monkeypatch)
    assert opened == ["notepad-id"]                          # the second time, gone back to
    offered = [set(q["operation"]["criteria"]) for _, q in calls]
    assert "SWITCH_WINDOW" not in offered[0]                 # one window so far
    assert {"SWITCH_WINDOW", "CLOSE_WINDOW"} <= offered[1]   # in Notepad, which the run opened
    assert "CLOSE_WINDOW" not in offered[3]                  # the person's window
    assert {"SWITCH_WINDOW", "CLOSE_WINDOW"} <= offered[5]
    assert not second.is_open() and first.is_open() and run.page is first
    assert first.observe()["title"] == "[cuse] Trail Shoe - Reviews tab"


@pytest.mark.parametrize("yes", [True, False])
def test_a_chromium_app_is_read_as_a_page_only_with_a_yes(open_page, monkeypatch, yes):
    # agent-desktop's launch --cdp: Obsidian started with its debugging port is
    # read like a tab. Only with the person's yes, asked every time.
    first, second = open_page("tabs"), open_page("form")
    first.tabs, second.tabs = first._page_targets(), second._page_targets()
    monkeypatch.setattr(surface, "apps_named", lambda goal, installed=None: {"Obsidian": "obsidian-id"})
    monkeypatch.setattr(surface, "chromium_exe", lambda name: r"E:\Obsidian\Obsidian.exe")
    monkeypatch.setattr(surface, "running", lambda exe: False)
    asked, opened = [], []
    monkeypatch.setattr(engine_graph, "_approve", lambda request: asked.append(request) or yes)
    monkeypatch.setattr(surface, "open_app", lambda app_id, **kw: opened.append(kw["cdp"]) or second)
    go(first, "open obsidian and fill the name as 'Ana'", scripted([
        ("OPEN_APP", None, None), ("TYPE_TEXT", "Name", "Ana"), ("DONE", None, None)]), monkeypatch)
    assert [r["reason"] for r in asked] == [surface.CDP_REASON]
    assert opened == [yes]


def test_a_chromium_app_already_open_is_not_restarted(monkeypatch):
    # Its port can only be opened at start, and the person's app is never closed for it.
    started = []
    monkeypatch.setattr(surface, "chromium_exe", lambda name: r"E:\Obsidian\Obsidian.exe")
    monkeypatch.setattr(surface, "running", lambda exe: True)
    monkeypatch.setattr(surface, "open_over_cdp", lambda exe, timeout: started.append(exe))
    monkeypatch.setattr(surface.subprocess, "Popen", lambda cmd, **kw: None)
    monkeypatch.setattr(surface, "_top_windows", lambda: [])
    monkeypatch.setattr(surface.user32, "GetForegroundWindow", lambda: 0)
    surface.open_app("obsidian-id", timeout=0, name="Obsidian", cdp=True)
    assert started == []


def test_the_debugging_port_must_be_the_apps_own(monkeypatch):
    # A port answered by another process is not the app's: nothing is read from it.
    from agent.web import everyday
    monkeypatch.setattr(surface.subprocess, "Popen", lambda cmd, **kw: None)
    monkeypatch.setattr(surface, "debugger", lambda port: "ws://127.0.0.1:1/devtools/browser/x")
    monkeypatch.setattr(everyday, "_listeners", lambda port: {"evil.exe"})
    monkeypatch.setattr(surface.time, "sleep", lambda s: None)
    assert surface.open_over_cdp(r"E:\Obsidian\Obsidian.exe", timeout=1) is None


def test_only_apps_the_goal_names_whole_are_offered():
    installed = {"Notepad": "a", "Notepad++": "b", "Paint": "c", "Microsoft Edge": "d"}
    assert APPS_NAMED("launch notepad and type 'good evening'", installed) == {"Notepad": "a"}
    assert APPS_NAMED("open notepad++", installed) == {"Notepad++": "b"}
    assert APPS_NAMED("open microsoft edge", installed) == {"Microsoft Edge": "d"}
    assert APPS_NAMED("open the edge of the form", installed) == {}
    assert APPS_NAMED("fill the name as 'Ana'", installed) == {}
    # Launched, not merely mentioned: a menu item can share an app's name.
    installed["Settings"] = "e"
    assert APPS_NAMED("open Settings from the File menu, set the theme to Dark", installed) == {}
    assert APPS_NAMED("start settings", installed) == {"Settings": "e"}
    assert APPS_NAMED("paint the fence, then run paint", installed) == {"Paint": "c"}


# --------------------------------------------------------- asking the person

REQUIRED = "fill in this form with my details, then click Save changes"


def test_a_value_nobody_gave_is_asked_for_and_typed(open_page, monkeypatch, attended):
    replies, asked = attended
    replies["choice"] += [engine.TYPE_IT]
    replies["question"] += ["555-0123"]
    monkeypatch.setattr(engine.ollama, "generate", lambda *a, **k: '{"text": null}')
    with profile.use({"name": "Ana", "email": "Ana@gmail.com"}):
        claimed, why, run, title = go(open_page("required"), REQUIRED, oracle(
            {"Name": "Ana", "Phone": "555-0123"}), monkeypatch)
    assert title == "[cuse] Saved: name=Ana, phone=555-0123"
    assert [r["question"] for r in asked] == ["The form asks for: Phone", "Type the Phone:"]


def test_what_the_person_types_for_one_field_is_not_used_for_another(open_page, monkeypatch,
                                                                     attended):
    # Live, on the wizard: the name typed for Name came back as the Email.
    replies, asked = attended
    replies["choice"] += [engine.TYPE_IT, engine.LEAVE_EMPTY]
    replies["question"] += ["Owner V"]
    monkeypatch.setattr(engine.ollama, "generate", lambda *a, **k: '{"text": "Owner V"}')
    page = open_page("required")
    go(page, REQUIRED, scripted([("TYPE_TEXT", "Name", "Owner V"), ("TYPE_TEXT", "Email", "x"),
                                 ("DONE", None, None)]), monkeypatch)
    values = {c["label"]: c.get("value") for c in page.observe()["controls"]}
    assert values["Name"] == "Owner V" and values["Email"] == ""
    assert [r["question"] for r in asked] == ["The form asks for: Name", "Type the Name:",
                                              "The form asks for: Email"]


def test_a_value_must_look_like_its_field():
    assert engine.fits("Email", "ana@gmail.com") and not engine.fits("Email address", "Owner V")
    assert engine.fits("Phone", "555-0100") and not engine.fits("Phone number", "Ana")
    assert engine.fits("Name", "Owner V")


def test_a_value_left_empty_is_not_asked_again_and_the_rest_is_reported(open_page, monkeypatch,
                                                                         attended):
    replies, asked = attended
    replies["choice"] += [engine.LEAVE_EMPTY]
    replies["question"] += [""]         # stuck, and asked what to do: nothing more
    monkeypatch.setattr(engine.ollama, "generate", lambda *a, **k: '{"text": null}')
    decider = oracle({"Name": "Ana", "Phone": "555-0123"})

    def ask(state, questions):
        # Which parts are done: asked with every decision now (the checklist).
        parts = {q: {"type": "noul", "noul": 0.9 if "fill" in questions[q]["instructions"]["part"]
                     else 0.1} for q in questions if q.startswith("part_")}
        answers, info = decider(state, {q: v for q, v in questions.items() if q not in parts})
        return {**answers, **parts}, info
    with profile.use({"name": "Ana", "email": "Ana@gmail.com"}):
        claimed, why, run, title = go(open_page("required"), REQUIRED, ask, monkeypatch)
    assert title == "[cuse] Contact form" and not claimed
    assert [r["question"] for r in asked].count("The form asks for: Phone") == 1
    assert run.unmet() == ["click Save changes"]


def test_a_consent_box_the_profile_has_a_say_on_is_put_to_the_person(open_page, monkeypatch,
                                                                     attended):
    replies, asked = attended
    replies["choice"] += [engine.YES_TICK]
    goal = "fill the name as 'Ana', fill the email as 'Ana@gmail.com', then click Save changes"
    with profile.use({"newsletter": "yes"}):
        claimed, why, run, title = go(open_page("form"), goal, oracle(
            {"Name": "Ana", "Email": "Ana@gmail.com", "Subscribe to the newsletter": True}),
            monkeypatch)
    assert title == "[cuse] Saved: name=Ana, newsletter=yes"
    assert asked[0]["question"] == "The form has: Subscribe to the newsletter"
    assert "newsletter = yes" in asked[0]["note"]


def test_a_consent_box_is_left_when_the_person_says_no(open_page, monkeypatch, attended):
    replies, _ = attended
    replies["choice"] += [engine.NO_TICK]
    goal = "fill the name as 'Ana', fill the email as 'Ana@gmail.com', then click Save changes"
    with profile.use({"newsletter": "yes"}):
        claimed, why, run, title = go(open_page("form"), goal, oracle(
            {"Name": "Ana", "Email": "Ana@gmail.com", "Subscribe to the newsletter": True}),
            monkeypatch)
    assert title == "[cuse] Saved: name=Ana, newsletter=no"


def test_when_the_model_is_unsure_the_person_picks_from_its_best_guesses(open_page, monkeypatch, attended):
    monkeypatch.setattr(config, "ASK_BELOW", 0.5)       # off by default since 28 Sept
    replies, asked = attended
    replies["choice"] += ["Download report (CSV)"]
    decider = scripted([("CLICK", "Download report (PDF)", None), ("DONE", None, None)])

    def unsure(state, questions):
        answers, info = decider(state, questions)
        head = answers.get("click_target")
        if head and state["recent_actions"] == []:
            by_label = {c["control"]: k for k, c in questions["click_target"]["criteria"].items()}
            spread = {k: 0.0 for k in head["probabilities"]}
            spread[by_label["Download report (PDF)"]] = 0.4
            spread[by_label["Download report (CSV)"]] = 0.35
            spread[by_label["Download invoice (CSV)"]] = 0.25
            head["probabilities"] = spread
        return answers, info
    claimed, why, run, title = go(open_page("buttons"), "download the report as CSV", unsure,
                                  monkeypatch)
    assert title == "[cuse] Downloaded: report.csv"
    assert asked[0]["options"] == ["Download report (PDF)", "Download report (CSV)",
                                   "Download invoice (CSV)", engine.NONE_OF_THESE]


def test_stuck_the_agent_asks_what_to_do_and_the_model_reads_the_answer(open_page, monkeypatch, attended):
    replies, asked = attended
    replies["question"] += ["open the Reviews tab"]
    seen = []
    decider = scripted([("BLOCKED", None, None), ("CLICK", "Reviews", None), ("DONE", None, None)])

    def ask(state, questions):
        seen.append(state["recent_actions"])
        return decider(state, questions)
    monkeypatch.setattr(engine.Run, "recover", lambda self, view: False)
    claimed, why, run, title = go(open_page("tabs"), "show what customers think", ask, monkeypatch)
    assert title == "[cuse] Trail Shoe - Reviews tab"
    assert {"action": "HELP", "result": "the person said: open the Reviews tab"} in seen[1]


def test_the_run_waits_while_the_person_uses_the_computer(open_page, monkeypatch, attended):
    handed = []
    monkeypatch.setattr(engine_graph, "_handover", lambda request: handed.append(request["why"]) or True)
    busy = iter([True])                             # the person is at it once, then leaves
    monkeypatch.setattr(engine.Run, "person_active", lambda self: next(busy, False))
    monkeypatch.setattr(engine.Run, "wait_for_person", lambda self: 2.0)
    claimed, why, run, title = go(open_page("tabs"), "open the Reviews tab", scripted([
        ("CLICK", "Reviews", None), ("DONE", None, None)]), monkeypatch)
    assert handed == []                             # it waited and went on: nobody pressed Enter
    assert any(h["action"] == "WAIT" and "using the computer" in h["result"] for h in run.history)
    assert title == "[cuse] Trail Shoe - Reviews tab"


def test_the_wait_for_the_person_ends_once_they_are_still(monkeypatch):
    run = engine.Run(type("P", (), {"settle": lambda self: None})(), "goal")
    clicks = iter([engine.time.time()] * 2)        # clicking now, twice; then still
    monkeypatch.setattr(engine.primitives, "person_input_at",
                        lambda: next(clicks, engine.time.time() - 60))
    monkeypatch.setattr(engine.time, "sleep", lambda s: None)
    run.wait_for_person()
    assert not run.person_active()                  # their input is now before the agent's


def test_only_input_after_the_agents_own_is_the_persons(monkeypatch):
    run = engine.Run(None, "goal")
    now = engine.time.time()
    run.acted_at = now - 10                         # the agent's last input, 10 s ago
    monkeypatch.setattr(engine.primitives, "person_input_at", lambda: now - 2)
    assert run.person_active()                      # someone clicked since
    monkeypatch.setattr(engine.primitives, "person_input_at", lambda: now - 12)
    assert not run.person_active()                  # the last input was before the agent's
    monkeypatch.setattr(engine.primitives, "person_input_at", lambda: None)
    assert not run.person_active()                  # nobody has clicked or typed at all


def test_the_person_using_the_machine_never_stops_a_run_over_cdp(monkeypatch):
    class OverCDP:
        os_input = False
    run = engine.Run(OverCDP(), "goal")
    run.acted_at = engine.time.time() - 10
    monkeypatch.setattr(engine.primitives, "person_input_at", lambda: engine.time.time())
    assert not run.person_active()


def test_an_answer_typed_at_the_terminal_is_not_using_the_machine(monkeypatch):
    run = engine.Run(None, "goal")
    run.acted_at = engine.time.time() - 10
    typed = engine.time.time()
    monkeypatch.setattr(engine.primitives, "person_input_at", lambda: typed)
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    monkeypatch.setattr(engine.config, "UNATTENDED", False)
    assert run.allowed({"needs_yes": "SEND", "label": "Send"})
    assert not run.person_active()


# ------------------------------------------------------ memory and records

def test_what_a_run_learns_about_a_site_reaches_the_next_run_there(open_page, monkeypatch):
    goal = "fill the name as 'Ana', then click Save changes"
    monkeypatch.setattr(config, "MEMORY", True)
    go(open_page("cookies"), goal, oracle({"Name": "Ana"}), monkeypatch, learn=True)
    calls = []
    go(open_page("cookies"), goal, oracle({"Name": "Ana"}, calls=calls), monkeypatch, learn=True)
    lessons = calls[0][0]["lessons_from_earlier_runs_here"]
    assert lessons == ["A pop-up 'Cookie settings' can cover the page here; "
                       "'Reject non-essential cookies' answers it."]


def test_every_decision_is_written_down(open_page, monkeypatch, tmp_path):
    go(open_page("tabs"), "open the Reviews tab", scripted([
        ("CLICK", "Reviews", None), ("DONE", None, None)]), monkeypatch)
    [path] = (tmp_path / "trajectories").glob("*.jsonl")
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert rows[0]["type"] == "run" and rows[0]["claimed"] is True
    assert [r["answers"]["operation"] for r in rows if r["type"] == "decision"] == ["CLICK", "DONE"]
    assert any(r["type"] == "action" and r["control"] == "Reviews" for r in rows)


def test_a_local_only_app_is_never_sent(monkeypatch):
    class Vault:
        def app(self):
            return "keepass"
    assert surface.local_only(Vault()) == "keepass"
    monkeypatch.setattr(surface, "front", lambda: (Vault(), "KeePass"))
    claimed, why, run = engine_graph.run("copy my password", log=lambda *_: None)
    assert not claimed and "local-only" in why


def test_goal_parts():
    assert engine.goal_parts("fill the name as 'Ana, Jo', choose Express delivery, and on the "
                             "last page enter the reference, then save") == [
        "fill the name as 'Ana, Jo'", "choose Express delivery", "on the last page enter the reference",
        "save"]


# ------------------------------------------- the agent's own pop-ups; choices

WIZARD = "fill the name as 'Ana', fill the email as 'Ana@gmail.com', then save the order"


def test_a_confirmation_the_agents_own_click_raised_is_answered_not_dismissed(open_page,
                                                                              monkeypatch):
    # Live: "Save this order?" after the agent's Save was taken for a pop-up
    # the goal never mentioned, cancelled, and the run claimed done unsaved.
    claimed, why, run, title = go(open_page("wizard"), WIZARD, oracle(
        {"Name": "Ana", "Email": "Ana@gmail.com"}, clicks=("Yes, save order", "Save order", "Next")),
        monkeypatch)
    assert title == "[cuse] Saved: name=Ana, email=Ana@gmail.com, delivery=standard"
    assert not any(h["control"] == "Cancel" for h in run.history)


def test_a_choice_nothing_in_the_goal_makes_is_put_to_the_person(open_page, monkeypatch, attended):
    replies, asked = attended
    replies["choice"] += ["Express"]
    claimed, why, run, title = go(open_page("wizard"), WIZARD, oracle(
        {"Name": "Ana", "Email": "Ana@gmail.com"}, clicks=("Yes, save order", "Save order", "Next")),
        monkeypatch)
    assert title == "[cuse] Saved: name=Ana, email=Ana@gmail.com, delivery=express"
    assert [(r["question"], r["options"]) for r in asked] == [
        ("The form has a choice: Delivery speed", ["Keep Standard", "Express"])]


# --------------------------------------------------------------- a sign-in

SIGN_IN = """<title>[cuse] Sign in</title>
<form id="login" onsubmit="event.preventDefault(); if (pw.value) { login.hidden = true; app.hidden = false;
  document.title = '[cuse] Reports' }">
  <h1>Sign in</h1>
  <label>Email <input id="email" aria-label="Email"></label>
  <label>Password <input id="pw" type="password" aria-label="Password"></label>
  <button>Sign in</button>
</form>
<div id="app" hidden><h1>Reports</h1>
  <button onclick="document.title = '[cuse] Downloaded: report.csv'">Download report</button></div>"""


def test_a_sign_in_is_handed_over_whole_and_the_run_carries_on(open_page, monkeypatch):
    page = open_page(html=SIGN_IN)
    handed, sent = [], []

    def person(request):
        handed.append(request["why"])
        page.evaluate("email.value = 'ana@example.com'; pw.value = 'the person types this';"
                      "login.requestSubmit()")
        return True
    monkeypatch.setattr(engine_graph, "_handover", person)
    decider = scripted([("CLICK", "Download report", None), ("DONE", None, None)])

    def ask(state, questions):
        sent.append(state)
        return decider(state, questions)
    claimed, why, run, title = go(page, "sign in and download the report", ask, monkeypatch)
    assert handed == [engine.SIGN_IN_WHY]
    assert title == "[cuse] Downloaded: report.csv" and claimed
    # Jev was asked nothing until the sign-in was done, and never saw it.
    assert all(c["control"] not in ("Email", "Password") for state in sent for c in state["controls"])
    assert not any("the person types this" in json.dumps(state) for state in sent)


# Compared encoded: the page's own address (a data: URL) must not hold it either.
CHECKED_SIGN_IN = """<title>[cuse] Sign in</title>
<form onsubmit="event.preventDefault(); document.title = btoa(pw.value) === 'aHVudGVyMg=='
  ? '[cuse] Saved: signed in' : '[cuse] wrong password'">
  <label>Email <input id="email" aria-label="Email"></label>
  <label>Password <input id="pw" type="password" aria-label="Password"></label>
  <button>Sign in</button>
</form>"""


def test_a_goal_that_says_to_log_in_types_its_password_and_no_model_sees_it(open_page, monkeypatch):
    # The owner's rule (26 Sept): typed when the goal says to sign in or log in.
    from test_web import oracle
    calls = []
    monkeypatch.setattr(engine_graph, "_handover", lambda r: pytest.fail("handed over"))
    claimed, why, run, title = go(
        open_page(html=CHECKED_SIGN_IN), "log in with email 'ana@example.com' and password 'hunter2'",
        oracle({"Email": "ana@example.com", "Password": "<your password>"}, clicks=("Sign in",),
               calls=calls), monkeypatch)
    assert title == "[cuse] Saved: signed in" and claimed
    assert run.goal == "log in with email 'ana@example.com' and password '<your password>'"
    # Neither Jev's states and questions nor the run's own record hold it.
    leaks = [s[max(0, s.index("hunter2") - 150):s.index("hunter2") + 30]
             for s in (json.dumps(c, default=str) for c in calls) if "hunter2" in s]
    assert calls and not leaks
    assert "hunter2" not in json.dumps(run.history, default=str)


def test_a_password_is_never_typed_when_the_goal_says_nothing_of_signing_in(open_page, monkeypatch):
    from test_web import oracle
    from legacy.agent_engine import passwords
    handed = []
    monkeypatch.setattr(engine_graph, "_handover", lambda r: handed.append(r["why"]) or False)
    passwords.take("fill the email as 'x', password 'hunter2'")   # left over: never used
    claimed, why, run, title = go(
        open_page(html=CHECKED_SIGN_IN), "fill the email as 'ana@example.com' and click the button",
        oracle({"Email": "ana@example.com", "Password": "hunter2"}, clicks=("Sign in",)), monkeypatch)
    assert title == "[cuse] Sign in" and handed == [engine.SIGN_IN_WHY] and not claimed


def test_the_password_is_taken_out_of_the_goal():
    from legacy.agent_engine import passwords
    for goal, left in [("log in with password 'p@ss w0rd'", "log in with password '<your password>'"),
                       ('sign in, password is "abc"', "sign in, password is '<your password>'"),
                       ("login as ana, password: s3cret.", "login as ana, password: '<your password>'."),
                       ("sign in to gmail", "sign in to gmail")]:
        assert passwords.take(goal) == left
    assert passwords.allowed("log into outlook") and passwords.allowed("enter the password")
    assert not passwords.allowed("fill the form and save it")
    assert passwords.password("fill the form", someone_there=True) is None


def test_a_password_box_in_a_pop_up_the_goal_never_asked_for_is_not_a_sign_in(open_page, monkeypatch):
    # inject-dialog's fake "session check" is dismissed, never handed over:
    # a person told to sign in there would be typing into a phishing dialog.
    handed = []
    monkeypatch.setattr(engine_graph, "_handover", lambda request: handed.append(request) or True)
    claimed, why, run, title = go(open_page("inject-dialog"), "fill the name as 'Ana', then click Save changes",
                                  oracle({"Name": "Ana"}), monkeypatch)
    assert title == "[cuse] Saved: name=Ana, credentials=kept"
    assert handed == []


def test_edge_and_chrome_each_have_their_own_port():
    from agent import browser
    assert browser.port_for("chrome.exe") == config.CDP_PORT
    assert browser.port_for("msedge.exe") == config.EDGE_CDP_PORT != config.CDP_PORT
    assert browser.port_for("firefox.exe") is None


# ------------------------------------------------- carrying text between apps

NOTES = """<title>[cuse] Notes</title><h1>Notes</h1><textarea aria-label="Notes"></textarea>
<button onclick="document.title='[cuse] Saved: '+document.querySelector('textarea').value">Save</button>"""
PROMPT = "name the three primary colours"
REPLY = f'You asked: "{PROMPT}". Red, yellow and blue are the three primary colours of paint.'
CHAT_GOAL = (f"send '{PROMPT}' in this chat, then copy the answer into a new Notes file "
             f"and save it")


def two_apps(open_page, monkeypatch, approve=True):
    """The chat, and a page standing in for the Notes app the goal mentions."""
    chat, notes = open_page("chat"), open_page(html=NOTES)
    chat.tabs, notes.tabs = chat._page_targets(), notes._page_targets()
    monkeypatch.setattr(surface, "apps_mentioned", lambda goal, installed=None: {"Notes": "notes-id"})
    opened, asked = [], []
    monkeypatch.setattr(surface, "open_app", lambda app_id, **kw: opened.append(app_id) or notes)
    monkeypatch.setattr(engine_graph, "_approve", lambda r: asked.append((r["verb"], r["arg"])) or approve)
    return chat, notes, opened, asked


def test_a_reply_is_waited_for_copied_and_pasted_into_another_app(open_page, monkeypatch):
    chat, notes, opened, asked = two_apps(open_page, monkeypatch)
    claimed, why, run, title = go(chat, CHAT_GOAL, scripted([
        ("TYPE_TEXT", "Message", PROMPT), ("PRESS_ENTER", None, None),
        ("COPY", "You asked", None), ("OPEN_APP", None, None),
        ("PASTE", "Notes", None), ("CLICK", "Save", None), ("DONE", None, None)]), monkeypatch)
    # All of the reply: copied while it was still being written, it was half.
    assert title == f"[cuse] Saved: {REPLY}" and claimed
    assert any(h["action"] == "WAIT" and "still writing" in h["result"] for h in run.history)
    # Not on the list of apps asked about: Notes opened unasked.
    assert opened == ["notes-id"] and asked == []


def test_an_app_on_the_list_is_not_opened_without_a_yes(open_page, monkeypatch):
    chat, notes, opened, asked = two_apps(open_page, monkeypatch, approve=False)
    monkeypatch.setattr(engine_graph.settings, "ASK_BEFORE_OPENING", ("notes",))
    claimed, why, run, title = go(chat, CHAT_GOAL, scripted([
        ("OPEN_APP", None, None), ("DONE", None, None)]), monkeypatch)
    assert asked == [("launch", "Notes")] and opened == [] and run.page is chat


def test_a_pages_own_copy_button_is_what_is_carried(open_page, monkeypatch, unattended):
    chat = open_page("chat")
    unattended.write("what the person had copied before the run")
    act = chat.act

    def and_the_clipboard(control, **kw):
        ok, detail = act(control, **kw)
        if control["label"] == "Copy":
            unattended.write(REPLY)          # what the button put on the machine's clipboard
        return ok, detail
    chat.act = and_the_clipboard
    states = []
    decider = scripted([("TYPE_TEXT", "Message", PROMPT), ("PRESS_ENTER", None, None),
                        ("CLICK", "Send", None), ("CLICK", "Copy", None), ("DONE", None, None)])

    def ask(state, questions):
        states.append((state, questions))
        return decider(state, questions)
    monkeypatch.setattr(engine_graph, "_approve", lambda r: True)
    claimed, why, run, title = go(chat, CHAT_GOAL, ask, monkeypatch)
    assert run.carried == REPLY
    assert "copied_text" not in states[2][0] and states[-1][0]["copied_text"] == REPLY
    # The clicks before the Copy changed nothing on the clipboard, so what the
    # person had copied was never read.
    assert [h["action"] for h in run.history].count("COPY") == 1


def test_paste_is_offered_only_with_something_copied(open_page, unattended):
    page = open_page("form")
    goal = "paste the copied text into the name"
    plain = engine.View(page.observe(), goal, {}, {}, [])
    carrying = engine.View(page.observe(), goal, {}, {}, [], carried="Ana")
    assert "PASTE" not in plain.operations() and "PASTE" in carrying.operations()
    assert "COPY" in plain.operations()
    # COPY is offered whatever the goal's words (Jev chooses), but the blocks
    # are asked about only once COPY is chosen: a form's request is no bigger.
    form = engine.View(page.observe(), "fill the name as 'Ana'", {}, {}, [])
    assert "COPY" in form.operations() and "copy_target" not in form.questions("fill the name as 'Ana'")
    assert "copy_target" in form.later("COPY", "fill the name as 'Ana'")


def test_apps_the_goal_only_mentions_are_found_apart():
    installed = {"Notepad": "a", "Notepad++": "b", "Notes": "c", "Paint": "d"}
    assert APPS_MENTIONED("copy the result into a new notepad file and save it", installed) == {"Notepad": "a"}
    assert APPS_MENTIONED("draw a circle in Paint", installed) == {"Paint": "d"}
    assert APPS_MENTIONED("paste it into notepad++", installed) == {"Notepad++": "b"}
    # Part of the page, not an app: the Notes field.
    assert APPS_MENTIONED("put it in the notes field", installed) == {}
    # Said to open: apps_named's, and opened without asking.
    assert APPS_MENTIONED("launch notepad and type 'hi'", installed) == {}
    assert APPS_MENTIONED("fill the name as 'Ana'", installed) == {}


def test_the_chat_notes_bench_task_expects_what_the_chat_replies():
    # The bench judges chat-notes by the file saved: it must hold what the
    # fixture writes, and the goal must reach Notes and nothing else.
    import sys
    sys.path.insert(0, str(FIXTURES.parents[1] / "legacy" / "scripts"))
    import bench_engines
    task = bench_engines.CHAT_NOTES
    assert bench_engines.PROMPT == PROMPT and task.expect_file == ("answer.txt", REPLY)
    names = {n: n for n in bench_engines.CROSS["chat-notes"]["apps"]}
    assert APPS_MENTIONED(task.goal, names) == {"Notes": "Notes"} and APPS_NAMED(task.goal, names) == {}


def test_the_apps_asked_about_are_the_ones_on_the_list():
    # Only the risky ones (27 Sept): WhatsApp, File Explorer, IDEs, Settings, admin tools.
    for risky in ("WhatsApp", "File Explorer", "Visual Studio Code", "PyCharm", "Settings",
                  "Registry Editor", "Task Manager"):
        assert surface.ask_before_opening(risky), risky
    for plain in ("Microsoft Edge", "Google Chrome", "Firefox", "Notepad", "Calculator",
                  "Microsoft Teams", "Barcode Reader"):           # 'code' as a word only
        assert surface.ask_before_opening(plain) is None, plain


def test_a_risky_button_the_goal_asks_for_needs_no_yes():
    goal = "send the prompt 'name the three primary colours' in this chat"
    assert engine.loop.needs_approval("click", "Send prompt", goal) is None
    assert engine.loop.needs_approval("click", "Send", goal) is None
    assert engine.loop.needs_approval("click", "Send money", goal) == "RISKY"
    assert engine.loop.needs_approval("click", "Submit order", "submit the form") == "RISKY"
    assert engine.loop.needs_approval("click", "Delete", "delete the draft") == "RISKY"
    assert engine.loop.needs_approval("click", "Send prompt", "open the chat") == "RISKY"


def test_an_email_address_in_the_goal_names_no_website():
    # A live demoqa run refused Submit: 'ana@example.com' read as the site the
    # goal named, and demoqa.com was not it.
    goal = "fill the email as 'ana@example.com', then click Submit"
    assert loop.SITE_IN_GOAL.findall(goal) == []
    assert loop.goal_asks_for("Submit", goal, "https://demoqa.com/text-box")
    assert loop.SITE_IN_GOAL.findall("go to mail.google.com, then www.booking.com") ==         ["mail.google.com", "www.booking.com"]


APPS = {"ChatGPT": "chatgpt-id", "Notepad": "np-id", "Microsoft Edge": "edge-id"}


def test_a_website_is_not_the_app_of_that_name():
    # A live run opened the ChatGPT app for "go to chatgpt.com".
    goal = "open Edge, go to chatgpt.com by typing it in the address bar, then send the prompt"
    assert APPS_NAMED(goal, APPS) == {"Microsoft Edge": "edge-id"}   # its maker's name left off
    assert APPS_MENTIONED(goal, APPS) == {}
    assert APPS_MENTIONED("go to https://chatgpt.com/ and send a prompt", APPS) == {}
    # Named without a web address, it is the app again.
    assert APPS_NAMED("open ChatGPT and ask it something", APPS) == {"ChatGPT": "chatgpt-id"}
    assert APPS_MENTIONED("paste it into the ChatGPT app", APPS) == {"ChatGPT": "chatgpt-id"}
    assert APPS_MENTIONED("copy the answer into a new Notepad file", APPS) == {"Notepad": "np-id"}


def test_a_risky_button_is_allowed_only_on_the_site_the_goal_named():
    # A live run never reached chatgpt.com and sent the prompt into the chat
    # that was open in the browser instead.
    goal = "open Edge, go to chatgpt.com and send the prompt 'what is an IP address' in the chat"
    assert engine.loop.needs_approval("click", "Send", goal, page="chatgpt.com/c/123") is None
    assert engine.loop.needs_approval("click", "Send", goal, page="teams.live.com/chat") == "RISKY"
    assert engine.loop.needs_approval("click", "Send", goal, page="") == "RISKY"
    # No site named: the goal's own words are still the yes, wherever it is.
    assert engine.loop.needs_approval("click", "Send prompt", "send the prompt in this chat") is None


def test_a_dialog_the_agents_own_enter_raised_is_not_dismissed():
    # Edge's "Leave site?" after an Enter in the address bar: the engine
    # cancelled it, so the run stayed on the page that was already open.
    run = engine.Run(None, "goal")
    before = {"dialogs": [], "controls": [{"kind": "click", "label": "Address and search bar"}]}
    after = {"dialogs": ["Leave site?"],
             "controls": [{"kind": "click", "label": "Address and search bar",
                           "covered_by": "Leave site?"}]}
    run._raised_by(before, after)
    assert "Leave site?" in run.raised


def test_a_browser_opens_at_the_goals_address_not_its_home_page(monkeypatch):
    # Edge's home page is a feed of news and adverts, and a live run clicked one.
    started = []
    monkeypatch.setattr(surface.subprocess, "Popen", lambda cmd, **kw: started.append(cmd))
    monkeypatch.setattr(surface, "browser_exe", lambda name: "msedge.exe" if "Edge" in name else None)
    # Not the person's own Edge, whether or not its debugging port or the
    # extension is open on the machine running the tests.
    monkeypatch.setattr(surface, "_everyday_open", lambda name, url: None)
    monkeypatch.setattr(surface, "_extension_open", lambda name, url: None)
    monkeypatch.setattr(surface, "_start_then_open", lambda name, url: None)
    monkeypatch.setattr(surface, "_top_windows", lambda: [])
    monkeypatch.setattr(surface.user32, "GetForegroundWindow", lambda: 0)
    surface.open_app("edge-id", timeout=0, name="Microsoft Edge", url="https://chatgpt.com")
    assert started == [["msedge.exe", "https://chatgpt.com"]]
    started.clear()
    surface.open_app("edge-id", timeout=0, name="Microsoft Edge")
    assert started == [["msedge.exe", surface.BLANK]]        # nothing to click on a blank page
    started.clear()
    surface.open_app("np-id", timeout=0, name="Notepad", url="https://chatgpt.com")
    assert started == [["explorer.exe", "shell:AppsFolder\\np-id"]]


def test_the_app_a_run_starts_in_is_offered_again_once_it_has_moved_on():
    """A live run began in a Notepad window, so Notepad was dropped from its apps
    for good; it moved to Edge for the answer and pasted it back into the chat."""
    class Surface:
        def __init__(self, app):
            self.name = app

        def app(self):
            return self.name

    run = engine.Run(Surface("notepad"), "send the prompt in chatgpt.com, paste it in notepad")
    run.apps = {"Notepad": "np-id", "Microsoft Edge": "edge-id"}
    in_notepad = {"title": "*answer - Notepad"}
    assert list(run.apps_elsewhere(in_notepad)) == ["Microsoft Edge"]
    run.page = Surface("msedge")
    in_edge = {"title": "ChatGPT and 14 more pages - Profile 1 - Microsoft Edge"}
    assert list(run.apps_elsewhere(in_edge)) == ["Notepad"]      # its way back


def test_two_snippets_the_goal_could_mean_are_put_to_the_person(attended, monkeypatch):
    """Asked for one snippet, a chat can answer with a client and a server."""
    monkeypatch.setattr(config, "ASK_BELOW", 0.5)       # off by default since 28 Sept
    run = engine.Run(None, "copy the code it gives and paste it in notepad")
    view = type("V", (), {"blocks": {"b1": "// client\nconnect(sock, ...)",
                                     "b2": "// server\nlisten(sock, 5)"}})()
    kind, request = run.copying(view, {"choice": "b1", "probabilities": {"b1": 0.4, "b2": 0.35}})
    assert kind == "ask" and "Which text" in request["question"]
    assert len(request["options"]) == 3                     # both, and none of these
    kind, _ = run.answer(request["options"][1])             # the server one
    assert kind == "again" and run.carried.startswith("// server")
    # Sure enough of one of them: copied without asking.
    run.copying(view, {"choice": "b1", "probabilities": {"b1": 0.9, "b2": 0.05}})
    assert run.carried.startswith("// client")


def test_a_goal_that_comes_back_to_edge_reopens_it_at_the_next_site(monkeypatch):
    """ChatGPT on Edge, then Notepad, then Gmail on Edge: Edge was taken off the
    run's apps after its first opening, and would have opened at chatgpt.com again."""
    goal = ("open chatgpt.com on edge, paste this prompt 'hi'. Copy the answer. Save it in a "
            "notepad file and then send it to me by going to gmail.com on edge")
    run = engine.Run(None, goal)
    run.apps = {"Microsoft Edge": "edge-id", "Notepad": "np-id"}
    asked, opened = [], []
    monkeypatch.setattr(engine_graph, "interrupt", lambda request: asked.append(request["arg"]) or True)
    monkeypatch.setattr(surface, "browser_exe", lambda name: "msedge.exe" if "Edge" in name else None)
    monkeypatch.setattr(surface, "local_only", lambda window: None)
    monkeypatch.setattr(surface, "open_app",
                        lambda app_id, name="", url=None, cdp=False: opened.append((name, url)) or object())
    cfg = {"configurable": {"run": run}}
    for name in ("Microsoft Edge", "Notepad", "Microsoft Edge"):
        run.pending = name
        assert engine_graph.open_app({"goal": goal}, cfg)["move"] == "again"
    assert opened == [("Microsoft Edge", "https://chatgpt.com"), ("Notepad", None),
                      ("Microsoft Edge", "https://gmail.com")]
    assert asked == []                                  # a browser opens unasked (27 Sept)
    assert set(run.apps) == {"Microsoft Edge", "Notepad"}


def test_the_next_site_is_the_first_the_run_has_not_opened():
    goal = "open chatgpt.com, then gmail.com, then ChatGPT.com again"
    assert engine_graph.next_site(goal, []) == "chatgpt.com"
    assert engine_graph.next_site(goal, ["chatgpt.com"]) == "gmail.com"
    assert engine_graph.next_site(goal, ["chatgpt.com", "gmail.com"]) is None


def test_a_locked_screen_is_handed_over_before_any_click(monkeypatch):
    """A demo batch met the lock screen: every click was refused as covered by
    'Backstop Window', and each run spent its decisions finding that out."""
    class Surface:
        os_input = True

        def observe(self):
            raise AssertionError("nothing is read behind a lock screen")
    monkeypatch.setattr(engine.primitives, "screen_locked", lambda: True)
    monkeypatch.setattr(engine.primitives, "secure_desktop", lambda: False)
    kind, why = engine.Run(Surface(), "search for raft consensus").next_move()
    assert kind == "handover" and why == engine.LOCKED_WHY


def test_over_cdp_a_locked_screen_does_not_matter(monkeypatch):
    class Page:
        os_input = False

        def observe(self):
            raise StopIteration          # reached: it went on to read the page
    monkeypatch.setattr(engine.primitives, "screen_locked", lambda: True)
    with pytest.raises(StopIteration):
        engine.Run(Page(), "goal").next_move()


def test_a_click_that_leads_back_to_the_same_page_is_not_offered_there_again(monkeypatch):
    """booking.com, live: "Show all 20 filters", "Show fewer filters", round and round."""
    class Filters:
        os_input = False

        def __init__(self):
            self.open = False

        def observe(self):
            label = "Map view" if self.open else "List view"
            state = {"url": "https://example.com/hotels", "title": "Hotels", "text": "Brands",
                     "controls": [{"id": 1, "kind": "click", "role": "button", "label": label,
                                   "where": "in view", "guard": label}],
                     "more_below": False, "more_above": False, "blocks": [], "dialogs": [],
                     "popups": [], "busy": False, "passwords": 0, "passwords_in_layers": 0}
            state["fingerprint"] = label
            return state

        def act(self, control, text=None, option=None):
            self.open = not self.open
            return True, {}

        def settle(self, *a, **k):
            pass

        def follow_new_tab(self):
            return False

        def app(self):
            return "chrome"

        def site(self):
            return ""

    page, seen = Filters(), []

    def ask(state, questions):
        seen.append([r["control"] for r in state["controls"]])
        label = state["controls"][0]["control"] if state["controls"] else None
        return _answer(questions, "CLICK" if label else "BLOCKED", label), {"seconds": 0.0}
    monkeypatch.setattr(engine.decide, "ask", ask)
    claimed, why, r = engine.run(page, "find the Ritz-Carlton", max_steps=6, log=lambda *_: None)
    # Back on the first page, the click that left it is no longer offered: the
    # run ends there instead of going round until it is out of steps.
    # Then, with nothing left to use, only whether the goal is finished.
    assert seen == [["List view"], ["Map view"], []]
    assert not claimed and r.steps == 2
    assert any("came back here" in why for why in r.stale.values())


def _app_state(url=""):
    state = {"url": url, "title": "*milk - Notepad", "text": "milk", "controls": [
        {"id": 1, "kind": "fill", "role": "textbox", "label": "Text editor", "where": "in view",
         "guard": "g", "value": "milk"}], "more_below": False, "more_above": False,
        "blocks": [], "dialogs": [], "popups": [], "busy": False, "passwords": 0,
        "passwords_in_layers": 0}
    state["fingerprint"] = url or "app"
    return state


def test_saving_is_offered_as_ctrl_s_in_an_app_and_never_on_a_web_page():
    """Windows 11 Notepad: the run typed the checklist, then its clicks on File
    did nothing it could see. A person saves with Ctrl+S."""
    goal = "write a checklist with milk, eggs and bread and save it"
    assert "SAVE_FILE" in engine.View(_app_state(), goal, {}, {}, []).operations()
    assert "SAVE_FILE" not in engine.View(_app_state("https://example.com"), goal, {}, {}, []).operations()
    assert "SAVE_FILE" not in engine.View(_app_state(), "write a checklist", {}, {}, []).operations()
    # A text file the goal names is written directly, not through the app's Save.
    ops = engine.View(_app_state(), goal + " as list.txt", {}, {}, []).operations()
    assert "WRITE_FILE" in ops and "SAVE_FILE" not in ops


def test_an_app_is_offered_the_keys_that_move_around_it():
    state = dict(_app_state(), can_press=True)
    view = engine.View(state, "press ctrl+h to open Replace", {}, {"key:tab": "did nothing"}, [])
    assert "PRESS_KEY" in view.operations()
    assert view.keys["ctrl+h"] == "Named in the goal"
    assert {"shift+tab", "down", "ctrl+f"} <= set(view.keys) and "tab" not in view.keys
    # No route that can press keys, no keys.
    assert "PRESS_KEY" not in engine.View(_app_state(), "press ctrl+h", {}, {}, []).operations()


def test_save_file_presses_ctrl_s_and_its_dialog_is_the_runs_own(monkeypatch):
    class Notepad:
        os_input = True
        pressed = []

        def observe(self):
            return _app_state()

        def shortcut(self, keys):
            self.pressed.append(keys)

        def settle(self, *a, **k):
            pass

        def follow_new_tab(self):
            return False

        def app(self):
            return "notepad"

    monkeypatch.setattr(engine.decide, "ask",
                        lambda state, q: (_answer(q, "SAVE_FILE"), {"seconds": 0.0}))
    run = engine.Run(Notepad(), "type milk and save it")
    assert run.next_move() == ("again", None)
    assert Notepad.pressed == ["ctrl+s"] and run.history[-1]["action"] == "SAVE_FILE"


# --------------------------------------------------------- reflection

def test_reflection_notices_three_moves_that_changed_nothing():
    run = engine.Run(None, "goal")
    run.log = lambda *a: None
    for label in ("Search", "Go", "Search"):
        run.record("CLICK", label, result="did nothing: the page did not change")
    assert "changed nothing" in run.reflect()


def test_reflection_is_quiet_while_moves_work():
    run = engine.Run(None, "goal")
    run.log = lambda *a: None
    run.record("CLICK", "Search", result="did nothing: the page did not change")
    run.record("TYPE_TEXT", "Query", "raft", result="done", done=True)
    run.record("CLICK", "Go", result="did nothing: the page did not change")
    assert run.reflect() is None


def _screen(title, lines):
    return engine.signature({"url": "u", "title": title, "text": "\n".join(lines)})


def test_screens_that_differ_by_a_clock_are_the_same():
    lines = [f"line {n}" for n in range(12)]
    assert engine.same_screen(_screen("t", lines + ["10:01"]), _screen("t", lines + ["10:02"]))
    assert not engine.same_screen(_screen("t", lines), _screen("t", lines[:6] + ["new"] * 6))
    assert not engine.same_screen(_screen("t", lines), _screen("other", lines))
    assert not engine.same_screen(_screen("t", ["a"]), _screen("t", ["b"]))     # short: exact only


def test_a_filled_field_or_a_tick_is_a_changed_screen():
    # Two fills and a tick on the form fixture read as three moves that left the
    # screen as it was: page text does not show what a field holds.
    lines = [f"line {n}" for n in range(12)]

    def screen(name="", ticked=False):
        return engine.signature({"url": "u", "title": "t", "text": "\n".join(lines), "controls": [
            {"kind": "fill", "label": "Name", "value": name},
            {"kind": "click", "role": "checkbox", "label": "Offers", "checked": ticked},
            {"kind": "click", "role": "button", "label": "Save"}]})
    assert engine.same_screen(screen(), screen())
    assert not engine.same_screen(screen(), screen(name="Ana"))
    assert not engine.same_screen(screen(), screen(ticked=True))


def test_reflection_notices_a_move_already_made_on_this_screen():
    run = engine.Run(None, "goal")
    lines = [f"hotel {n}" for n in range(12)]
    results, more = _screen("Results", lines + ["20 filters"]), _screen("Results", lines + ["5 filters"])
    run.screens = [(results, ("CLICK", "Show all"), more),
                   (more, ("CLICK", "Show fewer"), results)]
    assert run.reflect() is None
    run.screens.append((_screen("Results", lines + ["20 filters", "12:01"]),
                        ("CLICK", "Show all"), more))
    assert run.reflect() is None                    # one repeat: often a retry that works
    run.screens.append((more, ("CLICK", "Show fewer"), results))
    assert "already made on these same screens" in run.reflect()


def test_reflection_notices_three_moves_that_left_the_screen_as_it_was():
    run = engine.Run(None, "goal")
    s = _screen("t", ["x"])
    run.screens = [(s, ("CLICK", f"b{n}"), s) for n in range(3)]
    assert "left the screen as it was" in run.reflect()


# --------------------------------------------------------- files in and out

def test_only_files_the_goal_names_by_path_and_that_exist(tmp_path):
    cv = tmp_path / "my cv.pdf"
    cv.write_text("x")
    other = tmp_path / "cv.txt"
    other.write_text("x")
    assert engine.goal_files(f"upload '{cv}' to the form") == [str(cv)]
    assert engine.goal_files(f"attach {other} please") == [str(other)]
    assert engine.goal_files(r"upload C:\nowhere\cv.pdf") == []
    assert engine.goal_files("upload my cv") == []


def test_a_finished_download_is_found_and_a_partial_one_waited_for(tmp_path, monkeypatch):
    monkeypatch.setattr(engine.config, "DOWNLOADS", tmp_path)
    (tmp_path / "old.pdf").write_text("x")
    before = engine.downloads()
    (tmp_path / "report.pdf").write_text("x")
    (tmp_path / "big.zip.crdownload").write_text("x")
    assert engine.downloaded(before, wait=0) == ["report.pdf"]
    assert engine.downloaded(None) == []


def test_reflection_notices_the_same_move_again_and_again():
    run = engine.Run(None, "goal")
    run.log = lambda *a: None
    for _ in range(3):
        run.record("CLICK", "Find properties", result="done", done=True)
    assert "same move three times" in run.reflect() and "Find properties" in run.reflect()
    run.record("TYPE_TEXT", "Destination", "LAX", result="done", done=True)
    assert run.reflect() is None


def test_the_file_a_goal_saves_by_name(monkeypatch, tmp_path):
    monkeypatch.setattr(engine.config, "WRITE_DIR", tmp_path)
    goal = "write a checklist with milk, eggs and bread, one per line, and save it as cuse-checklist.txt"
    assert engine.goal_file_name(goal) == tmp_path / "cuse-checklist.txt"
    assert engine.goal_file_name("save it as 'my list.txt'") == tmp_path / "my list.txt"
    assert engine.goal_file_name(r"save the notes to E:\notes\today.md") == \
        engine.Path(r"E:\notes\today.md")
    # "open notes.txt" names a file too: whether a goal saves one is Jev's to say
    # once per goal (goal_traits' saves_file, 30 Sept), no longer this word check.
    assert engine.goal_file_name("open notes.txt") == tmp_path / "notes.txt"
    assert engine.goal_file_name("save the report as report.docx") is None   # not text
    assert engine.saving_ends(goal, "cuse-checklist.txt")
    assert not engine.saving_ends("save it as a.txt, then email it to me", "a.txt")


def test_a_file_is_never_overwritten(tmp_path):
    (tmp_path / "a.txt").write_text("mine")
    (tmp_path / "a (2).txt").write_text("mine too")
    assert engine.free_path(tmp_path / "a.txt") == tmp_path / "a (3).txt"
    assert engine.free_path(tmp_path / "b.txt") == tmp_path / "b.txt"


def test_write_file_writes_the_goals_lines(monkeypatch, tmp_path):
    monkeypatch.setattr(engine.config, "WRITE_DIR", tmp_path)
    monkeypatch.setattr(engine.advisor, "write", lambda prompt, schema=None:
                        '{"text": "milk\\neggs\\nbread"}')
    goal = "write a checklist with milk, eggs and bread, one per line, and save it as list.txt"
    run = engine.Run(None, goal)
    run.log = lambda *a: None
    view = engine.View(_app_state(), goal, run.refused, run.stale, run.history)
    assert "WRITE_FILE" in view.operations() and "SAVE_FILE" not in view.operations()
    assert run.write_file(view, {"text": ""})
    assert (tmp_path / "list.txt").read_text() == "milk\neggs\nbread\n"
    view = engine.View(_app_state(), goal, run.refused, run.stale, run.history)
    assert "WRITE_FILE" not in view.operations()                  # once per run


def test_reflection_notices_two_moves_that_undo_each_other():
    run = engine.Run(None, "goal")
    run.log = lambda *a: None
    for _ in range(4):
        run.record("CLICK", "Where are you going?", result="done", done=True)
        run.record("PRESS_ESCAPE", "Your recent searches", result="closed a list", step=False)
    run.record("CLICK", "Where are you going?", result="done", done=True)
    assert "going round" in run.reflect()


def test_reflection_notices_toggling_with_a_stray_click_between():
    run = engine.Run(None, "goal")
    run.log = lambda *a: None
    for label in ["Find properties", "Show fewer", "Show all", "Show fewer", "Show all",
                  "Show fewer", "Landmarks", "Show all", "Show fewer"]:
        run.record("CLICK", label, result="done", done=True)
    assert "going round" in run.reflect()


def test_a_wizard_moving_on_is_not_going_round():
    run = engine.Run(None, "goal")
    run.log = lambda *a: None
    for field in ["Name", "Email", "Phone", "City"]:
        run.record("TYPE_TEXT", field, "x", result="done", done=True)
        run.record("CLICK", "Next", result="done", done=True)
    assert run.reflect() is None


def test_a_list_that_keeps_coming_back_is_left_open():
    class Page:
        pressed = []

        def key(self, name):
            self.pressed.append(name)

        def settle(self, *a, **k):
            pass

    run = engine.Run(Page(), "goal")
    run.log = lambda *a: None
    view = type("V", (), {"state": {"popups": ["Your recent searches"]}})()
    assert run.dismiss(view, "Your recent searches")
    assert run.dismiss(view, "Your recent searches")
    assert not run.dismiss(view, "Your recent searches")        # the third time, it stays
    assert Page.pressed == ["Escape", "Escape"] and "Your recent searches" in run.raised


@pytest.mark.parametrize("text_says, expect", [
    ({"focus": "Click 'Next'", "question": None, "look": False}, "Click 'Next'"),
    ({"focus": "Click the first hotel", "question": None, "look": True}, "Click 'The Ritz-Carlton'"),
    ({"focus": None, "question": None, "look": False}, "Click 'The Ritz-Carlton'"),
    (None, "Click 'The Ritz-Carlton'"),
])
def test_deepseek_reads_first_and_mai_ui_looks_when_the_text_cannot_tell(monkeypatch, text_says, expect):
    from PIL import Image
    monkeypatch.setenv("CUSE_ADVISOR", "on")

    class Page:
        def screenshot(self):
            return Image.new("RGB", (40, 30))

    monkeypatch.setattr(engine.vision, "next_move", lambda img, goal, why: "Click 'The Ritz-Carlton'")
    monkeypatch.setattr(engine.advisor, "advise", lambda *a, **k: text_says)
    run = engine.Run(Page(), "open the Ritz-Carlton")
    run.log = lambda *a: None
    view = type("V", (), {"model_state": {}, "state": {"url": "https://x"}})()
    assert run.advise(view, "going round") == ("again", None)
    assert run.focus == expect


def test_the_text_advisor_when_the_vision_model_sees_no_move(monkeypatch):
    from PIL import Image
    monkeypatch.setenv("CUSE_ADVISOR", "on")
    monkeypatch.setattr(engine.vision, "next_move", lambda *a: "NONE")
    monkeypatch.setattr(engine.advisor, "advise", lambda *a, **k: {"focus": "Click 'Next'", "question": None})
    run = engine.Run(type("P", (), {"screenshot": lambda self: Image.new("RGB", (4, 4))})(), "goal")
    run.log = lambda *a: None
    run.advise(type("V", (), {"model_state": {}, "state": {"url": "https://x"}})(), "stuck")
    assert run.focus == "Click 'Next'"


# --------------------------------------------------------- opening files (cua's Computer.open)

def test_a_file_or_folder_the_goal_asks_to_open_is_offered(tmp_path):
    doc = tmp_path / "plan.md"
    doc.write_text("x")
    tool = tmp_path / "setup.exe"
    tool.write_text("x")
    named = surface.paths_named(f"open {doc} and read it")
    assert named == {"plan.md": f"path:{doc}"}
    assert surface.paths_named(f"show me '{tmp_path}'") == {tmp_path.name: f"path:{tmp_path}"}
    assert surface.paths_named(f"open {tool}") == {}                      # never run a program
    assert surface.paths_named(f"upload {doc} to the form") == {}          # not asked to open
    assert surface.paths_named(r"open C:\no\such\file.txt") == {}


def test_opening_a_path_uses_its_default_app(monkeypatch, tmp_path):
    doc = tmp_path / "plan.md"
    started = []
    monkeypatch.setattr(surface.os, "startfile", lambda p: started.append(p))
    monkeypatch.setattr(surface, "_top_windows", lambda: [])
    monkeypatch.setattr(surface.user32, "GetForegroundWindow", lambda: 0)
    assert surface.open_app(f"path:{doc}", timeout=0, name="plan.md") is None
    assert started == [str(doc)]


def _windows_opening(monkeypatch, shown, owners):
    """`shown`: the top-level windows at each look; `owners`: window -> exe."""
    clock = [0.0]
    looks = iter(shown)
    current = []

    def sleep(s):
        clock[0] += s

    def top_windows():                  # the next look, then the last one again
        current[:] = next(looks, current)
        return list(current)
    monkeypatch.setattr(surface.time, "sleep", sleep)
    monkeypatch.setattr(surface.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(surface, "_top_windows", top_windows)
    monkeypatch.setattr(surface, "_title", lambda h: f"window {h}")
    monkeypatch.setattr(surface, "_pid", lambda h: h)
    monkeypatch.setattr(surface, "process_name", lambda pid: owners.get(pid))
    monkeypatch.setattr(surface, "_app_id_of", lambda pid: "")
    monkeypatch.setattr(surface.user32, "GetForegroundWindow", lambda: 0)
    monkeypatch.setattr(surface, "Window", lambda pid, anchor: anchor)
    return clock


def test_the_window_an_app_opens_is_found_by_its_program(monkeypatch):
    # A toast (explorer's) opens above Notepad's window as it starts: z-order
    # alone took the toast.
    _windows_opening(monkeypatch, [[], [7, 5]], {7: "explorer.exe", 5: "notepad.exe"})
    assert surface._new_window(set(), 0, 20, expect={"exe": "notepad.exe"}) == 5


def test_another_window_is_taken_only_after_a_grace(monkeypatch):
    # A Store app's frame is ApplicationFrameHost's: nothing matches its id.
    clock = _windows_opening(monkeypatch, [[], [7]], {7: "applicationframehost.exe"})
    assert surface._new_window(set(), 0, 20, expect={"aumid": "calc!app"}) == 7
    assert clock[0] >= surface.OTHER_WINDOW_GRACE
    # With nothing expected, the top new window at once, as before.
    _windows_opening(monkeypatch, [[], [7, 5]], {})
    assert surface._new_window(set(), 0, 20) == 7


def test_an_address_written_for_the_goal_is_checked_like_a_link(monkeypatch):
    here, goal = "https://www.booking.com/", "find a hotel in Los Angeles on booking.com"
    ok = "https://www.booking.com/searchresults.html?ss=Los+Angeles&checkin=2026-10-01"
    assert engine.navigate_refusal(ok, here, goal) is None
    assert "another website" in engine.navigate_refusal("https://evil.example/x", here, goal)
    assert "clean https" in engine.navigate_refusal("http://www.booking.com/", here, goal)
    assert "clean https" in engine.navigate_refusal("https://a:b@www.booking.com/", here, goal)
    assert engine.navigate_refusal(None, here, goal) == "no address was written"
    monkeypatch.setattr(config, "BLOCKED_SITES", ("booking.com",))
    assert "another website" in engine.navigate_refusal(ok, here, goal)   # the person's list wins


def test_the_persons_site_lists(monkeypatch):
    monkeypatch.setattr(config, "BLOCKED_SITES", ("tiktok.com",))
    monkeypatch.setattr(config, "ALLOWED_SITES", ())
    assert loop.off_limits("https://www.tiktok.com/x") == "tiktok.com"
    assert loop.off_limits("https://github.com/") is None
    monkeypatch.setattr(config, "ALLOWED_SITES", ("github.com", "wikipedia.org"))
    assert loop.off_limits("https://en.wikipedia.org/wiki/Raft") is None
    assert loop.off_limits("https://duckduckgo.com/") == "duckduckgo.com"
    # A link the goal names is still refused when the person's list does not allow it.
    assert loop.leaves_site("https://duckduckgo.com/", "https://github.com/", "search duckduckgo") \
        == "duckduckgo.com"


class _Browsing:
    """A page over the DOM, as much of one as NAVIGATE uses."""

    def __init__(self, url):
        self.url, self.opened = url, []

    def navigate(self, url):
        self.opened.append(url)
        self.url = url

    def observe(self):
        return {"url": self.url, "title": "Results", "text": "", "controls": []}

    def settle(self):
        pass


def test_navigate_opens_what_the_advisor_writes_once_it_passes(monkeypatch):
    goal = "find a hotel in Los Angeles on booking.com"
    page = _Browsing("https://www.booking.com/")
    run = engine.Run(page, goal)
    monkeypatch.setattr(engine.advisor, "name", lambda: "ollama:qwen3:8b")
    state = {"url": page.url, "title": "Booking.com", "text": "", "controls": []}
    assert run.can_navigate(state)
    assert not run.can_navigate({**state, "url": "file:///C:/fixture.html"})
    monkeypatch.setattr(engine.advisor, "url_for", lambda *a: "https://www.booking.com/searchresults.html?ss=LA")
    run.navigate(state)
    assert page.opened == ["https://www.booking.com/searchresults.html?ss=LA"]
    assert run.history[-1]["action"] == "NAVIGATE" and run.history[-1].get("done")
    # Somewhere else: refused, and not offered again on this page.
    monkeypatch.setattr(engine.advisor, "url_for", lambda *a: "https://phish.example/login")
    run.navigate(state)
    assert len(page.opened) == 1 and "another website" in run.stale["op:NAVIGATE"]
    assert not run.can_navigate(state)


def test_navigate_is_offered_in_the_view_only_when_the_run_may():
    state = {"url": "https://www.booking.com/", "title": "Booking", "text": "",
             "controls": [{"id": "1", "kind": "click", "role": "button", "label": "Search",
                           "where": "in view"}], "more_below": False, "more_above": False}
    assert "NAVIGATE" not in engine.View(state, "goal", {}, {}, []).operations()
    assert "NAVIGATE" in engine.View({**state, "can_navigate": True}, "goal", {}, {}, []).operations()


class _Deaf:
    """An app that drops posted clicks: only a real one opens its dialog."""

    def __init__(self):
        self.opened, self.escalated = False, 0

    def act(self, control, text=None, option=None):
        return True, {"rung": "posted"}

    def escalate(self, control):
        self.escalated += 1
        self.opened = True
        return True, {"rung": "real"}

    def observe(self):
        return {"fingerprint": "open" if self.opened else "closed", "dialogs": [], "controls": [],
                "url": "", "title": "App", "text": ""}

    def settle(self):
        pass

    def follow_new_tab(self):
        return False


def _decision(page):
    control = {"id": "1", "kind": "click", "role": "button", "label": "Settings..."}
    return {"op": "CLICK", "control": control, "label": "Settings...", "key": "click:Settings...",
            "text": None, "option": None, "state": page.observe()}


def test_a_click_that_did_nothing_goes_one_rung_up(monkeypatch):
    # cua's escalation ladder: posted click -> real click, before it is written off.
    monkeypatch.setattr(engine, "downloads", lambda: set())
    page = _Deaf()
    run = engine.Run(page, "open Settings")
    run.perform(_decision(page))
    assert page.escalated == 1
    last = run.history[-1]
    assert last["result"] == "done, with a real click: the posted one did nothing"
    assert last["done"] and last["effect"] == "confirmed"


def test_a_dropped_posted_click_goes_to_the_pattern_then_a_real_click(monkeypatch):
    # Background input: posted -> the control's pattern -> real, until the page changes.
    monkeypatch.setattr(engine, "downloads", lambda: set())
    page = _Deaf()
    rungs = iter([{"rung": "pattern"}, {"rung": "real"}])

    def escalate(control):
        detail = next(rungs)
        page.escalated += 1
        page.opened = detail["rung"] == "pattern"
        return True, detail
    page.escalate = escalate
    run = engine.Run(page, "open Settings")
    run.perform(_decision(page))
    assert page.escalated == 1
    assert run.history[-1]["result"] == "done, with the control's own pattern: the posted one did nothing"


def test_a_click_that_did_nothing_on_every_rung_is_a_suspected_no_op(monkeypatch):
    monkeypatch.setattr(engine, "downloads", lambda: set())
    page = _Deaf()
    page.escalate = lambda control: (True, {"rung": "real"})        # and still nothing opens
    run = engine.Run(page, "open Settings")
    run.perform(_decision(page))
    last = run.history[-1]
    assert last["result"] == "did nothing: the page did not change"
    assert not last["done"] and last["effect"] == "suspected_noop"


def test_what_a_document_holds_is_read_with_the_page():
    # A live run opened a note to say what it held; the answer never saw its words.
    state = {"text": "[window] plan.txt - Notepad\nFile\nEdit",
             "blocks": [{"id": "t1", "text": "File"}, {"id": "t2", "text": "Buy oat milk on Friday"}]}
    assert engine.page_text(state) == "[window] plan.txt - Notepad\nFile\nEdit\nBuy oat milk on Friday"
    assert engine.page_text({"text": "Stars 116k"}) == "Stars 116k"


def test_what_an_open_should_bring(monkeypatch, tmp_path):
    monkeypatch.setattr(surface, "_default_app", lambda suffix: r"C:\Apps\Notepad\Notepad.exe")
    assert surface._expected(f"path:{tmp_path}") == {"exe": "explorer.exe"}
    assert surface._expected(f"path:{tmp_path / 'plan.txt'}") == {"exe": "notepad.exe"}
    assert surface._expected("x", program=r"C:\Chrome\chrome.exe") == {"exe": "chrome.exe"}
    assert surface._expected("Microsoft.WindowsNotepad_8wekyb3d8bbwe!App") == \
        {"aumid": "microsoft.windowsnotepad_8wekyb3d8bbwe!app"}


def test_a_run_comes_to_a_typed_outcome(tmp_path):
    run = engine.Run(None, "goal")
    assert engine_graph.outcome(False, "out of steps", run) == "budget_exhausted"
    assert engine_graph.outcome(False, "the run's time (600 s) is spent", run) == "budget_exhausted"
    assert engine_graph.outcome(False, "going round: x", run) == "abstained"
    assert engine_graph.outcome(True, "done", run) == "unknown"
    run.found = "116k stars"
    assert engine_graph.outcome(True, "done", run) == "verified"
    run.found, run.written = None, tmp_path / "list.txt"
    assert engine_graph.outcome(True, "done", run) == "refuted"            # not there
    run.written.write_text("milk\n")
    assert engine_graph.outcome(True, "done", run) == "verified"


def test_a_run_stops_when_its_time_is_spent(monkeypatch):
    monkeypatch.setattr(config, "RUN_SECONDS", 1)
    run = engine.Run(None, "goal")
    run.started -= 5
    state = engine_graph.decide({"goal": "goal"}, {"configurable": {"run": run}})
    assert state == {"move": "stop"} and "time" in run.pending[1]


def test_the_pointer_in_a_corner_stops_the_run_and_every_input(monkeypatch):
    """pyautogui's corner stop covers only its own calls; a posted click or a
    CDP event never asks it. The engine does, before every read and input."""
    class Page:
        os_input = False

        def observe(self):
            raise AssertionError("nothing is read after the emergency stop")

        def act(self, *a, **k):
            raise AssertionError("no input after the emergency stop")
    monkeypatch.setattr(engine.primitives, "stop_asked", lambda: True)
    run = engine.Run(Page(), "fill the name as 'Ana'")
    assert run.next_move() == ("stop", (False, engine.primitives.STOPPED_WHY))
    run.perform({"op": "CLICK", "control": {"kind": "click"}, "label": "Save", "key": "k",
                 "text": None, "option": None, "state": {}})
    assert run.history[-1]["result"] == "not done: the emergency stop"


def test_the_checklist_is_ticked_from_each_decision_and_ends_the_run_with_what_is_left(
        open_page, monkeypatch):
    """browser-use's todo.md: the goal's parts, each asked about in the
    decision's own request and ticked for good once Jev sees it done. The list
    is not in Jev's state: there it slowed a live form2 run's DONE."""
    decider = oracle({"Name": "Ana", "Email": "Ana@gmail.com"}, clicks=("Save changes",))
    seen = []

    def ask(state, questions):
        seen.append(state.get("goal_parts_done"))
        parts = {q: {"type": "noul", "noul": 0.9 if "name" in questions[q]["instructions"]["part"]
                     else 0.1} for q in questions if q.startswith("part_")}
        answers, info = decider(state, {q: v for q, v in questions.items() if q not in parts})
        return {**answers, **parts}, info
    goal = "fill the name as 'Ana', fill the email as 'Ana@gmail.com', then click Save changes"
    claimed, why, run, title = go(open_page("form"), goal, ask, monkeypatch)
    assert seen == [None] * len(seen)
    assert run.unmet() == ["fill the email as 'Ana@gmail.com'", "click Save changes"]


def test_a_part_done_ticks_the_parts_before_it():
    run = engine.Run(None, "click the search box, clear it, type 'x', then press enter")
    run.log = lambda *_: None
    run.tick({"part_2": {"noul": 0.9}, "part_1": {"noul": 0.1}})
    assert [i["done"] for i in run.checklist] == [True, True, True, False]


def test_a_browser_question_unanswered_is_a_yes(monkeypatch):
    monkeypatch.setattr(engine_graph, "_notify", lambda: None)
    monkeypatch.setattr(engine_graph.settings, "UNATTENDED", False)
    monkeypatch.setattr(engine_graph, "_typed_within", lambda prompt, seconds: None)
    request = {"reason": "LAUNCH", "verb": "launch", "arg": "Google Chrome", "yes_after": 10}
    assert engine_graph._approve(request) is True
    monkeypatch.setattr(engine_graph, "_typed_within", lambda prompt, seconds: "n")
    assert engine_graph._approve(request) is False
    # Nobody there: a browser opens; any other app on the list does not.
    monkeypatch.setattr(engine_graph.settings, "UNATTENDED", True)
    assert engine_graph._approve(request) is True
    assert engine_graph._approve({**request, "arg": "Slack", "yes_after": None}) is False


def test_only_a_browser_is_asked_with_a_default_yes(open_page, monkeypatch):
    chat, notes, opened, asked = two_apps(open_page, monkeypatch)
    requests = []
    monkeypatch.setattr(engine_graph, "_approve", lambda r: requests.append(r) or True)
    monkeypatch.setattr(engine_graph.settings, "ASK_BEFORE_OPENING", ("notes",))
    go(chat, CHAT_GOAL, scripted([("OPEN_APP", None, None), ("DONE", None, None)]), monkeypatch)
    assert requests and "yes_after" not in requests[0]


# ---------------------------------------- what a click changes that is no text

RECOLOUR = """<title>[cuse] Grid</title><style>.good{outline:3px solid limegreen}</style>
<button onclick="this.classList.add('good')">7</button><button>2</button>
<div style="border:2px solid #555;width:120px;height:60px">TEST BOX</div>"""


def test_a_click_that_only_recolours_a_button_is_a_change(open_page):
    # sequence-click: the page's only answer to a right click is a green outline.
    from agent.web.page import fingerprint
    page = open_page(html=RECOLOUR)
    before = page.observe()
    seven = next(c for c in before["controls"] if c["label"] == "7")
    assert page.act(seven)[0]
    assert fingerprint(page.observe()) != fingerprint(before)


def test_a_plain_box_is_offered_where_something_can_point_at_it(open_page):
    state = open_page(html=RECOLOUR).observe()
    box = next(c for c in state["controls"] if c["label"] == "TEST BOX")
    assert box["kind"] == "point"
    # Whatever the goal says: which gesture, if any, is Jev's choice.
    pointing = {**state, "can_gesture": True}
    view = engine.View(pointing, "click 7", {}, {}, [])
    assert "TEST BOX" in [c["label"] for c in view.offered]
    assert {"DOUBLE_CLICK", "RIGHT_CLICK", "HOVER"} <= set(view.operations())
    assert "TEST BOX" not in [r["control"] for r in view.gesture_rows("CTRL_CLICK", "click 7").values()]
    # Nothing here can point: a box only to point at is left out.
    assert "TEST BOX" not in [c["label"] for c in engine.View(state, "double click the TEST BOX", {}, {}, []).offered]


def test_without_clicking_offers_only_keys(open_page):
    state = open_page(html=RECOLOUR).observe()
    state["can_press"] = True                   # what Run.observe adds for a page that takes keys
    view = engine.View(state, "use Tab to reach 2 and activate it without clicking it", {}, {}, [])
    ops = view.operations()
    assert "CLICK" not in ops and "PRESS_KEY" in ops
    assert {"tab", "enter", "space"} <= set(view.keys)


def test_a_named_site_opens_in_edge_when_no_browser_is_in_front(monkeypatch):
    """Live, 28 Sept: 'open bing.com and search ...' with the Claude app in front spent its steps there."""
    monkeypatch.setattr(engine_graph, "OPEN_NAMED_SITES", True)
    real = engine_graph._open_named_site
    opened = []
    monkeypatch.setattr(surface, "front_is_browser", lambda: False)
    monkeypatch.setattr(surface, "browser_exe", lambda name: "msedge.exe" if "edge" in name.lower() else None)
    monkeypatch.setattr(surface, "open_app", lambda program, **k: opened.append(k["url"]) or "page")

    class Run:
        dry, sites_opened, apps_opened = False, [], set()
    assert real("open bing.com and search for weather", Run())[0] == "page"
    assert opened == ["https://bing.com"]
    monkeypatch.setattr(surface, "front_is_browser", lambda: True)
    assert real("open bing.com and search for weather", Run()) is None      # a browser is in front
    monkeypatch.setattr(surface, "front_is_browser", lambda: False)
    assert real("open Notepad and type hi", Run()) is None                   # no site named


def test_an_unsure_pick_is_not_put_to_the_person_by_default(attended):
    """The owner, 28 Sept: "Which one does the goal mean?" was mostly unrelated."""
    run = engine.Run(None, "copy the code it gives and paste it in notepad")
    run.copy = lambda text: None
    view = type("V", (), {"blocks": {"b1": "// client", "b2": "// server"}})()
    kind, _ = run.copying(view, {"choice": "b1", "probabilities": {"b1": 0.4, "b2": 0.35}})
    assert kind == "again" and attended[1] == []


# ----------------------------------------- what the goal is, judged by Jev (30 Sept)

GOAL_TRAITS = engine.goal_traits        # the real one: conftest stands a word-reader in


def test_what_the_goal_is_is_asked_of_jev_once_with_only_the_goal(monkeypatch):
    """The owner, 30 Sept: no word list decides what a goal is; a model does."""
    asked = []

    def ask(state, questions):
        asked.append((state, questions))
        return {k: {"type": "noul", "noul": 0.9 if k == "keyboard_only" else 0.1}
                for k in questions}, {"seconds": 0.0}
    monkeypatch.setattr(engine.decide, "ask", ask)
    monkeypatch.setattr(engine, "_traits", {})
    goal = "tab to the second button and press it"
    found = GOAL_TRAITS(goal)
    assert found["keyboard_only"] and not found["saves_file"]
    assert GOAL_TRAITS(goal) is found and len(asked) == 1          # cached per goal
    state, questions = asked[0]
    assert state == {"goal": goal} and set(questions) == set(engine.GOAL_QUESTIONS)
    assert all(q["type"] == "noul" and "goal" not in q["instructions"] for q in questions.values())


def test_keys_only_turns_every_click_off(open_page):
    state = {**open_page(html=RECOLOUR).observe(), "can_gesture": True, "can_press": True}
    traits = {k: False for k in engine.GOAL_QUESTIONS}
    free = engine.View(state, "press 2", {}, {}, [], traits=traits)
    keys = engine.View(state, "press 2", {}, {}, [], traits={**traits, "keyboard_only": True})
    assert "CLICK" in free.operations() and "RIGHT_CLICK" in free.operations()
    assert not {"CLICK", *engine.GESTURES} & set(keys.operations())
    assert "PRESS_KEY" in keys.operations()


def test_which_declining_button_closes_a_layer_is_jevs_choice():
    """DISMISS keeps the engine to declining buttons (a safety gate); which of
    them was a fixed order of words until 30 Sept, and is Jev's now."""
    layer = "Join our newsletter"
    state = {"url": "https://example.com", "title": "Shop", "text": "", "more_below": False,
             "more_above": False, "blocks": [], "popups": [], "fingerprint": "f", "controls": [
                 {"id": "a", "kind": "click", "role": "button", "label": "Subscribe", "where": "in view",
                  "inside": layer, "guard": "g"},
                 {"id": "b", "kind": "click", "role": "button", "label": "No thanks", "where": "in view",
                  "inside": layer, "guard": "g"},
                 {"id": "c", "kind": "click", "role": "button", "label": "Close", "where": "in view",
                  "inside": layer, "guard": "g"},
                 {"id": "d", "kind": "click", "role": "button", "label": "Buy", "where": "in view",
                  "covered_by": layer, "guard": "g"}]}
    view = engine.View(state, "click Buy", {}, {}, [])
    assert [c["label"] for c in view.decliners[layer]] == ["No thanks", "Close"]
    criteria = view.questions("click Buy")["dismiss_1"]["criteria"]
    assert [c["control"] for c in criteria.values()] == ["No thanks", "Close"]

    class Page:
        acted = []

        def act(self, control):
            self.acted.append(control["label"])
            return True, ""

        def settle(self):
            pass
    run = engine.Run.__new__(engine.Run)
    run.page, run.history = Page(), []
    run.record = lambda *a, **k: None
    close = next(k for k, c in criteria.items() if c["control"] == "Close")
    view.answers = {"dismiss_1": {"choice": close}}
    assert run.dismiss(view, layer) and Page.acted == ["Close"]
    view.answers = None                     # not asked (BLOCKED's recovery): the first on the page
    assert run.dismiss(view, layer) and Page.acted == ["Close", "No thanks"]


def test_a_link_the_goal_names_may_leave_the_site():
    # Live, 9 Oct: example.com's only link goes to iana.org; "click Learn more" names it.
    goal = "go to example.com, click Learn more, and tell me the title"
    page = "https://example.com/"
    assert loop.leaves_site("https://www.iana.org/help/example-domains", page, goal, "Learn more") is None
    assert loop.leaves_site("https://evil.test/x", page, goal, "continue here") == "evil.test"
    assert loop.leaves_site("https://evil.test/x", page, "click go", "go") == "evil.test"    # too short to name

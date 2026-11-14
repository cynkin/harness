"""agent/planner.py: a goal made into a plan, checked in code, asked about when
unclear, and carried out step by step. The models and the engine are stood in."""
import json

import pytest

from agent import config
from legacy.agent_engine import advisor, engine_graph, passwords, planner

OPEN_FIRST = planner.open_first


def step(tool, do, keep=None, file=None):
    return {"tool": tool, "do": do, "keep": keep, "file": file}


def plan_of(*steps, answer=None, question=None, options=()):
    return {"question": question, "options": list(options), "steps": list(steps), "answer": answer}


JAPAN = plan_of(step("app", "Open Edge at bing.com and search for 'population of Japan'"),
                step("read", "the population of Japan, as a number only", "population"),
                answer="Japan has {population} people.")


@pytest.fixture(autouse=True)
def nothing_opened(monkeypatch):
    """An `app` step's opening is left to the stood-in engine: no test starts Edge."""
    monkeypatch.setattr(planner, "open_first", lambda text, log=print, tabs=(): (None, text))
    monkeypatch.setattr(planner.surface, "open_apps", lambda: {})     # nor what this PC has open


@pytest.fixture
def models(monkeypatch):
    """The planner's models, stood in: `replies` is what each call returns, in
    order; `calls` what each was asked, with whether it went to DeepSeek."""
    monkeypatch.setenv("CUSE_ADVISOR", "on")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    state = {"replies": [], "calls": []}

    def ask(who, prompt, schema, label, num_predict=300, local=False, hard=False):
        if prompt.startswith("A text was read off a screen"):     # read_value's second look
            return json.dumps({"gives_it": state.get("is_it", True)})
        state["calls"].append({"prompt": prompt, "hard": hard})
        reply = state["replies"].pop(0)
        advisor._answered("deepseek:deepseek-flash" if hard else "ollama:qwen3:4b")
        return json.dumps(reply)
    monkeypatch.setattr(advisor, "_ask", ask)
    return state


# ------------------------------------------------------------------ checks

def test_a_good_plan_has_no_problems():
    assert planner.problems(planner.tidy(JAPAN), "Find out the population of Japan?") == []


@pytest.mark.parametrize("found, goal, wrong", [
    (plan_of(step("app", "Open Calculator and type '50000 / {rate}'")),
     "open Calculator and work out 50000 in USD", "uses {rate} before a read step keeps it"),
    (plan_of(step("app", "Open Edge at bing.com and search for 'population of Japan'"),
             answer="Japan has {population} people."),
     "Find out the population of Japan?", "the answer uses {population}"),
    (plan_of(step("app", "Open Edge at bing.com and search for 'cua'"), step("read", "the command", "command"),
             step("save", "{command}", file="desktop\\cua.txt")),
     "Find cua's install command, copy it, and save it to a text file on the desktop",
     "says to copy, and no step does"),
    (plan_of(step("app", "Open Edge at b:github.com and search for 'cua'")),
     "Search github for cua", "is not a website's address"),
    (plan_of(step("app", "Open Edge at bing.com and search for 'rate'"), step("read", "the rate", "rate"),
             step("save", "{rate}", file="desktop\\rate.txt")),
     "What is the USD to INR rate?", "the request asks for none"),
    (plan_of(step("app", "Open Calculator and calculate 5000 / 83")),
     "Open Calculator and work out ₹50,000 / 83", "leaves out '50,000'"),
    (plan_of(step("app", "Open File Explorer and select the document to rename")),
     "Rename the document to final", "does not say which document"),
    (plan_of(step("read", "the rate", None)), "What is the rate?", "keeps it under no name"),
])
def test_what_a_small_model_gets_wrong_is_caught(found, goal, wrong):
    assert any(wrong in p for p in planner.problems(planner.tidy(found), goal)), wrong


def test_a_thing_the_goal_names_or_makes_is_not_asked_about():
    assert planner.unnamed("Send the file to him") == "file"
    assert planner.unnamed("Book a table at the restaurant tomorrow") == "restaurant"
    assert planner.unnamed("Send it to him") == "person"
    assert planner.unnamed("Rename the file 'notes.txt' to final") is None
    assert planner.unnamed("Write a poem in a new Notepad file and save the file") is None
    assert planner.unnamed("Find out the population of Japan") is None


def test_after_an_answer_the_goal_is_not_asked_about_again():
    found = planner.tidy(plan_of(step("app", "Open File Explorer and rename report.docx to final")))
    assert planner.problems(found, "Rename the document to final", answered=True) == []


def test_tidy_puts_the_reply_in_one_shape():
    found = planner.tidy({"steps": [{"tool": "READ", "do": " the rate ", "keep": "The Rate!"}, "junk"],
                          "options": ["a", "", None, "b"], "question": " ", "answer": None})
    assert found == {"question": None, "options": ["a", "b"], "answer": None,
                     "steps": [{"tool": "read", "do": "the rate", "keep": "therate", "file": None}]}


def test_worth_planning(monkeypatch):
    monkeypatch.setattr(planner, "_sorted", {"Find out the population of Japan?": {
        "asks": True, "steps": False, "web": False, "rows": False, "answer_from": "anywhere"}})
    assert planner.worth_planning("Find out the population of Japan?")
    assert planner.worth_planning("open Notepad, then type 'hi'")
    assert not planner.worth_planning("click Save")


# ----------------------------------------------------------------- planning

def test_qwen_first_then_qwen_told_its_problems_then_deepseek(models):
    bad = plan_of(step("app", "Open Edge at bing.com and search for 'population of Japan'"),
                  answer="Japan has {population} people.")
    models["replies"] = [bad, bad, JAPAN]
    found = planner.draft("Find out the population of Japan?", log=lambda *_: None)
    assert found["by"] == "deepseek:deepseek-flash" and len(found["steps"]) == 2
    assert [c["hard"] for c in models["calls"]] == [False, False, True]     # its first passed
    assert "problems" not in models["calls"][0]["prompt"]
    assert "the answer uses {population}" in models["calls"][1]["prompt"]     # qwen told what was wrong


def test_qwen_good_enough_means_no_deepseek(models):
    models["replies"] = [JAPAN]
    assert planner.draft("Find out the population of Japan?")["by"] == "ollama:qwen3:4b"
    assert len(models["calls"]) == 1


def test_no_deepseek_key_means_qwen_twice_then_no_plan(models, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY")
    bad = plan_of(step("app", "Open Calculator and type '{rate}'"))
    models["replies"] = [bad, bad]
    assert planner.draft("open Calculator", log=lambda *_: None) is None
    assert [c["hard"] for c in models["calls"]] == [False, False]


def test_no_model_no_plan():
    assert planner.plan("Find out the population of Japan?") is None       # conftest: advisor off


def test_an_unclear_goal_is_asked_about_then_planned_with_the_answer(models):
    models["replies"] = [
        plan_of(question="Which document?", options=["The newest in Documents", "Tell cuse"]),
        plan_of(step("app", "Open File Explorer and rename the newest document in Documents to final"))]
    asked = []

    def ask(request):
        asked.append(request)
        return request["options"][0]
    found = planner.plan("Rename the document to final", ask=ask, log=lambda *_: None)
    assert asked[0]["kind"] == "choice" and asked[0]["options"][-1] == "Something else (type it)"
    assert "They answered: The newest in Documents" in models["calls"][1]["prompt"]
    assert found["steps"] and not found["question"]


def test_something_else_is_typed(models):
    models["replies"] = [plan_of(question="Which document?", options=["a", "b"]),
                         plan_of(step("app", "Open Word and rename plan.docx to final"))]
    replies = iter(["Something else (type it)", "plan.docx"])
    planner.plan("Rename the document to final", ask=lambda r: next(replies), log=lambda *_: None)
    assert "They answered: plan.docx" in models["calls"][1]["prompt"]


def test_nobody_there_takes_the_best_guess_and_says_so(models):
    models["replies"] = [plan_of(question="Which document?", options=["The newest", "Tell cuse"]),
                         plan_of(step("app", "Open File Explorer and rename the newest document to final"))]
    said = []
    found = planner.plan("Rename the document to final", ask=None, log=said.append)
    assert found["steps"] and "taking 'The newest'" in said[0]


# --------------------------------------------------------------- carrying out

class FakePage:
    def __init__(self, text):
        self.text = text

    def observe(self):
        return {"text": self.text, "fingerprint": "f"}


class FakeRun:
    def __init__(self, page, read=(), carried=None):
        self.page, self.read, self.carried = page, list(read), carried


def test_read_keeps_only_what_the_pages_show(models):
    models["replies"] = [{"value": "123,294,513"}, {"value": "124 million"}]
    pages = ["Japan population 2026: 123,294,513 people"]
    assert planner.read_value("the population of Japan", pages, "goal") == "123,294,513"
    assert planner.read_value("the population of Japan", pages, "goal") is None


def test_fill_and_where(monkeypatch, tmp_path):
    assert planner.fill("50000 / {rate} = {usd}", {"rate": "83.2"}) == "50000 / 83.2 = {usd}"
    monkeypatch.setattr(config, "WRITE_DIR", tmp_path)
    monkeypatch.setattr(planner, "desktop", lambda: tmp_path / "Desktop")
    assert planner.where("desktop\\cua.txt") == tmp_path / "Desktop" / "cua.txt"
    assert planner.where("C:\\Windows\\System32\\x.txt") == tmp_path / "x.txt"     # no folder made up
    assert planner.where("documents/notes.md") == tmp_path / "notes.md"
    assert planner.where("desktop\\run.bat") is None and planner.where(None) is None


def test_the_plan_is_carried_out_step_by_step(models, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "RUNS_DIR", tmp_path)
    monkeypatch.setattr(planner, "desktop", lambda: tmp_path / "Desktop")
    copied = []
    monkeypatch.setattr(planner.clipboard, "write", lambda text: copied.append(text) or True)
    page = FakePage("Install: pip install cua-agent")
    runs = []

    def engine_run(goal, max_steps=20, page=None, carried=None, learn=True, dry=False):
        runs.append(goal)
        return True, "done", FakeRun(FakePage("Install: pip install cua-agent"),
                                     read=["Install: pip install cua-agent"])
    monkeypatch.setattr(engine_graph, "run", engine_run)
    models["replies"] = [
        plan_of(step("app", "Open Edge at github.com and search for 'cua'"),
                step("read", "the installation command for cua", "command"),
                step("copy", "{command}"),
                step("save", "{command}", file="desktop\\cua-install.txt"),
                answer="Saved: {command}"),
        {"value": "pip install cua-agent"}]
    said = []
    claimed, why, values = planner.run("Find cua's repository, copy the installation command, "
                                       "and save it to a text file on the desktop", ask=None,
                                       log=said.append)
    assert claimed, why
    assert runs == ["Open Edge at github.com and search for 'cua'"]
    assert values == {"command": "pip install cua-agent"} and copied == ["pip install cua-agent"]
    assert (tmp_path / "Desktop" / "cua-install.txt").read_text(encoding="utf-8") == "pip install cua-agent\n"
    assert "ANSWER: Saved: pip install cua-agent" in [line.strip() for line in said]
    assert (tmp_path / "plan.md").read_text(encoding="utf-8").count("[x]") == 4


def test_a_step_not_done_stops_the_plan(models, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "RUNS_DIR", tmp_path)
    monkeypatch.setattr(engine_graph, "run", lambda goal, **k: (False, "out of steps", FakeRun(None)))
    models["replies"] = [JAPAN]
    claimed, why, _ = planner.run("Find out the population of Japan?", ask=None, log=lambda *_: None)
    assert not claimed and why.startswith("step 1") and "out of steps" in why


def test_an_unclear_goal_nobody_answers_is_not_guessed(models, monkeypatch):
    models["replies"] = [plan_of(question="Who is 'him'?")]            # no options to guess from
    monkeypatch.setattr(engine_graph, "run", lambda *a, **k: pytest.fail("worked an unclear goal"))
    claimed, why, _ = planner.run("Send it to him", ask=lambda r: "", log=lambda *_: None)
    assert not claimed and "unclear" in why


def test_a_password_in_the_goal_is_kept_for_the_plans_steps():
    goal = passwords.take("log in to example.com with password 'hunter2', then open settings")
    assert "hunter2" not in goal and passwords._password == "hunter2"
    assert passwords.take("log in to example.com with password '<your password>'").endswith("'")
    assert passwords._password == "hunter2"                 # a step of the plan: already taken
    passwords.take("a new goal")
    assert passwords._password is None


# ------------------------------------------- opening the browser a step names

def test_open_edge_at_a_site_names_edge():
    from agent import surface
    installed = {"Microsoft Edge": "MSEdge", "Google Chrome": "Chrome"}
    goal = "Open Edge at bing.com and search for 'population of japan'"
    assert surface.apps_named(goal, installed) == {"Microsoft Edge": "MSEdge"}


def test_a_browser_is_started_by_its_program_when_the_start_menu_misses_it(monkeypatch):
    from agent import surface
    monkeypatch.setattr(surface, "browser_exe", lambda name: rf"C:{name}.exe" if "edge" in name.lower() else None)
    assert surface.browsers_named("Open Edge at bing.com") == {"Edge": r"C:edge.exe"}
    assert surface.browsers_named("search in Microsoft Edge") == {"Edge": r"C:edge.exe"}
    assert surface.browsers_named("go to edge.com") == {}
    assert surface.browsers_named("open Chrome") == {}            # not installed here


def test_an_open_step_is_opened_in_code_and_a_search_goes_to_its_results(monkeypatch):
    from agent import surface
    monkeypatch.setattr(planner, "open_first", OPEN_FIRST)     # the real one, surface stood in
    opened = []
    monkeypatch.setattr(surface, "browser_exe", lambda name: "msedge.exe" if "edge" in name.lower() else None)
    monkeypatch.setattr(surface, "open_app", lambda app_id, name="", url=None, **k: opened.append((name, url)) or "win")
    monkeypatch.setattr(surface, "apps_named", lambda goal: {"Notepad": "np"} if "notepad" in goal.lower() else {})
    say = lambda *_: None
    assert planner.open_first("Open Edge at bing.com and search for 'population of japan'", say) == ("win", "")
    assert opened[-1] == ("Edge", "https://www.bing.com/search?q=population+of+japan")
    assert planner.open_first("Open Edge at example.com and click 'More'", say) == ("win", "click 'More'")
    assert opened[-1] == ("Edge", "https://example.com")
    assert planner.open_first("Open Notepad and type 'hi'", say) == ("win", "type 'hi'")
    monkeypatch.setattr(surface, "window_of", lambda app: None)          # nothing open
    assert planner.open_first("In Calculator, calculate 5 * 3", say) == (None, "Open Calculator and calculate 5 * 3")
    assert planner.open_first("In Edge, open the repository page", say) == (None, "open the repository page")
    assert planner.open_first("Open Paint and draw", say) == (None, "Open Paint and draw")


def test_no_terminal_to_answer_at_gives_the_default(monkeypatch):
    import builtins
    monkeypatch.setattr(builtins, "input", lambda prompt="": (_ for _ in ()).throw(EOFError()))
    monkeypatch.setattr(engine_graph, "_notify", lambda: None)
    assert engine_graph._choose({"question": "q", "options": ["a", "b"], "default": "a"}) == "a"
    assert engine_graph._answer({"question": "q", "default": ""}) == ""


def test_a_value_for_a_sum_is_its_number():
    assert planner.in_a_sum("rate", [step("app", "Open Calculator and type '50000 / {rate}'")])
    assert not planner.in_a_sum("rate", [step("app", "Open Notepad and type '{rate}'")])
    assert planner.number_in("1 US Dollar = 95.81 Indian Rupee") == "95.81"
    assert planner.number_in("86,448.5") == "86448.5"


def test_a_calculator_step_is_typed_not_clicked():
    m = planner.CALCULATE.match("type '50000 / 86.448'")
    assert m and m["sum"] == "50000 / 86.448"
    assert planner.CALCULATE.match("calculate how much 50,000 is in USD") is None
    assert planner.OPEN_STEP.match("In Calculator, calculate 5 * 3")["app"] == "Calculator"


def test_what_the_goal_says_to_copy_is_what_is_read():
    goal = "Find the official repository for cua, copy the installation command, and save it to a text file"
    assert planner.copied_thing(goal) == "installation command"
    wrong = planner.tidy(plan_of(step("app", "Open Edge at bing.com and search for 'cua'"),
                                 step("read", "the repository URL", "url"), step("copy", "{url}"),
                                 step("save", "{url}", file=r"desktop\cua.txt")))
    assert any("installation command" in p for p in planner.problems(wrong, goal))


def test_a_value_is_kept_as_the_page_writes_it():
    text = ('Linux\n/bin/bash -c " $( curl -fsSL https://x.ai/install.sh ) "\n'
            '/bin/bash -c "$(curl -fsSL https://x.ai/install.sh)"\nJapan has 122.66 million people in 2024')
    assert planner.as_shown('bin/bash -c "$( curl -fsSL https://x.ai/install.sh )"', text) \
        == '/bin/bash -c "$(curl -fsSL https://x.ai/install.sh)"'
    assert planner.as_shown("122.66 million", text) == "122.66 million"      # a long line is not taken


def test_a_question_asked_again_after_the_answer_is_not_put(models):
    again = plan_of(question="Which repo: cuse or cua?", options=["cuse", "cua"])
    models["replies"] = [plan_of(question="Which document?", options=["a", "b"]), again,
                         plan_of(step("app", "Open Word and rename a.docx to final"))]
    asked = []
    found = planner.plan("Rename the document to final", ask=lambda r: asked.append(r) or "a",
                         log=lambda *_: None)
    assert len(asked) == 1 and found["steps"]
    assert "already answered" in models["calls"][2]["prompt"]


def test_qwen_asking_about_a_clear_goal_goes_to_deepseek(models):
    models["replies"] = [plan_of(question="Which github repo: for cuse or for cua?", options=["cuse", "cua"])] * 2 \
        + [plan_of(step("app", "Open Edge at bing.com and search for 'cua github'"),
                   step("read", "the repository link", "link"), answer="{link}")]
    found = planner.draft("Can you find the github repo link for cua - computer use?", log=lambda *_: None)
    assert found["by"] == "deepseek:deepseek-flash" and not found["question"]


def test_a_value_read_and_never_used_is_caught():
    found = planner.tidy(plan_of(step("app", "Switch to Notepad"), step("read", "the text", "text"),
                                 step("search", "What are the questions?", "answers"), answer="{answers}"))
    assert any("keeps {text}, and no later step" in p for p in planner.problems(found, "answer the questions"))


def test_a_goal_about_an_open_file_switches_to_it_and_changes_nothing():
    goal = "Find the answer to the questions listed in the currently open notepadfile and list them out."
    web = planner.tidy(plan_of(step("app", "Open Edge at bing.com and search for 'questions'"),
                               step("read", "the questions", "q"), answer="{q}"))
    assert any("already open" in p for p in planner.problems(web, goal))
    typed = planner.tidy(plan_of(step("app", "Switch to Notepad"), step("read", "the questions", "q"),
                                 step("search", "{q}", "a"), step("app", "Switch to Notepad and type '{a}'")))
    assert any("asks to change nothing" in p for p in planner.problems(typed, goal))
    good = planner.tidy(plan_of(step("app", "Switch to Notepad"), step("read", "the questions", "q"),
                                step("search", "{q}", "a"), answer="{a}"))
    assert planner.problems(good, goal) == []


def test_a_list_read_with_literal_line_breaks(models):
    models["replies"] = [{"value": "1. Whats php?\n2. whats cloudy skies called?"}]
    text = "prompt.txt - Notepad\n1. Whats php?\r2. whats cloudy skies called?"
    assert planner.read_value("the questions", [text], "g") == "1. Whats php?\n2. whats cloudy skies called?"


def test_search_steps_and_switch_steps_are_read():
    assert planner.SEARCH_STEP.match("search bing.com for 'cua repo'")["site"] == "bing.com"
    assert planner.SWITCH_STEP.match("Switch to Notepad and read it")["app"] == "Notepad"
    assert planner.READING.match("read the questions")


def test_a_search_step_looks_each_question_up_on_the_web(models, monkeypatch):
    opened = []
    monkeypatch.setattr(planner.surface, "browser_exe", lambda name: "msedge.exe")
    monkeypatch.setattr(planner.surface, "open_app", lambda app_id, name="", url=None: opened.append(url) or url)
    monkeypatch.setattr(planner, "screen_text", lambda page: {
        "https://www.google.com/search?q=whats+php%3F": "PHP is a general-purpose scripting language.",
        "https://www.google.com/search?q=whats+cloudy+skies+called%3F": "A cloudy sky is called overcast."}[page])
    monkeypatch.setattr(planner, "google_text", lambda page: planner.screen_text(page))   # no overview wait
    models["replies"] = [{"value": "PHP is a general-purpose scripting language."},
                         {"value": "A cloudy sky is called overcast."}]
    said = []
    got = planner.search_each("1. whats php? 2. whats cloudy skies called?", "g", said.append)
    assert len(opened) == 2 and "google.com/search?q=whats+php" in opened[0]
    assert got == ("1. whats php?\nPHP is a general-purpose scripting language.\n\n"
                   "2. whats cloudy skies called?\nA cloudy sky is called overcast.")



def test_one_value_asked_for_drops_its_heading(models):
    models["replies"] = [{"count": 1, "value": "macOS / Linux\n/bin/bash -c install.sh"},
                         {"count": 0, "value": "1. Whats php?\n2. whats cloudy skies called?"}]
    text = "macOS / Linux\n/bin/bash -c install.sh\n1. Whats php?\n2. whats cloudy skies called?"
    assert planner.read_value("the installation command", [text], "g") == "/bin/bash -c install.sh"
    assert planner.read_value("the questions listed", [text], "g").count("\n") == 1


def test_a_value_on_the_page_that_is_not_the_thing_is_not_kept(models):
    models["replies"] = [{"value": "chore(main): release cua-driver-rs 0.30.1"}]
    models["is_it"] = False
    assert planner.read_value("the installation command", ["chore(main): release cua-driver-rs 0.30.1"], "g") is None


def test_answers_found_are_not_searched_for_again():
    found = planner.tidy(plan_of(step("app", "Switch to Notepad"), step("read", "the questions", "q"),
                                 step("search", "{q}", "a"),
                                 step("app", "Open Edge at bing.com and search for '{a}'"), answer="{a}"))
    assert any("already found" in p for p in planner.problems(found, "answer the questions in the open notepad file"))


def test_google_s_ai_overview_is_read_first():
    page = ("Search instead for php\nAI Overview\nPHP is a server-side scripting language; yes, people "
            "absolutely still use it.\nShow more\nReddit\nDoes PHP still hold any ground?")
    first = planner.overview_first(page)
    assert first[0].startswith("PHP is a server-side") and "Reddit" not in first[0] and first[1] == page
    assert planner.overview_first("no overview here") == ["no overview here"]


def test_a_write_step_needs_a_request_to_write():
    steps = [step("app", "Switch to Notepad"), step("read", "the questions", "q"),
             step("search", "{q}", "a"), step("write", "{a}")]
    assert planner.problems(planner.tidy(plan_of(*steps)),
                            "answer the questions in the open notepad file and paste each answer below it") == []
    assert any("change nothing" in p for p in planner.problems(
        planner.tidy(plan_of(*steps, answer="{a}")), "answer the questions in the open notepad file and list them"))


def sorted_by(monkeypatch, replies):
    """A text model that sorts goals as `replies` says, keyed by goal."""
    monkeypatch.setattr(planner, "_sorted", {})
    monkeypatch.setattr(advisor, "name", lambda: "qwen3:4b")
    monkeypatch.setattr(advisor, "_ask", lambda who, prompt, *a, **k: json.dumps(
        next(v for g, v in replies.items() if g in prompt)))


def test_the_model_says_whether_a_goal_asks_to_be_told_something(monkeypatch):
    """Live, 28 Sept: "will it rain tomorrow?" was worked in the terminal in front.
    No list of question words: the text model sorts the goal."""
    sorted_by(monkeypatch, {"will it rain tomorrow?": {"asks": True, "answer_from": "now"},
                            "click Save": {"asks": False, "answer_from": "anywhere"}})
    assert planner.worth_planning("will it rain tomorrow?")
    assert not planner.worth_planning("click Save")


def test_with_no_model_nothing_is_judged_by_words(monkeypatch):
    """The owner, 30 Sept: no word list decides. With no text model the goal is
    not sorted, and no plan could be written without one either."""
    monkeypatch.setattr(planner, "_sorted", {})
    assert planner.sort_goal("find the population of Japan") == {
        "asks": False, "steps": False, "web": False, "rows": False, "only_reads": False, "answer_from": "anywhere"}
    assert not planner.worth_planning("click Save")


def test_the_web_is_not_asked_what_only_here_knows_or_what_changes(monkeypatch):
    from agent import webtools
    monkeypatch.setattr(webtools, "search", lambda *a, **k: (_ for _ in ()).throw(AssertionError("searched")))
    sorted_by(monkeypatch, {"my location": {"asks": True, "answer_from": "person"},
                            "noon tomorrow": {"asks": True, "answer_from": "now"}})
    assert planner.read_off_the_web("the rain", "will it rain in my location?") is None
    assert planner.read_off_the_web("the temperature", "temperature at noon tomorrow") is None


def test_the_engines_checked_answer_beats_the_plans_sentence(models, monkeypatch, tmp_path):
    """Live, 28 Sept: the engine found "a 32% chance of rain", then the reader
    refused the 32%, and the plan said "It will rain tomorrow: 24°C"."""
    monkeypatch.setattr(config, "RUNS_DIR", tmp_path)
    monkeypatch.setattr(planner, "_sorted", {"will it rain tomorrow?": {"asks": True, "answer_from": "now"}})
    sentence = "Tomorrow in Bengaluru shows a 32% chance of rain."

    def engine_run(goal, max_steps=20, page=None, carried=None, learn=True, dry=False):
        run = FakeRun(FakePage("Bing: weather"), read=["Bing: weather 29°"])
        run.found = sentence if goal.startswith("find") else None
        return True, "done", run
    monkeypatch.setattr(engine_graph, "run", engine_run)
    models["replies"] = [plan_of(step("app", "Open Edge at bing.com and search for 'will it rain tomorrow'"),
                                 step("read", "the rain forecast for tomorrow", "rain"),
                                 answer="It will {rain} tomorrow."),
                         {"value": None}, {"value": None}]
    said = []
    claimed, why, values = planner.run("will it rain tomorrow?", ask=None, log=said.append)
    assert claimed, why
    assert values == {"rain": sentence} and f"ANSWER: {sentence}" in [s.strip() for s in said]


def test_a_site_the_request_names_by_name_is_opened_at_its_address():
    """Live, 28 Sept: "open my gmail" went to Bing to search for gmail.com first."""
    assert planner.named_site("gmail.com", "open my gmail and type out the subjects")
    assert planner.named_site("chatgpt.com", "ask ChatGPT what jev is")
    assert not planner.named_site("cua.github.io", "find the repo for cua")      # made up
    assert not planner.named_site("gmail.com", "email my boss")
    plan = planner.tidy(plan_of(step("app", "Open Edge at gmail.com"),
                                step("read", "the subjects of the top 3 mails, one per line", "subjects"),
                                step("app", "Open Notepad and type '{subjects}'")))
    assert planner.problems(plan, "open my gmail and type out the subject of the top 3 mails in a new notepad tab") == []


def test_pasting_answers_into_notepad_needs_no_copy_step():
    """Live, 28 Sept: "Paste their answers into a notepad file" failed every plan."""
    plan = planner.tidy(plan_of(step("app", "Open Edge at chatgpt.com, type 'what is jev?' into the message box and send it"),
                                step("read", "the whole reply from ChatGPT", "answer"),
                                step("app", "Open Notepad and type '{answer}'")))
    goal = "open chatgpt.com and ask 'what is jev?' Paste the answer into a notepad file."
    assert not any("copy" in p for p in planner.problems(plan, goal))
    assert any("copy" in p for p in planner.problems(plan, "ask chatgpt.com 'what is jev?' and copy the answer"))


def test_the_value_check_sees_the_lines_the_value_came_from(monkeypatch):
    """A mail's subject that asks a question was judged not a subject, alone (28 Sept)."""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    seen = []
    monkeypatch.setattr(advisor, "_ask", lambda who, prompt, *a, **k: seen.append(prompt) or '{"gives_it": true}')
    page = "THE PAGE'S MAIN LIST, top first:\n1. Reddit | What's your opinion? | - r/x | 19:25\nInbox"
    assert planner.is_it("What's your opinion?", "the subject of the top mail", page)
    assert "1. Reddit | What's your opinion? | - r/x | 19:25" in seen[0]


def test_a_value_in_the_pages_list_is_picked_by_row_and_field_and_taken_in_code(models, monkeypatch):
    """Asked to copy, qwen3:4b copied whole rows for their subjects (28 Sept)."""
    from legacy.agent_engine import engine
    text = engine.page_text({"text": "Inbox", "list": [["Reddit", "What's new?", "19:25"],
                                                      ["Vikram", "7 Ways Python", "18:25"],
                                                      ["Nora", "I Tested Opus", "18:05"]]})
    assert planner.list_rows(text)[2] == {"a": "Vikram", "b": "7 Ways Python", "c": "18:25"}
    models["replies"] = [{"count": 2, "rows": [1, 2, 3], "field": "b", "value": None}]
    monkeypatch.setattr(planner, "right_field", lambda *a: True)
    assert planner.read_value("the subject of the top 2 mails", [text], "g") == "What's new?\n7 Ways Python"
    assert planner.from_list(text, [9], "b") is None


def test_a_note_rewrites_the_steps_still_to_do(monkeypatch):
    """Steering a plan (the owner, 29 Sept): the text model rewrites what is left."""
    from legacy.agent_engine import advisor, steer
    steps = [{"tool": "app", "do": "Open Notepad and type '{summary}'", "keep": None, "file": None},
             {"tool": "save", "do": "Save it as report.txt in Documents", "keep": None, "file": "report.txt"}]
    seen = []

    def model(who, prompt, schema, label, **kw):
        seen.append(prompt)
        return json.dumps({"goal": "summarise the page into report.txt in Downloads", "steps": [
            steps[0], {**steps[1], "do": "Save it as report.txt in Downloads"}]})
    monkeypatch.setattr(advisor, "_ask", model)
    goal, new = steer.plan("summarise the page into report.txt in Documents", steps,
                           ["use the Downloads folder instead"])
    assert "Downloads" in goal and new[1]["do"].endswith("in Downloads") and new[0]["do"] == steps[0]["do"]
    assert "{summary}" in seen[0] and "use the Downloads folder instead" in seen[0]

    def down(*a, **k):
        raise RuntimeError("no model answers")
    monkeypatch.setattr(advisor, "_ask", down)
    goal, same = steer.plan("the goal", steps, ["use Downloads"])
    assert same == steps and goal == "the goal (The person has since said: use Downloads)"
    assert steer.goal("the goal", ["a", "b"]) == "the goal (The person has since said: a; b)"


def test_a_site_with_a_path_or_any_ending_is_an_address():
    # Live, 9 Oct: "quotes.toscrape.com/js/" failed the check four times over.
    for at in ("quotes.toscrape.com/js/", "https://example.museum/a?b=1", "docs.rs"):
        found = planner.tidy(plan_of(step("app", f"Open Edge at {at}"), step("read", "the quote", "quote")))
        assert not any("not a website's address" in p for p in planner.problems(found, f"read {at}")), at


def test_a_spent_budget_ends_the_plan():
    # Live, 9 Oct: [limits] dollars stopped step 2, and two new plans were asked for.
    assert planner.ends_the_plan("the run's money ($0.002) is spent")

"""designs/browser-setup.md: cuse sets up a browser of its own after one yes.

Nothing real is started: the installed programs, the profile folders and the start are stood in for.
"""
import contextlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import agent.browser as programs
from agent import surface, webtools
from agent.web import control_page, everyday, hidden
from cuse.config import Config
from cuse.tools import browser as tools
from cuse.types import Context

windows = pytest.mark.skipif(os.name != "nt", reason="the failed sign-in is Windows' own")
FACTS = {"os_password_blank": False, "os_password_last_changed": "13370000000000000"}


@pytest.fixture
def pc(tmp_path, monkeypatch):
    """pc(*installed) -> a PC with those browsers, no profile of cuse's yet, and a list of what was started."""
    def make(*installed):
        started = []
        there = {n: str(tmp_path / f"{n}.exe") for n in installed}
        monkeypatch.setattr(programs, "find", lambda browser="chrome": there.get(browser))
        monkeypatch.setitem(programs.BROWSERS["chrome"], "profile", lambda: tmp_path / "chrome-profile")
        monkeypatch.setitem(programs.BROWSERS["edge"], "profile", lambda: tmp_path / "edge-profile")
        monkeypatch.setattr(hidden, "password_facts", lambda: None)

        def start(url="about:blank", browser="chrome", timeout=20):
            started.append(browser)
            return "ws://fake"
        monkeypatch.setattr(programs, "start", start)
        monkeypatch.setattr("agent.web.cdp.CDP", lambda ws, **k: object())
        monkeypatch.setattr(tools, "Page", lambda cdp, url, **k: type("P", (), {"opened": [], "url": url})())
        return started
    return make


def run(answers=None, **browser):
    """A run's context; `answers`: what the person says in turn (None: nobody to ask)."""
    config = Config()
    config.browser = browser
    ctx = Context(goal="", session=None, workdir=Path("."), config=config)
    ctx.asked = []
    if answers is not None:
        def ask(question, options=None, multi=False):
            ctx.asked.append((question, options))
            return answers.pop(0) if answers else ""
        ctx.state["ask_user"] = ask
    return ctx


# ---- which browser

@pytest.mark.parametrize("installed, wanted, got", [
    (("chrome", "edge"), None, "chrome"), (("edge",), None, "edge"), ((), None, None),
    (("chrome", "edge"), "edge", "edge"), (("chrome",), "edge", "chrome"), (("edge",), "nonsense", "edge")])
def test_which_browser(pc, installed, wanted, got):
    pc(*installed)
    assert programs.pick(wanted) == got


def test_the_tools_are_offered_with_only_edge(pc):
    pc("edge")
    assert tools.available()
    pc()
    assert not tools.available()


def test_a_browser_in_another_place_is_found_where_windows_says(monkeypatch, tmp_path):
    exe = tmp_path / "chrome.exe"
    exe.write_bytes(b"")
    monkeypatch.setitem(programs.BROWSERS["chrome"], "places", ())
    monkeypatch.setattr(surface, "browser_exe", lambda name: str(exe) if name == "chrome" else None)
    assert programs.find("chrome") == str(exe)


# ---- the one question

def test_the_first_start_asks_once_and_names_the_browser(pc):
    started = pc("edge")
    ctx = run(["Set it up"])
    tools._open_link(ctx, "https://a.test/")
    (question, options), = ctx.asked
    assert question.startswith("Use Microsoft Edge for web tasks?") and "stay out of it" in question
    assert options == ["Set it up", "Not now"] and started == ["edge"]


@pytest.mark.parametrize("answer", ["Not now", "", "what is this?"])
def test_anything_but_the_yes_starts_nothing_and_is_not_asked_again(pc, answer):
    started = pc("chrome")
    ctx = run([answer, "Set it up"])
    for _ in range(2):
        with pytest.raises(RuntimeError, match="did not agree"):
            tools._open_link(ctx, "https://a.test/")
    assert started == [] and len(ctx.asked) == 1


def test_a_browser_that_was_set_up_is_not_asked_about(pc, tmp_path):
    started = pc("chrome")
    (tmp_path / "chrome-profile").mkdir()
    (tmp_path / "chrome-profile" / "Local State").write_text("{}")
    ctx = run([])
    tools._open_link(ctx, "https://a.test/")
    assert started == ["chrome"] and ctx.asked == []


@windows
def test_with_nobody_to_ask_only_a_seeded_profile_starts(pc, monkeypatch):
    started = pc("chrome")
    with pytest.raises(RuntimeError, match="set up"):
        tools._open_link(run(), "https://a.test/")
    assert started == []
    monkeypatch.setattr(hidden, "password_facts", lambda: FACTS)
    tools._open_link(run(), "https://a.test/")
    assert started == ["chrome"]


# ---- no hidden start without a seed

@windows
def test_no_hidden_browser_starts_without_a_seed(monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(hidden, "password_facts", lambda: None)
    monkeypatch.setattr(hidden, "sweep", lambda: 0)
    monkeypatch.setattr(hidden.subprocess, "Popen", lambda *a, **k: started.append(a))
    with pytest.raises(hidden.NoProfile):
        with hidden.browser("msedge.exe"):
            pass
    assert started == []


def test_the_page_reader_tries_that_browser_again_later(monkeypatch):
    """Not a browser that will not start: one that has to wait until a profile is set up."""
    from agent import _shared
    said = [hidden.NoProfile("no seed"), ("T", "text", "<html>read</html>")]

    def read(url, program, timeout):
        got = said.pop(0)
        if isinstance(got, Exception):
            raise got
        return got
    monkeypatch.setattr(_shared, "hidden_browsers", lambda: [("edge", "msedge.exe")])
    monkeypatch.setattr(_shared, "FAILED_HIDDEN", set())
    monkeypatch.setattr(hidden, "read", read)
    assert webtools.rendered("https://a.test/") is None
    assert webtools.rendered("https://a.test/") == "<html>read</html>"


@windows
def test_control_starts_no_throwaway_browser_without_a_seed(monkeypatch):
    calls = []
    client = type("C", (), {"call": lambda self, *a, **k: calls.append(a), "close": lambda self: None})()
    monkeypatch.setattr(control_page, "_client", lambda: client)
    monkeypatch.setattr(hidden, "password_facts", lambda: None)
    assert control_page.open_page("https://a.test/") is None and calls == []


@windows
def test_cuses_own_profiles_can_seed_a_new_one(tmp_path):
    """The installed app keeps them in its data folder, not under the program."""
    (tmp_path / "edge-profile").mkdir()
    (tmp_path / "edge-profile" / "Local State").write_text(json.dumps({"password_manager": FACTS}))
    env = {**os.environ, "CUSE_RUNS_DIR": str(tmp_path)}
    out = subprocess.run([sys.executable, "-c", "from agent.web import hidden; print(hidden.password_facts())"],
                         capture_output=True, text=True, env=env, cwd=Path(tools.__file__).resolve().parents[2])
    assert FACTS["os_password_last_changed"] in out.stdout, out.stderr


@pytest.mark.parametrize("use", ["headless", "isolated"])
def test_a_hidden_tab_uses_edge_when_there_is_no_chrome(pc, monkeypatch, tmp_path, use):
    pc("edge")
    used = []

    def stand_in(program, *a, **k):
        used.append(Path(program).name)
        return contextlib.nullcontext(object())
    monkeypatch.setattr(hidden, "browser", stand_in)
    monkeypatch.setattr(hidden, "isolated", stand_in)
    tools._open_isolated(run(), "https://a.test/") if use == "isolated" else tools._open_link(run(use="headless"), "https://a.test/")
    assert used == ["edge.exe"]


def test_the_persons_own_browser_is_the_one_they_have(pc, monkeypatch):
    pc("edge")
    asked = []
    monkeypatch.setattr(everyday, "endpoint", lambda b, *a: None)
    monkeypatch.setattr(everyday, "connect", lambda b: asked.append(b))
    monkeypatch.setattr(tools, "_extension_link", lambda name="chrome": None)
    with pytest.raises(RuntimeError, match="edge://inspect"):
        tools._open_link(run(use="everyday"), "https://a.test/")
    assert asked == ["edge"]


@windows
@pytest.mark.parametrize("answer, ticked", [("Let cuse in", ["chrome"]), ("Not now", []), ("", [])])
def test_the_box_is_ticked_only_after_a_yes(pc, monkeypatch, answer, ticked):
    pc("chrome")
    done = []
    monkeypatch.setattr(everyday, "endpoint", lambda b, *a: "ws://theirs" if done else None)
    monkeypatch.setattr(everyday, "tick", lambda b: done.append(b) or True)
    monkeypatch.setattr(everyday, "connect", lambda b: object() if done else None)
    monkeypatch.setattr(tools, "_extension_link", lambda name="chrome": None)
    ctx = run([answer, "Let cuse in"], use="everyday")
    for _ in range(2):                              # asked once in a run
        with contextlib.nullcontext() if ticked else pytest.raises(RuntimeError, match="chrome://inspect"):
            tools._open_link(ctx, "https://a.test/")
    (question, options), = ctx.asked
    assert "your own Google Chrome" in question and "every account you are signed in to" in question
    assert options == ["Let cuse in", "Not now"] and done == ticked


@windows
def test_nobody_is_asked_for_a_box_that_is_ticked_or_by_a_sub_agent(pc, monkeypatch):
    pc("chrome")
    monkeypatch.setattr(everyday, "tick", lambda b: pytest.fail("ticked"))
    monkeypatch.setattr(everyday, "connect", lambda b: object())
    monkeypatch.setattr(tools, "_extension_link", lambda name="chrome": None)
    monkeypatch.setattr(everyday, "endpoint", lambda b, *a: "ws://theirs")
    ctx = run(["Let cuse in"], use="everyday")
    tools._open_link(ctx, "https://a.test/")
    child = run(["Let cuse in"], use="everyday")
    child.depth = 1
    monkeypatch.setattr(everyday, "endpoint", lambda b, *a: None)
    tools._open_link(child, "https://a.test/")
    assert ctx.asked == child.asked == []


# ---- settings

def test_the_program_setting_is_checked(tmp_path):
    from cuse.app import store
    cfg = Config(root=tmp_path)
    assert store._check_settings({"browser": {"program": "edge"}}, cfg) == [("browser", "program", "edge")]
    with pytest.raises(ValueError):
        store._check_settings({"browser": {"program": "netscape"}}, cfg)


@windows
def test_a_new_profile_is_seeded_before_its_first_start(monkeypatch, tmp_path):
    profile, starts = tmp_path / "edge-profile", []
    monkeypatch.setattr(programs, "find", lambda browser="chrome": "msedge.exe")
    monkeypatch.setitem(programs.BROWSERS["edge"], "profile", lambda: profile)
    monkeypatch.setattr(hidden, "password_facts", lambda: FACTS)
    monkeypatch.setattr(surface, "debugger", lambda port: "ws://up" if starts else None)

    def popen(command, **k):
        starts.append(json.loads((profile / "Local State").read_text())["password_manager"])
    monkeypatch.setattr(programs.subprocess, "Popen", popen)
    assert not programs.is_set_up("edge")
    assert programs.start(browser="edge") == "ws://up"
    assert starts == [FACTS] and programs.is_set_up("edge")


# ---- a browser of cuse's own stays signed out

def features(command):
    """A browser reads only the last --disable-features, so there is one."""
    lists = [a.split("=", 1)[1].split(",") for a in command if a.startswith("--disable-features=")]
    assert len(lists) <= 1
    return lists[0] if lists else []


@windows
def test_edge_never_signs_itself_in_with_the_windows_account(monkeypatch, tmp_path):
    """25 Dec 2026, live: a new Edge profile, hidden or not, took the Windows account and synced it."""
    commands = []

    class Started(Exception):
        pass

    def popen(command, **k):
        commands.append(command)
        raise Started
    monkeypatch.setattr(hidden, "password_facts", lambda: FACTS)
    monkeypatch.setattr(hidden, "sweep", lambda: 0)
    monkeypatch.setattr(surface, "debugger", lambda port: None)
    monkeypatch.setattr(programs.subprocess, "Popen", popen)
    for name in ("chrome", "edge"):
        exe = "C:\\x\\" + programs.BROWSERS[name]["exe"]
        monkeypatch.setattr(programs, "find", lambda browser="chrome", exe=exe: exe)
        monkeypatch.setitem(programs.BROWSERS[name], "profile", lambda name=name: tmp_path / name)
        with pytest.raises(Started):
            programs.start(browser=name)
        with pytest.raises(Started), hidden.browser(exe):
            pass
    chrome, chrome_hidden, edge, edge_hidden = commands
    for c in (edge, edge_hidden):
        assert "--disable-sync" in c and "msImplicitSignin" in features(c)
    assert "--disable-sync" not in chrome           # the person may sign in to cuse's own Chrome, as before
    assert "CalculateNativeWinOcclusion" in features(edge_hidden) and features(chrome_hidden) == ["CalculateNativeWinOcclusion"]


def test_without_the_windows_modules_no_browser_is_found_and_nothing_breaks(monkeypatch):
    import agent
    monkeypatch.setitem(programs.BROWSERS["chrome"], "places", ())
    monkeypatch.setitem(programs.BROWSERS["edge"], "places", ())
    monkeypatch.delattr(agent, "surface", raising=False)
    monkeypatch.setitem(sys.modules, "agent.surface", None)         # its import fails, as on Linux
    assert programs.pick() is None and not tools.available()

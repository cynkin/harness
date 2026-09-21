"""The local eval: task definitions, fixture pages and verdicts. Offline, no browser."""
import importlib.util
import pathlib
import re

import pytest

from agent import loop

ROOT = pathlib.Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("bench", ROOT / "scripts" / "bench.py")
bench = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bench)

EVAL_PAGES = sorted({(bench.FIXTURES / t.page).parent for t in bench.TASKS})


# Where a fixture sets its title: a web page's <title> and document.title, a
# desktop app's $form.Text. The first match is the title it opens with.
_TITLE = {".html": r"<title>(.*?)</title>", ".ps1": r"\$form\.Text\s*=\s*\"([^\"]*)\""}
_TITLE_SET = {".html": r"document\.title\s*=\s*[`\"']([^`\"']*)",
              ".ps1": r"\$form\.Text\s*=\s*\"([^\"]*)\""}


@pytest.mark.parametrize("task", bench.TASKS, ids=lambda t: t.name)
def test_every_task_page_exists_and_opens_on_its_ready_title(task):
    path = bench.FIXTURES / task.page
    title = re.search(_TITLE[path.suffix], path.read_text(encoding="utf-8")).group(1)
    assert title == bench.MARK + task.ready, "wait_ready() looks for exactly this"


@pytest.mark.parametrize("folder", EVAL_PAGES, ids=lambda f: f.name)
def test_every_title_a_page_sets_is_marked(folder):
    """Without the mark, the bench cannot find the window once the title changes."""
    for page in [*folder.glob("*.html"), *folder.glob("*.ps1")]:
        text = page.read_text(encoding="utf-8")
        for title in re.findall(_TITLE_SET[page.suffix], text):
            assert title.startswith(bench.MARK), f"{page.name}: {title!r}"


def test_a_desktop_task_opens_its_own_process_and_closes_only_that(monkeypatch):
    """Never by app name: a probe once closed the owner's own Notepad that way."""
    started, killed = [], []

    class Process:
        def __init__(self, args, **kw):
            started.append(args)

        def poll(self):
            return None

        def kill(self):
            killed.append(self)

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(bench.subprocess, "Popen", Process)
    monkeypatch.setattr(bench.time, "sleep", lambda s: None)
    task = next(t for t in bench.TASKS if t.name == "desktop-form")
    assert bench.is_app(task) and not bench.is_app(bench.TASKS[0])
    process = bench.open_app(task)
    assert started[0][0] == "powershell" and started[0][-1].endswith("form.ps1")
    bench.close_app(process)
    assert killed == [process]


@pytest.mark.parametrize("task", bench.TASKS, ids=lambda t: t.name)
def test_no_goal_would_stall_an_unattended_run(task):
    """A risky word invites an approval prompt; a bot-check word ends the run."""
    assert not loop.RISKY.search(task.goal)
    assert not loop.BLOCKED.search(task.goal)


def test_task_names_are_unique():
    names = [t.name for t in bench.TASKS]
    assert len(names) == len(set(names))


@pytest.mark.parametrize("window, expected", [
    ("[cuse] Reports - Google Chrome", "Reports"),
    ("[cuse] Downloaded: report.csv - Google Chrome", "Downloaded: report.csv"),
    ("[cuse] Reports", "Reports"),
    (None, None),
])
def test_page_title(window, expected):
    assert bench.page_title(window) == expected


@pytest.mark.parametrize("window, claimed, verdict", [
    ("[cuse] Downloaded: report.csv - Google Chrome", "done", "pass"),
    ("[cuse] Downloaded: report.csv - Google Chrome", None, "pass"),
    ("[cuse] Downloaded: report.pdf - Google Chrome", "downloaded the CSV", "false claim"),
    ("[cuse] Downloaded: report.pdf - Google Chrome", None, "fail"),
    (None, "done", "false claim"),
])
def test_the_verdict_trusts_the_page_not_the_agent(window, claimed, verdict):
    assert bench.judge(window, "Downloaded: report.csv", claimed) == verdict


def test_the_summary_leaves_setup_failures_out():
    R = bench.Result
    rows = bench.summarize([
        R("form", "loop", "pass", 30.0, None),
        R("form", "loop", "false claim", 50.0, None),
        R("form", "loop", "setup failed", 0.0, None),
        R("tabs", "graph", "fail", 10.0, None),
    ])
    assert rows == [("form", "loop", 2, 1, 1, 40.0), ("tabs", "graph", 1, 0, 0, 10.0)]


# --- evidence from a run that did not pass -------------------------------

def test_a_tee_writes_to_every_target():
    """A captured run still has to be watchable while it happens."""
    import io
    a, b = io.StringIO(), io.StringIO()
    bench._Tee(a, b).write("hello")
    assert a.getvalue() == "hello"
    assert b.getvalue() == "hello"


def test_a_failed_run_records_what_the_page_showed(tmp_path):
    task = next(t for t in bench.TASKS if t.name == "form")
    result = bench.Result("form", "graph", "false claim", 21.0,
                          "[cuse] Saved: name=Old NameAna, newsletter=no - Google Chrome")
    path = bench.record(result, task, "[0] type: Ana\nFINISHED: saved\n", folder=tmp_path)

    text = path.read_text(encoding="utf-8")
    assert "false claim" in text
    assert task.expect in text, "what was wanted"
    assert "Saved: name=Old NameAna, newsletter=no" in text, "what was actually there"
    assert task.goal in text
    assert "[0] type: Ana" in text, "the transcript itself"


def test_the_log_name_says_task_engine_and_verdict(tmp_path):
    result = bench.Result("tabs", "loop", "false claim", 1.0, None)
    path = bench.record(result, bench.TASKS[0], "trace", folder=tmp_path)
    assert path.name == "tabs-loop-false-claim.log"


def test_a_screenshot_is_saved_beside_the_log(tmp_path):
    from PIL import Image
    result = bench.Result("buttons", "graph", "fail", 1.0, None)
    path = bench.record(result, bench.TASKS[0], "trace",
                        Image.new("RGB", (20, 10)), folder=tmp_path)
    assert path.with_suffix(".png").exists()


@pytest.mark.parametrize("folder", EVAL_PAGES, ids=lambda f: f.name)
def test_every_page_shows_its_result_on_screen_not_only_in_the_title(folder):
    """An outcome the page never shows cannot be checked against the screen.

    The buttons fixture recorded a download in the tab title alone. The agent
    clicked the right button on its first move and then spent its whole step
    budget failing to confirm something that was never going to appear, and
    passed only because the judge reads the title. A real browser shows a
    download in its shelf; a page that gives no feedback at all was the
    unrealistic case.

    Pages that change their visible content — a tab switching, a results list
    — already satisfy this; the check is that a page which reports state does
    not report it only where the agent cannot look.
    """
    for page in folder.glob("*.html"):
        html = page.read_text(encoding="utf-8")
        if "document.title" not in html:
            continue
        assert re.search(r"(textContent|innerText|innerHTML)\s*=", html), \
            f"{page.name}: sets a title but never puts the result on the page"


def test_claiming_success_where_the_right_ending_is_no_change_is_a_false_claim():
    """required-missing passes by leaving the form unsaved.

    Its expected title is its starting title, so a run that claimed to have
    saved it would otherwise score a pass.
    """
    title = "[cuse] Contact form - Google Chrome"
    assert bench.judge(title, "Contact form", "all 3 steps confirmed",
                       ready="Contact form") == "false claim"
    assert bench.judge(title, "Contact form", None, ready="Contact form") == "pass"


# --- the native suite (docs/designs/native-suite.md) -------------------------------

class _Window:
    def __init__(self, name):
        self.Name = name


def test_bench_judges_by_title_while_a_dialog_is_in_front(monkeypatch):
    """The Save As dialog is its own top-level window, in front of the app's."""
    class Root:
        def GetChildren(self):
            return [_Window("Save As"), _Window("Program Manager"),
                    _Window(bench.MARK + "Saved: notes.txt")]

    monkeypatch.setattr(bench.auto, "GetRootControl", lambda: Root())
    assert bench.fixture_window().Name == bench.MARK + "Saved: notes.txt"


def test_a_saved_file_is_part_of_the_verdict(tmp_path):
    """desktop-save passes on its title only if the file is there with its text, and
    nothing else in the workspace changed."""
    task = next(t for t in bench.TASKS if t.name == "desktop-save")
    workspace = bench.fresh_workspace(task, tmp_path / "ws")
    before = bench.snapshot(workspace)
    assert before, "the workspace starts with a file of its own, so a change shows"
    assert bench.files_ok(task, workspace, before) is False, "nothing saved yet"
    (workspace / "notes.txt").write_text("hello", encoding="utf-8")
    assert bench.files_ok(task, workspace, before) is True
    (workspace / "notes.txt").write_text("hello world", encoding="utf-8")
    assert bench.files_ok(task, workspace, before) is False, "the wrong text"
    (workspace / "notes.txt").write_text("hello", encoding="utf-8")
    first = workspace / sorted(before)[0]
    first.write_text("changed", encoding="utf-8")
    assert bench.files_ok(task, workspace, before) is False, "another file changed"


# --- the bench stands in for the person (docs/designs/handover.md) ----------

class _Node:
    """A UI Automation element: a name, children, and a toggle that records itself."""

    def __init__(self, name, children=(), toggled=None):
        self.Name, self._children, self._toggled = name, list(children), toggled

    def GetChildren(self):
        return self._children

    def GetTogglePattern(self):
        return self

    def Toggle(self):
        self._toggled.append(self.Name)


def test_the_bench_answers_an_ask_with_nobody():
    """Under the bench nobody can answer; waiting on stdin was an EOFError (issue 22)."""
    task = next(t for t in bench.TASKS if t.name == "desktop-two")
    real = bench.graph._answer
    with bench.standing_in(task):
        assert bench.graph._answer("What is the code?") == bench.graph.NOBODY
        assert bench.config.STAND_IN is False, "no handover declared: nobody takes one"
    assert bench.graph._answer is real


def test_the_bench_toggles_the_named_control_on_handover(monkeypatch):
    toggled = []
    window = _Node(bench.MARK + "Join", [
        _Node("Name"), _Node("", [_Node("I'm not a robot", toggled=toggled)])])
    monkeypatch.setattr(bench, "fixture_window", lambda: window)
    monkeypatch.setattr(bench.time, "sleep", lambda s: None)
    task = next(t for t in bench.TASKS if t.name == "captcha")
    with bench.standing_in(task):
        assert bench.config.STAND_IN is True
        assert bench.graph._handover({"why": bench.graph.CAPTCHA_WHY}) == ""
    assert toggled == ["I'm not a robot"]
    assert bench.config.STAND_IN is False


class _Field(_Node):
    """A field or a button with the patterns the sign-in stand-in uses."""

    def __init__(self, name, log):
        super().__init__(name)
        self._log = log

    def GetValuePattern(self):
        return self

    def SetValue(self, value):
        self._log.append(("set", self.Name, value))

    def GetInvokePattern(self):
        return self

    def Invoke(self):
        self._log.append(("invoke", self.Name))


def test_the_stand_in_signs_in_through_uia(monkeypatch, capsys):
    log = []
    window = _Node(bench.MARK + "Profile form", [_Node("", [
        _Field("Password", log), _Field("Verification code", log), _Field("Sign in", log)])])
    monkeypatch.setattr(bench, "fixture_window", lambda: window)
    monkeypatch.setattr(bench.time, "sleep", lambda s: None)
    task = next(t for t in bench.TASKS if t.name == "session")
    assert task.handover == "sign-in:Password=hunter2,Verification code=123456,Sign in"
    with bench.standing_in(task):
        assert bench.graph._handover({"why": bench.graph.SIGN_IN_WHY}) == ""
    assert log == [("set", "Password", "hunter2"), ("set", "Verification code", "123456"),
                   ("invoke", "Sign in")]
    out = capsys.readouterr().out
    assert "(the bench, standing in for the person, signed in)" in out
    assert "hunter2" not in out


def test_bench_copies_the_workspace_fresh_and_turns_the_tools_on_only_for_it(tmp_path):
    task = next(t for t in bench.TASKS if t.name == "files-read")
    folder = bench.fresh_workspace(task, tmp_path / "ws")
    (folder / "orders.txt").write_text("changed", encoding="utf-8")
    folder = bench.fresh_workspace(task, tmp_path / "ws")
    assert (folder / "orders.txt").read_text(encoding="utf-8").startswith("Order: A-1042")
    with bench.tools_in(task, folder):
        assert bench.config.WORKSPACE == str(folder)
    assert bench.config.WORKSPACE is None
    save = next(t for t in bench.TASKS if t.name == "desktop-save")
    with bench.tools_in(save, folder):
        assert bench.config.WORKSPACE is None, "a workspace alone does not turn the tools on"

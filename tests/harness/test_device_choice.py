"""Who does it, control or cuse's own code (internal notes, "The choice"): the settings, and the two rules of cuse's own
desktop. The rules are written out here as they were in the tools before the choice had a place of its own."""
import itertools
import sys
from types import SimpleNamespace

import pytest

from cuse.device_choice import Who, choose

SAID = (None, "python", "control", "x")         # a setting that is missing, each value it has, and one it does not have
DESKTOPS = ((False, False), (False, True), (True, False), (True, True))     # cuse's own desktop is used, a control was started there


def config(reads=None, acts=None, looks=None, drives=None):
    desktop = {"reads": reads, "acts": acts, "looks": looks}
    return SimpleNamespace(desktop={k: v for k, v in desktop.items() if v}, browser={"drives": drives} if drives else None)


def test_every_combination_of_settings_and_desktop():
    seen = 0
    for reads, acts, looks, drives in itertools.product(SAID, repeat=4):
        for own, has in DESKTOPS:
            by, there = reads == "control", not own or has
            assert choose(config(reads, acts, looks, drives), own, has) == Who(
                reads=by, acts=by and acts == "control", looks=by and looks == "control" and there,
                windows=by and acts == "control" and there, hand=by and acts == "control" and not own,
                drives=drives == "control"), (reads, acts, looks, drives, own, has)
            seen += 1
    assert seen == 1024


@pytest.mark.parametrize("nothing", [None, SimpleNamespace(), SimpleNamespace(desktop=None, browser=None)])
def test_without_settings_cuse_does_everything(nothing):
    assert not any(choose(nothing))


@pytest.mark.skipif(sys.platform != "win32", reason="Windows device layer")
def test_the_tools_ask_it_with_the_desktop_of_now(monkeypatch):
    from cuse.tools import app, own_desktop, screen
    for reads, acts, looks in itertools.product(SAID, repeat=3):
        ctx = SimpleNamespace(config=config(reads, acts, looks), state={}, depth=0)
        for own, has in DESKTOPS:                   # a control may come up during a run: asked anew each time
            monkeypatch.setattr(own_desktop, "_active", (1, 1) if own else None)
            monkeypatch.setattr(own_desktop, "_control", 1 if has else None)
            who = choose(ctx.config, own, has)
            assert app._who(ctx) == who
            assert (app._reads(ctx) == "control", app._acts(ctx) == "control", app._windows_by_control(ctx), screen._by_control(ctx)) == \
                (who.reads, who.acts, who.windows, who.looks)
            assert app._opens_by_control(ctx) == who.hand       # as real input: never on cuse's own desktop


def test_the_tools_compare_no_setting_themselves():
    """The settings are read in one place, so that a rule changed there holds everywhere."""
    import re
    from pathlib import Path

    import cuse
    compares = re.compile(r"""get\(["'](reads|acts|looks|drives)["']\)\s*(==|!=)|\[["'](reads|acts|looks|drives)["']\]\s*(==|!=)""")
    root = Path(cuse.__file__).parent
    found = {p.relative_to(root).as_posix() for p in root.rglob("*.py") if compares.search(p.read_text(encoding="utf-8"))}
    assert found == {"device_choice.py", "control_program.py", "elevated.py"}


# Who may ask for the choice, by file (internal notes, "What still asks"). A new name here is a new place where control
# and cuse's own code part ways: first see whether a method of `Window` can decide it instead.
MAY_ASK = {
    "cuse/tools/app.py": {"_who", "_reads", "_acts", "_windows_by_control", "_opens_by_control", "_by_control",        # the questions
                          "_surface", "_open", "app_close", "app_window", "app_survey", "Desktop.survey", "use_own_desktop", "_send_posted",
                          "_keyboard_in_field", "_click_field", "app_key", "_dialog_at_once"},        # with another order of steps
    "cuse/tools/own_desktop.py": {"make"},          # OwnDesktop.survey, in the class made there
    "cuse/tools/screen.py": {"_by_control", "_by_hand", "_capture", "_settled", "_after", "screen_watch"},
    "cuse/tools/browser.py": {"_by_control", "_everyday_page"},
    "cuse/control_worker.py": {"act"},
}
# These compare the settings for a reason of their own: starting control, and what a process run as administrator is told.
OWN_RULES = {"cuse/device_choice.py", "cuse/control_program.py", "cuse/elevated.py"}
QUESTIONS = {"choose", "has_control", "_who", "_reads", "_acts", "_windows_by_control", "_opens_by_control", "_by_control"}
ANSWERS = {"reads", "acts", "looks", "hand", "drives"}


def asks(node, file: str) -> bool:
    """Does this piece of code ask who works: names a question, takes an answer from its record, or compares with "control"?"""
    import ast
    if isinstance(node, ast.Compare):
        return any(isinstance(o, (ast.Eq, ast.NotEq)) for o in node.ops) and \
            any(isinstance(x, ast.Constant) and x.value == "control" for x in (node.left, *node.comparators))
    name = node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""
    if name == "_by_control" and file == "cuse/tools/browser.py":
        return False                    # there it opens the page and says None when it did not: work, not a question
    return name in QUESTIONS or isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load) and name in ANSWERS


def askers(source: str, file: str) -> set:
    """The functions of a file that ask, as "function" or "Class.method"; "" for code outside them. `Window` may ask anywhere."""
    import ast
    found = set()

    def look(node, where, inside):
        if isinstance(node, ast.ImportFrom) and any(a.name in QUESTIONS and a.asname for a in node.names):
            found.add("import under another name")
        if not inside and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            where, inside = f"{where}.{node.name}".strip("."), not isinstance(node, ast.ClassDef)
        if asks(node, file):
            found.add(where)
        for child in ast.iter_child_nodes(node):
            if isinstance(node, ast.Attribute) and isinstance(child, ast.Attribute) and child.attr in ANSWERS:
                child = child.value         # something with parts of its own, so no answer
            look(child, where, inside)
    look(ast.parse(source), "", False)
    return {name for name in found if not (file == "agent/native/window.py" and name.startswith("Window."))}


def test_only_the_listed_functions_ask_who_works():
    from pathlib import Path

    import agent
    import cuse
    found = {}
    for package in (agent, cuse):
        root = Path(package.__file__).parent
        for p in root.rglob("*.py"):
            file = p.relative_to(root.parent).as_posix()
            if file not in OWN_RULES and (names := askers(p.read_text(encoding="utf-8"), file)):
                found[file] = names
    assert found == MAY_ASK


@pytest.mark.parametrize("line", ['_who(ctx).acts', 'app._reads(ctx)', 'app._who', 'win.acts', 'getattr(win, "acts", "") != "control"',
                                  '"control" == desktop["reads"]', 'own_desktop.has_control()'])
def test_a_new_place_that_asks_is_noticed(line):
    assert askers(f"def app_new(ctx, win, desktop):\n    def inner():\n        return {line}\n", "cuse/tools/app.py") == {"app_new"}
    assert askers(f"KEPT = {line}\n", "cuse/tools/app.py") == {""}


def test_another_name_for_the_choice_is_noticed():
    assert askers("from ..device_choice import choose as pick\n", "cuse/new.py") == {"import under another name"}


def test_what_window_decides_itself_is_not_asking():
    assert askers("class Window:\n    def act(self):\n        return self._by_control(1)\n", "agent/native/window.py") == set()
    assert askers("class Other:\n    def act(self):\n        return self._by_control(1)\n", "agent/native/window.py") == {"Other.act"}
    # the run's count of replies that only read (cuse/loop.py): an answer is a yes or a word, and has no parts
    assert askers("def app_new(run):\n    run.reads.saw(1)\n    return run.reads.count\n", "cuse/tools/app.py") == set()
    assert askers('def app_new(win):\n    win.acts = "python"\n    return "control" in "x"\n', "cuse/tools/app.py") == set()

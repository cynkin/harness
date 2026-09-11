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


@pytest.mark.parametrize("task", bench.TASKS, ids=lambda t: t.name)
def test_every_task_page_exists_and_opens_on_its_ready_title(task):
    html = (bench.FIXTURES / task.page).read_text(encoding="utf-8")
    title = re.search(r"<title>(.*?)</title>", html).group(1)
    assert title == bench.MARK + task.ready, "wait_ready() looks for exactly this"


@pytest.mark.parametrize("folder", EVAL_PAGES, ids=lambda f: f.name)
def test_every_title_a_page_sets_is_marked(folder):
    """Without the mark, the bench cannot find the window once the title changes."""
    for page in folder.glob("*.html"):
        html = page.read_text(encoding="utf-8")
        for title in re.findall(r"document\.title\s*=\s*[`\"']([^`\"']*)", html):
            assert title.startswith(bench.MARK), f"{page.name}: {title!r}"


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

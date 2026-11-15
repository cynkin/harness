"""Project instructions (cuse/instructions.py, parity F1): home CUSE.md trusted, the working
folder's file wrapped as data, both capped, read only at the start of a new run."""
import pytest

from cuse import instructions, loop, prompts
from cuse.config import Config
from cuse.session import Session
from cuse.tools import registry

from .test_loop import PLAN, Checker, Driver, Gate, Strong, add, done, reply


@pytest.fixture(autouse=True)
def only_core_and_test_tools(monkeypatch):
    monkeypatch.setattr(registry, "_loaded", True)
    monkeypatch.setattr(registry, "_tools", {k: v for k, v in registry._tools.items() if v.toolset == "core"})
    add("echo")


def dirs(tmp_path):
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    return home, work


def test_both_files_home_first_and_only_the_folder_one_wrapped(tmp_path):
    home, work = dirs(tmp_path)
    (home / "CUSE.md").write_text("always be brief", encoding="utf-8")
    (work / "AGENTS.md").write_text("tests live in t/", encoding="utf-8")
    text = instructions.load(home, work)
    assert text.index(instructions.HOME_HEAD) < text.index(instructions.FOLDER_HEAD)
    assert f"{instructions.HOME_HEAD}\nalways be brief" in text
    assert prompts.wrap("tests live in t/") in text
    assert "<data>\nalways be brief" not in text


def test_only_one_and_the_first_name_wins(tmp_path):
    home, work = dirs(tmp_path)
    (work / "CLAUDE.md").write_text("claude notes", encoding="utf-8")
    (work / "AGENTS.md").write_text("agents notes", encoding="utf-8")
    text = instructions.load(home, work)
    assert "agents notes" in text and "claude notes" not in text and instructions.HOME_HEAD not in text
    (work / "AGENTS.md").unlink()
    (work / "CLAUDE.md").unlink()
    (home / "CUSE.md").write_text("home only", encoding="utf-8")
    assert instructions.load(home, work) == f"{instructions.HOME_HEAD}\nhome only"


def test_neither(tmp_path):
    assert instructions.load(*dirs(tmp_path)) == ""


def test_the_cap(tmp_path):
    home, work = dirs(tmp_path)
    (work / "CUSE.md").write_text("x" * 9000, encoding="utf-8")
    text = instructions.load(home, work)
    assert "x" * 8000 in text and "x" * 8001 not in text and "9000 characters" in text


def run_in(tmp_path, home, work, **kw):
    config = Config(root=home)
    driver = Driver(reply(PLAN), reply(done()))
    out = loop.run("g", config=config, driver=driver, gate=Gate(), checker=Checker(True),
                   toolsets=["test"], strong=Strong(), workdir=work, **kw)
    return config, out, driver


def test_the_first_message_carries_them_before_memory(tmp_path):
    home, work = dirs(tmp_path)
    (home / "CUSE.md").write_text("home rule", encoding="utf-8")
    (work / "CUSE.md").write_text("folder rule", encoding="utf-8")
    (home / "memory").mkdir()
    (home / "memory" / "MEMORY.md").write_text("- a remembered fact\n", encoding="utf-8")
    _, _, driver = run_in(tmp_path, home, work)
    first = driver.seen[0]["messages"][1]["content"]
    assert first.startswith("Goal: g")
    assert first.index("home rule") < first.index("folder rule") < first.index("a remembered fact")


def test_nothing_read_on_a_follow_up(tmp_path, monkeypatch):
    home, work = dirs(tmp_path)
    config, out, _ = run_in(tmp_path, home, work)
    read = []
    monkeypatch.setattr(instructions, "load", lambda *a: read.append(a) or "SHOULD NOT APPEAR")
    session = Session.load(out.session_id, root=home / "runs" / "sessions")
    driver = Driver(reply(PLAN), reply(done()))
    loop.run("", config=config, session=session, follow_up="more", driver=driver, gate=Gate(),
             checker=Checker(True), toolsets=["test"], strong=Strong(), workdir=work)
    assert read == []
    assert not any("SHOULD NOT APPEAR" in (m.get("content") or "") for m in driver.seen[0]["messages"])

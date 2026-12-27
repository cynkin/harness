"""Backups before a change, and undo, offline."""
import shutil
from pathlib import Path

import pytest

from cuse import undo
from cuse.approve import AutoApprover, decide
from cuse.config import ROOT, Config
from cuse.gate import Gate
from cuse.types import Context, Tool, ToolResult


class FakeSession:
    def __init__(self, dir):
        self.dir = dir
        self.log = []

    def append(self, type, **fields):
        self.log.append({"type": type, **fields})


def tool(name, effect, facts):
    return Tool(name=name, description="", parameters={}, run=lambda a, c: ToolResult("ok"),
                toolset="test", effect=effect, facts=facts)


WRITE = tool("write_file", "write",
             lambda a, c: {"path": str(Path(c.workdir) / a["path"]), "exists": (Path(c.workdir) / a["path"]).exists()})
SHELL = tool("shell_run", "exec", lambda a, c: {"command": a["command"], "shell": "powershell", "cwd": str(c.workdir)})


@pytest.fixture
def ctx(tmp_path):
    p = tmp_path / "policy.toml"
    shutil.copy(ROOT / "policy.toml", p)
    work = tmp_path / "work"
    work.mkdir()
    return Context(goal="g", session=FakeSession(tmp_path / "session"), workdir=work,
                   config=Config(policy_path=p))


def test_round_trip(tmp_path):
    a, b = tmp_path / "a.txt", tmp_path / "b.txt"
    a.write_text("first a")
    b.write_text("first b")
    s = tmp_path / "s"
    assert undo.back_up(s, [str(a)], tool="write_file", args={"path": str(a)}) == 1
    a.write_text("second a")
    assert undo.back_up(s, [str(a), str(b)], tool="shell_run", args={"command": "x"}) == 2
    a.write_text("third a")
    b.unlink()
    assert [c["n"] for c in undo.changes(s)] == [1, 2]
    assert sorted(undo.undo(s)) == sorted([str(a.resolve()), str(b.resolve())])     # the latest: 2
    assert a.read_text() == "second a" and b.read_text() == "first b"
    assert undo.undo(s) == [str(a.resolve())]                                       # then 1
    assert a.read_text() == "first a"
    assert undo.undo(s) == []                                                       # nothing left
    with pytest.raises(ValueError):
        undo.undo(s, 2)
    assert a.read_text() == "first a"
    assert undo.restore_version(s, 2) and a.read_text() == "second a"


def test_nothing_to_copy(tmp_path):
    assert undo.back_up(tmp_path / "s", [], tool="t", args={}) is None
    assert undo.changes(tmp_path / "s") == []
    with pytest.raises(ValueError):
        undo.undo(tmp_path / "s", 4)


def test_big_files_and_folders_not_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(undo, "BIGGEST", 10)
    big, folder = tmp_path / "big.bin", tmp_path / "dir"
    big.write_bytes(b"x" * 11)
    folder.mkdir()
    n = undo.back_up(tmp_path / "s", [str(big), str(folder)], tool="t", args={})
    record = undo.changes(tmp_path / "s")[0]
    assert n == 1 and record["kept"] == {} and len(record["not_kept"]) == 2


def test_decide_backs_up_an_overwrite(ctx):
    f = Path(ctx.workdir) / "notes.md"
    f.write_text("mine")
    allowed, message = decide(Gate(ctx.config), AutoApprover("once"), WRITE, {"path": "notes.md"}, ctx)
    assert allowed and "change 1" in message
    f.write_text("the agent's")
    undo.commit(ctx.session.dir, 1)
    assert undo.undo(ctx.session.dir) == [str(f.resolve())] and f.read_text() == "mine"


def test_decide_backs_up_a_shell_delete(ctx):
    f = Path(ctx.workdir) / "report.txt"
    f.write_text("keep me")
    allowed, _ = decide(Gate(ctx.config), AutoApprover("once"), SHELL, {"command": "Remove-Item report.txt"}, ctx)
    assert allowed
    f.unlink()                                      # what the command would do
    undo.commit(ctx.session.dir, 1)
    undo.undo(ctx.session.dir)
    assert f.read_text() == "keep me"
    assert any(e["type"] == "change" for e in ctx.session.log)


def test_new_files_are_recorded_and_refusals_are_not(ctx):
    gate = Gate(ctx.config)
    allowed, message = decide(gate, AutoApprover("once"), WRITE, {"path": "new.md"}, ctx)
    assert allowed and "Recorded as change 1" in message      # part-rows.md 1: undo removes new files
    (Path(ctx.workdir) / "x.txt").write_text("x")
    assert not decide(gate, AutoApprover("no"), WRITE, {"path": "x.txt"}, ctx)[0]
    assert not undo.changes(ctx.session.dir)
    (ctx.workdir / "new.md").write_text("fresh")
    undo.commit(ctx.session.dir, 1)
    changes = undo.changes(ctx.session.dir)
    assert len(changes) == 1 and changes[0]["created"] and changes[0]["created"][0].endswith("new.md")


def test_cli_lists_and_undoes(ctx, capsys):
    f = Path(ctx.workdir) / "a.txt"
    f.write_text("one")
    undo.back_up(ctx.session.dir, [str(f)], tool="write_file", args={"path": str(f)}, kind="overwrite")
    f.write_text("two")
    undo.main([str(ctx.session.dir)])
    assert "write_file" in capsys.readouterr().out
    undo.main([str(ctx.session.dir), "1"])
    assert f.read_text() == "one"

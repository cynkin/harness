"""The app's diff view for a change whose own lines were not kept (a command or a whole-file
write): the file against the copy kept before the session first changed it (undo.diff)."""
import pytest

from cuse import undo


def test_a_command_change_gets_a_whole_file_diff(tmp_path):
    session, f = tmp_path / "s", tmp_path / "work" / "notes.txt"
    f.parent.mkdir()
    f.write_text("one\ntwo\nthree\n", encoding="utf-8")
    undo.back_up(session, [str(f)], tool="run_command", args={"command": "sed ..."})
    f.write_text("one\nTWO\nthree\nfour\n", encoding="utf-8")
    undo.back_up(session, [str(f)], tool="run_command", args={"command": "again"})   # a later copy
    d = undo.diff(session, str(f))
    assert d["from"] == 1 and not d["binary"] and not d["same"]
    assert "-two" in d["lines"] and "+TWO" in d["lines"] and "+four" in d["lines"]
    assert d["lines"][0].startswith("@@")


def test_same_binary_big_gone_and_unknown(tmp_path):
    session, f = tmp_path / "s", tmp_path / "a.bin"
    f.write_bytes(b"\0\1\2")
    undo.back_up(session, [str(f)], tool="run_command", args={})
    assert undo.diff(session, str(f))["binary"]
    g = tmp_path / "b.txt"
    g.write_text("x\n", encoding="utf-8")
    undo.back_up(session, [str(g)], tool="run_command", args={})
    assert undo.diff(session, str(g))["same"]
    assert undo.diff(session, str(g), max_bytes=1)["binary"]
    g.unlink()
    d = undo.diff(session, str(g))
    assert d["gone"] and "-x" in d["lines"]
    with pytest.raises(ValueError):
        undo.diff(session, str(tmp_path / "never.txt"))


def test_the_route_needs_a_path_and_a_kept_copy(tmp_path):
    from types import SimpleNamespace
    from cuse.app import server
    from cuse.app.runs import Refused
    calls = []
    app = SimpleNamespace(runs=SimpleNamespace(diff=lambda sid, path: calls.append((sid, path)) or {"ok": 1}))
    with pytest.raises(server.ApiError):
        server.change_diff(app, "sid1", {})
    assert server.change_diff(app, "sid1", {"path": ["C:/w/a.txt"]}) == {"ok": 1} and calls == [("sid1", "C:/w/a.txt")]
    assert Refused

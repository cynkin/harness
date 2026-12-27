"""Undo removes new files; redo brings everything back, offline."""
import pytest

from cuse import undo


def _change(tmp_path, existing_text="old"):
    s = tmp_path / "s"
    a = tmp_path / "a.txt"
    new = tmp_path / "new.txt"
    a.write_text(existing_text)
    n = undo.back_up(s, [str(a), str(new)], tool="write_file", args={})
    a.write_text("changed")
    new.write_text("fresh")
    undo.commit(s, n)
    return s, a, new, n


def test_undo_removes_created_and_restores_overwritten(tmp_path):
    s, a, new, n = _change(tmp_path)
    assert undo.changes(s)[0]["created"] == [str(new.resolve())]
    d = undo.undo_detail(s)
    assert a.read_text() == "old" and not new.exists()
    assert d["restored"] == [str(a.resolve())] and d["removed"] == [str(new.resolve())]


def test_redo_brings_both_back(tmp_path):
    s, a, new, n = _change(tmp_path)
    assert len(undo.undo(s)) == 2
    put = undo.redo(s)
    assert sorted(put) == sorted([str(a.resolve()), str(new.resolve())])
    assert a.read_text() == "changed" and new.read_text() == "fresh"
    rec = undo.changes(s)[0]
    assert "undone" not in rec and rec["redone"]
    undo.undo(s)                                     # and it can be undone again
    assert a.read_text() == "old" and not new.exists()


def test_redo_of_a_change_never_undone_is_refused(tmp_path):
    s, a, new, n = _change(tmp_path)
    with pytest.raises(ValueError):
        undo.redo(s, n)
    with pytest.raises(ValueError):
        undo.redo(s)


def test_created_folder_is_left_and_listed(tmp_path):
    s = tmp_path / "s"
    folder = tmp_path / "newdir"
    undo.back_up(s, [str(folder)], tool="shell_run", args={})
    folder.mkdir()
    (folder / "x.txt").write_text("x")
    d = undo.undo_detail(s)
    assert d["left"] == [str(folder.resolve())] and d["removed"] == []
    assert (folder / "x.txt").exists()
    assert undo.changes(s)[0]["left"] == [str(folder.resolve())]


def test_all_new_change_gets_a_record(tmp_path):
    s = tmp_path / "s"
    n = undo.back_up(s, [str(tmp_path / "x.md")], tool="write_file", args={})
    assert n == 1
    rec = undo.changes(s)[0]
    assert rec["created"] == [str(tmp_path / "x.md")] or rec["created"][0].endswith("x.md")
    assert rec["kept"] == {}


def test_cli_redo(tmp_path, capsys):
    s, a, new, n = _change(tmp_path)
    undo.main([str(s), "1"])
    undo.main([str(s), "--redo"])
    assert "redone" in capsys.readouterr().out and new.read_text() == "fresh"

"""A backup is evidence of the precondition, never evidence that a change happened."""
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from cuse import replacing, undo
from cuse.tools import files, registry
from cuse.types import ToolResult
from .test_undo import AutoApprover, Gate, WRITE, ctx, decide  # noqa: F401


def test_failed_write(ctx, monkeypatch):
    args = dict(path="new.md", content="generated")
    assert decide(Gate(ctx.config), AutoApprover("once"), WRITE, args, ctx)[0]

    def fail(*_):
        raise OSError("publication interrupted")

    monkeypatch.setattr(files, "write_bytes", fail)
    assert not files.write_file(args, ctx).ok
    target = ctx.workdir / "new.md"
    target.write_text("user created independently")
    assert undo.undo(ctx.session.dir) == []
    assert target.read_text() == "user created independently"
    assert undo.changes(ctx.session.dir) == []


def test_already_undone(tmp_path):
    item = tmp_path / "item"
    item.write_text("before")
    n = undo.back_up(tmp_path, [item], tool="write_file", args={})
    item.write_text("after")
    undo.undo(tmp_path, n)
    item.write_text("subsequent user work")
    with pytest.raises(ValueError, match="already undone"):
        undo.undo(tmp_path, n)
    assert item.read_text() == "subsequent user work"
    with pytest.raises(ValueError, match="changed"):
        undo.redo(tmp_path, n)


def _prepare(ctx, name, args, call="test"):
    tool = registry.get(name)
    ctx.gate = Gate(ctx.config)
    with undo.preparing(ctx, call):
        assert decide(ctx.gate, AutoApprover("once"), tool, args, ctx)[0]
    undo.validate(ctx, call, tool, args)
    return tool


def _run(ctx, name, args):
    tool = _prepare(ctx, name, args)
    result = tool.run(args, ctx)
    undo.settle(ctx, "test", result)
    assert result.ok, result.text
    assert files.postcondition(args, ctx, result)
    return result


def test_approval_alone_creates_no_active_change(ctx):
    _prepare(ctx, "write_file", {"path": "x", "content": "x"})
    undo.discard(ctx, "test")
    assert not undo.changes(ctx.session.dir)
    (ctx.workdir / "x").write_text("somebody else")
    assert not undo.undo(ctx.session.dir)


def test_prepared_write_refuses_new_user_file(ctx):
    args = {"path": "new.md", "content": "mine"}
    with undo.preparing(ctx, "t"):
        assert decide(Gate(ctx.config), AutoApprover("once"), WRITE, args, ctx)[0]
    (ctx.workdir / "new.md").write_text("theirs")
    with pytest.raises(ValueError, match="changed"):
        undo.validate(ctx, "t", WRITE, args)
    assert not undo.changes(ctx.session.dir)


@pytest.mark.parametrize("direction", ["undo", "redo"])
@pytest.mark.parametrize("replace", [True, False])
def test_conflict_even_when_identical_bytes_or_preserved_mtime(ctx, direction, replace):
    path = ctx.workdir / "story.txt"
    path.write_text("BEFORE")
    _run(ctx, "write_file", {"path": str(path), "content": "AFTER"})
    if direction == "redo":
        assert undo.undo(ctx.session.dir)
    stat = path.stat()
    if replace:
        other = ctx.workdir / "copy"
        other.write_bytes(path.read_bytes())
        os.replace(other, path)
    else:
        path.write_bytes(b"0" * stat.st_size)
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    before = path.read_bytes()
    with pytest.raises(ValueError, match="changed"):
        getattr(undo, direction)(ctx.session.dir)
    assert path.read_bytes() == before


def test_new_then_modified_repeated_undo_and_redo(ctx):
    path = ctx.workdir / "a"
    for value in ["one", "two", "three"]:
        _run(ctx, "write_file", {"path": str(path), "content": value})
    for _ in range(2):
        for value in ["two", "one", None]:
            assert undo.undo(ctx.session.dir) == [str(path)]
            assert (path.read_text() if path.exists() else None) == value
        for value in ["one", "two", "three"]:
            assert undo.redo(ctx.session.dir) == [str(path)]
            assert path.read_text() == value


@pytest.mark.parametrize("overwrite", [True, False])
def test_move_checks_both_members_before_undo(ctx, overwrite):
    a, b = ctx.workdir / "a", ctx.workdir / "b"
    a.write_text("source")
    if overwrite:
        b.write_text("destination")
    _run(ctx, "move_file", {"source": "a", "destination": "b"})
    a.write_text("new")
    with pytest.raises(ValueError, match="changed"):
        undo.undo(ctx.session.dir)
    assert b.read_text() == "source" and a.read_text() == "new"
    a.unlink()
    undo.undo(ctx.session.dir)
    assert a.read_text() == "source"
    assert b.read_text() == "destination" if overwrite else not b.exists()
    undo.redo(ctx.session.dir)
    assert not a.exists() and b.read_text() == "source"


def test_lost_acknowledgment_before_commit_cannot_adopt_new_file(ctx):
    args = {"path": "x", "content": "agent"}
    result = _prepare(ctx, "write_file", args).run(args, ctx)
    (ctx.workdir / "x").write_text("theirs")
    undo.settle(ctx, "test", result)
    assert result.uncertain
    assert not undo.undo(ctx.session.dir)
    assert (ctx.workdir / "x").read_text() == "theirs"


def test_partial_failure_leaves_recovery_copy_not_ordinary_undo(ctx):
    first, second = ctx.workdir / "one", ctx.workdir / "two"
    first.write_text("one")
    second.write_text("two")
    with undo.preparing(ctx, "cmd"):
        n = undo.back_up(ctx.session.dir, [first, second], tool="shell_run", args={})
    first.unlink()
    undo.settle(ctx, "cmd", ToolResult("partial", uncertain=True))
    assert not undo.changes(ctx.session.dir)
    assert undo.pending(ctx.session.dir)[0]["n"] == n
    assert undo.restore_version(ctx.session.dir, n)
    assert first.read_text() == "one" and second.read_text() == "two"


@pytest.mark.parametrize("direction", ["undo", "redo"])
def test_interrupted_publication_can_resume_after_first_file(tmp_path, monkeypatch, direction):
    paths = [tmp_path / name for name in ("a", "b")]
    for path in paths:
        path.write_text("old")
    n = undo.back_up(tmp_path, paths, tool="shell_run", args={})
    for path in paths:
        path.write_text("new")
    undo.commit(tmp_path, n)
    if direction == "redo":
        undo.undo(tmp_path)
    original = replacing.replace
    count = 0

    def crash(src, dst):
        nonlocal count
        if Path(dst) in paths:
            count += 1
            if count == 2:
                raise OSError("power lost")
        return original(src, dst)

    with monkeypatch.context() as patch:
        patch.setattr(replacing, "replace", crash)
        with pytest.raises(OSError, match="power lost"):
            getattr(undo, direction)(tmp_path)
    assert sorted(p.read_text() for p in paths) == ["new", "old"]
    assert getattr(undo, direction)(tmp_path)
    assert all(p.read_text() == ("old" if direction == "undo" else "new") for p in paths)


def test_concurrent_backups_have_unique_numbers(tmp_path):
    def run(i):
        return undo.back_up(tmp_path, [tmp_path / f"new{i}"], tool="write_file", args={})
    with ThreadPoolExecutor(6) as pool:
        assert sorted(pool.map(run, range(12))) == list(range(1, 13))


def test_legacy_created_name_is_not_ownership(tmp_path):
    import json
    p = tmp_path / "user"
    p.write_text("theirs")
    folder = tmp_path / "backup" / "1"
    folder.mkdir(parents=True)
    (folder / "change.json").write_text(json.dumps({"n": 1, "created": [str(p)], "kept": {}}))
    assert undo.undo_detail(tmp_path)["left"] == [str(p)]
    assert p.read_text() == "theirs"


def test_edit_does_not_overwrite_a_change_since_read(ctx):
    p = ctx.workdir / "notes"
    p.write_text("old")
    files.read_file({"path": str(p)}, ctx)
    p.write_text("old amended")
    assert not files.edit_file({"path": str(p), "old": "old", "new": "new"}, ctx).ok
    assert p.read_text() == "old amended"


def test_write_refuses_read_only_and_hardlinked_targets(ctx):
    p = ctx.workdir / "notes"
    p.write_text("old")
    p.chmod(0o444)
    try:
        assert not files.write_file({"path": str(p), "content": "new"}, ctx).ok
    finally:
        p.chmod(0o644)
    os.link(p, ctx.workdir / "other")
    assert not files.write_file({"path": str(p), "content": "new"}, ctx).ok
    assert p.read_text() == "old"


def test_creation_publication_does_not_replace_a_new_arrival(tmp_path):
    path = tmp_path / "new"
    with pytest.raises(FileExistsError):
        with replacing.staged(path, guarded=True) as tmp:
            tmp.write_text("agent")
            path.write_text("user")
    assert path.read_text() == "user" and list(tmp_path.iterdir()) == [path]


def test_direct_approval_and_tool_roundtrip(ctx):
    args = {"path": "note", "content": "written"}
    assert decide(Gate(ctx.config), AutoApprover("once"), WRITE, args, ctx)[0]
    assert files.write_file(args, ctx).ok
    assert undo.undo(ctx.session.dir) == [str(ctx.workdir / "note")]
    assert not (ctx.workdir / "note").exists()
    undo.redo(ctx.session.dir)
    assert (ctx.workdir / "note").read_text() == "written"


def test_successful_legacy_snapshot_is_not_a_live_creation_record(tmp_path):
    target = tmp_path / "new"
    undo.back_up(tmp_path, [target], tool="write_file", args={})
    target.write_text("newly created by the user")
    assert undo.undo_detail(tmp_path)["left"] == [str(target)]
    assert target.read_text() == "newly created by the user"


def test_missing_final_acknowledgement_is_recoverable(ctx, monkeypatch):
    path = ctx.workdir / "existing"
    path.write_text("before")
    args = {"path": str(path), "content": "new"}
    result = _prepare(ctx, "write_file", args).run(args, ctx)
    with monkeypatch.context() as patch:
        def fail(*_):
            raise OSError("disk full")
        patch.setattr(undo, "_save", fail)
        undo.settle(ctx, "test", result)
    assert result.uncertain and not undo.changes(ctx.session.dir)
    assert undo.pending(ctx.session.dir)
    undo.restore_version(ctx.session.dir, 1)
    assert path.read_text() == "before"
    undo.undo(ctx.session.dir)
    assert path.read_text() == "new"


def test_user_writes_identical_content_before_readback(ctx, monkeypatch):
    publish = files.write_bytes

    def replace_fast(path, data):
        version = publish(path, data)
        twin = path.with_suffix(".twin")
        twin.write_bytes(data)
        os.replace(twin, path)
        return version

    monkeypatch.setattr(files, "write_bytes", replace_fast)
    args = {"path": "a", "content": "same"}
    result = _prepare(ctx, "write_file", args).run(args, ctx)
    undo.settle(ctx, "test", result)
    assert result.uncertain and undo.undo(ctx.session.dir) == []
    assert (ctx.workdir / "a").read_text() == "same"


def test_owned_path_changes_between_reservation_and_publication(ctx):
    args = {"path": "a", "content": "agent"}
    tool = _prepare(ctx, "write_file", args)
    (ctx.workdir / "a").write_text("newly arrived")
    result = tool.run(args, ctx)
    undo.settle(ctx, "test", result)
    assert not result.ok and not undo.undo(ctx.session.dir)
    assert (ctx.workdir / "a").read_text() == "newly arrived"


def test_write_refuses_obsolete_read(ctx):
    target = ctx.workdir / "a"
    target.write_text("first")
    files.read_file({"path": str(target)}, ctx)
    target.write_text("second")
    result = files.write_file({"path": str(target), "content": "replacement"}, ctx)
    assert not result.ok and target.read_text() == "second"


def test_undo_of_move_with_missing_source_backup_leaves_both_members(ctx, monkeypatch):
    monkeypatch.setattr(undo, "BIGGEST", 4)
    src, dest = ctx.workdir / "src", ctx.workdir / "dest"
    src.write_text("too large to backup")
    dest.write_text("old")
    _run(ctx, "move_file", {"source": "src", "destination": "dest"})
    with pytest.raises(ValueError, match="backup"):
        undo.undo(ctx.session.dir)
    assert not src.exists() and dest.read_text() == "too large to backup"


def test_interrupted_undo_wont_resume_over_user_replacement(tmp_path, monkeypatch):
    path = tmp_path / "file"
    path.write_text("prior")
    n = undo.back_up(tmp_path, [path], tool="write_file", args={})
    path.write_text("next")
    undo.commit(tmp_path, n)
    save = undo._save

    def fail_at_end(folder, record):
        if record.get("undone"):
            raise OSError("interrupted")
        save(folder, record)

    with monkeypatch.context() as patch:
        patch.setattr(undo, "_save", fail_at_end)
        with pytest.raises(OSError, match="interrupted"):
            undo.undo(tmp_path)
    assert path.read_text() == "prior"
    path.write_text("someone else")
    with pytest.raises(ValueError, match="changed"):
        undo.undo(tmp_path)
    assert path.read_text() == "someone else"


def test_undo_checks_backup_contents_before_restoration(tmp_path):
    target = tmp_path / "target"
    target.write_text("old")
    n = undo.back_up(tmp_path, [target], tool="write_file", args={})
    target.write_text("new")
    undo.commit(tmp_path, n)
    saved = undo.changes(tmp_path)[0]["kept"][str(target)]
    (tmp_path / "backup" / str(n) / saved).write_text("corrupt")
    with pytest.raises(ValueError, match="changed"):
        undo.undo(tmp_path)
    assert target.read_text() == "new"

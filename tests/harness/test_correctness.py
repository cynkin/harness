import pytest

from cuse.config import load
from cuse.tools import files
from cuse.types import Context


@pytest.fixture
def ctx(tmp_path):
    return Context(goal="test", session=None, workdir=tmp_path, config=load())


@pytest.mark.parametrize("data", [b"old\x81", b"old\xe9", b"\xff\xfeo\x00l\x00d\x00x"])
def test_lossy_edit_refused(ctx, tmp_path, data):
    p = tmp_path / "file.txt"
    p.write_bytes(data)
    files.read_file({"path": str(p)}, ctx)
    result = files.edit_file({"path": str(p), "old": "old", "new": "\u2603"}, ctx)
    assert not result.ok and p.read_bytes() == data


def test_utf16_byte_order(ctx, tmp_path):
    p = tmp_path / "file.txt"
    p.write_bytes("\ufeffold".encode("utf-16-be"))
    assert files.read_file({"path": str(p)}, ctx).ok
    assert files.edit_file({"path": str(p), "old": "old", "new": "new"}, ctx).ok
    assert p.read_bytes() == "\ufeffnew".encode("utf-16-be")


def test_nested_paths_are_serialized(ctx):
    from types import SimpleNamespace as NS
    from cuse.loop import Run
    run = NS(ctx=ctx, tools={k: NS(effect=k, facts=None) for k in ("read", "write")})
    parent = NS(name="write", args={"source": "tree", "destination": "out"})
    child = NS(name="read", args={"path": str(ctx.workdir / "tree" / "a")})
    assert Run.same_path(run, [parent], child)
    assert Run.same_path(run, [child], parent)
    assert not Run.same_path(run, [child], child)
    assert not Run.same_path(run, [parent], NS(name="write", args={"path": "tree2/a"}))


def test_move_into_self_creates_no_folders(ctx, tmp_path):
    (tmp_path / "tree").mkdir()
    assert not files.move_file({"source": "tree", "destination": "tree/sub/new"}, ctx).ok
    assert not (tmp_path / "tree/sub").exists()


def test_schedule_excludes_concurrent_run_even_without_pid(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from cuse import schedule

    sid = schedule.add(tmp_path, "job", at="09:00", system=False)
    entered, release = Event(), Event()
    calls = []

    def goal(*args):
        calls.append(1)
        entered.set()
        assert release.wait(5)
        return 0

    monkeypatch.setattr(schedule, "_run_goal", goal)
    monkeypatch.setattr(schedule, "_alive", lambda text: False)
    with ThreadPoolExecutor() as pool:
        first = pool.submit(schedule.run_scheduled, tmp_path, sid)
        try:
            assert entered.wait(5)
            assert schedule.run_scheduled(tmp_path, sid) == 0
            assert len(calls) == 1
        finally:
            release.set()
        assert first.result() == 0
    assert schedule.run_scheduled(tmp_path, sid, by_hand=True) == 0
    assert len(calls) == 2


def test_redo_stack_and_branch(tmp_path):
    from cuse import undo
    p = tmp_path / "text"
    p.write_text("a")
    for value in ("b", "c"):
        undo.back_up(tmp_path, [str(p)], tool="edit_file", args={})
        p.write_text(value)
    undo.undo(tmp_path)
    undo.undo(tmp_path)
    for value in ("b", "c"):
        undo.redo(tmp_path)
        assert p.read_text() == value
    undo.undo(tmp_path)
    undo.back_up(tmp_path, [str(p)], tool="edit_file", args={})
    with pytest.raises(ValueError):
        undo.redo(tmp_path)


def test_redo_move_and_conflict(tmp_path):
    from cuse import undo
    a, b = tmp_path / "a", tmp_path / "b"
    a.write_text("original")
    undo.back_up(tmp_path, [str(a), str(b)], tool="move_file", args={})
    a.rename(b)
    undo.commit(tmp_path, 1)
    undo.undo(tmp_path)
    b.write_text("unrelated")
    with pytest.raises(ValueError):
        undo.redo(tmp_path)
    assert a.exists() and b.read_text() == "unrelated"
    b.unlink()
    undo.redo(tmp_path)
    assert not a.exists() and b.read_text() == "original"


@pytest.mark.parametrize("edit", [True, False])
def test_failed_publication_leaves_original(ctx, tmp_path, monkeypatch, edit):
    from cuse import replacing
    p = tmp_path / "file.txt"
    p.write_bytes(b"old")
    files.read_file({"path": str(p)}, ctx)
    seen = []

    def fail(src, dst):
        seen.append((src.parent, src.read_bytes(), dst.read_bytes()))
        raise OSError("busy")

    monkeypatch.setattr(replacing, "replace", fail)
    tool = files.edit_file if edit else files.write_file
    assert not tool({"path": str(p), "content": "new", "old": "old", "new": "new"}, ctx).ok
    assert seen == [(tmp_path, b"new", b"old")]
    assert list(tmp_path.iterdir()) == [p] and p.read_bytes() == b"old"


def test_schedule_offsets_and_utc_suffix():
    import datetime as dt
    from cuse import schedule
    from cuse.tools.tasks import parse_when
    now = dt.datetime(2030, 1, 1, 8, tzinfo=dt.timezone.utc)
    expected = (now + dt.timedelta(hours=1)).astimezone().replace(tzinfo=None)
    raw = {"goal": "test", "every": "once", "run_at": "2030-01-01T14:30:00+05:30"}
    assert schedule.validate(raw)["run_at"] == expected.isoformat(timespec="minutes")
    assert schedule.next_run(raw, now) == expected.isoformat(timespec="minutes")
    assert schedule.not_started({"starts": "2030-01-01T09:00Z"}, now)
    assert parse_when("2030-01-01T09:00Z", now) == expected

"""The observed transition matters, even after a successful tool return."""
import threading
from types import SimpleNamespace

import pytest

from cuse import actions, resources
from cuse.tools import app, browser, registry
from cuse.types import Context, ToolResult


@pytest.fixture
def ctx(tmp_path):
    return Context("test", SimpleNamespace(dir=tmp_path), tmp_path, SimpleNamespace(root=tmp_path))


@pytest.mark.parametrize("name", ["app_fill", "browser_fill"])
def test_wrong_field_value_is_not_verified(name, ctx):
    r = ToolResult("sent", changed=True, signature="new", data={"value_matches": False})
    actions.observe(registry.get(name), {"text": "wanted"}, ctx, r, False)
    assert r.uncertain and not r.ok


@pytest.mark.parametrize("module, name", [(browser, "browser_click"), (app, "app_click")])
def test_disconnect_after_input(module, name, ctx):
    def disconnected(*a):
        raise ConnectionError("lost response")
    assert module._safe(name, disconnected)({}, ctx).uncertain


def test_lost_page_ack_never_triggers_another_input(ctx):
    sent = []
    page = SimpleNamespace(dialog=lambda: None, settle=lambda: None, observe=lambda: {"url": "example"})
    ctx.state["browser_seen"] = page.observe()
    def click():
        sent.append(1)
        raise browser.PageChanged("connection lost")
    with pytest.raises(browser.PageChanged):
        browser._perform(ctx, page, click)
    assert len(sent) == 1


def test_missing_download_is_uncertain(ctx):
    r = ToolResult("ok", data={"path": str(ctx.workdir / "missing"), "bytes": 5})
    actions.observe(registry.get("download"), {}, ctx, r, False)
    assert r.uncertain


def test_command_receipt_checks_expected_artifact(ctx):
    r = ToolResult("ok", data={"exit": 0})
    actions.observe(registry.get("shell_run"), {"expected_files": ["report.txt"]}, ctx, r, False)
    assert r.uncertain


def test_shared_readers_and_cancelled_waiter(ctx):
    read = resources.demand(registry.get("read_file"), {"path": "x"}, ctx)
    write = resources.demand(registry.get("write_file"), {"path": "x"}, ctx)
    other = resources.demand(registry.get("write_file"), {"path": "y"}, ctx)
    assert not read.conflicts(other)
    waited = threading.Event()
    def stopped():
        if waited.is_set():
            return True
        waited.set()
        return False
    with resources.acquire(read, lambda: False), resources.acquire(read, lambda: False):
        with pytest.raises(InterruptedError), resources.acquire(write, stopped):
            pytest.fail("writer started while readers held the file")


def test_processes_cannot_both_claim(tmp_path):
    import subprocess
    import sys
    script = "from cuse.journal import Journal; import sys; print(Journal(sys.argv[1]).claim('one','job','job',1)[0])"
    workers = [subprocess.Popen([sys.executable, "-c", script, str(tmp_path)], stdout=subprocess.PIPE)
               for _ in range(4)]
    assert sorted(p.communicate(timeout=20)[0].strip() for p in workers) == [b"maybe"] * 3 + [b"run"]


@pytest.mark.parametrize("name", ["shell_run", "remote_run", "remote_copy"])
def test_failed_command_can_have_partial_effects(ctx, name):
    result = ToolResult("failed", ok=False, data={"exit": 1})
    actions.observe(registry.get(name), {}, ctx, result, False)
    assert result.uncertain


@pytest.mark.parametrize("before", [True, False])
def test_task_settles_only_once_its_child_finishes(ctx, before):
    from cuse.tools.tasks import board
    b = board(ctx)
    task = b.tasks[1] = {"id": 1, "state": "running"}
    call = actions.Actions(ctx)
    tool = registry.get("task_start")
    call.prepare(tool, {"task": "example"}, "a", set())
    if before:
        b.log(task, state="done", status="done")
    result = call.invoke(tool, {"task": "example"}, "a", lambda: False,
                         lambda: ToolResult("accepted", data={"id": 1}))
    call.settle("a", result)
    if not before:
        assert call.book.unsettled(current=True)
        b.log(task, state="done", status="done")
    assert not call.book.unsettled(current=True)
    assert call.book.entries()[-1]["state"] == "done"


@pytest.mark.parametrize("existed", [True, False])
def test_download_does_not_replace_intervening_user_file(ctx, monkeypatch, existed):
    from agent import webtools
    dest = ctx.workdir / "output.zip"
    if existed:
        dest.write_bytes(b"old")

    def transfer(url, into, **kwargs):
        into.write_bytes(b"download")
        dest.write_bytes(b"user")
        return True, "saved"

    monkeypatch.setattr(webtools, "download", transfer)
    result = registry.get("download").run({"url": "https://example.test/x", "path": dest.name}, ctx)
    assert not result.ok and dest.read_bytes() == b"user"
    assert list(ctx.workdir.iterdir()) == [dest]


def test_schedule_receipt_must_match_committed_state(ctx):
    result = ToolResult("added", data={"schedule_id": "new"})
    actions.observe(registry.get("schedule_add"), {"goal": "example"}, ctx, result, False)
    assert result.uncertain


@pytest.mark.parametrize("first, second", [({"message"}, set()), (set(), {"message"})])
def test_reclassification_is_not_a_retry(ctx, first, second):
    tool = registry.get("shell_run")
    call = actions.Actions(ctx)
    args = {"command": "example"}
    ran = []
    for kinds in (first, second):
        call.prepare(tool, args, "a", kinds)
        result = call.invoke(tool, args, "a", lambda: False,
                             lambda: ran.append(1) or ToolResult("lost", uncertain=True))
        call.settle("a", result)
    assert ran == [1] and result.data["duplicate"]

"""The app's run controls (docs/designs/app-controls.md, section 1): pause between steps,
checkpoint, rewind (files back, a fork), follow-up, artifacts, export, folder picker, doctor."""
import json
import threading
import time

from cuse import undo
from cuse.session import Session
from cuse.types import ToolResult
from tests.harness.test_app_runs import Harness, only_core_and_test_tools, wait_for  # noqa: F401
from tests.harness.test_app_server import make  # noqa: F401
from tests.harness.test_loop import PLAN, add, done, reply


def held(event, then):
    """A script item that holds the model call until `event` is set, then answers `then`."""
    def item(messages, tools):
        event.wait(5)
        return then
    return item


# ---- the loop's pause --------------------------------------------------------------------------

def test_pause_waits_between_steps_and_resume_carries_on(tmp_path):
    go_on = threading.Event()
    h = Harness(tmp_path, [reply(PLAN), held(go_on, reply(("echo", {"text": "x"}))), reply(done())])
    sid = h.runs.start("job")
    wait_for(lambda: len(h.drivers[0].seen) == 2)
    h.runs.pause(sid)
    assert h.runs.status(sid) == "paused"
    go_on.set()                                         # the call under way finishes...
    time.sleep(1.2)
    assert len(h.drivers[0].seen) == 2                  # ...and no next step starts while paused
    assert not any(e["type"] == "tool" and e["name"] == "echo" for e in h.runs.events(sid))   # nor its tool
    h.runs.pause(sid, False)
    assert h.finished(sid) == "done"
    events = h.runs.events(sid)
    assert [e["on"] for e in events if e["type"] == "pause"] == [True, False]
    end = [e for e in events if e["type"] == "end"][0]
    assert end["seconds"] < 1.0                         # paused time is not run time
    assert {"type": "status", "session": sid, "status": "paused"} in [
        {k: v for k, v in m.items() if k != "paused_seconds"} for m in h.messages()]


def test_stop_while_paused_ends_the_run(tmp_path):
    go_on = threading.Event()
    h = Harness(tmp_path, [reply(PLAN), held(go_on, reply(("echo", {"text": "x"})))])
    sid = h.runs.start("job")
    wait_for(lambda: len(h.drivers[0].seen) == 2)
    h.runs.pause(sid)
    go_on.set()
    time.sleep(0.3)
    h.runs.stop(sid)
    assert h.finished(sid) == "stopped"


def test_paused_time_does_not_spend_the_time_budget(tmp_path):
    go_on = threading.Event()
    h = Harness(tmp_path, [reply(PLAN), held(go_on, reply(("echo", {"text": "x"}))), reply(done())],
                limits={"seconds": 2})
    sid = h.runs.start("job")
    wait_for(lambda: len(h.drivers[0].seen) == 2)
    h.runs.pause(sid)
    go_on.set()
    time.sleep(2.5)
    h.runs.pause(sid, False)
    assert h.finished(sid) == "done"


# ---- the routes --------------------------------------------------------------------------------

def test_pause_and_unpause_routes(make):
    go_on = threading.Event()
    c = make([reply(PLAN), held(go_on, reply(("echo", {"text": "x"}))), reply(done())])
    sid = c.call("POST", "/api/sessions", {"goal": "job"})[1]["id"]
    wait_for(lambda: len(c.h.drivers[0].seen) == 2)
    assert c.call("POST", f"/api/sessions/{sid}/pause")[1] == {"ok": True, "status": "paused"}
    go_on.set()
    assert c.call("POST", f"/api/sessions/{sid}/unpause")[1]["status"] == "running"
    assert c.h.finished(sid) == "done"
    assert c.call("POST", f"/api/sessions/{sid}/pause")[0] == 409        # not going any more
    assert c.call("POST", "/api/sessions/nope/pause")[0] == 404


def test_checkpoint_rewind_and_follow_up_on_the_fork(make, tmp_path):
    c = make([reply(PLAN), reply(done())], [reply(PLAN), reply(done("again"))])
    sid = c.call("POST", "/api/sessions", {"goal": "job"})[1]["id"]
    assert c.h.finished(sid) == "done"
    folder = c.h.runs.dir(sid)
    target = tmp_path / "work" / "a.txt"
    target.parent.mkdir(exist_ok=True)
    target.write_text("one", encoding="utf-8")
    undo.back_up(folder, [str(target)], tool="write_file", args={"path": str(target)})   # change 1
    target.write_text("two", encoding="utf-8")

    status, mark, _ = c.call("POST", f"/api/sessions/{sid}/checkpoint", {"label": "  after   two "})
    assert status == 200 and mark["type"] == "checkpoint" and mark["label"] == "after two" and mark["backup"] == 1
    undo.back_up(folder, [str(target)], tool="write_file", args={"path": str(target)})   # change 2
    target.write_text("three", encoding="utf-8")
    c.call("POST", f"/api/sessions/{sid}/checkpoint", {})

    status, fork, _ = c.call("POST", f"/api/sessions/{sid}/rewind", {"seq": mark["seq"]})
    assert status == 201 and fork["restored"] == [str(target.resolve())]
    assert target.read_text(encoding="utf-8") == "two"                  # as it was at the checkpoint
    events = Session.load(fork["id"], root=c.h.runs.root).events()
    assert events[-1] == {**events[-1], "type": "fork", "source": sid, "at": mark["seq"]}
    assert [e["seq"] for e in events] == list(range(len(events))) and events[-2]["seq"] == mark["seq"]
    assert len(c.h.runs.events(sid)) > len(events) - 1                  # the old one is kept whole
    assert c.call("POST", f"/api/sessions/{sid}/rewind", {"seq": 1})[0] == 404     # not a checkpoint
    assert c.call("POST", f"/api/sessions/{sid}/rewind", {"seq": "1"})[0] == 400

    assert c.call("POST", f"/api/sessions/{fork['id']}/follow_up", {"text": "do it again"})[0] == 200
    assert c.h.finished(fork["id"]) == "done"
    after = c.h.runs.events(fork["id"])
    assert any(e["type"] == "user" and e.get("follow_up") for e in after)
    assert after[-1]["type"] == "end" and after[-1]["answer"] == "again"
    assert c.call("POST", f"/api/sessions/{fork['id']}/follow_up", {"text": " "})[0] == 400


def test_rewind_refuses_a_going_run(make):
    go_on = threading.Event()
    c = make([reply(PLAN), held(go_on, reply(done()))])
    sid = c.call("POST", "/api/sessions", {"goal": "job"})[1]["id"]
    wait_for(lambda: len(c.h.drivers[0].seen) == 2)
    mark = c.call("POST", f"/api/sessions/{sid}/checkpoint", {"label": "x"})[1]
    assert c.call("POST", f"/api/sessions/{sid}/rewind", {"seq": mark["seq"]})[0] == 409
    go_on.set()
    c.h.finished(sid)


def test_artifacts_list_written_files_backups_and_pictures(make, tmp_path):
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    made = work / "made.txt"

    def write(a, ctx):
        made.write_text("new file", encoding="utf-8")
        return ToolResult("wrote", changed=True, data={"path": str(made)})
    add("write_file", run=write, effect="write")
    c = make([reply(PLAN), reply(("write_file", {"text": "x"})), reply(("write_file", {"text": "y"})), reply(done())])
    sid = c.call("POST", "/api/sessions", {"goal": "make a file"})[1]["id"]
    assert c.h.finished(sid) == "done"
    folder = c.h.runs.dir(sid)
    gone = work / "gone.txt"
    gone.write_text("x", encoding="utf-8")
    undo.back_up(folder, [str(gone)], tool="shell_run", args={})
    gone.unlink()
    (folder / "shot.png").write_bytes(b"\x89PNG\r\n\x1a\nxx")
    rows = c.call("GET", f"/api/sessions/{sid}/artifacts")[1]
    by = {r["name"]: r for r in rows}
    assert set(by) == {"made.txt", "gone.txt", "shot.png"}
    assert by["made.txt"] == {**by["made.txt"], "how": "write_file", "exists": True, "size": 8, "image": False}
    assert by["gone.txt"]["exists"] is False and by["gone.txt"]["size"] is None
    assert by["shot.png"]["image"] is True
    status, pic, _ = c.call("GET", f"/api/sessions/{sid}/file?path={by['shot.png']['path']}")
    assert status == 200 and pic["image"] is True and pic["content"].startswith("data:image/png;base64,")


def test_export_markdown_and_json(make):
    c = make([reply(PLAN), reply(("echo", {"text": "hello"})), reply(done("the answer"))])
    sid = c.call("POST", "/api/sessions", {"goal": "say hello"})[1]["id"]
    assert c.h.finished(sid) == "done"
    md = c.call("GET", f"/api/sessions/{sid}/export?format=md")[1]
    assert md["filename"] == f"{sid}.md"
    text = md["content"]
    assert text.startswith("# say hello") and "## Plan" in text and "1. [ ] look" in text
    assert "`echo` hello: echo hello" in text and "## Answer" in text and "the answer" in text
    assert "done, checked: yes, 3 steps" in text
    js = c.call("GET", f"/api/sessions/{sid}/export?format=json")[1]
    assert json.loads(js["content"])[0]["type"] == "start"
    assert c.call("GET", f"/api/sessions/{sid}/export?format=pdf")[0] == 400


def test_pick_folder_and_doctor(make, tmp_path):
    c = make()
    asked = []
    c.app.pick = lambda start: asked.append(start) or "C:/chosen"
    assert c.call("POST", "/api/pick-folder", {"start": str(tmp_path)})[1] == {"path": "C:/chosen"}
    assert c.call("POST", "/api/pick-folder", {"start": "Z:/no/such"})[1] == {"path": "C:/chosen"}
    assert asked == [str(tmp_path), ""]
    rows = c.call("GET", "/api/doctor")[1]["rows"]
    names = [r["what"] for r in rows]
    assert "home" in names and "versions" in names and "terminal" not in names
    assert next(r for r in rows if r["what"] == "home")["ok"] is True


def test_a_follow_up_can_set_this_tasks_mode_checked_as_for_a_new_run(make):
    c = make([reply(PLAN), reply(done())], [reply(PLAN), reply(done("again"))])
    sid = c.call("POST", "/api/sessions", {"goal": "job"})[1]["id"]
    assert c.h.finished(sid) == "done"
    assert c.call("POST", f"/api/sessions/{sid}/follow_up", {"text": "more", "mode": "nonsense"})[0] == 400
    assert c.call("POST", f"/api/sessions/{sid}/follow_up", {"text": "more", "mode": "ask"})[0] == 200
    assert c.h.finished(sid) == "done"
    assert json.loads((c.h.runs.dir(sid) / "app.json").read_text(encoding="utf-8"))["mode"] == "ask"

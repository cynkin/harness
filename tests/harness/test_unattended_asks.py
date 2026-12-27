"""Unattended runs ask the owner instead of refusing (docs/designs/unattended-asks.md)."""
import json
import threading
import time
from types import SimpleNamespace

from cuse import approve, automations, schedule
from cuse.app.__main__ import write_ask_file
from cuse.config import Config
from tests.harness.test_app_runs import wait_for  # noqa: F401
from tests.harness.test_app_server import make  # noqa: F401
from tests.harness.test_loop import only_core_and_test_tools  # noqa: F401


def answer_next(app, answer: dict, seen: list):
    """Answer the next request the app opens, as the person pressing a button."""
    def go():
        for _ in range(200):
            with app.runs.requests.lock:
                open_ = list(app.runs.requests.open.values())
            if open_:
                seen.append(open_[0].body)
                app.runs.requests.answer(open_[0].id, answer)
                return
            time.sleep(0.02)
    threading.Thread(target=go, daemon=True).start()


def test_the_ask_token_opens_an_ask_and_the_answer_comes_back(make, tmp_path):
    c = make()
    write_ask_file(c.app, tmp_path)
    where = json.loads((tmp_path / "app-ask").read_text(encoding="utf-8"))
    assert where["port"] == c.app.port and where["token"] != c.app.token
    body = {"session": "s1", "body": {"kind": "approval", "tool": "shell_run", "what": "run x", "answer": "once"},
            "seconds": 5}
    status, _, _ = c.call("POST", "/api/asks", body, headers={"X-Cuse-Ask-Token": "wrong"}, token=False)
    assert status == 401
    seen = []
    answer_next(c.app, {"answer": "once"}, seen)
    status, got, _ = c.call("POST", "/api/asks", body, headers={"X-Cuse-Ask-Token": where["token"]}, token=False)
    assert status == 200 and got["answer"] == {"answer": "once"}
    assert seen[0]["unattended"] is True and seen[0]["always"] is False and "answer" not in seen[0]


def test_the_ask_token_cannot_answer_or_read(make, tmp_path):
    c = make()
    write_ask_file(c.app, tmp_path)
    token = json.loads((tmp_path / "app-ask").read_text(encoding="utf-8"))["token"]
    for method, path, body in [("POST", "/api/requests/abc", {"answer": "once"}), ("GET", "/api/sessions", None)]:
        status, _, _ = c.call(method, path, body, headers={"X-Cuse-Ask-Token": token}, token=False)
        assert status == 401


def test_the_unattended_approver_gets_the_owners_yes(make, tmp_path):
    c = make()
    write_ask_file(c.app, tmp_path)
    seen = []
    answer_next(c.app, {"answer": "once"}, seen)
    a = approve.UnattendedApprover(tmp_path, "s2", 5)
    tool = SimpleNamespace(name="shell_run")
    decision = SimpleNamespace(kind="shell", reason="it runs a command")
    assert a.ask(tool, {"command": "dir"}, decision) == "once"
    assert seen[0]["kind"] == "approval" and seen[0]["tool"] == "shell_run"
    answer_next(c.app, {"text": "blue"}, seen)
    assert a.ask_user("Which colour?") == "blue"


def test_no_app_is_a_logged_no(tmp_path):
    said = []
    a = approve.UnattendedApprover(tmp_path, "s3", 1, log=said.append)
    assert a.ask(SimpleNamespace(name="x"), {}, SimpleNamespace(kind="x", reason="")) == "no"
    assert said and "nobody answered" in said[0]


def test_nobody_answering_for_an_absent_checker_is_waited_for_once(tmp_path, monkeypatch):
    """With the checker down every click is a question: an hour's wait for each would hold the run for days."""
    waits, said, replies = [], [], [{"answer": "once"}, None]
    monkeypatch.setattr(approve, "ask_app", lambda *a, **k: waits.append(1) or (replies.pop(0) if replies else None))
    a = approve.UnattendedApprover(tmp_path, "s4", 3600, log=said.append)
    click = SimpleNamespace(name="browser_click")
    unjudged = SimpleNamespace(kind="unasked_change", reason="r", kinds=("unasked_change", "unjudged"))
    assert [a.ask(click, {}, unjudged) for _ in range(4)] == ["once", "no", "no", "no"]
    assert len(waits) == 2 and "checker" in said[-1]
    a.ask(click, {}, SimpleNamespace(kind="purchase", reason="r", kinds=("purchase",)))
    assert len(waits) == 3                          # any other question is still put to the owner
    replies.append({"text": "blue"})
    a.ask_user("Which colour?")                     # the owner is back
    a.ask(click, {}, unjudged)
    assert len(waits) == 5


def test_schedule_ask_off_refuses_at_once(tmp_path):
    cfg = Config(root=tmp_path)
    cfg.limits["schedule.ask"] = 0
    got = schedule.unattended_approver(tmp_path, {"id": "x"}, SimpleNamespace(id="s"), cfg)
    assert isinstance(got, approve.DenyApprover)
    cfg.limits["schedule.ask"] = 1
    assert isinstance(schedule.unattended_approver(tmp_path, {"id": "x"}, SimpleNamespace(id="s"), cfg),
                      approve.UnattendedApprover)


def watcher(tmp_path, folder, answers):
    w = automations.Watcher(tmp_path, Config(root=tmp_path), runner=lambda *a, **k: None)
    asked = []

    def ask(session, body):
        asked.append(body["what"])
        return answers.pop(0) if answers else None
    w.ask = ask
    return w, asked


def test_a_runs_own_writes_ask_before_setting_off_an_automation(tmp_path, monkeypatch):
    folder = tmp_path / "in"
    folder.mkdir()
    a = {"id": "a1", "goal": "tidy", "watch": str(folder), "trigger": "files"}
    w, asked = watcher(tmp_path, folder, [{"answer": "once"}])
    w.items = [a]
    w.seen["a1"] = automations.snapshot(a, 100)

    def fake_run(root, s, runner):                  # the run writes into the folder it watches
        (folder / "made_by_the_run.txt").write_text("x", encoding="utf-8")
        return 0
    monkeypatch.setattr(schedule, "_run_goal", fake_run)
    w.fire(a, ["first.txt"])
    wait_for(lambda: w.approved)
    assert "auto-a1's run changed 1 file(s)" in asked[0]
    assert w.approved[0] == ("a1", ["made_by_the_run.txt"])


def test_own_writes_off_takes_them_in_silently(tmp_path, monkeypatch):
    folder = tmp_path / "in"
    folder.mkdir()
    a = {"id": "a1", "goal": "tidy", "watch": str(folder), "trigger": "files"}
    w, asked = watcher(tmp_path, folder, [])
    w.own_writes = False
    w.items = [a]
    w.seen["a1"] = automations.snapshot(a, 100)
    monkeypatch.setattr(schedule, "_run_goal",
                        lambda root, s, runner: (folder / "b.txt").write_text("x", encoding="utf-8") and 0)
    w.fire(a, ["first.txt"])
    time.sleep(0.3)
    assert not asked and not w.approved


def test_the_hourly_cap_asks_once_and_a_yes_lets_it_run(tmp_path):
    w, asked = watcher(tmp_path, tmp_path, [{"answer": "once"}])
    w.per_hour = 1
    w.ask_past_cap("a1")
    w.ask_past_cap("a1")                            # asked once only
    wait_for(lambda: "a1" in w.past_cap)
    assert len(asked) == 1 and "1 automation runs in the last hour" in asked[0]


def test_a_scheduled_runs_question_holds_a_long_buttons_whole_name(tmp_path, monkeypatch):
    bodies = []
    monkeypatch.setattr(approve, "ask_app", lambda root, session, body, *a, **k: bodies.append(body))
    d = SimpleNamespace(kind="unasked_change", reason="r", kinds=("unasked_change",), label="Show more, then Delete all " * 5)
    approve.UnattendedApprover(tmp_path, "s4", 5).ask(SimpleNamespace(name="browser_click"), {"id": 1}, d)
    assert bodies[0]["args"] == {"id": "1", "the control's whole name": d.label}

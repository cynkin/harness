"""The shared board (agents-next.md 2): claims by revision, owners, release at a task's end."""
import json
import threading
from types import SimpleNamespace

from cuse.tools import tasks, team

from .test_tasks import _hold, fake_ctx


def _lead(tmp_path):
    return fake_ctx(tmp_path, left={"tokens": 1000, "seconds": 100})


def _child(lead, name="task 1"):
    c = fake_ctx(lead.session.dir)
    c.depth = 1
    c.state["team"] = team.team(lead)
    c.state["report_to"] = (None, name)
    return c


def test_add_claim_done_and_results_are_read(tmp_path):
    lead = _lead(tmp_path)
    a = team.team_add({"subject": "find the price"}, lead)
    b = team.team_add({"subject": "write it down", "after": [1]}, lead)
    assert a.ok and b.ok
    kid = _child(lead)
    assert not team.team_claim({"id": 2, "revision": 1}, kid).ok          # its 'after' is not done
    ready = team.team_list({"ready": True}, kid).data["items"]
    assert [i["id"] for i in ready] == [1]
    got = team.team_claim({"id": 1, "revision": 1}, kid)
    assert got.ok and got.data["owner"] == "task 1" and got.data["revision"] == 2
    assert team.team_done({"id": 1, "revision": 2, "result": "7 USD"}, kid).ok
    items = team.team_list({}, kid).data["items"]
    assert items[0]["result"] == "7 USD" and items[0]["state"] == "done"
    assert team.team_claim({"id": 2, "revision": 1}, kid).ok                # now ready
    rows = [json.loads(x) for x in (tmp_path / "team.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [r["action"] for r in rows] == ["add", "add", "claim", "done", "claim"]


def test_a_stale_revision_is_refused_with_the_current_one(tmp_path):
    lead = _lead(tmp_path)
    team.team_add({"subject": "x"}, lead)
    one, two = _child(lead, "task 1"), _child(lead, "task 2")
    assert team.team_claim({"id": 1, "revision": 1}, one).ok
    r = team.team_claim({"id": 1, "revision": 1}, two)
    assert not r.ok and "revision is now 2" in r.text


def test_only_one_of_many_racing_claims_wins(tmp_path):
    lead = _lead(tmp_path)
    team.team_add({"subject": "x"}, lead)
    kids = [_child(lead, f"task {i}") for i in range(8)]
    wins = []
    ts = [threading.Thread(target=lambda k=k: wins.append(team.team_claim({"id": 1, "revision": 1}, k).ok))
          for k in kids]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert wins.count(True) == 1


def test_owner_or_lead_release_and_done_lead_only_drops(tmp_path):
    lead = _lead(tmp_path)
    team.team_add({"subject": "x"}, lead)
    one, two = _child(lead, "task 1"), _child(lead, "task 2")
    team.team_claim({"id": 1, "revision": 1}, one)
    assert not team.team_release({"id": 1, "revision": 2}, two).ok
    assert not team.team_done({"id": 1, "revision": 2, "result": "r"}, two).ok
    assert not team.team_drop({"id": 1, "revision": 2}, one).ok
    assert team.team_release({"id": 1, "revision": 2}, lead).ok
    assert team.team_drop({"id": 1, "revision": 3}, lead).ok
    assert team.team_list({"state": "dropped"}, lead).data["items"][0]["id"] == 1
    assert not team.team_done({"id": 1, "revision": 4, "result": "r"}, lead).ok   # already dropped


def test_an_ended_task_releases_what_it_holds(tmp_path, monkeypatch):
    lead = _lead(tmp_path)
    started = threading.Event()
    _hold(monkeypatch, started)
    assert tasks.task_start({"task": "a", "budget": {"tokens": 10, "seconds": 10}}, lead).ok
    started.wait(2)
    board = team.team(lead)
    board.add("x", "", [], "lead")
    assert board.change(1, 1, "task 1", "claim")["state"] == "claimed"
    tasks.task_cancel({"id": 1}, lead)
    tasks.board(lead).tasks[1]["_thread"].join(3)
    assert board.items[1]["state"] == "pending" and board.items[1]["owner"] == ""


def test_the_cap_and_the_lengths(tmp_path, monkeypatch):
    lead = _lead(tmp_path)
    team.team(lead).max_items = 2                       # [limits] team.max_items
    team.team_add({"subject": "s" * 500, "detail": "d" * 9000}, lead)
    team.team_add({"subject": "y"}, lead)
    assert not team.team_add({"subject": "z"}, lead).ok
    item = team.team(lead).items[1]
    assert len(item["subject"]) == 200 and len(item["detail"]) == 8000
    team.team(lead).max_items = 5
    assert not team.team_add({"subject": "w", "after": [9]}, lead).ok


def test_children_of_task_start_get_the_board_tools_but_not_drop(tmp_path, monkeypatch):
    from cuse import loop
    from cuse.config import Config
    from .test_loop import GOAL, PLAN, Checker, Driver, Gate, Strong, done, reply
    seen = {}
    real = loop.Run.__init__

    def spy(self, *a, **kw):
        real(self, *a, **kw)
        seen[self.ctx.depth] = set(self.tools)
    monkeypatch.setattr(loop.Run, "__init__", spy)
    board = team.TeamBoard(tmp_path)
    loop.run(GOAL, config=Config(root=tmp_path), driver=Driver(reply(PLAN), reply(done())), gate=Gate(),
             checker=Checker(True, True, True), strong=Strong(), toolsets=["files"], depth=1,
             state={"team": board, "report_to": (None, "task 1")}, rounds=0)
    have = seen.get(1, set())
    assert {"team_add", "team_list", "team_claim", "team_done", "team_release"} <= have
    assert "team_drop" not in have and "task_start" not in have

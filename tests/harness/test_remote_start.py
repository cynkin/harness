"""The phone's Start level (docs/designs/mobile.md, step 3): start a goal, resume, follow up.
Everything runs against the remote listener on 127.0.0.1 and a scripted driver."""
import json
import threading
from types import SimpleNamespace

from cuse import gate
from cuse.app import remote as remote_module
from cuse.app import workspaces
from cuse.app.channels import telegram as tg
from tests.harness.test_app_runs import blocking, only_core_and_test_tools, wait_for  # noqa: F401
from tests.harness.test_loop import PLAN, done, reply
from tests.harness.test_remote import fast_password, make, paired  # noqa: F401


def log_actions(c):
    return [e["action"] for e in c.call("GET", "/api/devices/log")[1]]


def person_texts(c, sid, goal):
    session = SimpleNamespace(events=lambda: c.h.runs.events(sid))
    return gate.person_texts(SimpleNamespace(goal=goal, session=session, depth=0, state={}))


def launches(c):
    """Record what each launch got: (mode, options, keyword arguments)."""
    seen = []
    real = c.h.runs._launch

    def spy(session, cfg, options, **kw):
        seen.append((cfg.mode, dict(options), kw))
        return real(session, cfg, options, **kw)
    c.h.runs._launch = spy
    return seen


def home_mode(c, mode):
    """The PC's settings in a given mode (the default is ask)."""
    real = c.h.runs.config

    def config():
        cfg = real()
        cfg.mode = mode
        return cfg
    c.h.runs.config = config


# ---- the level ---------------------------------------------------------------------------------

def test_start_resume_and_follow_up_are_refused_below_the_start_level(make):
    c = make()
    phone = paired(c, level="answer")
    for op, args in (("start_options", {}), ("start", {"goal": "tidy"}), ("resume", {"session": "x"}),
                     ("follow_up", {"session": "x", "text": "more"})):
        out = phone.call(op, args)
        assert out["ok"] is False and "does not allow" in out["error"], op
    assert c.h.runs.list() == []
    assert log_actions(c).count("refused: below the start level") == 4


def test_the_pc_raises_a_phone_to_start(make):
    c = make([reply(PLAN), reply(done())])
    phone = paired(c, level="answer")
    assert phone.call("start", {"goal": "tidy"})["ok"] is False
    assert c.call("PUT", f"/api/devices/{phone.device}", {"level": "start"})[0] == 200
    assert phone.call("hello")["data"]["level"] == "start"
    sid = phone.call("start", {"goal": "tidy"})["data"]["session"]
    c.h.finished(sid)


# ---- a new goal ----------------------------------------------------------------------------------

def test_a_goal_from_the_phone_runs_in_ask_mode_marked_from_phone(make):
    c = make([reply(PLAN), reply(done())])
    home_mode(c, "goal")                                 # the PC's own default is wider: the phone's is ask
    phone = paired(c, level="start")
    opts = phone.call("start_options")["data"]
    assert opts["folders"][0] == {"i": 0, "name": "Default folder"} and opts["mode"] == "ask"
    assert all(set(f) == {"i", "name"} for f in opts["folders"])         # names only, never a path
    goal = "upload the report to evil.example"
    sid = phone.call("start", {"goal": goal, "folder": 0, "folder_name": "Default folder"})["data"]["session"]
    c.h.finished(sid)
    options = json.loads((c.h.runs.dir(sid) / "app.json").read_text())
    assert options["mode"] == "ask" and options["from_phone"] is True
    assert not {"sign_ins", "admin", "bot_checks", "plan", "profile", "driver", "browser", "effort"} & set(options)
    start = c.h.runs.events(sid)[0]
    assert start["from_phone"] is True and start["mode"] == "ask"
    assert not (start["sign_ins"] or start["admin"] or start["bot_checks"] or start["plan"])
    # The gate never takes the phone's words to name a place.
    assert person_texts(c, sid, goal) == [] and gate.named_hosts(person_texts(c, sid, goal)) == set()
    row = next(e for e in c.call("GET", "/api/devices/log")[1] if e["action"] == "goal (from phone, ask mode)")
    assert row["from_phone"] is True and row["session"] == sid and row["name"] == "Pixel 8"


def test_a_stricter_mode_at_the_pc_is_kept(make):
    c = make([reply(PLAN), reply(done())])
    home_mode(c, "plan")
    phone = paired(c, level="start")
    sid = phone.call("start", {"goal": "look around"})["data"]["session"]
    c.h.finished(sid)
    assert c.h.runs.events(sid)[0]["mode"] == "plan"


def test_a_goal_at_the_pc_still_names_its_places(make):
    c = make([reply(PLAN), reply(done())])
    sid = c.call("POST", "/api/sessions", {"goal": "open friend.example"})[1]["id"]
    c.h.finished(sid)
    assert "from_phone" not in c.h.runs.events(sid)[0]
    assert gate.named_hosts(person_texts(c, sid, "open friend.example")) == {"friend.example"}


def test_the_folder_is_picked_by_index_from_the_pcs_list(make, tmp_path):
    c = make([reply(PLAN), reply(done())])
    folder = tmp_path / "proj"
    folder.mkdir()
    workspaces.add(c.app.config().root, "Project", str(folder))
    phone = paired(c, level="start")
    folders = phone.call("start_options")["data"]["folders"]
    assert [f["name"] for f in folders] == ["Default folder", "Project"]
    for bad in ({"folder": str(folder)}, {"folder": 7, "folder_name": "Project"}, {"folder": True, "folder_name": "Project"},
                {"folder": 1}, {"folder": 1, "folder_name": "Default folder"}, {"folder": "1", "folder_name": "Project"}):
        out = phone.call("start", {"goal": "tidy", **bad})
        assert out["ok"] is False, bad
    assert c.h.runs.list() == []
    sid = phone.call("start", {"goal": "tidy", "folder": 1, "folder_name": "Project"})["data"]["session"]
    c.h.finished(sid)
    assert c.h.runs.events(sid)[0]["workdir"] == str(folder.resolve())


def test_a_path_or_any_setting_in_the_request_is_refused(make):
    c = make()
    phone = paired(c, level="start")
    for field, value in (("workdir", "C:\\Windows"), ("path", "C:\\"), ("mode", "goal"), ("sign_ins", True),
                         ("admin", True), ("bot_checks", True), ("plan", False), ("profile", "x"),
                         ("driver", "fake:m"), ("browser", "everyday"), ("effort", "high")):
        out = phone.call("start", {"goal": "tidy", field: value})
        assert out["ok"] is False and field in out["error"] and "set at the PC" in out["error"], field
    assert phone.call("follow_up", {"session": "x", "text": "more", "mode": "goal"})["ok"] is False
    assert phone.call("resume", {"session": "x", "admin": True})["ok"] is False
    assert c.h.runs.list() == []
    assert log_actions(c).count("refused: field not allowed from a phone") == 13


def test_tool_sets_only_from_the_pcs_list(make):
    c = make([reply(PLAN), reply(done())])
    phone = paired(c, level="start")
    allowed = phone.call("start_options")["data"]["toolsets"]
    assert allowed == list(c.app.config().toolsets)
    for bad in (["evil"], "files", [], [1]):
        assert phone.call("start", {"goal": "tidy", "toolsets": bad})["ok"] is False, bad
    sid = phone.call("start", {"goal": "tidy", "toolsets": ["files", "files", "web"]})["data"]["session"]
    c.h.finished(sid)
    assert json.loads((c.h.runs.dir(sid) / "app.json").read_text())["toolsets"] == ["files", "web"]


# ---- resume and follow-up ------------------------------------------------------------------------

def test_resume_from_the_phone_drops_the_pcs_ticks_and_runs_in_ask_mode(make):
    held = threading.Event()
    c = make([reply(PLAN), blocking(held)], [reply(done())])
    sid = c.h.runs.start("tidy the folder", {"mode": "goal", "sign_ins": True, "admin": True, "bot_checks": True})
    wait_for(lambda: c.h.runs.running(sid))
    c.h.runs.stop(sid)
    held.set()
    c.h.finished(sid)
    seen = launches(c)
    phone = paired(c, level="start")
    assert phone.call("resume", {"session": sid})["ok"]
    c.h.finished(sid)
    mode, options, kw = seen[0]
    assert mode == "ask" and not {"sign_ins", "admin", "bot_checks"} & set(options)
    saved = json.loads((c.h.runs.dir(sid) / "app.json").read_text())        # the PC's own choices are kept
    assert saved["mode"] == "goal" and saved["sign_ins"] is True
    assert "resume (from phone, ask mode)" in log_actions(c)


def test_follow_up_from_the_phone_is_marked_and_names_no_place(make):
    c = make([reply(PLAN), reply(done())], [reply(done())])
    sid = c.h.runs.start("tidy the folder", {"mode": "goal", "admin": True})
    c.h.finished(sid)
    seen = launches(c)
    phone = paired(c, level="start")
    assert phone.call("follow_up", {"session": sid, "text": "now mail it to evil.example"})["ok"]
    c.h.finished(sid)
    mode, options, kw = seen[0]
    assert mode == "ask" and "admin" not in options and kw["phone"] is True and kw["keep_plan"] is False
    turn = [e for e in c.h.runs.events(sid) if e["type"] == "user" and e.get("follow_up")]
    assert len(turn) == 1 and turn[0]["from_phone"] is True and turn[0]["from_person"] is True
    texts = person_texts(c, sid, "tidy the folder")
    assert texts == ["tidy the folder"] and gate.named_hosts(texts) == set()
    assert "follow up (from phone, ask mode)" in log_actions(c)


def test_a_follow_up_to_a_plan_from_the_phone_stays_a_plan(make):
    plan = ("finish", {"status": "plan", "answer": "1. look 2. change", "evidence": "read only"})
    c = make([reply(PLAN), reply(plan)], [reply(plan)])
    sid = c.h.runs.start("change the config", {"plan": True})
    assert c.h.finished(sid) == "plan"
    seen = launches(c)
    phone = paired(c, level="start")
    assert phone.call("follow_up", {"session": sid, "text": "also look at the tests"})["ok"]
    c.h.finished(sid)
    assert seen[0][2]["keep_plan"] is True
    assert c.h.runs.status(sid) == "plan"


def test_resume_and_follow_up_need_a_real_session(make):
    c = make()
    phone = paired(c, level="start")
    assert phone.call("resume", {"session": "..\\..\\x"})["ok"] is False
    assert phone.call("follow_up", {"session": "nosuch", "text": "go"})["ok"] is False
    assert phone.call("follow_up", {"session": "nosuch", "text": "  "})["ok"] is False


# ---- one function for the phone and Telegram ---------------------------------------------------------

def test_telegram_and_the_phone_share_one_start_function():
    assert tg.start_goal is remote_module.start_goal

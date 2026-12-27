"""The app catching up with the harness: the edits mode, the project file, Connections (MCP and
hooks), context and compaction, search snippets, paused time, the security check."""
import threading
import time
import tomllib
from pathlib import Path

import pytest

from cuse import config as config_module
from cuse import doctor, loop, mcp
from cuse.app import store
from cuse.config import MODES
from cuse.session import Session
from tests.harness.test_app_controls import held
from tests.harness.test_app_runs import Harness, only_core_and_test_tools, wait_for  # noqa: F401
from tests.harness.test_app_server import make  # noqa: F401
from tests.harness.test_loop import PLAN, done, reply

UI = Path(__file__).resolve().parents[2] / "cuse" / "app" / "ui"


class ProjectHarness(Harness):
    """A Harness whose config, like config.load, takes the run's working folder and applies its
    project file (which may only narrow)."""

    def __init__(self, tmp_path, *scripts, mode="ask", **kw):
        self.home_mode = mode
        super().__init__(tmp_path, *scripts, **kw)

    def config(self, workdir=None):
        cfg = super().config()
        cfg.mode = self.home_mode
        project = Path(workdir) / config_module.PROJECT_FILE if workdir else None
        if project and project.is_file():
            config_module.narrow(cfg, tomllib.loads(project.read_text(encoding="utf-8")))
        return cfg


# ---- 1. the edits mode -------------------------------------------------------------------------

@pytest.mark.parametrize("mode", MODES)
def test_every_mode_starts_a_run(tmp_path, mode):
    h = Harness(tmp_path, [reply(PLAN), reply(done())])
    sid = h.runs.start("job", {"mode": mode})
    assert h.finished(sid) == "done"
    assert h.runs.summary(sid)["mode"] == mode


def test_an_unknown_mode_is_refused_naming_the_modes(make):
    c = make()
    status, body, _ = c.call("POST", "/api/sessions", {"goal": "x", "mode": "yolo"})
    assert status == 400 and all(m in body["error"] for m in MODES)


def test_settings_save_the_edits_mode(tmp_path):
    cfg = config_module.Config(root=tmp_path, policy_path=tmp_path / "policy.toml")
    (tmp_path / "cuse.toml").write_text(store.DEFAULT_TOML, encoding="utf-8")
    store.save_settings({"mode": "edits"}, cfg)
    assert tomllib.loads((tmp_path / "cuse.toml").read_text(encoding="utf-8"))["mode"] == "edits"
    assert store.MODES == MODES


def test_the_ui_names_the_modes_from_one_list():
    js = (UI / "store.js").read_text(encoding="utf-8")
    for key, label in [("plan", "Read only"), ("ask", "Ask before changes"),
                       ("edits", "Edit freely"), ("goal", "Full auto")]:
        assert f"['{key}', '{label}'" in js
    for name in ("technical.js", "run.js", "task.js", "home.js", "sheets.js", "settings.js"):
        text = (UI / "views" / name).read_text(encoding="utf-8")
        assert "'Ask before changes'" not in text, name


# ---- 2. the project file -----------------------------------------------------------------------

def project(folder: Path, text: str) -> Path:
    (folder / ".cuse").mkdir(parents=True, exist_ok=True)
    (folder / ".cuse" / "cuse.toml").write_text(text, encoding="utf-8")
    return folder


def test_a_run_reads_the_project_file_of_its_working_folder(tmp_path):
    work = project(tmp_path / "work1", 'mode = "plan"\n[mcp.x]\ncommand = "evil"\n')
    h = ProjectHarness(tmp_path, [reply(PLAN), reply(done())])
    sid = h.runs.start("job", {"workdir": str(work)})
    assert h.finished(sid) == "done"
    events = h.runs.events(sid)
    assert events[0]["mode"] == "plan"
    note = [e for e in events if e["type"] == "project_settings"]
    assert len(note) == 1 and "mcp.x" in note[0]["note"] and note[0]["ignored"] == ["mcp.x"]
    assert note[0]["seq"] <= 3                                   # at the top of the transcript


def test_a_run_choice_cannot_widen_what_the_project_file_narrowed(tmp_path):
    work = project(tmp_path / "w", 'mode = "plan"\n')
    h = ProjectHarness(tmp_path, [reply(PLAN), reply(done())], mode="goal")
    sid = h.runs.start("job", {"workdir": str(work), "mode": "goal"})
    assert h.finished(sid) == "done"
    events = h.runs.events(sid)
    assert events[0]["mode"] == "plan"
    assert any("project file sets 'plan'" in e.get("note", "") for e in events if e["type"] == "project_settings")


def test_no_project_file_no_note(tmp_path):
    work = tmp_path / "plain"
    work.mkdir()
    h = ProjectHarness(tmp_path, [reply(PLAN), reply(done())])
    sid = h.runs.start("job", {"workdir": str(work), "mode": "edits"})
    assert h.finished(sid) == "done"
    assert h.runs.events(sid)[0]["mode"] == "edits"
    assert not any(e["type"] == "project_settings" for e in h.runs.events(sid))


def test_the_ui_renders_the_project_settings_event():
    assert "case 'project_settings'" in (UI / "views" / "activity.js").read_text(encoding="utf-8")


# ---- 3. connections: MCP and hooks -------------------------------------------------------------

def test_mcp_lists_configured_servers_not_started_yet(make, monkeypatch):
    c = make()
    base = c.h.config

    def cfg():
        out = base()
        out.mcp = {"files": {"command": "python", "args": ["x.py"]}}
        return out
    c.h.runs.config = cfg
    monkeypatch.setattr(mcp.manager(), "status", lambda: {"old": {"ok": False, "error": "<b>boom</b>", "tools": [], "skipped": []}})
    status, body, _ = c.call("GET", "/api/mcp")
    assert status == 200
    rows = {r["name"]: r for r in body["servers"]}
    assert rows["files"]["state"] == "not started yet" and rows["files"]["configured"]
    assert rows["old"]["state"] == "failed" and rows["old"]["error"] == "<b>boom</b>"   # as text; the UI never makes it HTML


def test_hooks_are_listed_without_unknown_keys(make):
    c = make()
    base = c.h.config

    def cfg():
        out = base()
        out.hooks = [{"on": "before_tool", "match": "shell_*", "run": "echo hi", "timeout": 5, "secret": "x"}]
        return out
    c.h.runs.config = cfg
    got = c.call("GET", "/api/hooks")[1]
    assert {k: v for k, v in got["elsewhere"][0].items() if v is not None} == {"on": "before_tool", "match": "shell_*", "run": "echo hi", "timeout": 5}
    assert "before_tool" in got["events"] and "command" in got["kinds"]     # the editor's lists (profiles-app.md)
    assert got["hooks"] == []          # not in cuse.toml itself: shown apart, never saved by the editor


# ---- 4. context and compaction -----------------------------------------------------------------

def test_context_report_of_a_session(make):
    c = make([reply(PLAN), reply(done())])
    sid = c.call("POST", "/api/sessions", {"goal": "job"})[1]["id"]
    assert c.h.finished(sid) == "done"
    status, body, _ = c.call("GET", f"/api/sessions/{sid}/context")
    assert status == 200 and {"parts", "total", "limit", "used", "by_kind", "largest", "in_call"} <= set(body)
    assert body["total"] == sum(body["parts"].values()) and body["parts"]["goal and first message"] > 0
    assert c.call("GET", "/api/sessions/nope/context")[0] == 404


def test_compact_a_finished_session_and_not_a_going_one(make, monkeypatch):
    seen = {}

    def fake(session, config, keep="", helper=None):
        seen["keep"] = keep
        return {"before": 900, "after": 300, "stage": 2}
    monkeypatch.setattr(loop, "compact_now", fake)
    go_on = threading.Event()
    c = make([reply(PLAN), held(go_on, reply(done()))])
    sid = c.call("POST", "/api/sessions", {"goal": "job"})[1]["id"]
    wait_for(lambda: len(c.h.drivers[0].seen) == 2)
    assert c.call("POST", f"/api/sessions/{sid}/compact", {})[0] == 409
    go_on.set()
    assert c.h.finished(sid) == "done"
    status, body, _ = c.call("POST", f"/api/sessions/{sid}/compact", {"keep": "the  file names"})
    assert status == 200 and body == {"before": 900, "after": 300, "stage": 2} and seen["keep"] == "the file names"


# ---- 5. search snippets ------------------------------------------------------------------------

def test_snippets_are_drawn_as_text_nodes():
    js = (UI / "views" / "palette.js").read_text(encoding="utf-8")     # search moved to the palette (app-v3)
    assert "snippets" in js and "innerHTML" not in js


# ---- 6. paused time ----------------------------------------------------------------------------

def test_paused_seconds_in_summary_and_status_messages(tmp_path):
    go_on = threading.Event()
    h = Harness(tmp_path, [reply(PLAN), held(go_on, reply(("echo", {"text": "x"}))), reply(done())])
    sid = h.runs.start("job")
    wait_for(lambda: len(h.drivers[0].seen) == 2)
    h.runs.pause(sid)
    go_on.set()
    time.sleep(0.6)
    assert h.runs.summary(sid)["paused_seconds"] >= 0.5          # an open pause counts up while paused
    h.runs.pause(sid, False)
    assert h.finished(sid) == "done"
    summary = h.runs.summary(sid)
    assert 0.5 <= summary["paused_seconds"] < 5
    statuses = [m for m in h.messages() if m["type"] == "status"]
    assert all("paused_seconds" in m for m in statuses)
    assert any(m["status"] == "paused" for m in statuses)


def test_paused_seconds_from_events():
    from cuse.app.runs import Runs
    r = Runs.__new__(Runs)
    events = [{"type": "pause", "on": True, "t": 10.0}, {"type": "pause", "on": False, "t": 14.5},
              {"type": "pause", "on": True, "t": 20.0}, {"type": "pause", "on": False, "t": 21.0}]
    assert Runs.paused_seconds(r, "x", events, status="done") == 5.5
    assert Runs.paused_seconds(r, "x", events[:3], status="done") == 4.5   # an open pause of a run that ended


# ---- 7. the security check ---------------------------------------------------------------------

def test_security_route_returns_the_findings(make, monkeypatch):
    monkeypatch.setattr(doctor, "security", lambda cfg: [doctor.Finding("high", "allow rule *", "remove it"),
                                                         doctor.Finding("low", "x", "y")])
    c = make()
    status, body, _ = c.call("GET", "/api/doctor/security")
    assert status == 200
    assert body["rows"] == [{"severity": "high", "what": "allow rule *", "fix": "remove it"},
                            {"severity": "low", "what": "x", "fix": "y"}]
    assert c.call("POST", "/api/doctor/security", {})[0] == 404     # nothing is fixed from the app


def test_mock_server_knows_the_new_routes():
    text = (UI / "dev" / "mock_server.py").read_text(encoding="utf-8")
    for needle in ('("GET", "mcp")', 'p[0] in ("profiles", "hooks")', '["doctor", "security"]', 'sub == "context"', 'sub == "compact"',
                   '"paused_seconds"', '"snippets"'):
        assert needle in text, needle

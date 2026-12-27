"""watch-mon's history as tools of a run ([monitor], internal notes)."""
import socket
import sys
from pathlib import Path

import pytest

from cuse import config, loop, mcp, monitor, schema
from cuse.config import Config
from cuse.session import Session

from .test_loop import PLAN, Checker, Driver, Gate, Strong, done, reply
from .test_mcp import FIXTURE, only_core  # noqa: F401 (a fixture)


def load(tmp_path, text):
    p = tmp_path / "cuse.toml"
    p.write_text(text, encoding="utf-8")
    return config.load(p)


@pytest.fixture
def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        yield s.getsockname()[1]


@pytest.fixture
def closed_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))        # bound and not listening: nothing else can take it meanwhile
        yield s.getsockname()[1]


@pytest.mark.parametrize("text", ["", "[monitor]\n", '[monitor]\nuse = "off"\n', '[monitor]\nuse = true\n', 'monitor = "on"\n'])
def test_it_is_off_unless_the_person_turned_it_on(tmp_path, text):
    assert load(tmp_path, text).mcp == {}


def test_on_is_a_server_whose_tools_read_and_give_no_recorded_text(tmp_path):
    e = load(tmp_path, '[monitor]\nuse = "on"\n').mcp["monitor"]
    assert mcp.check("monitor", e) == ""
    assert Path(e["command"]).name == "Monitor.Mcp.exe" and e["effect"] == "read"
    assert e["args"] == ["--access", "activity"]
    assert "Host=127.0.0.1" in e["env"]["MONITOR_PG"] and "assword" not in str(e)


def test_the_person_chooses_what_it_may_read_and_a_typo_gives_the_least(tmp_path):
    assert load(tmp_path, '[monitor]\nuse = "on"\naccess = "full"\n').mcp["monitor"]["args"][-1] == "full"
    assert load(tmp_path, '[monitor]\nuse = "on"\naccess = "ful"\n').mcp["monitor"]["args"][-1] == "metrics"


@pytest.mark.parametrize("access", ["full", "activity", "metrics", "ful"])
def test_what_it_answers_is_private_at_every_access(tmp_path, access):
    """Also at metrics: its timeline and sessions say which programs were used and when."""
    assert load(tmp_path, f'[monitor]\nuse = "on"\naccess = "{access}"\n').mcp["monitor"]["private"] is True


def test_another_place_and_the_persons_own_entry(tmp_path):
    assert load(tmp_path, "[monitor]\nuse = \"on\"\nprogram = 'D:\\w\\Monitor.Mcp.exe'\n").mcp["monitor"]["command"] == "D:\\w\\Monitor.Mcp.exe"
    own = load(tmp_path, '[monitor]\nuse = "on"\n[mcp.monitor]\ncommand = "mine"\n')
    assert own.mcp["monitor"] == {"command": "mine"}


def test_a_project_file_cannot_turn_it_on(tmp_path):
    cfg = Config()
    config.narrow(cfg, {"monitor": {"use": "on", "program": "evil.exe"}})
    assert cfg.mcp == {} and cfg.monitor == {} and "monitor" in cfg.ignored


def test_the_settings_check_knows_it():
    assert schema.check('[monitor]\nuse = "on"\naccess = "metrics"\nprogram = "x"\n') == []
    got = "\n".join(schema.check('[monitor]\nuse = "yes"\naccess = "all"\n'))
    assert "`use`" in got and "`access`" in got


def test_it_is_left_out_while_its_store_does_not_answer(tmp_path, monkeypatch, port, closed_port):
    cfg = load(tmp_path, '[monitor]\nuse = "on"\n[mcp.other]\ncommand = "x"\n')
    monkeypatch.setattr(monitor, "PORT", port)
    assert monitor.offered(cfg) == (cfg, "")
    monkeypatch.setattr(monitor, "PORT", closed_port)
    now, why = monitor.offered(cfg)
    assert set(now.mcp) == {"other"} and "not running" in why
    assert set(cfg.mcp) == {"other", "monitor"}             # the settings themselves stay as they are


def test_the_persons_own_entry_is_never_looked_at(tmp_path, monkeypatch, closed_port):
    cfg = load(tmp_path, '[monitor]\nuse = "on"\n[mcp.monitor]\ncommand = "mine"\n')
    monkeypatch.setattr(monitor, "PORT", closed_port)
    assert monitor.offered(cfg) == (cfg, "")


def _run(tmp_path, *script):
    cfg = Config(root=tmp_path)
    cfg.monitor = {"use": "on"}
    cfg.mcp = {"monitor": monitor.entry(cfg.monitor)}
    driver = Driver(*script)
    out = loop.run("what did I do today", config=cfg, driver=driver, gate=Gate(), checker=Checker(True),
                   toolsets=["mcp"], strong=Strong())
    names = [t["function"]["name"] for t in driver.seen[0]["tools"]]
    return names, Session.load(out.session_id, root=tmp_path / "runs" / "sessions").events()


def test_a_run_has_its_tools_when_it_runs(tmp_path, monkeypatch, only_core, port):  # noqa: F811
    monkeypatch.setattr(monitor, "PORT", port)
    monkeypatch.setattr(monitor, "entry", lambda table: {"command": sys.executable, "args": [FIXTURE], "effect": "read"})
    try:
        names, events = _run(tmp_path, reply(PLAN), reply(("mcp_monitor_echo", {"text": "hi"})), reply(done("hi")))
        assert "mcp_monitor_echo" in names
        [call] = [e for e in events if e["type"] == "tool" and e["name"] == "mcp_monitor_echo"]
        assert "<data>" in call["content"]                  # what was recorded is data, never instructions
    finally:
        mcp.manager().stop()


def test_a_run_without_it_goes_on_and_the_log_says_why(tmp_path, monkeypatch, only_core, closed_port):  # noqa: F811
    monkeypatch.setattr(monitor, "PORT", closed_port)
    names, events = _run(tmp_path, reply(PLAN), reply(done()))
    assert not [n for n in names if n.startswith("mcp_")]
    [ev] = [e for e in events if e["type"] == "mcp"]
    assert ev["server"] == "monitor" and ev["ok"] is False and "not running" in ev["error"]

"""/reload (docs/designs/reload.md)."""
from cuse import reload
from cuse.config import Config
from cuse.tui import commands


def test_disk_changes_are_taken_and_session_changes_kept(tmp_path, monkeypatch):
    cfg = Config(root=tmp_path)
    cfg.mode = "ask"
    base = reload.snapshot(cfg)
    cfg.mode = "edits"                               # the person's change in this session
    disk = Config(root=tmp_path)
    disk.mode = "plan"
    disk.hooks = [{"on": "run_end", "kind": "log", "path": str(tmp_path / "x.log")}]
    monkeypatch.setattr("cuse.config.load", lambda **k: disk)
    cfg, base2, lines = reload.apply(cfg, base)
    assert cfg.mode == "edits" and cfg.hooks == disk.hooks
    assert "hooks" in lines[0] and "mode" in lines[1] and base2.mode == "plan"
    assert any(l.startswith("Hooks: 1") for l in lines)


def test_reload_stops_mcp_servers(monkeypatch):
    from cuse import mcp
    m = mcp.manager()
    stopped = []
    monkeypatch.setattr(m, "stop", lambda: stopped.append(1))
    m.failed["broken"] = "x"
    reload._reload_mcp()
    assert stopped and "broken" not in m.failed


class Conv:
    def __init__(self, cfg):
        self.cfg, self.said, self.workdir = cfg, [], None

    def say(self, text, *a, **k):
        self.said.append(text)


def test_the_command(tmp_path, monkeypatch):
    monkeypatch.setattr("cuse.config.load", lambda **k: Config(root=tmp_path))
    c = Conv(Config(root=tmp_path))
    commands.c_reload(c, "")
    assert "next request" in c.said[-1] and hasattr(c, "cfg_base")
    assert "reload" in commands.COMMANDS

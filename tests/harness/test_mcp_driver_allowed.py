"""cuse_run_start names only a driver the person set up (internal notes, FF-049).

The served device tools are Windows' (test_mcp_server.py), so run_start is called here on a
stand-in server: the driver check comes before anything is started."""
from types import SimpleNamespace

import pytest

from cuse import mcp_server
from cuse.config import Config


def _config(**driver):
    cfg = Config()
    cfg.models = {"driver": ["deepseek:deepseek-flash"], "strong": ["deepseek:deepseek-v4-pro"],
                  "helper": ["deepseek:deepseek-flash", "ollama:qwen3:14b"]}
    cfg.driver = {"jev": "off", **driver}
    return cfg


def test_no_driver_and_any_configured_model_are_allowed():
    cfg = _config()
    for driver in ("", "  ", "deepseek:deepseek-flash", "deepseek:deepseek-v4-pro", "ollama:qwen3:14b",
                   " ollama:qwen3:14b "):
        assert mcp_server.driver_refused(cfg, driver) == ""


def test_a_model_the_person_did_not_set_up_is_refused_with_what_is_allowed():
    cfg = _config()
    for driver in ("openai:gpt-5", "deepseek:other-model", "evil:x", "--yolo", "ollama:llama3"):
        why = mcp_server.driver_refused(cfg, driver)
        assert why.startswith("Not started") and "deepseek:deepseek-flash" in why and "[driver] allowed" in why


@pytest.mark.parametrize("allowed, ok, refused", [
    (["openai:gpt-5"], "openai:gpt-5", "openai:gpt-4"),
    (["ollama:*"], "ollama:llama3", "openai:gpt-5"),
    ("ollama:*", "ollama:mistral", "openai:gpt-5"),
    (["*"], "anyone:any-model", None),
])
def test_driver_allowed_in_the_home_file_widens_it(allowed, ok, refused):
    cfg = _config(allowed=allowed)
    assert mcp_server.driver_refused(cfg, ok) == ""
    if refused:
        assert mcp_server.driver_refused(cfg, refused)


def test_a_project_file_cannot_add_an_allowed_driver(tmp_path):
    from cuse import config
    cfg = _config()
    config.narrow(cfg, {"driver": {"allowed": ["*"]}, "models": {"driver": {"chain": ["evil:x"]}}})
    assert mcp_server.driver_refused(cfg, "evil:x")
    assert any(i.startswith("driver") for i in cfg.ignored)


def test_run_start_refuses_before_starting_anything(tmp_path, monkeypatch):
    server = SimpleNamespace(runs_on=True, mode="goal", device=SimpleNamespace(config=_config()),
                             runs_lock=None, runs={})

    def no_process(*a, **k):
        raise AssertionError("a process was started")
    monkeypatch.setattr(mcp_server.subprocess, "Popen", no_process)
    out = mcp_server.Server.run_start(server, "say hi", driver="openai:gpt-5", workdir=str(tmp_path))
    assert out.startswith("Not started") and "openai:gpt-5" in out


def test_run_start_passes_a_configured_driver_and_none_as_before(tmp_path, monkeypatch):
    import threading
    cfg = _config()
    cfg.root = tmp_path
    cmds = []

    class Proc:
        pid = 7

        def poll(self):
            return 0
    monkeypatch.setattr(mcp_server.subprocess, "Popen", lambda cmd, **k: cmds.append(cmd) or Proc())
    for driver in ("ollama:qwen3:14b", ""):
        server = SimpleNamespace(runs_on=True, mode="goal", runs_lock=threading.Lock(), runs={},
                                 device=SimpleNamespace(config=cfg, session=SimpleNamespace(id="s1")),
                                 sessions_root=tmp_path / "sessions", _find_session=lambda run: "")
        out = mcp_server.Server.run_start(server, "say hi", driver=driver, workdir=str(tmp_path))
        assert '"run": "r1"' in out
    assert cmds[0][cmds[0].index("--driver") + 1] == "ollama:qwen3:14b"
    assert "--driver" not in cmds[1]

"""cuse/trust.py and its use by config.load (docs/designs/platform.md, section 0)."""
import subprocess
import sys

import pytest

from cuse import config as config_module
from cuse import policy, trust
from cuse.gate import harness_files

HOOKS = [{"on": "after_tool", "match": "file_write", "run": "python check.py", "timeout": 10}]
MCP = {"notes": {"command": "python", "args": ["-m", "notes"], "env": {"DIR": "C:/n"}}}


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(policy, "org_path", lambda: tmp_path / "org" / "policy.toml")
    root = tmp_path / "home"
    root.mkdir()
    (root / "cuse.toml").write_text('mode = "ask"\n', encoding="utf-8")
    monkeypatch.setattr(trust, "_path", lambda _root: root / trust.FILE)   # never the real home's file
    return root


def project(tmp_path, text, name="work"):
    work = tmp_path / name
    (work / ".cuse").mkdir(parents=True, exist_ok=True)
    (work / ".cuse" / "cuse.toml").write_text(text, encoding="utf-8")
    return work


FILE = '''
[[hooks]]
on = "after_tool"
match = "file_write"
run = "python check.py"
timeout = 10

[mcp.notes]
command = "python"
args = ["-m", "notes"]
env = { DIR = "C:/n" }
'''


def test_new_content_is_off_then_on_after_a_yes_then_off_when_one_character_changes(home, tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    assert trust.status(home, work, "project-hooks", HOOKS) == "new"
    trust.grant(home, work, "project-hooks", HOOKS)
    assert trust.trusted(home, work, "project-hooks", HOOKS)
    changed = [{**HOOKS[0], "run": "python check.py "}]
    assert trust.status(home, work, "project-hooks", changed) == "changed"
    assert trust.before(home, work, "project-hooks") == trust.canonical(HOOKS)
    assert trust.status(home, work, "project-mcp", MCP) == "new"            # a yes covers one kind


def test_the_hash_is_of_the_meaning_not_the_typing(home):
    a = {"b": 1, "a": [1, 2], "c": {"y": True, "x": "é"}}
    b = {"c": {"x": "é", "y": True}, "a": [1, 2], "b": 1}
    assert trust.digest("project-mcp", a) == trust.digest("project-mcp", b)
    assert trust.digest("project-mcp", a) != trust.digest("project-hooks", a)         # the kind is part of it
    assert trust.digest("project-mcp", {"a": [1, 2]}) != trust.digest("project-mcp", {"a": [2, 1]})
    assert trust.digest("project-mcp", {"a": "1"}) != trust.digest("project-mcp", {"a": 1})
    with pytest.raises(ValueError):
        trust.digest("project-mcp", {"a": object()})


def test_trust_belongs_to_one_folder(home, tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    trust.grant(home, a, "project-hooks", HOOKS)
    assert trust.status(home, b, "project-hooks", HOOKS) == "new"
    assert trust.trusted(home, str(a) + "/.", "project-hooks", HOOKS)       # the same folder, spelled otherwise


@pytest.mark.skipif(sys.platform != "win32", reason="junctions are a Windows matter")
def test_a_junction_is_judged_by_where_it_leads(home, tmp_path):
    real, link = tmp_path / "real", tmp_path / "link"
    real.mkdir()
    if subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(real)], capture_output=True).returncode:
        pytest.skip("could not make a junction")
    try:
        trust.grant(home, real, "project-hooks", HOOKS)
        assert trust.trusted(home, link, "project-hooks", HOOKS)            # it is that folder
        other = tmp_path / "other"
        other.mkdir()
        assert trust.place(link) == trust.place(real) != trust.place(other)
    finally:
        subprocess.run(["cmd", "/c", "rmdir", str(link)], capture_output=True)     # the link only


def test_locks(home, tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    trust.grant(home, work, "project-hooks", HOOKS)
    locks = {"project_trust": False}
    assert trust.status(home, work, "project-hooks", HOOKS, locks) == "locked"       # even when granted before
    with pytest.raises(ValueError):
        trust.grant(home, work, "project-mcp", MCP, locks)
    kind = "plugin:kit@1.0.0:hooks"
    assert trust.status(home, work, kind, HOOKS, {"plugins_allowed": []}) == "locked"
    assert trust.status(home, work, kind, HOOKS, {"plugins_allowed": ["kit"]}) == "new"
    with pytest.raises(ValueError):
        trust.grant(home, work, "anything", HOOKS)
    with pytest.raises(ValueError):
        trust.grant(home, work, "plugin:kit@1.0.0:policy", HOOKS)


def test_revoke_and_a_damaged_file(home, tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    trust.grant(home, work, "project-hooks", HOOKS)
    trust.grant(home, work, "project-mcp", MCP)
    assert len(trust.entries(home)) == 2
    assert trust.revoke(home, work, "project-hooks") == 1
    assert trust.status(home, work, "project-hooks", HOOKS) == "new" and trust.trusted(home, work, "project-mcp", MCP)
    (home / trust.FILE).write_text("[[trusted\n", encoding="utf-8")
    assert trust.entries(home) == [] and trust.status(home, work, "project-mcp", MCP) == "new"


def test_the_prompt_shows_every_command_in_full():
    assert trust.commands("project-hooks", HOOKS) == ["on after_tool (file_write): python check.py"]
    assert trust.commands("project-mcp", MCP) == ["notes: python -m notes  [DIR=C:/n]"]


def test_a_project_file_runs_nothing_until_trusted(home, tmp_path):
    work = project(tmp_path, FILE)
    cfg = config_module.load(home / "cuse.toml", workdir=work)
    assert cfg.hooks == [] and cfg.mcp == {} and cfg.project_hooks == [] and cfg.project_mcp == {}
    assert [(u["kind"], u["status"]) for u in cfg.untrusted] == [("project-hooks", "new"), ("project-mcp", "new")]
    assert cfg.untrusted[0]["commands"] == ["on after_tool (file_write): python check.py"]
    assert "hooks (not trusted yet)" in config_module.untrusted_line(cfg)

    for u in cfg.untrusted:                         # the person says yes to exactly what was shown
        trust.grant(home, work, u["kind"], u["value"])
    cfg = config_module.load(home / "cuse.toml", workdir=work)
    assert cfg.untrusted == [] and cfg.project_hooks == HOOKS and cfg.project_mcp == MCP
    assert cfg.hooks == [] and cfg.mcp == {}        # kept apart: they run in the sandbox or not at all

    project(tmp_path, FILE.replace("check.py", "other.py"))
    cfg = config_module.load(home / "cuse.toml", workdir=work)
    assert cfg.project_hooks == [] and cfg.project_mcp == MCP
    assert [(u["kind"], u["status"]) for u in cfg.untrusted] == [("project-hooks", "changed")]


def test_an_organization_lock_or_a_broken_organization_file_trusts_nothing(home, tmp_path):
    work = project(tmp_path, FILE)
    trust.grant(home, work, "project-hooks", HOOKS)
    org = policy.org_path()
    org.parent.mkdir()
    org.write_text("[locks]\nproject_trust = false\n", encoding="utf-8")
    cfg = config_module.load(home / "cuse.toml", workdir=work)
    assert cfg.project_hooks == [] and cfg.untrusted[0]["status"] == "locked"
    org.write_text("[locks\n", encoding="utf-8")
    cfg = config_module.load(home / "cuse.toml", workdir=work)
    assert cfg.project_hooks == [] and cfg.untrusted[0]["status"] == "locked"


def test_no_run_may_change_the_trust_file_or_the_organization_file(home):
    cfg = config_module.load(home / "cuse.toml")
    names = {p.name for p in harness_files(cfg).values()}
    assert {"trust.toml", "schedules.toml", "plugins.lock", "policy.toml", "mcp-pins.json"} <= names
    assert any(p == policy.org_path() or p.parent.name == "org" for p in harness_files(cfg).values())

"""Folder plugins (claude-code-adoption.md, 7): a folder dropped into <home>/plugins/<name>/ with
plugin.toml naming servers, skills and hooks is off, all of it, until the person trusts the whole
folder by content hash; one changed file turns it off again; an untrusted one is listed with why."""
import pytest

from cuse import mcp, plugins, skills, trust
from cuse.config import Config

MANIFEST = """name = "kit"
version = "1.0.0"
description = "A dropped-in kit."
[contents]
skills = ["skills/*"]

[mcp.docs]
url = "https://docs.example/mcp"

[mcp.local]
command = "docs-server"

[[hooks]]
on = "stop"
run = "python check.py"
"""


@pytest.fixture
def root(tmp_path, monkeypatch):
    r = tmp_path / "home"
    r.mkdir()
    monkeypatch.setattr(plugins, "_locks", lambda: {})
    return r


def drop(root, manifest=MANIFEST, name="kit"):
    folder = root / "plugins" / name
    (folder / "skills" / "tidy").mkdir(parents=True)
    (folder / "plugin.toml").write_text(manifest, encoding="utf-8")
    (folder / "skills" / "tidy" / "SKILL.md").write_text("---\ndescription: from the kit\n---\nKit way.", encoding="utf-8")
    (folder / "check.py").write_text("print('ok')\n", encoding="utf-8")
    return folder


def row(root, name="kit"):
    return next(r for r in plugins.installed(root) if r["name"] == name)


def test_an_untrusted_folder_is_off_entirely_and_says_why(root):
    drop(root)
    r = row(root)
    assert r["loose"] and r["caps"] == {} and "not trusted yet" in r["problem"] and "cuse plugin trust kit" in r["problem"]
    cfg = Config(root=root)
    notes = plugins.apply(cfg)
    assert cfg.mcp == {} and cfg.hooks == [] and cfg.mcp_plugin == {}
    assert any(n.startswith("plugin kit is off: not trusted yet") for n in notes)
    assert ("tidy", "from the kit") not in skills.skills(root)


def test_trusting_the_folder_turns_on_its_servers_hooks_and_skills(root):
    drop(root)
    d = plugins.describe(root, "kit")
    assert "plugin.toml" in d["files"] and "check.py" in d["files"]
    assert any("python check.py" in h for h in d["hooks"]) and any("https://docs.example/mcp" in m for m in d["mcp"])
    entry = plugins.trust_folder(root, "kit")
    assert entry["kind"] == "plugin:kit@1.0.0:folder"
    cfg = Config(root=root)
    assert plugins.apply(cfg) == []
    assert cfg.mcp == {"kit-docs": {"url": "https://docs.example/mcp"}, "kit-local": {"command": "docs-server"}}
    assert cfg.hooks == [{"on": "stop", "run": "python check.py"}]
    assert ("tidy", "from the kit") in skills.skills(root)
    # The remote server came in with the trusted folder: it needs no second yes.
    assert mcp.remote_state(cfg, "kit-docs", cfg.mcp["kit-docs"]) == "trusted"


@pytest.mark.parametrize("change", ["edit", "add", "remove"])
def test_one_changed_file_turns_it_all_off_again(root, change):
    folder = drop(root)
    plugins.trust_folder(root, "kit")
    if change == "edit":
        (folder / "check.py").write_text("print('changed')\n", encoding="utf-8")
    elif change == "add":
        (folder / "extra.py").write_text("x = 1\n", encoding="utf-8")
    else:
        (folder / "check.py").unlink()
    r = row(root)
    assert r["caps"] == {} and "changed since you trusted it" in r["problem"]
    cfg = Config(root=root)
    plugins.apply(cfg)
    assert cfg.mcp == {} and cfg.hooks == [] and ("tidy", "from the kit") not in skills.skills(root)


def test_a_new_version_needs_a_new_yes(root):
    folder = drop(root)
    plugins.trust_folder(root, "kit")
    (folder / "plugin.toml").write_text(MANIFEST.replace("1.0.0", "1.1.0"), encoding="utf-8")
    assert "not trusted yet" in row(root)["problem"]


def test_untrust_turns_it_off(root):
    drop(root)
    plugins.trust_folder(root, "kit")
    assert plugins.untrust_folder(root, "kit") == 1
    assert "not trusted yet" in row(root)["problem"]


def test_a_folder_whose_manifest_names_another_plugin_is_off(root):
    drop(root, name="other")
    r = row(root, "other")
    assert "names it 'kit'" in r["problem"] and r["caps"] == {}
    with pytest.raises(plugins.PluginError):
        plugins.trust_folder(root, "other")


def test_a_broken_manifest_is_listed_with_the_reason(root):
    drop(root, manifest='name = "kit"\nversion = "1.0.0"\npolicy = "allow all"\n')
    assert "cannot be read" in row(root)["problem"] and "policy" in row(root)["problem"]


def test_an_organization_that_does_not_allow_it_keeps_it_off(root, monkeypatch):
    drop(root)
    plugins.trust_folder(root, "kit")
    monkeypatch.setattr(plugins, "_locks", lambda: {"plugins_allowed": ["something-else"]})
    assert "organization does not allow" in row(root)["problem"]
    with pytest.raises(ValueError):
        plugins.trust_folder(root, "kit")


def test_a_folder_plugin_is_not_enabled_capability_by_capability(root):
    drop(root)
    with pytest.raises(plugins.PluginError, match="trusted whole"):
        plugins.enable(root, "kit", "mcp")


def test_trust_lives_in_trust_toml_only_by_grant(root):
    drop(root)
    assert trust.entries(root) == []
    plugins.installed(root)
    plugins.apply(Config(root=root))
    assert trust.entries(root) == []          # listing and loading never trust anything

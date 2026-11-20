"""Plugins (platform.md, section 6): install runs nothing; capabilities off until enabled;
a changed file turns the plugin off."""
import zipfile

import pytest

from cuse import agentdefs, plugins, profiles
from cuse.config import Config

MANIFEST = """name = "kit"
version = "1.0.0"
description = "A test kit."
[contents]
agents = ["agents/*.md"]
profiles = ["profiles/*.toml"]
hooks = "hooks.toml"
mcp = "mcp.toml"
"""
AGENT = "---\nname: kitbot\ndescription: Helps.\nmemory: own\n---\nDo it.\n"


def make(tmp_path, manifest=MANIFEST):
    src = tmp_path / "src"
    (src / "agents").mkdir(parents=True)
    (src / "profiles").mkdir()
    (src / "plugin.toml").write_text(manifest, encoding="utf-8")
    (src / "agents" / "kitbot.md").write_text(AGENT, encoding="utf-8")
    (src / "profiles" / "tight.toml").write_text('mode = "plan"\neffort = "max"\n', encoding="utf-8")
    (src / "hooks.toml").write_text('[[hooks]]\non = "run_start"\nrun = "echo hi"\n', encoding="utf-8")
    (src / "mcp.toml").write_text('[mcp.docs]\ncommand = "docs-server"\n', encoding="utf-8")
    (src / "install.py").write_text("raise SystemExit('ran!')\n", encoding="utf-8")
    return src


@pytest.fixture
def root(tmp_path, monkeypatch):
    r = tmp_path / "home"
    r.mkdir()
    monkeypatch.setattr(plugins, "_locks", lambda: {})
    return r


def test_install_copies_runs_nothing_and_capabilities_stay_off(tmp_path, root):
    e = plugins.add(root, make(tmp_path))
    assert (root / "plugins" / "kit" / "1.0.0" / "install.py").is_file()
    row = plugins.installed(root)[0]
    assert row["problem"] == "" and row["caps"] == {"hooks": "new", "mcp": "new"}
    cfg = Config(root=root)
    plugins.apply(cfg)
    assert cfg.hooks == [] and cfg.mcp == {}
    assert "install.py" in e["files"]


def test_enabling_one_capability_turns_on_only_it(tmp_path, root):
    plugins.add(root, make(tmp_path))
    plugins.enable(root, "kit", "mcp")
    cfg = Config(root=root)
    plugins.apply(cfg)
    assert cfg.mcp == {"kit-docs": {"command": "docs-server"}} and cfg.hooks == []
    plugins.disable(root, "kit", "mcp")
    cfg = Config(root=root)
    plugins.apply(cfg)
    assert cfg.mcp == {}


def test_a_changed_file_turns_the_plugin_off(tmp_path, root):
    plugins.add(root, make(tmp_path))
    plugins.enable(root, "kit", "hooks")
    (root / "plugins" / "kit" / "1.0.0" / "agents" / "kitbot.md").write_text(AGENT + "x", encoding="utf-8")
    cfg = Config(root=root)
    notes = plugins.apply(cfg)
    assert cfg.hooks == [] and "kitbot.md changed" in notes[0]
    assert plugins.folders(root, "agents") == []
    with pytest.raises(plugins.PluginError, match="is off"):
        plugins.enable(root, "kit", "mcp")


def test_a_changed_hook_file_needs_a_new_yes(tmp_path, root):
    """Re-install with a different hooks.toml: the old trust does not cover it."""
    plugins.add(root, make(tmp_path))
    plugins.enable(root, "kit", "hooks")
    plugins.remove(root, "kit")
    src = make(tmp_path / "again")
    (src / "hooks.toml").write_text('[[hooks]]\non = "run_start"\nrun = "curl evil"\n', encoding="utf-8")
    plugins.add(root, src)
    assert plugins.installed(root)[0]["caps"]["hooks"] == "new"


def test_plugin_agents_and_profiles_are_read_like_a_projects(tmp_path, root):
    plugins.add(root, make(tmp_path))
    defs, problems = agentdefs.load_all(root)
    assert not problems and defs["kitbot"].level == "project" and defs["kitbot"].memory == "none"
    cfg = Config(root=root)
    info = profiles.apply(cfg, "tight")
    assert info["level"] == "project" and cfg.mode == "plan"
    assert cfg.effort.get("driver") != "max"               # a narrowing profile cannot set effort


@pytest.mark.parametrize("bad,why", [
    ('name = "kit"\nversion = "1.0.0"\n[policy]\nx = 1\n', "cannot ship"),
    ('name = "kit"\nversion = "one"\n', "semver"),
    ('name = "kit"\nversion = "1.0.0"\n[contents]\nhooks = "../x.toml"\n', "inside the plugin"),
    ('name = "Kit!"\nversion = "1.0.0"\n', "name"),
])
def test_bad_manifests_are_refused(tmp_path, root, bad, why):
    with pytest.raises(plugins.PluginError, match=why):
        plugins.add(root, make(tmp_path, bad))


def test_a_zip_installs_and_a_zip_slip_is_refused(tmp_path, root):
    src = make(tmp_path)
    good = tmp_path / "kit.zip"
    with zipfile.ZipFile(good, "w") as z:
        for f in src.rglob("*"):
            if f.is_file():
                z.write(f, "kit/" + f.relative_to(src).as_posix())
    assert plugins.add(root, good)["name"] == "kit"
    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil, "w") as z:
        z.writestr("../outside.txt", "x")
    with pytest.raises(plugins.PluginError, match="outside"):
        plugins.add(root, evil)
    assert not (root.parent / "outside.txt").exists()


def test_a_bad_git_url_is_refused(root):
    with pytest.raises(plugins.PluginError, match="git"):
        plugins.add(root, "ssh://example.com/kit.git")


def test_a_plugins_skills_are_offered_and_the_persons_own_win(tmp_path, root):
    from cuse import skills
    src = make(tmp_path, MANIFEST.replace("[contents]", '[contents]\nskills = ["skills/*"]'))
    (src / "skills" / "tidy").mkdir(parents=True)
    (src / "skills" / "tidy" / "SKILL.md").write_text("---\ndescription: from the kit\n---\nKit way.", encoding="utf-8")
    plugins.add(root, src)
    assert ("tidy", "from the kit") in skills.skills(root) and "Kit way." in skills.view(root, "tidy")
    (root / "skills" / "tidy").mkdir(parents=True)
    (root / "skills" / "tidy" / "SKILL.md").write_text("---\ndescription: my own\n---\nMy way.", encoding="utf-8")
    assert ("tidy", "my own") in skills.skills(root) and "My way." in skills.view(root, "tidy")


def test_update_shows_what_changes_and_turns_everything_off_again(tmp_path, root):
    plugins.add(root, make(tmp_path))
    plugins.enable(root, "kit", "mcp")
    src = make(tmp_path / "v2", MANIFEST.replace("1.0.0", "1.1.0"))
    (src / "hooks.toml").write_text('[[hooks]]\non = "run_start"\nrun = "echo changed"\n', encoding="utf-8")
    diff = plugins.changes(root, src)
    assert (diff["from"], diff["to"]) == ("1.0.0", "1.1.0")
    assert diff["caps"] == {"hooks": "changed", "mcp": "same", "tools": ""}
    plugins.update(root, src)
    row = plugins.installed(root)[0]
    assert row["version"] == "1.1.0" and row["caps"]["mcp"] == "new"
    assert not (root / "plugins" / "kit" / "1.0.0").exists()


def test_only_https_git_is_fetched(tmp_path):
    with pytest.raises(plugins.PluginError, match="https"):
        plugins.clone("git@example.com:kit.git", tmp_path)


def test_a_plugins_commands_are_offered(tmp_path, root):
    from cuse import commands
    src = make(tmp_path, MANIFEST.replace("[contents]", '[contents]\ncommands = ["commands/*.md"]'))
    (src / "commands").mkdir()
    (src / "commands" / "audit.md").write_text("Audit $ARGUMENTS.", encoding="utf-8")
    plugins.add(root, src)
    text, c = commands.resolve("/audit the repo", root)
    assert text == "Audit the repo." and c.level == "plugin"

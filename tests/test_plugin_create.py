from cuse import commands, plugins, skills


def test_create_scaffolds_and_locks(tmp_path):
    e = plugins.create(tmp_path, "notes", "Take notes")
    lock = plugins.read_lock(tmp_path)
    assert lock["notes"]["version"] == "0.1.0" and "plugin.toml" in lock["notes"]["files"]
    assert (tmp_path / "plugin-sources" / "notes" / "plugin.toml").is_file()
    row = next(r for r in plugins.installed(tmp_path) if r["name"] == "notes")
    assert not row["problem"]
    assert "notes" in commands.load_all(tmp_path)
    assert any((b / "notes" / "SKILL.md").is_file() for b in skills._bases(tmp_path))
    import pytest
    with pytest.raises(plugins.PluginError):
        plugins.create(tmp_path, "notes")
    with pytest.raises(plugins.PluginError):
        plugins.create(tmp_path, "Bad Name")


def test_defaults_install_once_and_load(tmp_path):
    names = plugins.install_defaults(tmp_path)
    assert {"page-tools", "form-helpers"} <= set(names)
    assert plugins.install_defaults(tmp_path) == []
    cmds = commands.load_all(tmp_path)
    assert {"page-md", "links", "fill-form", "form-fields"} <= set(cmds)
    assert all(not r["problem"] for r in plugins.installed(tmp_path))
    names = {f.parent.name for b in skills._bases(tmp_path) for f in b.glob("*/SKILL.md")}
    assert {"page-to-markdown", "form-fill"} <= names


def test_ticked_defaults_install_only_those(tmp_path):
    rows = {r["name"]: r for r in plugins.shipped(tmp_path)}
    assert {"page-tools", "form-helpers"} <= set(rows) and not any(r["installed"] for r in rows.values())
    assert plugins.install_defaults(tmp_path, {"page-tools"}) == ["page-tools"]
    rows = {r["name"]: r for r in plugins.shipped(tmp_path)}
    assert rows["page-tools"]["installed"] and not rows["form-helpers"]["installed"]

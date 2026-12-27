"""Profiles, hooks and MCP servers edited from the app (docs/designs/profiles-app.md)."""
import tomllib

import pytest

from cuse import profiles
from cuse.app import connections
from cuse.config import Config


def make(folder, name, text):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.toml").write_text(text, encoding="utf-8")


def test_default_is_always_listed_first_and_applies_nothing_without_a_file(tmp_path):
    make(tmp_path / "profiles", "a", 'description = "A"\nbrowser = "own"\n')
    rows = profiles.listing(tmp_path)
    assert [r["name"] for r in rows] == ["default", "a"] and rows[1]["browser"] == "own" and rows[1]["editable"]
    cfg = Config(root=tmp_path)
    before = (cfg.mode, list(cfg.toolsets), dict(cfg.browser))
    assert profiles.apply(cfg, "default")["sha256"] == ""
    assert (cfg.mode, list(cfg.toolsets), dict(cfg.browser)) == before


def test_a_profile_sets_the_browser_and_keeps_only_its_named_hooks(tmp_path):
    make(tmp_path / "profiles", "p", 'browser = "headless"\n[hooks]\nenabled = ["keep"]\n')
    cfg = Config(root=tmp_path)
    cfg.hooks = [{"name": "keep", "on": "finish", "run": "a"}, {"name": "drop", "on": "finish", "run": "b"},
                 {"on": "finish", "run": "unnamed"}]
    profiles.apply(cfg, "p")
    assert cfg.browser["use"] == "headless" and [h["name"] for h in cfg.hooks] == ["keep"]


def test_a_working_folder_profile_may_not_drop_hooks_or_widen_the_browser(tmp_path):
    work = tmp_path / "w"
    make(work / ".cuse" / "profiles", "p", 'browser = "everyday"\n[hooks]\nenabled = []\n')
    cfg = Config(root=tmp_path)
    cfg.hooks = [{"name": "guard", "on": "before_tool", "run": "x"}]
    cfg.browser = {"use": "own"}
    profiles.apply(cfg, "p", work)
    assert cfg.hooks and cfg.browser["use"] == "own" and any("may only narrow" in i for i in cfg.ignored)
    make(work / ".cuse" / "profiles", "h", 'browser = "headless"\n')
    profiles.apply(cfg, "h", work)
    assert cfg.browser["use"] == "headless"


def test_save_keeps_keys_set_by_hand_renames_and_null_removes(tmp_path):
    make(tmp_path / "profiles", "p", '# mine\nmode = "plan"\n[limits]\nsteps = 9\n')
    got = profiles.save(tmp_path, "p", {"description": "Web work", "browser": "own", "toolsets": ["web"],
                                        "mcp": ["a"], "hooks": ["h"], "rename": "web"})
    assert not (tmp_path / "profiles" / "p.toml").exists()
    data = tomllib.loads((tmp_path / "profiles" / "web.toml").read_text(encoding="utf-8"))
    assert data["mode"] == "plan" and data["limits"]["steps"] == 9 and data["browser"] == "own"
    assert data["mcp"]["servers"] == ["a"] and data["hooks"]["enabled"] == ["h"] and got["other"] == ["limits", "mode"]
    profiles.save(tmp_path, "web", {"browser": None, "mcp": None, "hooks": None})
    data = tomllib.loads((tmp_path / "profiles" / "web.toml").read_text(encoding="utf-8"))
    assert "browser" not in data and "mcp" not in data and "hooks" not in data and data["mode"] == "plan"


@pytest.mark.parametrize("body,why", [({"browser": "chrome"}, "browser must"), ({"toolsets": "web"}, "list of names"),
                                      ({"mode": "goal"}, "a profile takes"), ({"rename": "../x"}, "not a profile name")])
def test_save_refuses_a_bad_body_and_writes_nothing(tmp_path, body, why):
    with pytest.raises(profiles.ProfileError, match=why):
        profiles.save(tmp_path, "n", body)
    assert not (tmp_path / "profiles").exists()


def test_default_keeps_its_name_and_delete(tmp_path):
    with pytest.raises(profiles.ProfileError, match="keeps its name"):
        profiles.save(tmp_path, "default", {"rename": "x"})
    profiles.save(tmp_path, "default", {"browser": "own"})
    assert profiles.read(tmp_path, "default")["browser"] == "own"
    assert profiles.delete(tmp_path, "default") is True and profiles.delete(tmp_path, "default") is False
    with pytest.raises(profiles.ProfileError):
        profiles.delete(tmp_path, "nope")


TOML = '''mode = "ask"   # mine

[[hooks]]
on = "finish"
run = "old"

[limits]
steps = 9

[mcp.files]
command = "npx"
args = ["a"]

[mcp.files.env]
A = "1"
'''


def test_hooks_are_rewritten_named_and_checked_first(tmp_path):
    (tmp_path / "cuse.toml").write_text(TOML, encoding="utf-8")
    make(tmp_path / "profiles", "p", '[hooks]\nenabled = ["old"]\n')
    connections.save_hooks(tmp_path, [{"name": "new", "on": "finish", "run": "echo hi", "timeout": 5},
                                      {"on": "after_tool", "match": "shell_*", "run": "x"}], {"old": "new"})
    text = (tmp_path / "cuse.toml").read_text(encoding="utf-8")
    data = tomllib.loads(text)
    assert [h["name"] for h in data["hooks"]] == ["new", "hook-2"] and "# mine" in text
    assert data["limits"]["steps"] == 9 and data["mcp"]["files"]["env"] == {"A": "1"}
    before = text
    for bad, why in (([{"on": "nope", "run": "x"}], "must be one of"), ([{"on": "finish"}], "missing"),
                     ([{"name": "a", "on": "finish", "run": "x"}, {"name": "a", "on": "finish", "run": "y"}], "two hooks")):
        with pytest.raises(connections.ConnectionError_, match=why):
            connections.save_hooks(tmp_path, bad)
    assert (tmp_path / "cuse.toml").read_text(encoding="utf-8") == before


def test_mcp_servers_are_added_edited_renamed_and_deleted(tmp_path):
    (tmp_path / "cuse.toml").write_text(TOML, encoding="utf-8")
    make(tmp_path / "profiles", "p", '[mcp]\nservers = ["files"]\n')
    connections.save_mcp(tmp_path, "files", {"command": "uvx", "args": ["b"], "env": {"B": "2"}}, rename="disk")
    data = tomllib.loads((tmp_path / "cuse.toml").read_text(encoding="utf-8"))
    assert "files" not in data["mcp"] and data["mcp"]["disk"] == {"command": "uvx", "args": ["b"], "env": {"B": "2"}}
    assert tomllib.loads((tmp_path / "profiles" / "p.toml").read_text(encoding="utf-8"))["mcp"]["servers"] == ["disk"]
    connections.save_mcp(tmp_path, "web", {"url": "https://example.test/mcp", "effect": "read"})
    with pytest.raises(connections.ConnectionError_, match="https"):
        connections.save_mcp(tmp_path, "bad", {"url": "http://example.test"})
    with pytest.raises(connections.ConnectionError_, match="token"):
        connections.save_mcp(tmp_path, "bad", {"url": "https://x.test", "token": "s"})
    assert connections.delete_mcp(tmp_path, "disk") and not connections.delete_mcp(tmp_path, "disk")
    data = tomllib.loads((tmp_path / "cuse.toml").read_text(encoding="utf-8"))
    assert list(data["mcp"]) == ["web"] and data["hooks"][0]["run"] == "old" and data["limits"]["steps"] == 9


@pytest.mark.parametrize("method,path", [("PUT", "/api/hooks"), ("PUT", "/api/mcp/files"), ("DELETE", "/api/mcp/files"),
                                         ("PUT", "/api/profiles/research"), ("DELETE", "/api/profiles/research")])
def test_the_writes_never_come_from_a_phone(method, path):
    """Laptop only. At the window they need no press (the person's choice, 11 Dec 2026)."""
    from cuse.app import answer_guard, server
    from cuse.app.phone_router import LAPTOP_ONLY, route_class
    assert not answer_guard.needs_press(method, path, {})
    _, _, pattern = server.ROUTES.match_full(method, path)
    assert route_class(method, pattern) == LAPTOP_ONLY


def test_a_hook_name_is_text_or_the_hook_is_refused():
    from cuse import hooks

    class C:
        project_hooks = []
    C.hooks = [{"name": "ok", "on": "finish", "run": "x"}]
    assert hooks.load(C)[0].run == "x"
    for bad in ("", "  ", 3, ["a"]):
        C.hooks = [{"name": bad, "on": "finish", "run": "x"}]
        with pytest.raises(hooks.HookError, match="name"):
            hooks.load(C)


# ---- the second Opus review (profiles-app.md)

def test_no_run_may_write_a_home_profile(tmp_path):
    from types import SimpleNamespace
    from cuse import gate
    cfg = Config(root=tmp_path)
    ctx = SimpleNamespace(config=cfg)
    for p in (tmp_path / "profiles" / "default.toml", tmp_path / "profiles" / "new.toml", tmp_path / "profiles"):
        assert gate._harness_file(p, ctx), p
    assert not gate._harness_file(tmp_path / "work" / "profiles.toml", ctx)


def test_plugin_hooks_are_never_copied_into_cuse_toml(tmp_path):
    from types import SimpleNamespace
    from cuse.app import server
    (tmp_path / "cuse.toml").write_text('[[hooks]]\nname = "mine"\non = "finish"\nrun = "a"\n', encoding="utf-8")
    cfg = Config(root=tmp_path)
    cfg.hooks = [{"name": "mine", "on": "finish", "run": "a"}, {"on": "finish", "run": "python plugin_hook.py"}]
    got = server.hooks_list(SimpleNamespace(config=lambda: cfg))
    assert [r["run"] for r in got["hooks"]] == ["a"] and [r["run"] for r in got["elsewhere"]] == ["python plugin_hook.py"]


def test_a_value_that_cannot_be_written_leaves_cuse_toml_whole(tmp_path):
    f = tmp_path / "cuse.toml"
    f.write_text('mode = "ask"\n', encoding="utf-8")
    with pytest.raises(Exception):
        connections.save_mcp(tmp_path, "x", {"command": "a\ud800b"})
    assert f.read_text(encoding="utf-8") == 'mode = "ask"\n' and not (tmp_path / "cuse.toml.tmp").exists()


def test_adding_a_server_never_replaces_one_of_the_same_name(tmp_path):
    (tmp_path / "cuse.toml").write_text(TOML, encoding="utf-8")
    with pytest.raises(connections.ConnectionError_, match="exists already"):
        connections.save_mcp(tmp_path, "files", {"command": "x"}, new_one=True)
    assert tomllib.loads((tmp_path / "cuse.toml").read_text(encoding="utf-8"))["mcp"]["files"]["env"] == {"A": "1"}


def test_a_comment_above_the_next_table_and_quoted_headers(tmp_path):
    (tmp_path / "cuse.toml").write_text('[["hooks"]]\non = "finish"\nrun = "old"\n\n# my browser\n[browser]\nuse = "own"\n'
                                        '\n[plugins]\nhooks = true\n', encoding="utf-8")
    connections.save_hooks(tmp_path, [{"name": "n", "on": "finish", "run": "new"}])
    text = (tmp_path / "cuse.toml").read_text(encoding="utf-8")
    assert "# my browser\n[browser]" in text and "old" not in text
    assert [h["run"] for h in tomllib.loads(text)["hooks"]] == ["new"]


def test_odd_shapes_and_names_are_refused_plainly(tmp_path):
    make(tmp_path / "profiles", "p", 'mcp = {servers = ["a"]}\n')
    with pytest.raises(profiles.ProfileError, match="cannot edit"):
        profiles.save(tmp_path, "p", {"mcp": ["b"]})
    with pytest.raises(profiles.ProfileError, match="not a profile name"):
        profiles.save(tmp_path, "a\n", {})
    with pytest.raises(connections.ConnectionError_, match="letters"):
        connections.save_mcp(tmp_path, "a\n", {"command": "x"})
    (tmp_path / "cuse.toml").write_text("a = = b\n", encoding="utf-8")
    with pytest.raises(connections.ConnectionError_, match="cannot be read"):
        connections.save_mcp(tmp_path, "x", {"command": "x"})


def test_hooks_a_profile_turns_off_are_said_in_the_run(tmp_path):
    make(tmp_path / "profiles", "p", '[hooks]\nenabled = ["keep"]\n')
    cfg = Config(root=tmp_path)
    cfg.hooks = [{"name": "keep", "on": "finish", "run": "a"}, {"name": "guard", "on": "before_tool", "run": "b"}]
    profiles.apply(cfg, "p")
    assert any("hooks off: guard" in i for i in cfg.ignored)


# ---- nothing the editor does not list is dropped (audit of the app, 25 Dec 2026) -----------------

def _picker(tmp_path, look, known, chosen, kept):
    import json
    import re
    from tests.harness.ui_node import UI, run
    source = (UI / look / "views" / "settings.js").read_text(encoding="utf-8")
    fn = re.search(r"^function namePicker\(.*?^}", source, re.S | re.M).group(0)
    return run(tmp_path, [], {}, """
      const h = (tag, a, ...kids) => { const el = document.createElement(tag); Object.assign(el, { value: a?.value ?? '', checked: !!a?.checked });
        el.append(...kids.flat().filter((x) => x != null)); return el; };
      """ + fn + f"""
      const p = namePicker('tool sets', {json.dumps(known)}, {json.dumps(chosen)}, '', '', {json.dumps(kept)});
      console.log(JSON.stringify([p.value(), words(p.el)]));""")


@pytest.mark.parametrize("look", ["", "classic"])
def test_saving_a_profile_keeps_the_names_the_page_does_not_know(tmp_path, look):
    value, shown = _picker(tmp_path, look, ["browser", "files"], ["core", "files", "newer", "shell"], ["core", "shell"])
    assert sorted(value) == ["core", "files", "newer", "shell"]
    assert "newer" in shown                       # and it can be unticked
    assert _picker(tmp_path, look, ["browser"], None, ["core"])[0] is None


def test_the_old_look_offers_every_tool_set_too():
    import re
    from cuse.config import KNOWN_TOOLSETS
    from tests.harness.ui_node import UI
    source = (UI / "classic" / "views" / "settings.js").read_text(encoding="utf-8")
    table = re.search(r"TOOLSETS = \{(.*?)\};", source, re.S).group(1)
    assert set(re.findall(r"(\w+): '", table)) == set(KNOWN_TOOLSETS)


def test_a_copy_of_a_profile_has_all_of_it(tmp_path):
    (tmp_path / "profiles").mkdir()
    (tmp_path / "profiles" / "careful.toml").write_text(
        'description = "Looks only"\nmode = "plan"\ntoolsets = ["core", "web"]\n\n[limits]\nsteps = 5\n', encoding="utf-8")
    got = profiles.save(tmp_path, "careful-copy", {"copy": "careful"})
    assert got["other"] == ["limits", "mode"] and got["toolsets"] == ["core", "web"]
    with pytest.raises(profiles.ProfileError, match="exists"):
        profiles.save(tmp_path, "careful-copy", {"copy": "careful"})
    with pytest.raises(profiles.ProfileError):
        profiles.save(tmp_path, "x", {"copy": "../secrets"})
    assert profiles.save(tmp_path, "plain", {"copy": "default"})["toolsets"] is None

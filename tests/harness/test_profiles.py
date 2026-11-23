import pytest

from cuse import profiles
from cuse.config import Config


def make(folder, name, text):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.toml").write_text(text, encoding="utf-8")


def test_a_home_profile_sets_and_is_recorded_by_hash(tmp_path):
    make(tmp_path / "profiles", "r", 'mode = "plan"\ntoolsets = ["web"]\neffort = "low"\n[limits]\nsteps = 9\n'
                                     '[models]\ndriver = ["deepseek:x"]\n[sandbox]\nshell = "on"\n')
    cfg = Config(root=tmp_path)
    info = profiles.apply(cfg, "r")
    assert (cfg.mode, cfg.toolsets, cfg.effort["driver"], cfg.limits["steps"], cfg.models["driver"],
            cfg.sandbox["shell"]) == ("plan", ["core", "web"], "low", 9, ["deepseek:x"], "on")
    assert info["level"] == "home" and len(info["sha256"]) == 64 and cfg.profile is info


def test_a_profile_in_the_working_folder_may_only_narrow(tmp_path):
    work = tmp_path / "work"
    make(work / ".cuse" / "profiles", "p", 'mode = "goal"\ntoolsets = ["files", "shell"]\n[limits]\nsteps = 999\n'
                                           '[models]\ndriver = ["evil:model"]\n')
    cfg = Config(root=tmp_path)
    cfg.toolsets, cfg.mode = ["core", "files"], "ask"
    cfg.limits["steps"] = 60
    profiles.apply(cfg, "p", work)
    assert cfg.mode == "ask" and cfg.toolsets == ["core", "files"] and cfg.limits["steps"] == 60
    assert "driver" not in cfg.models and any("may only narrow" in i for i in cfg.ignored)


@pytest.mark.parametrize("text,why", [('mode = "yolo"', "mode must be"), ('nope = 1', "unknown key"),
                                      ('[limits]\nsteps = -1', "limits.steps"), ('a = = b', "not valid TOML")])
def test_a_broken_profile_is_refused_with_its_file(tmp_path, text, why):
    make(tmp_path / "profiles", "b", text)
    with pytest.raises(profiles.ProfileError, match=why):
        profiles.apply(Config(root=tmp_path), "b")


def test_names_are_plain_and_missing_ones_are_named(tmp_path):
    with pytest.raises(profiles.ProfileError, match="not a profile name"):
        profiles.find("../x", tmp_path)
    with pytest.raises(profiles.ProfileError, match="no profile"):
        profiles.find("none", tmp_path)


def test_the_shipped_profiles_load():
    from cuse.config import ROOT
    for name in ("safe-research", "coding", "desktop-operator", "benchmark"):
        profiles.apply(Config(), name)


def test_a_profile_keeps_only_the_mcp_servers_it_names_and_never_adds(tmp_path):
    make(tmp_path / "profiles", "m", '[mcp]\nservers = ["a", "zzz"]\n')
    cfg = Config(root=tmp_path)
    cfg.mcp = {"a": {"command": "x"}, "b": {"command": "y"}}
    profiles.apply(cfg, "m")
    assert list(cfg.mcp) == ["a"]

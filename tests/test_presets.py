import shutil
from pathlib import Path

import pytest

from cuse import profiles
from cuse.config import Config

REPO = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("name", ["creator", "research", "coder", "quick"])
def test_shipped_presets_apply(tmp_path, name):
    (tmp_path / "profiles").mkdir()
    shutil.copy(REPO / "profiles" / f"{name}.toml", tmp_path / "profiles")
    cfg = Config(root=tmp_path)
    info = profiles.apply(cfg, name)
    assert info["level"] == "home"
    if name == "creator":
        assert str(tmp_path) in info["brief"] and "{home}" not in info["brief"]


def test_create_preset_from_settings(tmp_path):
    out = profiles.create(tmp_path, {"name": "mine", "description": "d", "mode": "edits",
                                     "toolsets": ["web"], "effort": "low",
                                     "limits": {"steps": 9, "limit_by": "cost", "cost": 1.5}})
    cfg = Config(root=tmp_path)
    profiles.apply(cfg, "mine")
    assert out["level"] == "home" and cfg.mode == "edits" and cfg.limit("steps") == 9
    assert cfg.limit_by() == "cost" and cfg.cost_cap() == 1.5
    with pytest.raises(profiles.ProfileError):
        profiles.create(tmp_path, {"name": "mine"})            # exists
    profiles.create(tmp_path, {"name": "mine", "overwrite": True, "mode": "plan"})


@pytest.mark.parametrize("body", [{"name": "Bad Name"}, {"name": "x", "mode": "yolo"},
                                  {"name": "x", "limits": {"steps": -1}}, {"name": "x", "policy": 1}])
def test_bad_presets_write_nothing(tmp_path, body):
    with pytest.raises(profiles.ProfileError):
        profiles.create(tmp_path, body)
    assert not (tmp_path / "profiles" / "x.toml").exists()

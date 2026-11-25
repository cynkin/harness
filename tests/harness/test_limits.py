"""The limits catalogue (docs/designs/limits.md, step 1): every key validates, floors and ceilings
hold, 0 means off only where it says so, the artifact cap is off by default, the API reads and
saves, and Telegram splits a long message instead of cutting it."""
import tomllib

import pytest

from cuse import limits, schema
from cuse.app import store
from cuse.config import DEFAULT_LIMITS, Config
from cuse.tools import artifacts
from tests.harness.test_app_server import make  # noqa: F401  (the fixture)
from tests.harness.test_artifacts import ctx_for


def cfg_with(**values):
    cfg = Config()
    cfg.limits.update({k.replace("__", "."): v for k, v in values.items()})
    return cfg


def test_every_key_is_well_formed_and_its_default_validates():
    assert len(limits.CATALOG) > 150
    for key, lim in limits.CATALOG.items():
        assert key == key.lower() and lim.group in limits.GROUPS and lim.unit in limits.UNITS and lim.text
        assert key in DEFAULT_LIMITS or "." in key or key in ("cost", "limit_by", "tool_loading", "keep_awake",
                                                              "plan_first", "replay"), key
        assert limits.check(key, lim.default) == lim.default, key
        assert not schema.check(f"[limits]\n{key} = {_toml(lim.default)}\n"), key
    for key in [*DEFAULT_LIMITS, "cost", "limit_by", "tool_loading", "keep_awake", "plan_first", "replay"]:
        assert key in limits.CATALOG, key
    assert set(limits.GROUPS) == {lim.group for lim in limits.CATALOG.values()}


def _toml(v):
    return f'"{v}"' if isinstance(v, str) else str(v)


def test_defaults_equal_todays_values():
    assert {k: limits.get_default(k) or 0 for k in DEFAULT_LIMITS} == DEFAULT_LIMITS
    assert Config().limit("tokens") == 2_000_000 and Config().limit("steps") == 0
    assert limits.get(Config(), "files.read_lines") == 400 and limits.get(Config(), "cost") == 2.0
    assert limits.get(Config(), "tool_loading") == "auto"


def test_floors_and_ceilings_are_enforced_on_save_and_on_read():
    cases = [("devices.min_password", 7), ("devices.phone_iterations", 599_999), ("devices.max_unseal_fails", 0),
             ("devices.confirm_tries", 0), ("gate.goal_sure", 0.5), ("gate.raise_at", 0.6),
             ("gate.pure_read_chars", 5000), ("gate.script_chars", 100), ("telegram.message_chars", 5000),
             ("telegram.button_chars", 201), ("remote.body_cap", 10 * 1024 * 1024), ("gate.near_words", 3)]
    for key, bad in cases:
        with pytest.raises(ValueError):
            limits.check(key, bad)
        with pytest.raises(ValueError):
            store._check_settings({"limits": {key: bad}}, Config())
        assert schema.check(f"[limits]\n{key} = {bad}\n"), key
    # A file edited by hand is clamped on read, the stricter way.
    cfg = cfg_with(devices__min_password=4, gate__goal_sure=0.1, gate__raise_at=0.9, telegram__message_chars=9999,
                   devices__pbkdf2_iterations=1000, gate__pure_read_chars=99_999)
    assert limits.get(cfg, "devices.min_password") == 8
    assert limits.get(cfg, "gate.goal_sure") == 0.7 and limits.get(cfg, "gate.raise_at") == 0.5
    assert limits.get(cfg, "telegram.message_chars") == 4096
    assert limits.get(cfg, "devices.pbkdf2_iterations") == 600_000
    assert limits.get(cfg, "gate.pure_read_chars") == 4000
    # Stricter is allowed.
    assert limits.check("gate.goal_sure", 0.9) == 0.9 and limits.check("gate.raise_at", 0.2) == 0.2
    assert limits.check("devices.phone_iterations", 1_000_000) == 1_000_000
    assert limits.check("gate.pure_read_chars", 0) == 0


def test_zero_means_off_only_where_it_says_so():
    assert limits.get(cfg_with(files__read_lines=0), "files.read_lines") is None
    assert limits.check("files.read_lines", 0) == 0
    # Security counters: 0 is never unlimited guesses.
    with pytest.raises(ValueError):
        limits.check("devices.max_proof_fails", 0)
    assert limits.get(cfg_with(devices__max_proof_fails=0), "devices.max_proof_fails") == 1
    # Outside-request caps: 0 is the built-in maximum.
    assert limits.check("remote.body_cap", 0) == 0
    lim = limits.CATALOG["remote.body_cap"]
    assert limits.get(cfg_with(remote__body_cap=0), "remote.body_cap") == lim.ceiling
    assert limits.get(cfg_with(remote__connections=0), "remote.connections") == 64
    # A limit that is neither: 0 refused.
    with pytest.raises(ValueError):
        limits.check("apps.open_wait", 0)
    # Switches take 0.
    assert limits.check("keep_awake", 0) == 0 and limits.get(cfg_with(keep_awake=0), "keep_awake") == 0
    # Wrong types: refused on save, the default on read.
    with pytest.raises(ValueError):
        limits.check("files.read_lines", "many")
    with pytest.raises(ValueError):
        limits.check("files.read_lines", True)
    with pytest.raises(ValueError):
        limits.check("nosuch.key", 1)
    assert limits.get(cfg_with(files__read_lines="many"), "files.read_lines") == 400
    assert limits.get(cfg_with(tool_loading="nonsense"), "tool_loading") == "auto"
    # Config.limit keeps its old contract: 0 for an off limit at 0.
    assert cfg_with(steps=0).limit("steps") == 0 and cfg_with(steps=7).limit("steps") == 7


def test_current_config_hook():
    try:
        limits.set_current(cfg_with(files__read_lines=12))
        assert limits.get(None, "files.read_lines") == 12
        assert limits.get_default("files.read_lines") == 400
        limits.set_current(None)
        assert limits.get(None, "files.read_lines") == 400
    finally:
        limits.set_current(None)


def test_the_artifact_cap_is_off_by_default_and_can_be_set(tmp_path):
    assert limits.get_default("artifacts.max_bytes") is None
    ctx, _ = ctx_for(tmp_path)
    assert artifacts.publish({"title": "big", "html": "a" * (3 * 1024 * 1024)}, ctx).ok
    ctx.config.limits["artifacts.max_bytes"] = 1000
    r = artifacts.publish({"title": "big", "html": "a" * 1001}, ctx)
    assert not r.ok and "1000" in r.text
    assert artifacts.publish({"title": "ok", "html": "a" * 1000}, ctx).ok


def test_save_settings_takes_catalogue_keys_and_the_old_rules_stay(tmp_path):
    path = tmp_path / "cuse.toml"
    path.write_text('# mine\n[limits]\nsteps = 60\n', encoding="utf-8")
    store.save_settings({"limits": {"files.read_lines": 50, "gate.goal_sure": 0.8, "tool_loading": "lazy"}},
                        Config(root=tmp_path), path)
    data = tomllib.loads(path.read_text(encoding="utf-8"))["limits"]
    assert data == {"steps": 60, "files.read_lines": 50, "gate.goal_sure": 0.8, "tool_loading": "lazy"}
    with pytest.raises(ValueError):                       # the run limits keep their own rules
        store._check_settings({"limits": {"approval_seconds": 0}}, Config())
    with pytest.raises(ValueError):
        store._check_settings({"limits": {"cost": 0}}, Config())


def test_api_get_put_and_reset(make, tmp_path):
    from tests.harness.test_app_server import _load
    c = make()
    (tmp_path / "cuse.toml").write_text('mode = "ask"\n[limits]\nsteps = 40\n', encoding="utf-8")
    c.app.runs.config = lambda: _load(tmp_path)
    status, body, _ = c.call("GET", "/api/limits")
    assert status == 200 and body["groups"] == list(limits.GROUPS)
    by = {x["key"]: x for x in body["limits"]}
    assert set(by) == set(limits.CATALOG)
    assert by["steps"]["value"] == 40 and by["steps"]["set"] and by["steps"]["default"] == 0
    assert by["files.read_lines"]["value"] == 400 and not by["files.read_lines"]["set"]
    assert by["devices.min_password"]["floor"] == 8 and by["telegram.message_chars"]["ceiling"] == 4096
    assert by["artifacts.max_bytes"]["off"] and by["artifacts.max_bytes"]["default"] == 0

    status, body, _ = c.call("PUT", "/api/limits", {"files.read_lines": 50, "remote.body_cap": 0})
    assert status == 200
    by = {x["key"]: x for x in body["limits"]}
    assert by["files.read_lines"]["value"] == 50 and by["files.read_lines"]["set"]
    assert by["remote.body_cap"]["effective"] == limits.CATALOG["remote.body_cap"].ceiling
    text = (tmp_path / "cuse.toml").read_text(encoding="utf-8")
    assert '"files.read_lines" = 50' in text or 'files.read_lines = 50' in text

    # Refused values write nothing.
    before = (tmp_path / "cuse.toml").read_text(encoding="utf-8")
    assert c.call("PUT", "/api/limits", {"files.read_lines": 10, "devices.min_password": 4})[0] == 400
    assert c.call("PUT", "/api/limits", {"nosuch": 1})[0] == 400
    assert (tmp_path / "cuse.toml").read_text(encoding="utf-8") == before

    # null resets to the default: the line leaves [limits].
    status, body, _ = c.call("PUT", "/api/limits", {"files.read_lines": None, "steps": None})
    assert status == 200
    by = {x["key"]: x for x in body["limits"]}
    assert by["files.read_lines"]["value"] == 400 and not by["files.read_lines"]["set"]
    assert by["steps"]["value"] == 0
    data = tomllib.loads((tmp_path / "cuse.toml").read_text(encoding="utf-8"))
    assert "files.read_lines" not in data.get("limits", {}) and "steps" not in data.get("limits", {})
    assert data["limits"]["remote.body_cap"] == 0 and data["mode"] == "ask"


def test_a_written_dotted_key_loads_back(tmp_path, monkeypatch):
    path = tmp_path / "cuse.toml"
    path.write_text("[limits]\n", encoding="utf-8")
    store.save_settings({"limits": {"files.read_lines": 33}}, Config(root=tmp_path), path)
    from cuse import config as cfgmod
    cfg = cfgmod._load_home(path)
    assert limits.get(cfg, "files.read_lines") == 33


def test_telegram_splits_a_long_message():
    from cuse.app.channels import telegram as tg
    text = ("word " * 1800)[:9000]
    parts = tg.split_message(text, 4096)
    assert len(parts) == 3 and all(len(p) <= 4096 for p in parts)
    assert "".join(parts) == text
    lines = "\n".join("x" * 99 for _ in range(90))       # 9000 characters in lines
    parts = tg.split_message(lines, tg.MESSAGE_CAP)
    assert all(len(p) <= 4096 for p in parts) and sum(p.count("x") for p in parts) == 99 * 90
    assert tg.split_message("short", 4096) == ["short"]
    assert all(len(p) <= 4096 for p in tg.split_message("y" * 9000, 99_999))   # never above Telegram's limit


def test_telegram_send_sends_every_part(monkeypatch):
    from cuse.app.channels import telegram as tg
    sent = []

    class Fake:
        store = type("S", (), {"settings": staticmethod(lambda: {"owner": 1})})()

        def _call(self, method, payload):
            sent.append(payload)
            return {"message_id": len(sent)}

    mid = tg.Telegram.send(Fake(), "z" * 9000, buttons=[("Yes", "t1")], reply_to=5)
    assert len(sent) == 3 and all(len(p["text"]) <= 4096 for p in sent)
    assert "".join(p["text"] for p in sent) == "z" * 9000
    assert sent[0].get("reply_to_message_id") == 5 and "reply_to_message_id" not in sent[1]
    assert "reply_markup" in sent[-1] and "reply_markup" not in sent[0]
    assert mid == 3

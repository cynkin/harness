"""The price calendar (docs/designs/price-calendar.md): per-model prices, peak hours and free days,
shipped for DeepSeek with the official Chinese holidays, any model's from cuse.toml."""
import datetime as dt

import pytest

from cuse import config as config_module, llm, pricing
from cuse.config import Config

UTC = dt.timezone.utc


def at(day, hour):
    return dt.datetime.fromisoformat(f"{day}T{hour:02d}:30:00").replace(tzinfo=UTC)


@pytest.mark.parametrize("day", ["2026-10-01", "2026-10-07", "2026-02-16", "2027-02-08", "2027-06-09", "2027-09-15"])
def test_a_shipped_holiday_is_off_peak(day):
    assert llm.prices("deepseek:deepseek-flash", at(day, 2)) == (0.003, 0.15, 0.60)


def test_an_ordinary_weekday_is_peak_and_a_makeup_saturday_is_not():
    assert llm.prices("deepseek:deepseek-flash", at("2026-10-08", 2)) == (0.006, 0.30, 1.20)
    assert llm.prices("deepseek:deepseek-flash", at("2026-10-10", 2)) == (0.003, 0.15, 0.60)   # Saturday


def test_shipped_holidays_are_the_official_counts():
    days = set(pricing.CN_HOLIDAYS)
    assert len([d for d in days if d.startswith("2026")]) == 3 + 9 + 3 + 5 + 3 + 3 + 7
    assert len([d for d in days if d.startswith("2027")]) == 3 + 9 + 3 + 5 + 1 + 1 + 7
    for d in days:
        dt.date.fromisoformat(d)


def test_cuse_toml_overrides_a_key_and_prices_a_new_model(tmp_path):
    cfg = Config(pricing={"deepseek-flash": {"peak_hours_utc": ["12:00-13:00"]},
                          "ollama:qwen3": {"peak": [0, 0.1, 0.2]},
                          "vendor:fast": {"peak": [0.1, 1, 2], "off_peak": [0.05, 0.5, 1],
                                          "peak_hours_utc": ["08:00-18:00"], "peak_weekdays": [1, 2, 3, 4, 5, 6, 7],
                                          "free_days": ["2026-12-25"]}})
    assert pricing.prices("deepseek:deepseek-flash", at("2026-12-07", 12), cfg) == (0.006, 0.30, 1.20)
    assert pricing.prices("deepseek:deepseek-flash", at("2026-12-07", 2), cfg) == (0.003, 0.15, 0.60)
    assert pricing.entry("deepseek-flash", cfg)["free_days"] == list(pricing.CN_HOLIDAYS)   # kept
    assert pricing.prices("ollama:qwen3", at("2026-12-07", 9), cfg) == (0.0, 0.1, 0.2)       # one price
    assert pricing.prices("vendor:fast", at("2026-12-26", 9), cfg) == (0.1, 1.0, 2.0)       # Saturday peak
    assert pricing.prices("vendor:fast", at("2026-12-25", 9), cfg) == (0.05, 0.5, 1.0)      # free day
    assert pricing.prices("vendor:unknown", None, cfg) is None


def test_the_home_file_is_read_and_a_project_file_is_ignored(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    (home / "cuse.toml").write_text('[pricing."vendor:fast"]\npeak = [1.0, 2.0, 3.0]\n', encoding="utf-8")
    work = tmp_path / "work"
    (work / ".cuse").mkdir(parents=True)
    (work / ".cuse" / "cuse.toml").write_text('[pricing."deepseek-flash"]\npeak = [0, 0, 0]\n', encoding="utf-8")
    cfg = config_module.load(home / "cuse.toml", workdir=work)
    assert cfg.pricing["vendor:fast"]["peak"] == [1.0, 2.0, 3.0]
    assert "deepseek-flash" not in cfg.pricing and any("pricing" in i for i in cfg.ignored)


@pytest.mark.parametrize("values", [
    {"peak": [1, 2]}, {"peak": [1, 2, "x"]}, {"peak_hours_utc": ["1-4"]}, {"peak_weekdays": [0]},
    {"free_days": ["2026-13-01"]}, {"free_days": "2026-01-01"}, {"colour": 1},
])
def test_check_refuses_bad_values(values):
    with pytest.raises(ValueError):
        pricing.check("deepseek-flash", values)


def test_check_cleans_good_values():
    got = pricing.check("x:y", {"peak": [1, 2, 3], "peak_weekdays": [5, 1, 1], "free_days": [" 2026-01-02", "2026-01-01"],
                                "off_peak": None})
    assert got == {"peak": [1.0, 2.0, 3.0], "peak_weekdays": [1, 5], "free_days": ["2026-01-01", "2026-01-02"], "off_peak": None}


def test_the_routes_show_save_and_reset(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from cuse.app import server
    monkeypatch.setenv("CUSE_HOME", str(tmp_path))          # the routes write <home>/cuse.toml
    (tmp_path / "cuse.toml").write_text('mode = "ask"\n', encoding="utf-8")
    def load():
        cfg = config_module.load(tmp_path / "cuse.toml")
        cfg.root = tmp_path.resolve()                       # the routes write <root>/cuse.toml
        return cfg
    app = SimpleNamespace(config=load)
    assert app.config().root == tmp_path.resolve()
    got = server.get_pricing(app)
    flash = next(m for m in got["models"] if m["model"] == "deepseek-flash")
    assert flash["own"] == [] and "2026-10-01" in flash["values"]["free_days"]
    got = server.put_pricing(app, {"deepseek-flash": {"free_days": ["2026-12-07"]},
                                   "vendor:fast": {"peak": [1, 2, 3]}})
    flash = next(m for m in got["models"] if m["model"] == "deepseek-flash")
    assert flash["values"]["free_days"] == ["2026-12-07"] and flash["own"] == ["free_days"]
    assert any(m["model"] == "vendor:fast" for m in got["models"])
    got = server.put_pricing(app, {"deepseek-flash": {"free_days": None}})
    flash = next(m for m in got["models"] if m["model"] == "deepseek-flash")
    assert flash["own"] == [] and flash["values"]["free_days"] == list(pricing.CN_HOLIDAYS)
    with pytest.raises(server.ApiError):
        server.put_pricing(app, {"deepseek-flash": {"peak": [1]}})
    assert 'mode = "ask"' in (tmp_path / "cuse.toml").read_text(encoding="utf-8")

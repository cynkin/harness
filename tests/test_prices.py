"""What a call costs: found in a price table, never written in the code."""
import datetime as dt

import pytest

from agent import policy, prices, usage

TABLE = {
    "deepseek/deepseek-flash": {
        "input_cost_per_token": 3e-07, "output_cost_per_token": 1.2e-06,
        "cache_read_input_token_cost": 6e-09, "litellm_provider": "deepseek",
        "off_peak_pricing": {"input_cost_per_token": 1.5e-07, "output_cost_per_token": 6e-07,
                             "cache_read_input_token_cost": 3e-09,
                             "windows": [{"hours_utc": ["00:00-01:00", "10:00-00:00"],
                                          "weekdays": [1, 2, 3, 4, 5]},
                                         {"hours_utc": "00:00-00:00", "weekdays": [6, 7]}]}},
    "typesafe/jev-1.13.0": {"input_cost_per_token": 4.2e-08, "output_cost_per_token": 0.0,
                            "litellm_provider": "typesafe"},
    "openrouter/typesafe/jev-1.13": {"input_cost_per_token": 9e-08},
}
PEAK = dt.datetime(2026, 10, 7, 5, 0, tzinfo=dt.timezone.utc)          # a Wednesday, 05:00 UTC


@pytest.fixture(autouse=True)
def table(monkeypatch):
    monkeypatch.setattr(prices, "_table", TABLE)
    monkeypatch.setitem(policy.POLICY, "prices", {"models": {}})
    usage.reset()
    yield
    usage.reset()


def test_a_model_is_found_under_its_provider():
    assert prices.cost("deepseek:deepseek-flash", 1_000_000, 0, when=PEAK) == pytest.approx(0.30)


def test_a_model_its_maker_names_otherwise_is_found_by_its_name_alone():
    # cuse calls TypeSafe's model "jev:..."; the table files it under typesafe/.
    assert prices.cost("jev:jev-1.13.0", 1_000_000, 50, when=PEAK) == pytest.approx(0.042)


def test_input_read_from_the_cache_is_priced_as_such():
    full = prices.cost("deepseek:deepseek-flash", 1000, 0, cached=0, when=PEAK)
    cached = prices.cost("deepseek:deepseek-flash", 1000, 0, cached=800, when=PEAK)
    assert cached == pytest.approx(200 * 3e-07 + 800 * 6e-09) and cached < full


def test_off_peak_hours_come_from_the_table():
    evening = dt.datetime(2026, 10, 7, 15, 0, tzinfo=dt.timezone.utc)
    sunday = dt.datetime(2026, 10, 11, 5, 0, tzinfo=dt.timezone.utc)
    for when in (evening, sunday):
        assert prices.cost("deepseek:deepseek-flash", 1_000_000, 0, when=when) == pytest.approx(0.15)


def test_an_unknown_hosted_model_has_no_price_never_zero():
    assert prices.cost("deepseek:deepseek-unheard-of", 1000, 1000) is None


def test_a_model_on_the_persons_own_host_costs_nothing():
    assert prices.cost("ollama:MAI-UI-8B", 10_000, 500, hosted=False) == 0.0


def test_a_price_set_in_the_policy_wins(monkeypatch):
    monkeypatch.setitem(policy.POLICY, "prices", {"models": {"jev:jev-1.13.0": {"in": 1.0, "out": 0}}})
    assert prices.cost("jev:jev-1.13.0", 1_000_000, 0, when=PEAK) == pytest.approx(1.0)


def test_a_run_adds_up_what_its_calls_cost(monkeypatch):
    monkeypatch.setattr(prices.dt, "datetime", type("D", (dt.datetime,), {"now": staticmethod(lambda tz=None: PEAK)}))
    monkeypatch.setattr(usage.dt, "datetime", prices.dt.datetime)
    usage.add("jev:jev-1.13.0", {"input_tokens": 10_000, "output_tokens": 30})
    usage.add("deepseek:deepseek-flash", {"prompt_tokens": 1000, "completion_tokens": 100,
                                          "prompt_cache_hit_tokens": 600})
    usage.add("ollama:qwen3:4b", {"prompt_eval_count": 500, "eval_count": 20})
    usage.add("deepseek:deepseek-unheard-of", {"prompt_tokens": 10, "completion_tokens": 1})
    t = usage.totals()
    want = 10_000 * 4.2e-08 + (400 * 3e-07 + 600 * 6e-09 + 100 * 1.2e-06)
    assert t["cost"] == pytest.approx(want)
    assert t["unpriced"] == ["deepseek:deepseek-unheard-of"]
    assert t["by_model"]["ollama:qwen3:4b"]["cost"] == 0.0
    assert t["by_model"]["deepseek:deepseek-unheard-of"]["cost"] is None
    assert t["by_model"]["deepseek:deepseek-flash"]["cached"] == 600
    assert any("unpriced" in line for line in usage.cost_lines())

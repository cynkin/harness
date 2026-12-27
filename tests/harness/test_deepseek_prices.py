"""DeepSeek's peak and off-peak prices, by the time of each call (7 Dec 2026 price page)."""
import datetime as dt

import pytest

from cuse import llm
from cuse.llm import Usage, cost, peak, prices

UTC = dt.timezone.utc
MON = dt.datetime(2026, 12, 7, tzinfo=UTC)          # a Monday


@pytest.mark.parametrize("hour,expected", [(0, False), (1, True), (3, True), (4, False), (5, False),
                                           (6, True), (9, True), (10, False), (23, False)])
def test_peak_hours_on_a_weekday(hour, expected):
    assert peak(MON.replace(hour=hour, minute=30)) is expected


def test_weekends_are_off_peak_and_epoch_seconds_work():
    sat = MON + dt.timedelta(days=5)
    assert not peak(sat.replace(hour=7))
    assert peak(MON.replace(hour=7).timestamp())
    assert peak(dt.datetime(2026, 12, 7, 7, 0))       # a naive time is taken as UTC


def test_prices_by_the_hour_and_old_names_bill_as_flash():
    at_peak, off = MON.replace(hour=7), MON.replace(hour=12)
    assert prices("deepseek:deepseek-flash", at_peak) == (0.006, 0.30, 1.20)
    assert prices("deepseek:deepseek-flash", off) == (0.003, 0.15, 0.60)
    assert prices("deepseek:deepseek-v4-pro", off) == (0.022, 0.66, 1.98)
    assert prices("deepseek:deepseek-v4-pro", at_peak) == (0.044, 1.32, 3.96)
    for old in ("deepseek-v4-flash", "deepseek-v4-flash-vision-exp"):
        assert prices(f"deepseek:{old}", off) == (0.003, 0.15, 0.60)
    u = Usage(prompt=1_000_000, cached=500_000, completion=1_000_000)
    assert cost("deepseek:deepseek-flash", u, off) == pytest.approx(0.5 * 0.003 + 0.5 * 0.15 + 0.60)
    assert cost("deepseek:deepseek-flash", u, at_peak) == pytest.approx(0.5 * 0.006 + 0.5 * 0.30 + 1.20)


def test_a_peak_free_day_is_off_peak(monkeypatch):
    from cuse import limits
    from cuse.config import Config
    monkeypatch.setattr(limits, "_current", Config(pricing={"deepseek-flash": {"free_days": ["2026-12-07"]}}))
    assert not peak(MON.replace(hour=7))
    assert peak(MON.replace(hour=7), "deepseek-v4-pro")        # only that model's calendar changed


def test_the_tally_prices_each_call_when_made(monkeypatch):
    llm.reset_usage()
    monkeypatch.setattr(llm, "peak", lambda at=None, model="": True)
    llm._count("deepseek:deepseek-flash", Usage(prompt=1_000_000, completion=0), 1.0)
    monkeypatch.setattr(llm, "peak", lambda at=None, model="": False)
    llm._count("deepseek:deepseek-flash", Usage(prompt=1_000_000, completion=0), 1.0)
    assert llm.usage_report()["cost"] == pytest.approx(0.30 + 0.15)
    llm.reset_usage()

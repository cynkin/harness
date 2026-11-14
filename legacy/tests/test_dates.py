"""Dates with how far away they are (agent/dates.py, typesafe's dates.py)."""
import datetime as dt

from legacy.agent_engine import dates, engine

NOW = dt.date(2026, 9, 24)


def test_the_ways_a_page_writes_a_date():
    assert dates.when("TechCrunch Disrupt, October 27-29, 2026", NOW) == "2026-10-27, in 33 days"
    assert dates.when("Tue, 20 Oct", NOW) == "2026-10-20, in 26 days"
    assert dates.when("2026-12-01 Berlin", NOW) == "2026-12-01, in 68 days"
    assert dates.when("Sessions: AI, 5 Mar 2025", NOW) == "2025-03-05, 568 days ago"
    assert dates.when("Tomorrow's talk: Sep 25", NOW) == "2026-09-25, tomorrow"


def test_a_date_without_a_year_is_the_one_nearest_today():
    assert dates.when("StrictlyVC Jan 15", NOW) == "2027-01-15, in 113 days"   # not last January
    assert dates.when("Aug 30 recap", NOW) == "2026-08-30, 25 days ago"         # recent past stays


def test_what_is_not_one_day_is_left_alone():
    assert dates.when("05/10/2026", NOW) is None             # 5 October or 10 May
    assert dates.when("Oct 2026", NOW) is None
    assert dates.when("May I help you?", NOW) is None
    assert dates.when("31 Feb 2026", NOW) is None


def test_page_text_is_annotated_line_by_line():
    text = "Upcoming events\nDisrupt: Oct 27\nStrictlyVC: Jan 15"
    assert dates.annotate(text, NOW) == ("Upcoming events\nDisrupt: Oct 27 (2026-10-27, in 33 days)\n"
                                        "StrictlyVC: Jan 15 (2027-01-15, in 113 days)")


def test_jev_sees_today_and_each_controls_date(monkeypatch):
    monkeypatch.setattr(dates, "today", lambda: NOW)
    state = {"url": "https://example.com", "title": "Events", "text": "Next: Oct 27",
             "controls": [{"id": "1", "kind": "click", "role": "link", "label": "Tickets for Oct 27",
                           "where": "in view"}],
             "more_below": False, "more_above": False}
    view = engine.View(state, "open the next upcoming event", {}, {}, [])
    assert view.model_state["today"] == "Thursday 2026-09-24"
    assert view.model_state["page"]["text"] == "Next: Oct 27 (2026-10-27, in 33 days)"
    assert view.model_state["controls"][0]["date"] == "2026-10-27, in 33 days"

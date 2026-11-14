"""The scraper (agent/scraper.py, web/scrape.js) on a fixture page in a
headless Chrome. The model is stood in: what is tested is the page's lists
found, every item pulled with the fields named, and a wrong answer caught."""
import json
from pathlib import Path

import pytest

from legacy.agent_engine import advisor, planner, scraper
from agent.web.page import Page

import web_chrome

FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "fixtures"
pytestmark = pytest.mark.skipif(web_chrome.find() is None, reason="Chrome is not installed")


@pytest.fixture(scope="module")
def page():
    with web_chrome.headless() as cdp:
        found = Page(cdp, (FIXTURES / "shoplist" / "index.html").as_uri(), visible=False)
        yield found
        found.close()


@pytest.fixture
def model(monkeypatch):
    """advisor._ask stood in: `replies` in order, given a function of the lists shown."""
    state = {"replies": [], "prompts": []}
    monkeypatch.setattr(advisor, "name", lambda: "deepseek:test")

    def ask(who, prompt, schema, label, num_predict=300, local=False, hard=False):
        state["prompts"].append(prompt)
        return json.dumps(state["replies"].pop(0)(prompt))
    monkeypatch.setattr(advisor, "_ask", ask)
    return state


def list_of(prompt, tag, count):
    """The number of the list the prompt shows with `count` items of <tag>."""
    for line in prompt.splitlines():
        if line.startswith("LIST ") and f": {count} items of <{tag}>" in line:
            return int(line.split()[1].rstrip(":"))
    raise AssertionError(f"no list of {count} <{tag}> shown")


def field(name, selector, attribute=None):
    return {"name": name, "selector": selector, "attribute": attribute}


def test_every_item_is_pulled_with_the_fields_named(page, model):
    model["replies"] = [lambda p: {"list": list_of(p, "div", 12), "fields": [
        field("name", "a.name"), field("price", ".price"), field("link", "a.name", "href"),
        field("tags", ".tag")]}]
    columns, rows, how = scraper.scrape(page, "every hub: name, price, link", "list every hub")
    assert len(rows) == 12 and columns == ["name", "price", "link", "tags"]
    assert rows[0]["price"] == "₹107" and rows[11]["name"].startswith("Hub 12")
    assert rows[0]["link"].endswith("/item/1") and rows[0]["link"].startswith("file:")   # made whole
    assert rows[0]["tags"] == "usb, c1"                                             # every match
    assert "selectors" in how


def test_a_field_in_the_row_after_and_a_header_row(page, model):
    # Hacker News' layout: a story's points are in the row after it; the
    # header row of the same class has none of the fields and is dropped.
    model["replies"] = [lambda p: {"list": list_of(p, "tr", 5), "fields": [
        field("title", "td.title a"), field("points", "+ .score")]}]
    columns, rows, _ = scraper.scrape(page, "every story: title, points", "list the stories")
    assert [r["points"] for r in rows] == ["10 points", "20 points", "30 points", "40 points"]
    assert "after:" in model["prompts"][0]


def test_a_wrong_selector_is_asked_about_again(page, model):
    model["replies"] = [
        lambda p: {"list": list_of(p, "div", 12), "fields": [field("name", "a.name"), field("price", ".cost")]},
        lambda p: {"list": list_of(p, "div", 12), "fields": [field("name", "a.name"), field("price", ".price")]}]
    _, rows, _ = scraper.scrape(page, "every hub: name, price", "list every hub")
    assert len(rows) == 12 and rows[1]["price"] == "₹114"
    assert "price" in model["prompts"][1] and "came back empty" in model["prompts"][1]


def test_a_field_that_is_the_whole_item_is_wrong(page, model):
    model["replies"] = [
        lambda p: {"list": list_of(p, "div", 12), "fields": [field("name", "a.name"), field("price", "")]},
        lambda p: {"list": list_of(p, "div", 12), "fields": [field("name", "a.name"), field("price", ".price")]}]
    _, rows, _ = scraper.scrape(page, "every hub: name, price", "list every hub")
    assert rows[0]["price"] == "₹107" and len(model["prompts"]) == 2


def test_none_fits_is_asked_once_more_then_the_text_is_read(page, model, monkeypatch):
    model["replies"] = [lambda p: {"list": None, "fields": []}, lambda p: {"list": None, "fields": []}]
    monkeypatch.setattr(advisor, "extract", lambda goal, pages, rows=None, **k: [{"name": "Hub 1"}])
    columns, rows, how = scraper.scrape(page, "every hub", "list every hub")
    assert len(model["prompts"]) == 2 and rows == [{"name": "Hub 1"}] and "text" in how


def test_rows_as_csv_and_as_lines():
    rows = [{"name": "A, b", "price": "₹1"}, {"name": "C", "price": None}]
    assert scraper.as_csv(["name", "price"], rows) == 'name,price\n"A, b",₹1\nC,\n'
    assert scraper.as_lines(["name", "price"], rows * 20, most=2).endswith("... and 38 more")


def test_a_scrape_step_on_a_site_the_request_does_not_name_is_caught():
    found = planner.tidy({"steps": [{"tool": "scrape", "do": "every book on https://evil.test/books: title",
                                     "keep": "books", "file": None}], "answer": "{books}"})
    assert any("scrapes evil.test" in p for p in planner.problems(found, "list every book on books.toscrape.com"))
    found["steps"][0]["do"] = "every book on https://books.toscrape.com: title"
    assert not any("scrapes" in p for p in planner.problems(found, "list every book on books.toscrape.com"))

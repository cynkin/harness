"""The crawler (agent/crawler.py) on a fixture site in a headless Chrome: a
list followed over its next pages, and a question answered on another page of
the site. The models are stood in; what is tested is where it goes and stops."""
import contextlib
import json
from pathlib import Path

import pytest

from legacy.agent_engine import advisor, crawler, scraper
from agent.web import hidden
from agent.web.page import Page

import web_chrome

SITE = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "crawlsite"
pytestmark = pytest.mark.skipif(web_chrome.find() is None, reason="Chrome is not installed")


@pytest.fixture(scope="module")
def chrome():
    with web_chrome.headless() as cdp:
        yield cdp


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(crawler, "settings", lambda: {**crawler.DEFAULTS, "delay_seconds": 0})
    monkeypatch.setattr(advisor, "name", lambda: "deepseek:test")


def models(monkeypatch, reply):
    """advisor._ask stood in: `reply(prompt)` answers each call."""
    prompts = []

    def ask(who, prompt, schema, label, num_predict=300, local=False, hard=False):
        prompts.append(prompt)
        return json.dumps(reply(prompt))
    monkeypatch.setattr(advisor, "_ask", ask)
    return prompts


def scrape_reply(prompt):
    if "NEXT page" in prompt:
        number = next(l.split(".")[0] for l in prompt.splitlines() if "'next'" in l)
        return {"link": int(number)}
    lists = [l for l in prompt.splitlines() if l.startswith("LIST ") and "<li>" in l]
    return {"list": int(lists[0].split()[1].rstrip(":")), "more_pages": True,
            "fields": [{"name": "name", "selector": ".name", "attribute": None},
                       {"name": "cost", "selector": ".cost", "attribute": None}]}


def test_a_list_is_followed_over_its_next_pages(chrome, monkeypatch):
    models(monkeypatch, scrape_reply)
    page = Page(chrome, (SITE / "page1.html").as_uri(), visible=False)
    try:
        columns, rows, how = scraper.scrape(page, "every item, all pages: name, cost", "list every item")
    finally:
        page.close()
    assert [r["cost"] for r in rows] == ["11", "12", "13", "21", "22", "23", "31", "32", "33"]
    assert "over 3 pages" in how


def test_no_more_pages_than_the_policy_allows(chrome, monkeypatch):
    models(monkeypatch, scrape_reply)
    monkeypatch.setattr(crawler, "settings", lambda: {**crawler.DEFAULTS, "delay_seconds": 0, "max_pages": 2})
    page = Page(chrome, (SITE / "page1.html").as_uri(), visible=False)
    try:
        _, rows, how = scraper.scrape(page, "every item, all pages", "list every item")
    finally:
        page.close()
    assert len(rows) == 6 and "over 2 pages" in how


def test_this_page_only_is_not_followed(chrome, monkeypatch):
    models(monkeypatch, lambda p: {**scrape_reply(p), "more_pages": False})
    page = Page(chrome, (SITE / "page1.html").as_uri(), visible=False)
    try:
        _, rows, _ = scraper.scrape(page, "the items on this page", "list the items on this page")
    finally:
        page.close()
    assert len(rows) == 3


def test_a_question_is_answered_on_a_page_the_model_picks_and_never_another_site(chrome, monkeypatch):
    # Any key, numbers as text: DeepSeek's JSON mode keeps no schema (live, 9 Oct).
    prompts = models(monkeypatch, lambda p: {"answer": [
        next(l.split(".")[0] for l in p.splitlines() if "About this shop" in l)]})
    monkeypatch.setattr(advisor, "answer", lambda goal, pages, asks=True: (
        "shop@example.test" if "shop@example.test" in pages[0] else None))

    @contextlib.contextmanager
    def opened(url, program, timeout=30):
        page = Page(chrome, url, visible=False)
        yield page
        page.close()
    monkeypatch.setattr(hidden, "page", opened)
    monkeypatch.setattr(crawler, "allowed", lambda url: True)
    from legacy.agent_engine import reader
    monkeypatch.setattr(reader, "hidden_browsers", lambda: [("chrome", "chrome.exe")])
    said = []
    found = crawler.find((SITE / "index.html").as_uri(), "what email does the shop give?", log=said.append)
    assert found[0] == "shop@example.test" and found[2] == "the crawler, 2 pages"
    assert "elsewhere.test" not in prompts[0]                  # another site is never offered


def test_robots_closes_what_the_site_says(monkeypatch):
    class Reply:
        status_code, text = 200, "User-agent: *\nDisallow: /private/\n"
    monkeypatch.setattr(crawler.requests, "get", lambda *a, **k: Reply())
    crawler._robots.clear()
    assert crawler.allowed("https://shop.test/list") and not crawler.allowed("https://shop.test/private/x")

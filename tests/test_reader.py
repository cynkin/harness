"""The invisible reader: a question about one named page, answered from its text."""
import pytest

from agent import advisor, engine_graph, reader


@pytest.mark.parametrize("goal, url", [
    ("how many stars does github.com/browser-use/browser-use have?",
     "https://github.com/browser-use/browser-use"),
    ("what is the price of the Pro plan on https://example.com/pricing",
     "https://example.com/pricing"),
    ("find the latest release of python.org", "https://python.org"),
    ("list the top 5 stories on news.ycombinator.com", "https://news.ycombinator.com"),
])
def test_a_question_about_one_page_is_read(goal, url):
    assert reader.reads_only(goal) == url


@pytest.mark.parametrize("goal", [
    "star github.com/browser-use/browser-use and tell me how many stars it has",
    "what are my orders on amazon.com",
    "find the price on example.com and save it to prices.txt",
    "go to example.com and click Pricing",                   # asks nothing
    "compare the price on example.com with example.org",     # two sites
    "what is the weather",                                   # no page
    "find flights on booking.com and book the cheapest",
    "send the price of example.com to ana on gmail.com",
])
def test_anything_more_than_reading_runs_as_always(goal):
    assert reader.reads_only(goal) is None


def test_off_means_never(monkeypatch):
    monkeypatch.setenv("CUSE_READER", "off")
    assert reader.reads_only("how many stars does github.com/x/y have?") is None


def test_a_page_is_its_words_without_scripts():
    html = """<html><head><title>t</title><style>p{}</style></head><body>
      <script>var stars = 1;</script><nav>Home</nav>
      <h1>browser-use</h1><p>Stars <b>72,400</b></p><ul><li>a</li><li>b</li></ul></body></html>"""
    assert reader.text_of(html) == "Home\nbrowser-use\nStars 72,400\na\nb"


PAGE = "browser-use\nMake websites accessible for AI agents.\nStars 72,400\n" + "x " * 300


def test_the_site_first_then_jina_when_the_site_is_built_by_scripts(monkeypatch):
    fetched = []
    monkeypatch.setattr(reader, "_direct", lambda url, t: fetched.append("site") or "<div id=app>")
    monkeypatch.setattr(reader, "_jina", lambda url, t: fetched.append("jina") or PAGE)
    monkeypatch.setattr(advisor, "name", lambda: "ollama:test")
    monkeypatch.setattr(advisor, "answer", lambda goal, pages: "It has 72,400 stars.")
    found, text, source = reader.read("how many stars does github.com/browser-use/browser-use have?")
    assert (found, text, source, fetched) == ("It has 72,400 stars.", PAGE, "Jina Reader", ["site", "jina"])


def test_direct_never_asks_jina(monkeypatch):
    monkeypatch.setenv("CUSE_READER", "direct")
    monkeypatch.setattr(reader, "_direct", lambda url, t: "")
    monkeypatch.setattr(reader, "_jina", lambda url, t: pytest.fail("Jina was asked"))
    monkeypatch.setattr(advisor, "name", lambda: "ollama:test")
    assert reader.read("how many stars does github.com/x/y have?") is None


def test_no_checked_answer_means_the_run_goes_on(monkeypatch):
    monkeypatch.setattr(reader, "_direct", lambda url, t: PAGE)
    monkeypatch.setattr(reader, "_jina", lambda url, t: PAGE)
    monkeypatch.setattr(advisor, "name", lambda: "ollama:test")
    monkeypatch.setattr(advisor, "answer", lambda goal, pages: None)
    assert reader.read("how many stars does github.com/x/y have?") is None


def test_a_read_run_opens_nothing(monkeypatch):
    monkeypatch.setattr(reader, "read", lambda goal: ("It has 72,400 stars.", PAGE, "the site"))
    monkeypatch.setattr(advisor, "extract", lambda goal, pages, shape=None: None)
    monkeypatch.setattr(engine_graph, "build", lambda: pytest.fail("the graph ran"))
    claimed, why, run = engine_graph.run("how many stars does github.com/x/y have?",
                                         log=lambda *_: None)
    assert claimed and run.found == "It has 72,400 stars." and run.outcome == "verified"
    assert why == "read off the page by the site, without opening it"
    assert run.steps == 0 and run.page is None

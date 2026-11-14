"""The invisible reader: a question about one named page, answered from its text."""
import pytest

from legacy.agent_engine import advisor, engine_graph, planner, reader


READS = {"asks": True, "steps": False, "web": False, "rows": False, "only_reads": True,
         "answer_from": "anywhere"}


@pytest.fixture(autouse=True)
def judged(monkeypatch):
    """The goal sorter (a model) stood in for: every goal only reads, unless a
    test says otherwise. Whether a goal only reads is the model's, not words."""
    said = {}
    monkeypatch.setattr(planner, "sort_goal", lambda goal: said.get(goal, READS))
    return said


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


@pytest.mark.parametrize("sorted_", [
    {**READS, "only_reads": False},          # "star it and tell me", "save it to prices.txt"
    {**READS, "asks": False},                # "go to example.com and click Pricing"
    {**READS, "answer_from": "person"},      # "what are my orders on amazon.com"
])
def test_what_the_model_says_is_more_than_reading_runs_as_always(judged, sorted_):
    judged["what is on example.com"] = sorted_
    assert reader.reads_only("what is on example.com") is None


def test_two_sites_or_none_are_not_one_page(judged, monkeypatch):
    assert reader.reads_only("compare the price on example.com with example.org") is None
    asked = []
    monkeypatch.setattr(planner, "sort_goal", lambda goal: asked.append(goal) or READS)
    assert reader.reads_only("what is the weather") is None
    assert asked == []                      # no page named: no model asked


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
    monkeypatch.setattr(reader, "github", lambda url, t: fetched.append("api") or "")
    monkeypatch.setattr(reader, "_direct", lambda url, t: fetched.append("site") or "<div id=app>")
    monkeypatch.setattr(reader, "hidden", lambda url, t: fetched.append("hidden") or "")
    monkeypatch.setattr(reader, "_jina", lambda url, t: fetched.append("jina") or PAGE)
    monkeypatch.setattr(advisor, "name", lambda: "ollama:test")
    monkeypatch.setattr(advisor, "answer", lambda goal, pages, asks=None: "It has 72,400 stars.")
    found, text, source = reader.read("how many stars does github.com/browser-use/browser-use have?")
    assert (found, text, source, fetched) == ("It has 72,400 stars.", PAGE, "Jina Reader",
                                              ["api", "site", "hidden", "jina"])


def test_direct_never_asks_jina(monkeypatch):
    monkeypatch.setenv("CUSE_READER", "direct")
    monkeypatch.setattr(reader, "github", lambda url, t: "")
    monkeypatch.setattr(reader, "_direct", lambda url, t: "")
    monkeypatch.setattr(reader, "hidden", lambda url, t: "")
    monkeypatch.setattr(reader, "_jina", lambda url, t: pytest.fail("Jina was asked"))
    monkeypatch.setattr(advisor, "name", lambda: "ollama:test")
    assert reader.read("how many stars does github.com/x/y have?") is None


def test_no_checked_answer_means_the_run_goes_on(monkeypatch):
    monkeypatch.setattr(reader, "github", lambda url, t: PAGE)
    monkeypatch.setattr(reader, "_direct", lambda url, t: PAGE)
    monkeypatch.setattr(reader, "hidden", lambda url, t: PAGE)
    monkeypatch.setattr(reader, "_jina", lambda url, t: PAGE)
    monkeypatch.setattr(advisor, "name", lambda: "ollama:test")
    monkeypatch.setattr(advisor, "answer", lambda goal, pages, asks=None: None)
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


@pytest.mark.parametrize("url, first", [
    ("https://www.youtube.com/watch?v=aircAruvnKk", "YouTube's captions"),
    ("https://youtu.be/aircAruvnKk", "YouTube's captions"),
    ("https://github.com/browser-use/browser-use", "GitHub's API"),
    ("https://github.com/browser-use/browser-use/issues/12", "GitHub's API"),
    ("https://github.com/browser-use/browser-use/blob/main/README.md", "the site"),
    ("https://example.com/feed.xml", "the site"),
])
def test_a_site_with_a_channel_is_read_through_it_first(url, first):
    assert reader.sources(url)[0][0] == first
    assert reader.sources(url)[-1][0] == "Jina Reader"


def test_a_videos_id_keeps_its_case():
    assert reader.reads_only("summarise youtube.com/watch?v=aircAruvnKk") == \
        "https://youtube.com/watch?v=aircAruvnKk"
    assert reader.video_id("https://youtu.be/aircAruvnKk?t=30") == "aircAruvnKk"
    assert reader.video_id("https://www.youtube.com/shorts/AbC123") == "AbC123"


@pytest.mark.parametrize("url, path", [
    ("https://github.com/a/b", "repos/a/b"),
    ("https://github.com/a/b.git", "repos/a/b"),
    ("https://github.com/a/b/pull/7", "repos/a/b/issues/7"),
    ("https://github.com/a/b/releases", "repos/a/b/releases"),
    ("https://github.com/a", None),
    ("https://github.com/a/b/tree/main", None),
])
def test_github_pages_map_to_the_api(url, path):
    assert reader.github_api_path(url) == path


def test_captions_come_back_with_when_they_are_said(monkeypatch):
    class Reply:
        def __init__(self, data=None, text=""):
            self.data, self.text = data, text

        def raise_for_status(self):
            pass

        def json(self):
            return self.data
    player = {"videoDetails": {"title": "Neural networks", "author": "3Blue1Brown",
                               "lengthSeconds": "1120", "viewCount": "24473664"},
              "captions": {"playerCaptionsTracklistRenderer": {"captionTracks": [
                  {"languageCode": "de", "baseUrl": "de"},
                  {"languageCode": "en", "kind": "asr", "baseUrl": "asr"},
                  {"languageCode": "en", "baseUrl": "en"}]}}}
    got = []
    monkeypatch.setattr(reader.requests, "post", lambda *a, **k: Reply(player))
    monkeypatch.setattr(reader.requests, "get", lambda url, **k: got.append(url) or Reply(
        text='<p t="4220" d="1">This is a 3.</p><p t="65000" d="1">It&#39;s 28x28 pixels</p>'))
    text = reader.youtube("https://youtu.be/aircAruvnKk", 5)
    assert got == ["en"]                       # written English, not the automatic one
    assert text == ("Video: Neural networks\nChannel: 3Blue1Brown\nLength: 18:40\n"
                    "Views: 24,473,664\nCaptions:\n[0:04] This is a 3.\n[1:05] It's 28x28 pixels")


def test_a_feed_is_its_items():
    rss = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>HN</title>
      <item><title>F-Droid 2.0</title><link>https://f-droid.org</link>
        <pubDate>Thu, 25 Sep 2026</pubDate><description>&lt;p&gt;Out now&lt;/p&gt;</description></item>
      <item><title>Second</title><link>https://b.example</link></item></channel></rss>"""
    assert reader.feed(rss) == ("Feed: HN\n1. F-Droid 2.0 (Thu, 25 Sep 2026) https://f-droid.org\n"
                                "   Out now\n2. Second https://b.example")
    atom = b"""<feed xmlns="http://www.w3.org/2005/Atom"><title>Blog</title>
      <entry><title>Post</title><link href="https://x.example/p"/><updated>2026-09-01</updated></entry></feed>"""
    assert reader.feed(atom) == "Feed: Blog\n1. Post (2026-09-01) https://x.example/p"
    assert reader.feed(b"<html><body>hi</body></html>") == ""


def test_a_long_text_keeps_its_start_and_the_parts_the_goal_is_about():
    parts = [f"part {i} " + "filler words here. " * 30 for i in range(40)]
    parts[25] = "part 25 the backpropagation algorithm is explained " + "x " * 250
    text = "\n".join(["Video: Neural networks"] + parts)
    cut = reader.relevant(text, "what does youtube.com/watch?v=x say about backpropagation?")
    assert len(cut) <= reader.BUDGET and cut.startswith("Video: Neural networks")
    assert "backpropagation algorithm" in cut


def test_a_summary_of_a_long_text_reads_it_all_through():
    text = "\n".join(f"line {i} " + "y" * 590 for i in range(100))
    cut = reader.relevant(text, "summarise youtube.com/watch?v=x")
    assert "line 0 " in cut and "line 99 " in cut and "line 50 " in cut
    assert reader.relevant("short", "anything") == "short"


def test_a_page_built_by_its_scripts_is_read_in_a_hidden_browser_before_jina(monkeypatch):
    monkeypatch.setattr(reader, "_direct", lambda url, t: "<div id=app>")
    monkeypatch.setattr(reader, "hidden", lambda url, t: PAGE)
    monkeypatch.setattr(reader, "_jina", lambda url, t: pytest.fail("Jina was asked"))
    monkeypatch.setattr(advisor, "name", lambda: "deepseek:test")
    monkeypatch.setattr(advisor, "answer", lambda goal, pages, asks=None: "72,400")
    assert reader.read("how many stars on example.com/x?")[2] == "a hidden browser"


def test_the_sources_order_is_the_policys(monkeypatch):
    from agent import policy
    monkeypatch.setitem(policy.POLICY, "reader", {"sources": ["hidden", "site"]})
    assert [s for s, _, _ in reader.sources("https://example.com")] == ["a hidden browser", "the site"]


def test_a_browser_that_will_not_start_hidden_is_passed_over(monkeypatch):
    from agent.web import hidden as hidden_web
    monkeypatch.setattr(reader, "_failed", set())
    monkeypatch.setattr(reader, "hidden_browsers", lambda: [("edge", "edge.exe"), ("chrome", "chrome.exe")])
    tried = []

    def read(url, program, timeout):
        tried.append(program)
        if program == "edge.exe":
            raise hidden_web.NotStarted("edge.exe did not start headless")
        return "Example", "This domain is for examples.", "<html>"
    monkeypatch.setattr(hidden_web, "read", read)
    assert reader.hidden("https://example.com", 5).startswith("Example")
    assert reader.hidden("https://example.com", 5)
    assert tried == ["edge.exe", "chrome.exe", "chrome.exe"]       # edge not tried again


@pytest.mark.parametrize("goal, url", [
    ("what year was Python released, according to https://en.wikipedia.org/wiki/Python_(programming_language)?",
     "https://en.wikipedia.org/wiki/Python_(programming_language)"),
    ("how many stars (roughly) does github.com/x/y have?", "https://github.com/x/y"),
    ("read the about page (example.com/about).", "https://example.com/about"),
])
def test_an_address_keeps_a_bracket_it_opened(goal, url):
    assert reader.reads_only(goal) == url

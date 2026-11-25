"""Limits wiring, tools and the device layer (docs/designs/limits.md): the caps of the file, web,
browser, app, screen, review and verify tools and of agent/ are read from the catalogue where they
are used. A set key changes behaviour; with nothing set, the result is today's."""
import pytest

from cuse import acceptance, driver_images, limits, review, undo, verify
from cuse.config import Config
from cuse.tools import app, app_render, browser_render, files, screen, system, web
from cuse.types import Context


def cfg_with(**values):
    cfg = Config()
    cfg.limits.update({k.replace("__", "."): v for k, v in values.items()})
    return cfg


@pytest.fixture
def current():
    """Make a config the current one (the device layer and renderers read it) for one test."""
    before = limits.current()

    def use(**values):
        cfg = cfg_with(**values)
        limits.set_current(cfg)
        return cfg
    yield use
    limits.set_current(before)


def ctx_of(tmp_path, cfg=None):
    return Context(goal="g", session=None, workdir=tmp_path, config=cfg or Config())


# ---------------------------------------------------------------- cuse/tools/files.py

def test_read_file_lines_and_line_chars(tmp_path):
    p = tmp_path / "a.txt"
    p.write_text("\n".join(f"line {n}" for n in range(1, 11)) + "\n" + "x" * 50, encoding="utf-8")
    plain = files.read_file({"path": str(p)}, ctx_of(tmp_path))
    assert "lines 1-11" in plain.text and "[line cut]" not in plain.text          # today's defaults
    short = files.read_file({"path": str(p)}, ctx_of(tmp_path, cfg_with(files__read_lines=3)))
    assert "lines 1-3" in short.text and "8 more lines" in short.text
    cut = files.read_file({"path": str(p)}, ctx_of(tmp_path, cfg_with(files__line_chars=10)))
    assert "[line cut]" in cut.text
    off = files.read_file({"path": str(p)}, ctx_of(tmp_path, cfg_with(files__read_lines=0, files__line_chars=0)))
    assert "lines 1-11" in off.text and "[line cut]" not in off.text


def test_list_find_and_search_caps(tmp_path):
    for n in range(5):
        (tmp_path / f"f{n}.txt").write_text("hit\nhit\n", encoding="utf-8")
    cfg = cfg_with(files__list_entries=2, files__find_results=2, files__search_matches=2)
    listed = files.list_dir({"path": str(tmp_path)}, ctx_of(tmp_path, cfg))
    assert "first 2 shown" in listed.text
    assert "first" not in files.list_dir({"path": str(tmp_path)}, ctx_of(tmp_path)).text
    found = files.find_files({"path": str(tmp_path), "pattern": "*.txt"}, ctx_of(tmp_path, cfg))
    assert "first 2 shown" in found.text
    hits = files.search_text({"path": str(tmp_path), "pattern": "hit", "mode": "files"}, ctx_of(tmp_path, cfg))
    assert "first 2 shown" in hits.text
    every = files.search_text({"path": str(tmp_path), "pattern": "hit", "mode": "files"},
                              ctx_of(tmp_path, cfg_with(files__search_matches=0)))
    assert "shown" not in every.text and every.text.count("f") >= 5          # off: no cap


def test_search_skips_big_files_and_caps_context(tmp_path):
    (tmp_path / "big.txt").write_text("needle " + "x" * 200, encoding="utf-8")
    (tmp_path / "ctx.txt").write_text("\n".join(["a", "b", "c", "needle", "d", "e", "f"]), encoding="utf-8")
    args = {"path": str(tmp_path), "pattern": "needle", "mode": "files"}
    assert "big.txt" in files.search_text(args, ctx_of(tmp_path)).text
    skipped = files.search_text(args, ctx_of(tmp_path, cfg_with(files__search_file_bytes=100)))
    assert "big.txt" not in skipped.text and "ctx.txt" in skipped.text
    lines = {"path": str(tmp_path / "ctx.txt"), "pattern": "needle", "context": 3}
    assert len(files.search_text(lines, ctx_of(tmp_path)).text.splitlines()) == 8      # 1 head + 7 lines
    narrow = files.search_text(lines, ctx_of(tmp_path, cfg_with(files__context_max=1)))
    assert len(narrow.text.splitlines()) == 4


def test_document_chars(tmp_path, current):
    from agent import files as documents
    p = tmp_path / "doc.txt"
    p.write_text("y" * 7000, encoding="utf-8")
    assert len(documents.read(p)) == 6000
    current(files__document_chars=100)
    assert len(documents.read(p)) == 100
    current(files__document_chars=0)
    assert len(documents.read(p)) == 7000


# ---------------------------------------------------------------- undo and acceptance

def test_undo_bytes_and_compare_bytes(tmp_path, current):
    f = tmp_path / "f.bin"
    f.write_bytes(b"x" * 20)
    n = undo.back_up(tmp_path / "s1", [str(f)], tool="t", args={})
    assert undo.changes(tmp_path / "s1")[n - 1]["kept"]
    current(files__undo_bytes=10, files__compare_bytes=10)
    n = undo.back_up(tmp_path / "s2", [str(f)], tool="t", args={})
    assert not undo.changes(tmp_path / "s2")[n - 1]["kept"]
    assert acceptance.snapshot([str(f)], tmp_path)[str(f.resolve())].startswith("size:")


def test_acceptance_lines_and_chars(current):
    class Helper:
        def chat(self, *a, **k):
            import json
            from types import SimpleNamespace
            return SimpleNamespace(content=json.dumps({"lines": [("L" * 40) + str(n) for n in range(15)]}))
    assert len(acceptance.make("r", Helper())["lines"]) == 10
    assert len(acceptance.make("r", Helper())["lines"][0]) == 41
    current(acceptance__max_lines=3, acceptance__line_chars=5)
    got = acceptance.make("r", Helper())
    assert len(got["lines"]) == 3 and got["lines"][0] == "LLLLL"


# ---------------------------------------------------------------- cuse/tools/web.py

def test_web_fetch_page_chars_links_and_answer(tmp_path, monkeypatch):
    links = [(f"l{n}", f"https://x.test/{n}") for n in range(25)]
    monkeypatch.setattr(web, "_fetch", lambda url: ("page", "T", "w" * 300, links))
    plain = web.web_fetch({"url": "https://x.test"}, ctx_of(tmp_path))
    assert "more characters" not in plain.text and "25 links in all" in plain.text
    cfg = cfg_with(web__page_chars=100, web__short_links=30)
    got = web.web_fetch({"url": "https://x.test"}, ctx_of(tmp_path, cfg))
    assert "200 more characters" in got.text and "- l24: https://x.test/24" in got.text
    whole = web.web_fetch({"url": "https://x.test"}, ctx_of(tmp_path, cfg_with(web__page_chars=0)))
    assert "more characters" not in whole.text


def test_web_empty_decides_a_browser_read(monkeypatch, current):
    import requests
    page = "<html><body>" + "z" * 150 + "</body></html>"

    class R:
        headers = {"Content-Type": "text/html; charset=utf-8"}
        text, url, content, encoding = page, "https://x.test", page.encode(), "utf-8"

        def raise_for_status(self):
            pass
    monkeypatch.setattr(requests, "get", lambda *a, **k: R())
    from agent import webtools
    asked = []
    monkeypatch.setattr(webtools, "rendered", lambda url: asked.append(url))
    current()
    web._fetch("https://x.test")
    assert asked                                            # 150 characters < 200: read again in a browser
    asked.clear()
    current(web__empty=100)
    web._fetch("https://x.test")
    assert not asked


def test_web_answer_chars(tmp_path):
    class Session:
        def save_output(self, text):
            return "saved.txt"

    class Reply:
        content, usage, model = "ok", None, "m"

    class Helper:
        def chat(self, messages, tools, max_tokens=0):
            self.seen = messages[-1]["content"]
            return Reply()
    helper = Helper()
    ctx = Context(goal="g", session=Session(), workdir=tmp_path, config=cfg_with(web__answer_chars=50))
    ctx.state["family"] = {"helper": helper}
    got = web._answer("https://x.test", "T", "q" * 200, "what?", ctx)
    assert "first 50 of 200 characters" in got.text and helper.seen.count("q") == 50


# ---------------------------------------------------------------- renderers

def _fields(n):
    return [{"id": i, "sid": i, "kind": "click", "role": "button", "label": f"B{i}", "where": "in view"}
            for i in range(1, n + 1)]


def test_browser_render_caps(current):
    state = {"url": "u", "title": "t", "controls": _fields(10), "text": "t" * 5000}
    assert len(browser_render.control_lines(state)) == 10
    current(browser__max_controls=4)
    assert len([l for l in browser_render.control_lines(state) if l.startswith("[") and "button" in l]) == 4
    current(browser__max_controls=0)
    assert len(browser_render.control_lines(state)) == 10
    select = {"id": 1, "kind": "select", "label": "S", "value": "v" * 90, "options": [{"label": f"o{n}"} for n in range(20)]}
    assert "+5 more" in browser_render.line(select)
    current(browser__options=3, browser__value_chars=10)
    got = browser_render.line(select)
    assert "+17 more" in got and "v" * 90 not in got
    current(browser__text_both=100)
    assert "[cut at 100 of" in browser_render.compact({**state, "controls": []}, "both", text="t" * 500)
    assert browser_render.NEW_SHOWN == 25 and browser_render.TEXT_ONLY == 8000   # old names, today's values


def test_app_render_caps(current):
    state = {"title": "w", "controls": _fields(10), "text": "t" * 5000}
    assert len([l for l in app_render.compact(state).splitlines() if l.startswith("[") and "button" in l]) == 10
    current(apps__max_controls=3)
    assert len([l for l in app_render.compact(state).splitlines() if l.startswith("[") and "button" in l]) == 3
    current(apps__text_both=50)
    assert "[cut at 50 of" in app_render.compact(state)
    current(apps__max_controls=0)
    assert len([l for l in app_render.compact(state).splitlines() if l.startswith("[") and "button" in l]) == 10
    current(apps__field_text=200)
    long = {"title": "w", "controls": [{"sid": 1, "kind": "fill", "label": "doc", "value": "d" * 500}], "text": ""}
    assert "[cut at 200 of 500" in app_render.compact(long)


# ---------------------------------------------------------------- cuse/tools/app.py

def test_app_waits_follow_the_limits(current):
    assert app._lim("apps.poll", app.POLL) == 0.15 and app._lim("apps.open_wait", app.OPEN_WAIT) == 45.0
    current(apps__poll=0.5, apps__open_wait=7.0, apps__reads_kept=2)
    assert app._lim("apps.poll", app.POLL) == 0.5 and app._lim("apps.open_wait", app.OPEN_WAIT) == 7.0
    assert app._lim("apps.reads_kept", app.READS_KEPT) == 2
    assert app._lim("apps.close_wait", 0) == 0                  # a module value set by a test wins


# ---------------------------------------------------------------- cuse/tools/system.py

def test_clipboard_chars(tmp_path, monkeypatch):
    from agent import clipboard
    monkeypatch.setattr(clipboard, "read", lambda: "c" * 300)
    assert "more characters" not in system.clipboard_read({}, ctx_of(tmp_path)).text
    got = system.clipboard_read({}, ctx_of(tmp_path, cfg_with(apps__clipboard_chars=100)))
    assert "[... 200 more characters]" in got.text


def test_vision_recheck_and_look_tokens(monkeypatch, current):
    from agent import ollama
    seen = {}
    monkeypatch.setattr(ollama, "generate", lambda model, **k: seen.update(k) or "x")
    current(sight__look_tokens=77)
    system._ask("m", object(), "q")
    assert seen["num_predict"] == 77
    clock = {"t": 1000.0}
    monkeypatch.setattr(system.time, "monotonic", lambda: clock["t"])
    system._ready.update(at=1000.0, ok=False)
    clock["t"] = 1030.0
    assert system.available() is False                          # 30 s < 60 s: not asked again
    current(sight__recheck=10)
    monkeypatch.setattr("cuse.config.load", lambda: Config())
    assert system.available() is False and system._ready["at"] == 1030.0     # asked again, no model


# ---------------------------------------------------------------- cuse/tools/screen.py, driver_images

def test_screen_caps(current):
    from PIL import Image
    image = Image.new("RGB", (2000, 1000))
    assert screen._small(image)[0].width == 1280
    current(sight__model_width=500, sight__list_max=2, sight__unsure=80)
    small, k = screen._small(image)
    assert small.width == 500 and k == 4
    assert screen.ANSWER_TOKENS == 400 and screen.WATCH_MAX == 120.0       # old names answer


def test_screen_list_max_and_gate_near_words(current):
    from agent.native.sight import Region
    regions = [Region(n, (0, n, 10, n + 5), "ocr", f"w{n}", "text") for n in range(1, 7)]
    assert screen._listing(regions).count("\n") >= 5
    current(sight__list_max=2)
    assert "+4 more regions without text" in screen._listing(regions) or screen._listing(regions).count("\n") < 4
    ocr = [(f"word{n}", (110 + n, 0, 111 + n, 10)) for n in range(30)]
    assert len(screen._near(ocr, (100, 0, 108, 10)).split()) == 12
    current(gate__near_words=20)
    assert len(screen._near(ocr, (100, 0, 108, 10)).split()) == 20


def test_sight_long_edge(tmp_path, current):
    from PIL import Image
    p = tmp_path / "s.png"
    Image.new("RGB", (3000, 1000)).save(p)

    def edge():
        import base64
        import io
        uri = driver_images.data_uri(p)
        return max(Image.open(io.BytesIO(base64.b64decode(uri.split(",", 1)[1]))).size)
    assert edge() == 1568 == driver_images.LONG_EDGE
    current(sight__long_edge=800)
    assert edge() == 800


# ---------------------------------------------------------------- review, verify

def test_review_caps(tmp_path, current):
    paths = []
    for n in range(5):
        f = tmp_path / f"w{n}.txt"
        f.write_text("x", encoding="utf-8")
        paths.append(str(f))
    assert "more" not in review._listing(paths)
    current(review__files_listed=2)
    assert "... and 3 more" in review._listing(paths)
    current(review__inline_chars=5, review__inline_files=1)
    big = tmp_path / "big.txt"
    big.write_text("y" * 12, encoding="utf-8")
    shown = review._contents([str(big)])
    assert "7 more characters" in shown


def test_review_steps_follow_the_config(tmp_path):
    calls = []

    class Reviewer:
        model = "r"

        def chat(self, messages, schemas):
            calls.append(len(messages))
            from types import SimpleNamespace
            return SimpleNamespace(content="", tool_calls=[], usage=None, model="r")
    ctx = ctx_of(tmp_path, cfg_with(review__steps=2))
    ctx.cancel.clear()
    try:
        review.review("do it", ["a"], [], "done", reviewer=Reviewer(), ctx=ctx)
    except Exception:
        pass
    assert len(calls) <= 2


def test_verify_caps(tmp_path):
    class Session:
        def entries(self):
            return []

        def events(self):
            return []
    ctx = Context(goal="find the price", session=Session(), workdir=tmp_path, config=Config())
    assert verify.JEV_NO == 0.2 and verify.QUESTION_CHARS == 6000
    big = "y" * 20000
    text = verify.facts(ctx.goal, big, big, ctx)
    assert len(text) + len(verify.QUESTION) < 6000
    ctx.config = cfg_with(verify__question_chars=2000)
    small = verify.facts(ctx.goal, big, big, ctx)
    assert len(small) + len(verify.QUESTION) < 2000 < len(text) + len(verify.QUESTION)
    current_before = limits.current()
    limits.set_current(cfg_with(verify__jev_no=0.5))
    try:
        assert verify.decide(0.4, None)[0] is False and verify.JEV_NO == 0.5
    finally:
        limits.set_current(current_before)
    assert verify.decide(0.4, None)[0] is True


# ---------------------------------------------------------------- agent/ (the device layer)

def test_agent_files_and_webtools(current):
    from agent import webtools
    page = "<title>t</title><body>" + "".join(f'<a href="https://x.test/{n}">l{n}</a>' for n in range(60)) + \
           "<p>" + "w " * 3000 + "</p></body>"
    current()
    title, text, links = webtools.read(page, "https://x.test")
    assert len(links) == 40 and len(text) == 3000
    current(web__max_links=5, web__read_chars=20)
    title, text, links = webtools.read(page, "https://x.test")
    assert len(links) == 5 and len(text) == 20
    current(web__max_links=0, web__read_chars=0)
    title, text, links = webtools.read(page, "https://x.test")
    assert len(links) == 60 and len(text) > 3000


def test_agent_presence(monkeypatch, current):
    from agent import presence
    monkeypatch.setattr(presence, "idle_seconds", lambda: 1.0)
    monkeypatch.setattr(presence, "_last_sent", presence.time.monotonic() - 100)
    current()
    assert presence.hands() is True                       # 1.0 s idle < 1.5 s
    current(apps__handover_quiet=0.5)
    assert presence.hands() is False


def test_agent_window_caps(current):
    from agent.native import window
    controls = [{"id": n, "region": "r", "kind": "click", "role": "button", "label": f"b{n}"} for n in range(30)]
    assert window.outline(controls, cap=400) is controls
    current(apps__max_controls=10)
    assert len(window.outline(controls)) <= 10
    current(apps__max_controls=0)
    assert window.outline(controls) is controls           # off: no cap
    current(apps__terminal_lines=2)

    class Term:
        pass
    assert window.SNAPSHOTS_KEPT == 3 and window.TERMINAL_LINES == 2
    current(apps__snapshots_kept=5)
    assert window.SNAPSHOTS_KEPT == 5


def test_agent_sight_marks_and_msaa(current):
    from agent.native import msaa, sight
    ocr = [(f"w{n}", (n * 30, 0, n * 30 + 20, 10)) for n in range(100)]
    assert len(sight.candidates(ocr=ocr)) == 60
    current(sight__max_marks=7)
    assert len(sight.candidates(ocr=ocr)) == 7
    assert msaa._limit("apps.msaa_cap") == 400
    current(apps__msaa_cap=9, apps__msaa_depth=3, apps__msaa_wait=0.5)
    assert (msaa._limit("apps.msaa_cap"), msaa._limit("apps.msaa_depth"), msaa._limit("apps.msaa_wait")) == (9, 3, 0.5)


def test_agent_page_hidden_bulk_surface_wgc_read_the_catalogue(current):
    from agent import surface
    from agent.native import bulk, wgc
    from agent.web import hidden, page
    current(browser__frame_timeout=9, browser__pointer_cap=0.7, browser__stale_seconds=5, apps__bulk_wait=8.0,
            apps__other_window_grace=4.0, sight__first_frame=2.5)
    for mod, key, want in ((page, "browser.frame_timeout", 9), (page, "browser.pointer_cap", 0.7),
                           (hidden, "browser.stale_seconds", 5), (bulk, "apps.bulk_wait", 8.0),
                           (surface, "apps.other_window_grace", 4.0), (wgc, "sight.first_frame", 2.5)):
        assert mod._limit(key) == want, (mod.__name__, key)

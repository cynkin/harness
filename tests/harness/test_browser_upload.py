"""browser_upload and the file inputs a page read shows (harness.md, "Files given to a page"), against
pages of this test's own in a headless Chrome, as test_browser_tools does."""
import threading
from pathlib import Path

import pytest

from agent.web.page import Page
from cuse.config import Config
from cuse.summary import summarize
from cuse.tools import browser as tools
from cuse.tools import browser_render as render
from cuse.tools.registry import get
from cuse.types import Context

import web_chrome

needs_chrome = pytest.mark.skipif(web_chrome.find() is None, reason="Chrome is not installed")

FORM = """<title>Apply</title><h1>Apply</h1>
<p><label>Your CV (PDF) <input type=file id=cv accept=".pdf" required></label></p>
<p><label>Photos <input type=file id=photos multiple></label></p>
<p><label>Name <input id=name></label></p><button id=send>Send</button>
<script>
for (const i of document.querySelectorAll('input[type=file]')) i.onchange = async () => {
  document.title = i.id + ': ' + (await Promise.all([...i.files].map(async f => f.name + '=' + await f.text()))).join(', '); };
send.onclick = () => { document.title = 'sent'; };
</script>"""
STYLED = """<title>Send</title><h1>Send a file</h1>
<div><input type=file id=f style="display:none"><button onclick="f.click()">Choose a file</button></div>
<p><button onclick="document.title='other'">Something else</button></p>"""


@pytest.fixture(scope="module")
def chrome():
    with web_chrome.headless() as cdp:
        yield cdp


@pytest.fixture
def at(chrome, tmp_path):
    """at(html) -> a Context whose browser shows that page, read, with cv.pdf and two pictures to give."""
    pages, work = [], tmp_path / "work"
    work.mkdir()
    for name in ("cv.pdf", "a.png", "b.png"):
        (work / name).write_text(f"<{name}>", encoding="utf-8")

    def open_(html, name="page.html"):
        (tmp_path / name).write_text("<!doctype html><meta charset=utf-8>" + html, encoding="utf-8")
        page = Page(chrome, (tmp_path / name).as_uri(), visible=False)
        pages.append(page)
        ctx = Context(goal="", session=None, workdir=work, config=Config(), cancel=threading.Event())
        ctx.state["browser"] = page
        get("browser_read").run({"mode": "both"}, ctx)
        return ctx
    yield open_
    for p in pages:
        p.close()


def call(ctx, name, **args):
    return get(name).run(args, ctx)


def file_id(ctx, n=0):
    return ctx.state["browser_seen"]["uploads"][n]["id"]


def button(ctx, label):
    return next(c["id"] for c in ctx.state["browser_seen"]["controls"] if c["label"] == label)


def title(ctx):
    return ctx.state["browser"].run("title")


def held(ctx, element):
    return ctx.state["browser"].evaluate(f"[...document.getElementById('{element}').files].map(f => f.name)")


# ---------------------------------------------------------------- the read

@needs_chrome
def test_a_read_shows_each_file_input_with_what_it_takes_and_holds(at):
    ctx = at(FORM)
    text = call(ctx, "browser_read", mode="controls").text
    cv, photos = file_id(ctx, 0), file_id(ctx, 1)
    assert f'FILE INPUT [{cv}] "Your CV (PDF)" (one file; accepts ".pdf"; required; empty)' in text
    assert f'FILE INPUT [{photos}] "Photos" (several files; empty)' in text
    assert "browser_upload" in text
    call(ctx, "browser_upload", id=cv, paths=["cv.pdf"])
    assert 'holds "cv.pdf"' in call(ctx, "browser_read", mode="both").text


@needs_chrome
def test_an_input_hidden_behind_a_button_is_shown_with_the_buttons_words(at):
    ctx = at(STYLED)
    text = call(ctx, "browser_read", mode="controls").text
    assert f"FILE INPUT [{file_id(ctx)}]" in text and 'by "Choose a file"' in text


def test_a_read_without_file_inputs_is_as_before_and_costs_no_call():
    state = {"url": "https://a.test/", "title": "A", "text": "hello", "controls":
             [{"id": 1, "kind": "click", "role": "button", "label": "Save", "where": "in view"}]}
    assert render.compact({**state, "uploads": []}) == render.compact(state)

    class Plain:
        def observe(self):
            return {**state, "uploads": []}

        def evaluate(self, *_):
            raise AssertionError("asked the page again")
    assert tools._observe(Plain())["uploads"] == []


@needs_chrome
def test_an_input_that_appears_after_a_click_is_among_what_is_new(at):
    ctx = at("""<button onclick="document.body.insertAdjacentHTML('beforeend',
        '<label>Letter <input type=file></label>')">Add a letter</button>""")
    r = call(ctx, "browser_click", id=button(ctx, "Add a letter"))
    assert "FILE INPUT [" in r.text and '"Letter"' in r.text


# ---------------------------------------------------------------- attaching

@needs_chrome
def test_the_page_gets_the_file_itself(at):
    ctx = at(FORM)
    r = call(ctx, "browser_upload", id=file_id(ctx), paths=["cv.pdf"])
    assert r.ok and r.changed and 'holds "cv.pdf" now' in r.text and "nothing on the page" not in r.text
    assert title(ctx) == "cv: cv.pdf=<cv.pdf>"
    r = call(ctx, "browser_upload", id=file_id(ctx, 1), paths=["a.png", "b.png"])
    assert r.ok and held(ctx, "photos") == ["a.png", "b.png"]


@needs_chrome
def test_an_input_in_a_frame_of_the_same_site_works(at):
    ctx = at("""<iframe srcdoc="<label>Scan <input type=file id=s></label>"></iframe>""")
    r = call(ctx, "browser_upload", id=file_id(ctx), paths=["cv.pdf"])
    assert r.ok, r.text
    assert ctx.state["browser"].evaluate(
        "document.querySelector('iframe').contentDocument.getElementById('s').files[0].name") == "cv.pdf"


@needs_chrome
def test_a_page_that_takes_the_file_and_empties_the_input_is_said_plainly(at):
    ctx = at("""<label>Doc <input type=file onchange="document.getElementById('got').textContent =
        'Received ' + this.files[0].name; this.value = ''"></label><p id=got></p>""")
    r = call(ctx, "browser_upload", id=file_id(ctx), paths=["cv.pdf"])
    assert r.ok and "empty again" in r.text and "Received cv.pdf" in r.text


@needs_chrome
def test_another_type_than_the_input_asks_for_is_pointed_out(at):
    ctx = at(FORM)
    r = call(ctx, "browser_upload", id=file_id(ctx), paths=["a.png"])
    assert r.ok and 'asks for ".pdf"' in r.text


# ---------------------------------------------------------------- refusals: nothing attached

@needs_chrome
def test_what_cannot_be_attached_is_refused_with_nothing_attached(at):
    ctx = at(FORM)
    cv, photos = file_id(ctx), file_id(ctx, 1)
    (Path(ctx.workdir) / "folder").mkdir()
    for args, words in (({"id": photos, "paths": ["a.png", "nope.png"]}, "nope.png"),
                        ({"id": photos, "paths": ["a.png", "folder"]}, "is a folder"),
                        ({"id": cv, "paths": ["a.png", "b.png"]}, "takes one file"),
                        ({"id": cv, "paths": []}, "at least one"),
                        ({"id": button(ctx, "Send"), "paths": ["cv.pdf"]}, "not a file input"),
                        ({"id": 9999, "paths": ["cv.pdf"]}, "not a file input")):
        r = call(ctx, "browser_upload", **args)
        assert not r.ok and words in r.text and "othing was attached" in r.text, (args, r.text)
    assert held(ctx, "cv") == [] and held(ctx, "photos") == []


@needs_chrome
def test_another_page_with_the_same_id_never_gets_the_file(at, tmp_path):
    ctx = at(FORM)
    cv = file_id(ctx)
    (tmp_path / "next.html").write_text("<title>Next</title><label>Something else <input type=file id=cv></label>",
                                        encoding="utf-8")
    page = ctx.state["browser"]
    page.navigate((tmp_path / "next.html").as_uri())
    page.observe()                                      # its ids start again from 1
    page.evaluate(f"window.__cuse.nodes.set({cv}, document.getElementById('cv')) && 1")
    r = call(ctx, "browser_upload", id=cv, paths=["cv.pdf"])
    assert not r.ok and "browser_read" in r.text
    assert held(ctx, "cv") == []


def without_a_browser(tmp_path, page, uploads):
    (tmp_path / "cv.pdf").write_text("x", encoding="utf-8")
    ctx = Context(goal="", session=None, workdir=tmp_path, config=Config(), cancel=threading.Event())
    ctx.state.update(browser=page, browser_seen={"url": "https://a.test/", "title": "A", "text": "", "controls": [],
                                                 "uploads": uploads})
    return ctx


def test_an_input_in_a_frame_from_another_site_is_shown_and_refused(tmp_path):
    state = {"url": "https://a.test/", "title": "A", "text": "", "controls": [], "uploads": []}
    Page._add_frames(state, [("F1", {"controls": [], "text": "", "uploads": [
        {"id": 5, "label": "ID scan", "multiple": False, "accept": ""}]})], {})
    text = render.compact(state)
    assert "ID scan" in text and "another site" in text and "[5]" not in text

    class NoCalls:
        def dialog(self):
            return None
    r = get("browser_upload").run({"id": 5, "paths": ["cv.pdf"]}, without_a_browser(tmp_path, NoCalls(), state["uploads"]))
    assert not r.ok and "another site" in r.text


def test_the_extension_and_control_say_why_they_cannot(tmp_path):
    from agent.web.control_page import ControlPage
    from agent.web.tab import Tab
    row = [{"id": 5, "label": "CV", "multiple": False, "accept": ""}]
    r = get("browser_upload").run({"id": 5, "paths": ["cv.pdf"]},
                                  without_a_browser(tmp_path, tools.ExtensionPage(Tab.__new__(Tab)), row))
    assert not r.ok and "chrome://inspect" in r.text and "othing was attached" in r.text
    ok, detail = ControlPage.__new__(ControlPage).upload(5, ["x"])
    assert not ok and "drives" in detail["why"]


@needs_chrome
def test_only_the_files_the_gate_judged_are_attached(at):
    ctx = at(FORM)
    ctx.state["browser_files"] = {str(["cv.pdf"]): [str(Path(ctx.workdir) / "a.png")]}
    r = call(ctx, "browser_upload", id=file_id(ctx), paths=["cv.pdf"])
    assert not r.ok and "changed" in r.text and held(ctx, "cv") == []


# ---------------------------------------------------------------- clicking instead

@needs_chrome
def test_a_click_on_the_input_or_its_button_names_the_tool(at):
    ctx = at(FORM)
    r = call(ctx, "browser_click", id=file_id(ctx))
    assert not r.ok and f"browser_upload({file_id(ctx)}" in r.text
    ctx = at(STYLED)
    r = call(ctx, "browser_click", id=button(ctx, "Choose a file"))
    assert f"browser_upload({file_id(ctx)}" in r.text and "Try another control" not in r.text
    r = call(ctx, "browser_click", id=button(ctx, "Something else"))
    assert "browser_upload" not in r.text and title(ctx) == "other"


@needs_chrome
def test_a_click_at_the_place_of_the_input_names_the_tool(at):
    ctx = at(FORM)
    x, y = ctx.state["browser"].evaluate(
        "(r => [r.x + 20, r.y + r.height / 2])(document.getElementById('cv').getBoundingClientRect())")
    r = call(ctx, "browser_point", target=f"{x},{y}")
    assert f"browser_upload({file_id(ctx)}" in r.text


@needs_chrome
def test_a_later_click_by_the_person_opens_the_dialog_as_ever(at):
    ctx = at(STYLED)
    call(ctx, "browser_click", id=button(ctx, "Choose a file"))
    assert ctx.state["browser"].evaluate(
        "(e => e.dispatchEvent(new MouseEvent('click', {cancelable: true})))(document.getElementById('f'))") is True


def test_the_step_is_said_in_plain_words():
    assert summarize("browser_upload", {"id": 5, "paths": ["C:\\x\\cv.pdf"]}, "").text == "Attached cv.pdf to the page"
    assert summarize("browser_upload", {"id": 5, "paths": ["a.png", "b.png"]}, "").text == "Attached 2 files to the page"


def test_a_path_form_that_hides_a_network_path_is_refused_by_its_text(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from cuse.tools import files
    monkeypatch.setattr(files, "resolve", lambda *a: pytest.fail("looked at"))
    monkeypatch.setattr(tools, "_page", lambda ctx: SimpleNamespace(dialog=lambda: None))
    ctx = SimpleNamespace(workdir=tmp_path, state={"browser_seen": {"uploads": [{"id": 5, "label": "CV"}]}})
    for path in (r"\\?\UNC\nosuch.invalid\C$\cv.pdf", "//./UNC/nosuch.invalid/C$/cv.pdf", r"\??\UNC\nosuch.invalid\C$\cv.pdf"):
        assert len(tools.upload_facts({"id": 5, "paths": [path]}, ctx)["uploads"]) == 1
        r = tools.browser_upload({"id": 5, "paths": [path]}, ctx)
        assert not r.ok and "plain path" in r.text and "Nothing was attached" in r.text

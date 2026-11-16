"""The person's own browser (`everyday`, gaps item 3): a run works in tabs it opened and closes only
those. Against a headless Chrome (a seeded throwaway profile) holding two "person" tabs, plus one the
person opens while the run works."""
import functools
import http.server
import threading
import time

import pytest

import web_chrome
from agent.web.page import Page

pytestmark = pytest.mark.skipif(web_chrome.find() is None, reason="Chrome is not installed")


PAGES = {
    "run.html": "<title>run page</title><a id=a href='child.html' target=_blank>open</a>"
                "<a id=b href='quiet.html' target=_blank rel=noopener>open quietly</a>",
    "child.html": "<title>run child</title>", "quiet.html": "<title>run child noopener</title>",
    "mail.html": "<title>person mail</title>", "bank.html": "<title>person bank</title>",
    "later.html": "<title>person later</title>",
}


@pytest.fixture
def site(tmp_path):
    for name, body in PAGES.items():
        (tmp_path / name).write_text(body, encoding="utf-8")
    handler = functools.partial(Quiet, directory=str(tmp_path))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}/"
    httpd.shutdown()
    httpd.server_close()


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def pages(cdp) -> dict:
    return {t["targetId"]: t["url"] for t in cdp.call("Target.getTargets")["targetInfos"] if t["type"] == "page"}


def wait_for(cdp, target, url, seconds=5.0):
    deadline = time.time() + seconds
    while time.time() < deadline and pages(cdp).get(target) != url:
        time.sleep(0.1)


def click(page: Page, selector: str) -> None:
    page.call("Runtime.evaluate", expression=f"document.querySelector('{selector}').click()",
              userGesture=True)
    time.sleep(0.6)


def test_a_run_in_the_persons_browser_leaves_their_tabs(site):
    RUN_PAGE, MAIL, BANK, LATER = (site + n for n in ("run.html", "mail.html", "bank.html", "later.html"))
    with web_chrome.headless() as cdp:
        mail = cdp.call("Target.createTarget", url=MAIL)["targetId"]
        bank = cdp.call("Target.createTarget", url=BANK)["targetId"]
        wait_for(cdp, mail, MAIL)
        wait_for(cdp, bank, BANK)
        page = Page(cdp, RUN_PAGE, visible=False, shared=True)
        assert {t["id"] for t in page.open_tabs()} == {page.target}       # the person's tabs are not listed

        later = cdp.call("Target.createTarget", url=LATER)["targetId"]  # the person opens a tab mid-run
        wait_for(cdp, later, LATER)
        assert not page.follow_new_tab()                                 # not followed: not the run's
        click(page, "#a")                                                # the run's page opens one
        assert page.follow_new_tab() and page.target not in (mail, bank, later)
        child = page.target
        assert child in page.opened and later not in page.opened
        page.switch_tab(page.worked[0])
        click(page, "#b")                                                # and one with noopener
        page.follow_new_tab()
        assert later not in page.opened and mail not in page.opened and bank not in page.opened

        # closing a tab: only the run's own; the person's are never reachable by switch or close
        assert not page.switch_tab(mail)
        page.close()                                                     # the end of the run
        time.sleep(0.5)
        left = pages(cdp)
        assert left.get(mail) == MAIL and left.get(bank) == BANK and left.get(later) == LATER
        assert child not in left and not (set(page.opened) & set(left))
        assert not [u for u in left.values() if "child" in u or "quiet" in u]   # none of the run's left

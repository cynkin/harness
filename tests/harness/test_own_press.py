"""The person's own press for policy, trust and devices, and a key prompt that was answered (open issue 71)."""
import http.server
import json
import os
import threading
import time
from pathlib import Path

import pytest
import web_chrome

from cuse import keys_install
from cuse.app import answer_guard


class Own:
    @staticmethod
    def busy():
        return False

    @staticmethod
    def is_own(hwnd, panel=True):
        return hwnd == 7


@pytest.mark.parametrize("method,path", [
    ("PUT", "/api/policy"), ("PUT", "/api/policy/free"), ("POST", "/api/trust"), ("POST", "/api/trust/remove"), ("PUT", "/api/devices/remote"),
    ("PUT", "/api/devices/app"), ("POST", "/api/devices/pair"), ("POST", "/api/devices/app/pair"), ("POST", "/api/devices/pairing/x/confirm"),
    ("PUT", "/api/devices/x"), ("DELETE", "/api/devices/x"), ("PUT", "/api/devices/x/password"), ("POST", "/api/requests/x")])
def test_these_need_the_persons_own_press(method, path):
    assert answer_guard.needs_press(method, path, {})
    guard = answer_guard.AnswerGuard(own=Own, last_input=lambda: None)
    guard.watching = True
    assert guard.refuse_request(method, path, {}, "")                           # a program's Invoke: no press
    guard.record(True, 7, "mouse")
    assert guard.refuse_request(method, path, {}, "mouse:10")                   # a program's click
    guard.record(False, 7, "mouse")
    assert guard.refuse_request(method, path, {}, "mouse:10") == ""             # the person's
    assert guard.refuse_request(method, path, {}, "mouse:10")                   # one press, one change


@pytest.mark.parametrize("method,path", [("GET", "/api/policy"), ("GET", "/api/devices"), ("PUT", "/api/settings"), ("POST", "/api/workspaces")])
def test_the_rest_is_taken_as_before(method, path):
    assert not answer_guard.needs_press(method, path, {})


class Child:
    def close(self):
        pass


@pytest.mark.skipif(os.name != "nt", reason="the Windows prompt")
@pytest.mark.parametrize("child,code,only_open,held", [
    (None, None, True, False), (Child(), 0, True, False), (Child(), 5, True, False), (Child(), None, True, True),      # None: still open
    (None, None, False, True), (Child(), 0, False, True)])                                                             # YOLO keeps its pace
def test_an_answered_prompt_does_not_hold_the_next_one_back(tmp_path, child, code, only_open, held):
    def ask():
        return keys_install.windows_prompt(policy=lambda: {}, launch=lambda exe, args: child, elevated=lambda: False, wait=lambda c: code,
                                           home=tmp_path, now=lambda: 1000.0, asked="secret-asked", every=60, only_open=only_open)
    ask()
    assert ("Windows asked less than" in ask()) is held


@pytest.mark.skipif(os.name != "nt", reason="the Windows prompt")
def test_a_finished_prompt_leaves_the_pace_of_one_still_open(tmp_path):
    def ask(at, wait):
        return keys_install.windows_prompt(policy=lambda: {}, launch=lambda exe, args: Child(), elevated=lambda: False, wait=wait, home=tmp_path,
                                           now=lambda: at, asked="secret-asked", every=60, only_open=True)

    def second_opens(child):
        ask(1070.0, lambda c: None)             # the first is open for over a minute; the second stays open
        return 5
    ask(1000.0, second_opens)
    assert "Windows asked less than" in ask(1080.0, lambda c: 0)


UI = Path(answer_guard.__file__).parent / "ui"


def _page() -> str:
    """The real handlers of the settings and task pages, with stand-ins for what they are drawn in."""
    settings, task = ((UI / "views" / n).read_text(encoding="utf-8") for n in ("settings.js", "task.js"))

    def cut(source, start):
        at = source.index(start)
        return source[at:source.index("\n}\n", at) + 3]
    return """<!doctype html><meta charset=utf-8><body style="padding:40px"><script type=module>
import {h, clear, button} from './dom.js'; import {segmented} from './ui/segmented.js';
import {get, put, post, del, enc} from './api.js'; import {confirmByHand} from './ui/gesture.js';
const icon = () => null, toast = () => {}, fail = () => {}, field = (l, c, x) => h('div', null, l, c, x), LEVEL_HINT = '', FULL_HINT = '';
const APP_LEVEL_WORDS = [['watch', 'Watch'], ['full', 'Full']], section = (t, ...c) => h('section', null, ...c), skeleton = () => h('p');
const locks = () => ({}), orgNote = () => null, errorBox = () => h('p'), el = {page: h('div')}, render = () => {};
const TRUST_DONE = new Set(), renderAttention = () => {}, device = h('div');
document.body.append(el.page, device);
""" + settings[settings.index("const DEFENCE_TEXT"):settings.index("function ruleList")] + cut(settings, "function deviceRow") + cut(task, "function trustCard") + """
const draw = async () => clear(device, deviceRow(await get('/api/devices/d1'), ['purchase'], draw));
await draw(); await freeMode();
el.page.append(trustCard('s', {}, {folder: 'C:/x', kind: 'project-hooks', digest: 'd', status: 'new', commands: ['a'], content: 'c'}));
window.ready = 1;
</script>"""


@pytest.mark.skipif(web_chrome.find() is None, reason="Chrome is not installed")
def test_after_a_refused_press_the_page_shows_what_holds_and_the_next_press_sends_the_same():
    writes = []

    class Server(http.server.SimpleHTTPRequestHandler):
        extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map, ".js": "text/javascript"}

        def __init__(self, *a, **k):
            super().__init__(*a, directory=str(UI), **k)

        def log_message(self, *a):
            pass

        def say(self, code, body, kind="application/json"):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/t.html":
                return self.say(200, _page().encode(), "text/html")
            if self.path == "/api/policy":
                return self.say(200, json.dumps({"free": {"on": True, "by": "x", "defences": {"injection_guard": True}}}).encode())
            if self.path == "/api/devices/d1":
                return self.say(200, json.dumps({"id": "d1", "name": "P", "level": "full", "kinds": {"purchase": True}, "password": {"set": False}}).encode())
            super().do_GET()

        def do_PUT(self):
            writes.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            self.say(409, b'{"error": "Press once more."}')
        do_POST = do_PUT

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with web_chrome.headless() as chrome:
            target = chrome.call("Target.createTarget", url=f"http://127.0.0.1:{server.server_port}/t.html")["targetId"]
            session = chrome.call("Target.attachToTarget", targetId=target, flatten=True)["sessionId"]

            def js(code):
                return chrome.call("Runtime.evaluate", session=session, expression=code, returnByValue=True)["result"].get("value")

            def until(true):
                end = time.monotonic() + 10
                while not true():
                    assert time.monotonic() < end, writes
                    time.sleep(0.05)

            def press(find):
                sent = len(writes)
                x, y = json.loads(js(f"(() => {{const e = {find}; e.scrollIntoView({{block: 'center'}}); const r = e.getBoundingClientRect();"
                                     "return JSON.stringify([r.x + r.width / 2, r.y + r.height / 2])})()"))
                for dx in (3, 0):
                    chrome.call("Input.dispatchMouseEvent", session=session, type="mouseMoved", x=x - dx, y=y)
                    time.sleep(0.7)                     # gesture.js: the pointer has to rest on the control
                for kind in ("mousePressed", "mouseReleased"):
                    chrome.call("Input.dispatchMouseEvent", session=session, type=kind, x=x, y=y, button="left", clickCount=1)
                until(lambda: len(writes) > sent)
                time.sleep(0.3)                         # the answer, and what the page draws after it
                return writes[-1]
            until(lambda: js("window.ready"))
            for find, holds in [("document.querySelector('[data-v=watch]')", "document.querySelector('[data-v=full]').getAttribute('aria-checked') === 'true'"),
                                ("document.querySelector('.check input')", "document.querySelector('.check input').checked"),
                                ("document.querySelector('[aria-label=\"Free mode\"]')", "document.querySelector('[aria-label=\"Free mode\"]').checked"),
                                ("document.querySelector('.trust button')", "!document.querySelector('.trust button').disabled")]:
                first = press(find)
                assert js(holds) is True, find
                assert press(find) == first
    finally:
        server.shutdown()
        server.server_close()


# ---- an answer from the keyboard, confirmed by Windows (app-v4.md, Safety; the owner, 25 Dec 2026)

class Asked:
    """The app with one open request, and a Windows prompt that says `says` ("" is a yes)."""

    def __init__(self, body, says=""):
        from types import SimpleNamespace
        self.prompts, self.says, self.now = [], says, [100.0]
        self.app = SimpleNamespace(runs=SimpleNamespace(requests=SimpleNamespace(body=lambda rid: body if rid == "r1" else None)))
        self.guard = answer_guard.AnswerGuard(own=Own, last_input=lambda: None, clock=lambda: self.now[0])

    def prompt(self, message, action, asked):
        self.prompts.append(message)
        return (not self.says, self.says)

    def send(self, answer, press="uac:5", path="/api/requests/r1"):
        return self.guard.refuse_request("POST", path, answer, press, self.app, prompt=self.prompt)


SHELL = {"id": "r1", "kind": "approval", "what": "shell run: Remove-Item old"}


@pytest.mark.parametrize("answer, words", [("once", "Allow once"), ("session", "Allow for this run"), ("always", "Always allow")])
def test_a_keyboard_yes_counts_once_windows_confirmed_it(answer, words):
    a = Asked(SHELL)                                        # the hooks need not watch: Windows vouches
    assert a.send({"answer": answer, "what": "something harmless"}) == ""
    assert len(a.prompts) == 1 and words in a.prompts[0] and "Remove-Item old" in a.prompts[0] and "harmless" not in a.prompts[0]


def test_a_cancelled_prompt_allows_nothing_and_holds_the_next_back():
    a = Asked(SHELL, says="the Windows prompt was cancelled")
    assert "cancelled" in a.send({"answer": "once"})
    a.says = ""
    assert a.send({"answer": "once"}) and len(a.prompts) == 1       # a program cannot wear the person down
    a.now[0] += answer_guard.DECLINED_FOR + 1
    assert a.send({"answer": "once"}) == "" and len(a.prompts) == 2


def test_a_keyboard_no_needs_no_prompt():
    a = Asked(SHELL)
    assert a.send({"answer": "no"}) == "" and a.prompts == []
    assert a.send({"answer": "no", "text": "yes, do it"}) == "" and len(a.prompts) == 1      # a text is an answer, not a no


def test_the_answer_to_a_question_is_shown_in_the_prompt():
    a = Asked({"id": "r1", "kind": "question", "question": "Which account?"})
    assert a.send({"text": "the work one"}) == ""
    assert "the work one" in a.prompts[0] and "Which account?" in a.prompts[0]


def test_only_an_answer_to_an_open_request_goes_this_way():
    a = Asked(SHELL)
    assert a.send({"answer": "once"}, path="/api/requests/gone") and a.prompts == []
    for method, path in (("PUT", "/api/policy"), ("POST", "/api/trust"), ("DELETE", "/api/devices/x")):
        assert a.guard.refuse_request(method, path, {}, "uac:5", a.app, prompt=a.prompt) and a.prompts == []


def test_nothing_is_asked_while_the_agent_uses_the_keyboard():
    a = Asked(SHELL)
    a.guard.own = type("Busy", (Own,), {"busy": staticmethod(lambda: True)})
    assert a.send({"answer": "once"}) == answer_guard.AGENT_BUSY and a.prompts == []


def test_a_prompt_that_fails_is_a_no():
    a = Asked(SHELL)

    def broken(*x):
        raise OSError("gone")
    a.prompt = broken
    assert a.send({"answer": "once"})


GESTURE = """
import { makeGesture } from './gesture.mjs';
const on = {}; const target = { addEventListener: (k, f) => { (on[k] ||= []).push(f); }, document: { querySelectorAll: () => [] } };
let t = 1000; const g = makeGesture(target, () => t, () => [0, 0, 100, 100]);
const button = { closest: () => null, tagName: 'BUTTON' };
const click = (over) => ({ type: 'click', isTrusted: true, detail: 0, target: button, currentTarget: button, ...over });
const out = {};
globalThis.CUSE_TRANSPORT = {}; out.phone = g.byWindows(click({})); delete globalThis.CUSE_TRANSPORT;
for (const [name, ev] of Object.entries({ keyboard: click({}), mouse: click({ detail: 1 }), script: click({ isTrusted: false }) })) {
  t += 5000;
  for (const f of on.click) f(ev);
  out[name] = [g.byWindows(ev), g.pressHeader()];
}
console.log(JSON.stringify(out));
"""


def test_the_page_asks_windows_only_for_a_press_from_the_keyboard(tmp_path):
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("node")
    ui = Path(answer_guard.__file__).parent / "ui" / "ui" / "gesture.js"
    (tmp_path / "gesture.mjs").write_text(ui.read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "t.mjs").write_text(GESTURE, encoding="utf-8")
    r = subprocess.run(["node", "t.mjs"], cwd=tmp_path, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == {"phone": False, "keyboard": [True, "uac:0"], "mouse": [False, ""], "script": [False, ""]}

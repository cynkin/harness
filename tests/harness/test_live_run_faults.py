"""Faults a real run in the app showed (25 Dec 2026): a stop told as an error, a sidebar that stayed on
"Working", a cut-off run told as stopped by the person, bash_run by its tool name, figures that stood still.
Scripted models and node only: no window, no network."""
import base64
import json
import re
import threading

import pytest

from cuse import llm, loop, summary
from cuse.interrupt import Interrupt
from cuse.keybroker import Answer
from cuse.session import Session
from tests.harness.test_app_runs import Harness, blocking, only_core_and_test_tools, wait_for  # noqa: F401 (a fixture)
from tests.harness.test_loop import PLAN, done, reply
from tests.harness.test_streaming import HTTP, Resp, delta, model, sse
from tests.harness.ui_node import NODE, UI, run as node

LOOKS = ["", "classic/"]
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


# ---- 1. a stop during the model's reply is a stop ------------------------------------------------

class StopMidReply(Resp):
    """A streamed reply during which the person presses Stop."""
    stop = None

    def iter_lines(self):
        for i, line in enumerate(super().iter_lines()):
            if i == 1:
                self.stop()
            yield line


class Pipe:
    """The key service's end of a streamed answer: frames of the body."""

    def __init__(self, lines):
        self.frames = [{"chunk_b64": base64.b64encode((x + "\n\n").encode()).decode()} for x in lines] + [{"end": True}]


def by_key_service(monkeypatch, lines, stop):
    from cuse import keybroker
    pipe = Pipe(lines)

    def read_frame(p, _limit):
        if len(p.frames) == len(lines) - 1:
            stop()
        return p.frames.pop(0)
    monkeypatch.setattr(keybroker, "read_frame", read_frame)
    return Answer(pipe, {"status": 200}, True)


@pytest.mark.parametrize("path", ["direct", "key service"])
def test_a_stop_during_the_reply_ends_the_run_as_stopped(tmp_path, monkeypatch, path):
    h = Harness(tmp_path)
    lines = sse(*[delta(content=f"word {i} ") for i in range(6)])

    def stop():
        next(iter(h.runs.live.values())).cancel.set()
    if path == "direct":
        answer = StopMidReply(lines)
        answer.stop = stop
    else:
        answer = by_key_service(monkeypatch, lines, stop)
    chain = llm.Chain([model(monkeypatch, HTTP(answer))])
    real = h.inject
    h.inject = h.runs.inject = lambda: {**real(), "driver": chain}
    sid = h.runs.start("write a story")
    assert h.finished(sid) == "stopped"
    end = [e for e in h.runs.events(sid) if e["type"] == "end"]
    assert [e["status"] for e in end] == ["stopped"] and not end[0].get("error")


def test_only_a_pressed_stop_turns_an_error_into_a_stop():
    cancel = threading.Event()

    def broken():
        raise llm.ProviderError("all providers failed")
    with pytest.raises(llm.ProviderError):
        loop._wait(broken, cancel, threading.Event(), Interrupt(), 0)

    def stopped():
        cancel.set()
        broken()
    assert loop._wait(stopped, cancel, threading.Event(), Interrupt(), 0) is None


# ---- 2. the sidebar follows the run's last status ------------------------------------------------

def imports(source):
    """{module: names} of a script's static imports."""
    return {m[2]: [n.split(" as ")[0].strip() for n in m[1].split(",") if n.strip()]
            for m in re.finditer(r"import \{([^}]*)\} from '([^']+)'", source)}


def stubs(own):
    """Stand-ins for what the scripts `own` import and is not among them: a name calls globalThis.S[name], if there."""
    from posixpath import dirname, join, normpath
    names = {}
    for at in own:
        for mod, wanted in imports((UI / at).read_text(encoding="utf-8")).items():
            names.setdefault(normpath(join(dirname(at), mod)), set()).update(wanted)
    return {path: "".join(f"export const {n} = (...a) => globalThis.S?.{n}?.(...a);\n" for n in sorted(wanted))
            for path, wanted in names.items() if path not in own}


STORE = """
export const state = { sessions: [], query: '', runs: {}, processes: [], approvals: [], questions: [], info: {} };
export const run = (id) => state.runs[id] ||= { events: [], status: '' };
export const set = (o) => Object.assign(state, o);
export const on = () => {}, touch = () => {}, save = () => {}, load = () => null, currentSession = () => null, promptGlyph = () => '$';
export const memo = new Map(), base = '';
"""


@needs_node
def test_a_read_asked_for_during_another_is_read_again(tmp_path):
    source = (UI / "app.js").read_text(encoding="utf-8")
    body = source[source.index("let refreshing = null"):]
    body = body[:body.index("\n}\n") + 3]
    out = node(tmp_path, [], {"list.js": body.replace("export function", "globalThis.refreshSessions = function", 1)}, r"""
const answers = []; let gets = 0;
globalThis.state = { query: '' }; globalThis.enc = String;
globalThis.set = (o) => Object.assign(state, o);
globalThis.get = () => { gets += 1; return new Promise((r) => answers.push((status) => r([{ id: 'a', status }]))); };
await import('./list.js');
const first = refreshSessions();
refreshSessions(); refreshSessions();        // the run's last status came meanwhile
answers[0]('running'); await tick();
answers[1]?.('done'); await first; await tick();
const after = { gets, status: state.sessions[0].status };
const next = refreshSessions(); answers[gets - 1]('done'); await next;
console.log(JSON.stringify([after, gets]));""")
    assert out == [{"gets": 2, "status": "done"}, 3]


# ---- 3. a run that broke off was not stopped by the person ---------------------------------------

def test_a_log_without_an_end_is_cut_off_and_a_stop_is_not(tmp_path):
    gate = threading.Event()
    h = Harness(tmp_path, [reply(PLAN), blocking(gate)])
    root = tmp_path / "runs" / "sessions"
    s = Session.new("long job", root=root, workdir=tmp_path)
    s.append("user", content="long job")
    assert h.runs.summary(s.id)["status"] == "stopped"          # the status stays what others read
    assert h.runs.summary(s.id)["cut_off"] and h.runs.status_message(s.id)["cut_off"]
    s.append("end", status="stopped")
    assert "cut_off" not in h.runs.summary(s.id) and "cut_off" not in h.runs.status_message(s.id)
    s.append("user", content="go on")                           # a later turn that broke off
    assert h.runs.summary(s.id)["cut_off"]
    sid = h.runs.start("stop me")
    wait_for(lambda: len(h.drivers[0].seen) == 2)
    assert "cut_off" not in h.runs.summary(sid)                 # it runs
    h.runs.stop(sid)
    h.finished(sid)
    gate.set()
    assert h.runs.summary(sid)["status"] == "stopped" and "cut_off" not in h.runs.summary(sid)


def test_a_fork_not_run_yet_is_not_cut_off():
    from cuse.app.runs import Runs
    assert not Runs.cut_off([{"type": "start"}, {"type": "user"}, {"type": "fork"}])
    assert Runs.cut_off([{"type": "start"}, {"type": "fork"}, {"type": "user"}])
    assert not Runs.cut_off([])


@needs_node
def test_the_sidebar_says_cut_off(tmp_path):
    out = node(tmp_path, ["ui/tasklist.js"], {}, r"""
import { line2 } from './ui/tasklist.js';
console.log(JSON.stringify([line2('stop', 'stopped', { cut: true }), line2('stop', 'stopped', { cut: false })]));""")
    assert out == ["Cut off, can carry on", "Stopped by you"]


@needs_node
@pytest.mark.parametrize("look", LOOKS)
def test_the_run_view_says_cut_off(tmp_path, look):
    at = f"{look}views/run.js"
    files = {**stubs([at]), f"{look}store.js": STORE}
    out = node(tmp_path, [at], files, f"""
globalThis.S = {{}};
const {{ verdictOf, previewOf }} = await import('./{at}');
const r = {{ status: 'stopped', events: [], pending: [] }};
console.log(JSON.stringify([true, false].map((cut_off) => verdictOf(r, {{ status: 'stopped', cut_off }}).slice(0, 2))));""")
    assert out == [["stop", "Cut off"], ["stop", "Stopped"]]


# ---- 4. bash_run and its neighbours have plain names ---------------------------------------------

def test_the_two_tables_say_the_same(tmp_path):
    if NODE is None:
        pytest.skip("node is not installed")
    cases = {"bash_run": {"command": "ls\nsecond"}, "terminal_send": {"text": "dir"}, "remote_run": {"host": "box", "command": "ls"},
             "remote_copy": {"host": "box", "direction": "get", "remote_path": "/a"}, "run_code": {"purpose": "sum it"},
             "do_steps": {"steps": [1, 2]}, "replay": {"rows": [1]}, "app_type": {"text": "hi"}, "app_file_dialog": {"path": "C:\\a\\b.txt"},
             "app_window": {"action": "maximize", "app": "Paint"}, "app_survey": {}, "browser_devtools": {}, "process_stop": {},
             "browser_gesture": {"how": "drag"}, "screen_click": {"target": "OK"}, "screen_type": {"text": "hi"}, "read_document": {"path": "a/b.pdf"},
             "convert_document": {"path": "a.docx", "to": "pdf"}, "task_start": {"task": "find it"}, "limit_set": {"key": "run.steps"},
             "schedule_add": {"goal": "report"}, "session_search": {"query": "books"}, "publish": {"title": "Page"}}
    out = node(tmp_path, ["summary.js", "dom.js", "icons.js"], {}, f"""
import {{ summarize }} from './summary.js';
const cases = {json.dumps(cases)};
console.log(JSON.stringify(Object.entries(cases).map(([n, a]) => {{ const s = summarize(n, a, ''); return [n, s.icon, s.text, s.detail || '']; }})));""")
    for name, icon, text, detail in out:
        s = summary.summarize(name, cases[name], "")
        assert (icon, text, detail) == (s.icon, s.text, s.detail or ""), name
        assert "_" not in name or (name not in text and name.replace("_", " ") not in text.lower())
    by = {x[0]: x[2:] for x in out}
    assert by["bash_run"] == ["Ran a bash command", "ls"]


def test_the_icons_of_the_table_exist():
    icons = set(re.findall(r"^\s*'?([\w-]+)'?:", (UI / "icons.js").read_text(encoding="utf-8"), flags=re.M))
    used = set(re.findall(r"^\s+\w+: \['([\w-]+)'", (UI / "summary.js").read_text(encoding="utf-8"), flags=re.M))
    assert used and used <= icons, used - icons


@needs_node
def test_a_card_asks_in_plain_words(tmp_path):
    out = node(tmp_path, ["summary.js", "dom.js", "icons.js"], {}, r"""
import { askTitle, summarize, runsCommand, sandboxWord } from './summary.js';
const t = (tool, args = {}) => askTitle(tool, summarize(tool, args, ''));
console.log(JSON.stringify([['bash_run', 'shell_run', 'terminal_send', 'run_code', 'app_click', 'screen_type', 'browser_click', 'schedule_add', 'process_stop'].map((n) => t(n)),
  ['bash_run', 'shell_run', 'bash_other'].map(runsCommand), sandboxWord('bash_run', { sandboxed: true }) === sandboxWord('shell_run', { sandboxed: true })]));""")
    assert out == [["Run a command?", "Run a command?", "Run a command?", "Run a short program?", "Act in an app?", "Act in an app?",
                    "Act in the browser?", "Add a schedule?", "Stop a program it started?"], [True, True, False], True]


@needs_node
@pytest.mark.parametrize("look", LOOKS)
def test_the_capsule_and_the_steps_know_bash(tmp_path, look):
    capsule, steps = f"{look}views/capsule.js", f"{look}views/steps.js"
    files = stubs([capsule, steps])
    out = node(tmp_path, [capsule, steps], files, f"""
globalThis.S = {{ clip: (t) => t, basename: (t) => t }};
const {{ doing }} = await import('./{capsule}'), {{ verbOf }} = await import('./{steps}');
const a = {{ command: 'ls' }};
console.log(JSON.stringify([doing('bash_run', a), doing('shell_run', a), verbOf('bash_run'), verbOf('shell_run')]));""")
    assert out[0] == out[1] and "bash" not in json.dumps(out[0]) and out[2] == out[3] == "$"


# ---- 5. cost and context follow the run ----------------------------------------------------------

@needs_node
@pytest.mark.parametrize("look", LOOKS)
def test_the_figures_are_loaded_again_after_replies_but_not_for_each(tmp_path, look):
    at = f"{look}views/run.js"
    files = {**stubs([at]), f"{look}store.js": STORE}
    out = node(tmp_path, [at], files, f"""
let gets = 0, now = 1e6; const timers = [];
Date.now = () => now;
globalThis.setTimeout = (f, ms) => {{ timers.push([f, ms]); return timers.length; }};
globalThis.clearTimeout = (n) => {{ if (n) timers[n - 1] = null; }};
globalThis.S = {{ enc: String, get: async () => {{ gets += 1; return {{ used: gets }}; }} }};
const {{ followContext, refreshContext }} = await import('./{at}');
const settle = async () => {{ for (let i = 0; i < 20; i++) await null; }};
await refreshContext('a'); await settle();
now += 500; for (let i = 0; i < 5; i++) followContext('a');
const waiting = timers.filter(Boolean), wait = waiting[0][1];
timers.length = 0; waiting[0][0](); await settle();
now += 9000; followContext('a');
console.log(JSON.stringify([waiting.length, wait, gets, timers.filter(Boolean)[0][1]]));""")
    assert out == [1, 1500, 2, 0]          # five replies, one more load; a quiet run's next reply loads at once


@needs_node
@pytest.mark.parametrize("look", LOOKS)
def test_the_task_view_asks_for_the_figures_after_a_reply(look):
    source = (UI / f"{look}views/task.js").read_text(encoding="utf-8")
    assert re.search(r"'assistant'\)\)?\s*followContext\(shown\)", source)


@needs_node
@pytest.mark.parametrize("look", LOOKS)
def test_no_reply_yet_goes_once_there_was_one(tmp_path, look):
    at = f"{look}views/modules.js"
    files = {**stubs([at]), f"{look}store.js": STORE}
    out = node(tmp_path, [at], files, f"""
const el = (t, p, ...kids) => {{ const n = document.createElement(typeof t === 'string' ? t : 'div'); for (const k of [p, ...kids].flat(9)) if (typeof k === 'string' || k instanceof Node) n.append(k); return n; }};
globalThis.S = {{ h: el, clear: (b, ...k) => b.replaceChildren(...k.flat(9).filter(Boolean)), isLive: (s) => s === 'running', money: (v) => 'cost ' + v,
  pct: (v) => Math.round(v * 100) + '%', totals: () => ({{ turns: 0, cost: 0 }}), button: () => el('button'), icon: () => el('i'), clip: String, basename: String }};
const {{ drawCost }} = await import('./{at}');
const {{ state, run }} = await import('./{look}store.js');
const r = run('a'); r.status = 'running'; r.ctxData = {{ used: 6200, limit: 256000, by_kind: {{ tools: 6200 }}, largest: [] }};
const see = () => {{ const b = document.createElement('div'); drawCost('a', b); return words(b); }};
const before = see();
r.events.push({{ type: 'assistant', seq: 2 }}); r.ctxData.spent = 0.25;
console.log(JSON.stringify([before, see()]));""")
    assert "No reply yet" in out[0] and "No re" not in out[1] and "cost 0.25" in out[1]


def test_the_server_tells_what_a_live_run_has_spent(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from cuse import spend
    from cuse.app import server
    s = Session.new("g", root=tmp_path / "s", workdir=tmp_path)
    s.append("end", status="done", usage={"cost": 0.5})
    monkeypatch.setattr(loop, "context_report", lambda *a: {})
    monkeypatch.setattr(server, "_run_config", lambda *a: None)
    monkeypatch.setattr(spend, "live_run", lambda control: SimpleNamespace(cost=0.25))
    live = SimpleNamespace(session=s, control={})
    app = SimpleNamespace(runs=SimpleNamespace(live={s.id: live}, running=lambda sid: True, _load=lambda sid: s))
    assert server.session_context(app, s.id)["spent"] == 0.75
    app.runs.running = lambda sid: False
    assert "spent" not in server.session_context(app, s.id)

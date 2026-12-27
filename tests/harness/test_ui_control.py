"""The two notices about control in the page (cuse/app/ui/ui/control.js), under node with a stand-in page and server."""
import pytest

from tests.harness import ui_node

pytestmark = pytest.mark.skipif(not ui_node.NODE, reason="node is not installed")

STUBS = {
    "api.js": """export const sent = []; export const says = { error: null }; export const enc = encodeURIComponent;
export const post = async (p, b) => { sent.push([p, b]); if (says.error) throw new Error(says.error); return { ok: true }; };""",
    "store.js": "const kept = {}; export const load = (k, d) => kept[k] ?? d; export const save = (k, v) => { kept[k] = v; };",
    "app.js": """import { h } from './dom.js';
export const box = document.createElement('div'); document.body.append(box);
export const toast = (text, kind = '', { action, stays, seconds } = {}) => { const t = h('div', { class: kind }, text, action ? h('button', { onclick: action.run }, action.label) : null);
  t.stays = !!stays; t.seconds = seconds; box.append(t); return t; };""",
    "ui/gesture.js": "export const used = []; export const byHand = () => { used.push('hand'); return false; }; export const byWindows = () => { used.push('windows'); return true; };",
    "icons.js": "export const icon = () => document.createElement('svg');",
}
START = """
import { sent, says } from './api.js'; import { box } from './app.js'; import { used } from './ui/gesture.js';
import { controlMessage, forgetStopped } from './ui/control.js';
const all = () => box.children.map(words); const out = {};
const stop = (session, id, goal = 'Sort the scans') => controlMessage({ type: 'control_stopped', session, id, goal });
const close = (id) => controlMessage({ type: 'control_closed', id });
const go = async () => { await press(box, 'Continue without Control'); await tick(); };
"""


def run(tmp_path, script):
    return ui_node.run(tmp_path, ["ui/control.js", "dom.js"], STUBS, START + script + "\nconsole.log(JSON.stringify(out));")


def test_closed_is_shown_once_for_each_closing_and_goes_when_control_opens(tmp_path):
    out = run(tmp_path, """
out.other = controlMessage({ type: 'status', session: 'a' });
close('1'); out.first = all(); out.kind = box.children[0].className;
close(null); out.opened = all(); close('1'); out.same = all(); close('2'); out.again = all().length;
""")
    assert out["other"] is False
    assert len(out["first"]) == 1 and "installed but not open" in out["first"][0] and "slower" in out["first"][0] and out["kind"] == "warn"
    assert out["opened"] == [] and out["same"] == [] and out["again"] == 1


def test_stopped_stays_until_the_press_or_the_start_of_control(tmp_path):
    out = run(tmp_path, """
stop('a', 'r1'); out.shown = all(); out.stays = box.children[0].stays;
stop('a', null); out.started = all();
stop('a', 'r2'); stop('b', 'r3', 'Other'); await go(); out.sent = sent; out.used = used; out.left = all();
forgetStopped(); out.lost = all();
""")
    assert "Control is stopped" in out["shown"][0] and "Sort the scans" in out["shown"][0] and out["stays"] is True
    assert out["started"] == []
    assert out["sent"] == [["/api/requests/r2", {"answer": "session"}]] and out["used"] == ["hand", "windows"]
    assert len(out["left"]) == 2 and "Other" in out["left"][0] and "goes on without Control" in out["left"][1]
    assert len(out["lost"]) == 1 and "Other" not in out["lost"][0]


def test_a_refused_press_says_why_and_can_be_made_again(tmp_path):
    out = run(tmp_path, """
says.error = 'cuse did not see your click or key on its window. Press again.';
stop('a', 'r1'); await go(); out.all = all(); says.error = null; await go(); out.sent = sent.length;
""")
    assert len(out["all"]) == 2 and "Press again" in out["all"][1] and out["sent"] == 2


def test_on_a_phone_nothing_can_be_pressed(tmp_path):
    out = run(tmp_path, """
globalThis.CUSE_TRANSPORT = {}; close('1'); out.closed = all(); stop('a', 'r1'); out.stopped = all();
out.buttons = box.all((n) => n.tagName === 'BUTTON').length;
""")
    assert out["closed"] == [] and "at the PC" in out["stopped"][0] and out["buttons"] == 0

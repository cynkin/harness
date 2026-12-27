"""Ctrl+Alt+Pause takes the run's browser over, for a bot check, and hands it back (docs/designs/
internal notes, "Taking over"). The Screen module's own code under node, with a stand-in page and server."""
import re

import pytest

from tests.harness import ui_node

pytestmark = pytest.mark.skipif(not ui_node.NODE, reason="node is not installed")

STUBS = {
    "api.js": """export const sent = []; export const pane = {};
export const enc = encodeURIComponent; export const get = async () => ({ ...pane });
export const post = async (p, b) => { sent.push(p); if (p.endsWith('/take')) pane.taken = true; if (p.endsWith('/give')) pane.taken = false; return { ...pane }; };
export const fetchStream = async () => ({ ok: false });""",
    "app.js": "export const toast = () => {}; export const openSettings = () => {};",
    "store.js": "export const state = { info: { config: {} }, current: 's1' }; export const on = () => {}; export const run = () => ({ status: 'running' }); export const currentSession = () => ({ status: 'running' }); export const load = (k, d) => d; export const save = () => {};",
    "ui/pop.js": "export const zoomOf = () => 1;",
    "ui/gesture.js": "export const armed = []; export const armKey = (ev, el) => { armed.push([ev.key, el.textContent]); };",
}
START = """
globalThis.matchMedia = () => ({ matches: true }); globalThis.ResizeObserver = class { observe() {} }; globalThis.setInterval = () => 0;
globalThis.getComputedStyle = () => ({ getPropertyValue: () => '' });
import { sent, pane } from './api.js'; import { armed } from './ui/gesture.js';
import { mountScreen, showScreen, browserKey } from './views/screen.js';
const body = document.createElement('div'), ws = document.createElement('section'); document.body.append(ws, body);
let shown = false; const reveals = [];
const panes = { isOpen: () => shown, shown: () => (shown ? ['screen'] : []), body: () => body, reveal: (k) => { reveals.push(k); shown = true; } };
mountScreen({ panes, ws, onChange() {} });
const key = (extra = {}) => ({ type: 'keydown', key: 'Cancel', code: 'Pause', ctrlKey: true, altKey: true, isTrusted: true, repeat: false, ...extra });
const see = async (p) => { for (const k of Object.keys(pane)) delete pane[k]; Object.assign(pane, p); showScreen(null); sent.length = armed.length = reveals.length = 0; showScreen('s1'); await tick(); };
const running = { enabled: true, available: true, taken: false, mode: 'run', url: 'https://shop.test/check' };
const press = async (ev = key(), opts = { mayTake: true }) => { const used = browserKey(ev, opts); await tick(); return used; };
const out = {};
"""


def run(tmp_path, script):
    return ui_node.run(tmp_path, ["views/screen.js", "views/pane.js", "ui/keys.js", "dom.js"], {**STUBS, "icons.js": "export const icon = () => document.createElement('svg');"},
                       START + script + "\nconsole.log(JSON.stringify(out));")


def test_the_key_presses_the_take_over_button_and_then_hands_back(tmp_path):
    out = run(tmp_path, """
await see(running);
const button = body.querySelector('sc-btn'); let clicks = 0; button.addEventListener('click', () => { clicks++; });
out.took = [await press(), [...sent], [...armed], clicks]; out.title = button.attrs.title ?? button.title;
out.gave = [await press(), [...sent]];
await press(); button.click(); await tick(); out.mixed = [...sent];
""")
    # The button itself, armed as this key's press: what a click sends is what the key sends.
    assert out["took"] == [True, ["/api/sessions/s1/pane/take"], [["Cancel", "Take over"]], 1]
    assert out["gave"] == [True, ["/api/sessions/s1/pane/take", "/api/sessions/s1/pane/give"]]
    assert [p.rsplit("/", 1)[1] for p in out["mixed"]] == ["take", "give", "take", "give"]


def test_the_key_does_nothing_when_there_is_nothing_to_take_over(tmp_path):
    out = run(tmp_path, """
out.cases = [];
for (const p of [{ enabled: true, available: false, taken: false, mode: null }, { ...running, enabled: false }, { ...running, mode: 'own' }]) {
  await see(p); out.cases.push([await press(), [...sent], [...armed]]);
}
await see(running);
out.held = [await press(key({ repeat: true })), await press(key({ isTrusted: false })), await press(key({ altKey: false })), await press(key({ key: 'p', code: 'KeyP' })), await press(key(), { mayTake: false }), [...sent]];
""")
    assert out["cases"] == [[False, [], []]] * 3
    assert out["held"] == [False] * 5 + [[]]                        # held, a program's, another key, a sheet in front


def test_a_hidden_module_is_shown_so_the_person_sees_what_they_took(tmp_path):
    out = run(tmp_path, """
await see(running); shown = false; body.replaceChildren(); reveals.length = 0;
out.used = await press(); out.reveals = reveals; out.sent = sent;
""")
    assert out == {"used": True, "reveals": ["screen"], "sent": ["/api/sessions/s1/pane/take"]}


def test_a_held_key_takes_over_and_does_not_hand_back(tmp_path):
    out = run(tmp_path, """
await see(running); await press();
out.repeat = await press(key({ repeat: true }));
const canvas = body.querySelector('sc-canvas'), held = key({ repeat: true });     // the picture has the focus now
let stopped = 0; await canvas.emit('keydown', { ...held, stopPropagation() { stopped++; } }); await tick();
out.sent = [...sent]; out.stopped = stopped;
await canvas.emit('keydown', key()); await tick(); out.after = [...sent];
""")
    assert out["repeat"] is False and out["sent"] == ["/api/sessions/s1/pane/take"] and out["stopped"] >= 1
    assert out["after"][1:] == ["/api/sessions/s1/pane/give"]       # let go and pressed again


def test_handing_back_works_behind_a_sheet_as_before(tmp_path):
    out = run(tmp_path, "await see({ ...running, taken: true }); out.used = await press(key(), { mayTake: false }); out.sent = sent;")
    assert out == {"used": True, "sent": ["/api/sessions/s1/pane/give"]}


def test_the_key_is_listed_once_and_shown_on_both_buttons():
    read = lambda p: (ui_node.UI / p).read_text(encoding="utf-8")
    rows = re.findall(r"\[browserKeyName\(\)\.replaceAll\(' ', '\+'\), '([^']*)'\]", read("ui/shortcuts.js"))
    assert len(rows) == 1 and "over" in rows[0] and "bot check" in rows[0] and "back" in rows[0]
    for view in ("views/screen.js", "views/research.js"):
        assert re.search(r"[Tt]ake over[^\n]*\(\$\{browserKeyName\(\)\}\)", read(view)), view
    app = read("app.js")
    assert "browserKey(ev, { mayTake: " in app and "isHandBack(ev) && handBack()" not in app


def test_a_chosen_key_takes_over_and_the_old_one_no_longer_does(tmp_path):
    out = run(tmp_path, """
import { state } from './store.js';
state.info.config = { desktop: { browser_takeover: 'alt+f8' } };
await see(running);
const mine = { key: 'F8', code: 'F8', keyCode: 119, ctrlKey: false };
out.old = await press();
out.took = [await press(key(mine)), [...sent]]; out.title = body.querySelector('sc-btn').title;
const canvas = body.querySelector('sc-canvas'); sent.length = 0;
await canvas.emit('keydown', { ...key(mine), stopPropagation() {} }); await tick();
out.gave = [...sent];
""")
    assert out["old"] is False and "Alt F8" in out["title"]
    assert out["took"] == [True, ["/api/sessions/s1/pane/take"]]
    assert out["gave"] == ["/api/sessions/s1/pane/give"]                # and nothing of it went to the page

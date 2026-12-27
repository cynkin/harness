"""The field in Settings that takes a key by pressing it (ui/keyfield.js). Its own code under node."""
import pytest

from tests.harness import ui_node

pytestmark = pytest.mark.skipif(not ui_node.NODE, reason="node is not installed")

START = """
const heard = {}; globalThis.addEventListener = (k, f) => { (heard[k] ||= new Set()).add(f); };
globalThis.removeEventListener = (k, f) => heard[k]?.delete(f);
globalThis.Event = class { constructor(type) { this.type = type; } };
const { keyField } = await import('./ui/keyfield.js');
const field = keyField('PC key', 'alt+x', 'alt+x'); document.body.append(field.el);
const pick = named(field.el, 'PC key'); let changes = 0; pick.dispatchEvent = () => { changes++; };
let stopped = 0;
const down = (keyCode, extra = {}) => { const ev = { type: 'keydown', key: '', code: '', keyCode, isTrusted: true, preventDefault() {}, stopImmediatePropagation() { stopped++; }, ...extra };
  for (const f of [...(heard.keydown || [])]) f(ev); };
const listening = () => (heard.keydown?.size || 0);
const out = {};
"""


def run(tmp_path, script):
    stubs = {"icons.js": "export const icon = () => document.createElement('svg');", "store.js": "export const state = {};"}
    return ui_node.run(tmp_path, ["ui/keyfield.js", "ui/keys.js", "dom.js"], stubs, START + script + "\nconsole.log(JSON.stringify(out));")


def test_the_pressed_keys_become_the_value(tmp_path):
    out = run(tmp_path, """
out.before = [field.value, words(pick)];
await pick.click(); out.asks = words(field.el);
down(17, { key: 'Control', ctrlKey: true }); out.held = field.value;
down(80, { key: 'p', code: 'KeyP', ctrlKey: true, altKey: true });
out.after = [field.value, words(pick), changes, stopped, listening()];
await press(field.el, 'Use Alt X'); out.reset = [field.value, changes];
""")
    assert out["before"] == ["alt+x", "Alt X"]
    assert "Press the new keys" in out["asks"] and out["held"] == "alt+x"
    assert out["after"] == ["ctrl+alt+p", "Ctrl Alt P", 1, 2, 0]         # neither press reached the app's own shortcuts
    assert out["reset"] == ["alt+x", 2]


def test_esc_or_leaving_keeps_the_key(tmp_path):
    out = run(tmp_path, """
await pick.click(); down(27, { key: 'Escape' }); out.esc = [field.value, listening(), changes];
await pick.click(); await pick.emit('blur'); out.left = [field.value, listening(), changes];
""")
    assert out == {"esc": ["alt+x", 0, 0], "left": ["alt+x", 0, 0]}


def test_a_key_that_cannot_be_one_says_what_can(tmp_path):
    out = run(tmp_path, """
await pick.click(); down(80, { key: 'p' }); out.bare = [field.value, listening(), words(field.el)];
down(188, { key: ',', ctrlKey: true }); out.comma = [field.value, listening()];
down(119, { key: 'F8', altKey: true }); out.then = field.value;
""")
    assert out["bare"][:2] == ["alt+x", 1] and "Ctrl or Alt" in out["bare"][2]
    assert out["comma"] == ["alt+x", 1] and out["then"] == "alt+f8"


def test_a_programs_key_is_not_taken(tmp_path):
    out = run(tmp_path, "await pick.click(); down(80, { altKey: true, isTrusted: false }); out.v = field.value;")
    assert out["v"] == "alt+x"

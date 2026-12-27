"""Unsaved edits in Settings outlive a change of section and of window (audit of the app, 25 Dec 2026).
The page is drawn anew each time; ui/drafts.js keeps the blocks the person was working in. In node."""
import pytest

from tests.harness.ui_node import NODE, UI, run as node

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

DOM_JS = """
export function h(tag, attrs, ...kids) { const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) { if (v == null || v === false) continue;
    if (k === 'class') el.className = v; else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'dataset') Object.assign(el.dataset, v); else if (k === 'value') el.value = v; else el.setAttribute(k, v); }
  el.append(...kids.flat().filter((x) => x != null)); return el; }
export const button = (t, onclick) => h('button', { onclick }, t);
"""
# A settings section as the page draws it: made fresh each time from what is saved.
SCRIPT = """
const { h } = await import('./dom.js');
const { createDrafts } = await import('./ui/drafts.js');
let redrawn = 0;
const drafts = createDrafts(() => { redrawn++; });
const sec = (title, ...kids) => h('section', { class: 'set-section' }, title ? h('h2', null, title) : null, ...kids);
const box = (label, value) => h('input', { 'aria-label': label, value });
const page = (...kids) => h('div', null, ...kids);
const type = (p, label, value) => { const i = named(p, label); i.value = value; drafts.touch(i); return i; };
"""


def js(tmp_path, body):
    return node(tmp_path, ["ui/drafts.js"], {"dom.js": DOM_JS}, SCRIPT + body)


def test_what_was_typed_is_there_after_a_change_of_section(tmp_path):
    assert js(tmp_path, """
      const build = () => page(sec('Mode', box('mode', 'ask')), sec('Rules', box('rule', '')));
      const a = build(); type(a, 'rule', 'purchase');
      drafts.hold('permissions', a);
      const away = drafts.waiting('permissions').length;
      const b = build(); drafts.place('permissions', b);
      console.log(JSON.stringify([away, named(b, 'rule').value, named(b, 'mode').value, words(b.children[1]), drafts.waiting('permissions').length]));
    """) == [1, "purchase", "ask", "Rules Not saved yet. Discard", 0]


def test_a_block_nobody_changed_shows_what_is_saved_now(tmp_path):
    assert js(tmp_path, """
      const a = page(sec('Mode', box('mode', 'ask')), sec('Rules', box('rule', '')));
      type(a, 'rule', 'x'); drafts.hold('p', a);
      const b = page(sec('Mode', box('mode', 'goal')), sec('Rules', box('rule', 'old'))); drafts.place('p', b);
      console.log(JSON.stringify([named(b, 'mode').value, named(b, 'rule').value]));
    """) == ["goal", "x"]


def test_a_saved_block_is_drawn_fresh_and_the_other_keeps_its_edit(tmp_path):
    """Saving one block re-reads the settings and draws the page again: a key pasted in another card stays."""
    assert js(tmp_path, """
      const card = (n, v) => h('div', { dataset: { draft: `provider:${n}` } }, box(n, v));
      const a = page(sec('Providers', card('one', ''), card('two', '')));
      const i = type(a, 'one', 'k1'); type(a, 'two', 'k2');
      drafts.press(i); const done = drafts.saving(); done();
      drafts.hold('models', a);
      const b = page(sec('Providers', card('one', 'saved'), card('two', ''))); drafts.place('models', b);
      console.log(JSON.stringify([named(b, 'one').value, named(b, 'two').value]));
    """) == ["saved", "k2"]


def test_a_failed_save_keeps_the_edit(tmp_path):
    assert js(tmp_path, """
      const a = page(sec('Memory', box('m', '')));
      drafts.press(type(a, 'm', 'typed')); drafts.saving();       // never called back
      console.log(JSON.stringify(drafts.dirty(a)));
    """) is True


def test_an_editor_gets_only_its_own_edit(tmp_path):
    """The skill or profile editor is drawn after its data was read; another one's edit does not land in it."""
    assert js(tmp_path, """
      const ed = (n, v) => h('div', { dataset: { draft: `profile:${n}` } }, sec('', box('desc', v)));
      const a = page(ed('research', '')); type(a, 'desc', 'mine'); drafts.hold('profiles', a);
      const b = page(ed('default', 'other')); drafts.place('profiles', b);
      const first = named(b, 'desc').value, waits = drafts.waiting('profiles', 'profile:');
      drafts.hold('profiles', b);
      const c = page(ed('research', '')); drafts.place('profiles', c);
      console.log(JSON.stringify([first, waits, named(c, 'desc').value]));
    """) == ["other", ["profile:research"], "mine"]


def test_what_is_saved_at_once_and_a_search_box_are_no_drafts(tmp_path):
    assert js(tmp_path, """
      const a = page(sec('Bot checks', h('div', { dataset: { saves: '' } }, box('switch', '1'))),
        sec('All limits', h('input', { 'aria-label': 'search', dataset: { nodraft: '' } })));
      type(a, 'switch', '0'); type(a, 'search', 'run');
      console.log(JSON.stringify(drafts.dirty(a)));
    """) is False


def test_a_form_that_was_cancelled_leaves_nothing_behind(tmp_path):
    assert js(tmp_path, """
      const form = h('div', null, box('name', '')), a = page(sec('Hooks', form));
      type(a, 'name', 'x'); const was = drafts.dirty(a); form.replaceChildren();
      console.log(JSON.stringify([was, drafts.dirty(a)]));
    """) == [True, False]


def test_a_removed_rule_counts(tmp_path):
    assert js(tmp_path, """
      const list = h('ul', null, box('rule', 'purchase')), a = page(sec('Rules', list));
      const was = drafts.dirty(a); drafts.mark(list);
      console.log(JSON.stringify([was, drafts.dirty(a)]));
    """) == [False, True]


def test_discard_forgets_the_edit_and_draws_the_page_again(tmp_path):
    assert js(tmp_path, """
      const a = page(sec('Rules', box('rule', ''))); type(a, 'rule', 'x'); drafts.hold('p', a);
      const b = page(sec('Rules', box('rule', 'purchase'))); drafts.place('p', b);
      await press(b, 'Discard');
      drafts.hold('p', b);
      console.log(JSON.stringify([redrawn, drafts.waiting('p')]));
    """) == [1, []]


@pytest.mark.parametrize("look", ["", "classic"])
def test_both_looks_keep_drafts(look):
    js_ = (UI / look / "views" / "settings.js").read_text(encoding="utf-8")
    assert "drafts.hold(" in js_ and "drafts.place(" in js_ and "watchDrafts(" in js_

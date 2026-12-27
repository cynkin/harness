"""Keys 1 to 9 pick a question's options, as 1 to 4 answer an approval (docs/designs/app-v4.md, Safety).
Both looks' own cards and the key's own choice of button under node, with a stand-in page and server."""
import pytest

from tests.harness import ui_node

pytestmark = pytest.mark.skipif(not ui_node.NODE, reason="node is not installed")

NOTHING = "() => null"


def names(*all_):
    return "".join(f"export const {n} = {NOTHING};" for n in all_)


STUBS = {
    "icons.js": "export const icon = () => document.createElement('svg');",
    "store.js": "export const state = { runs: new Map(), current: 's1' };" + names("set", "run", "currentSession", "touch"),
    "api.js": "export const sent = []; export const post = async (p, b) => { sent.push([p, b]); }; export const enc = encodeURIComponent;" + names("get", "del"),
    "summary.js": "export const summarize = () => ({ text: '' }); export const askTitle = () => 'Run a command?';",
    "app.js": names("toast", "loadRun", "refreshSessions"),
    "term.js": names("parseSgr", "promptFor", "storedOutput", "stripUnsafe"),
    "ui/menu.js": names("createMenu"), "ui/left.js": names("linesBelow", "whyEnded"),
    "ui/keys.js": names("keyLabel", "browserKeyName"),
    "ui/mark.js": "export const mark = () => document.createElement('i');", "ui/title.js": names("plain", "says"),
    "views/sheets.js": names("confirmSheet"), "views/screen.js": names("screenCapsule"),
    # Only the armed button counts as pressed, once: what gesture.js does (test_floating_approval.py).
    "ui/gesture.js": """let armed = null; export const armKey = (ev, el) => { armed = el; };
export const byHand = (el) => { const ok = armed === el; armed = null; return ok; }; export const byWindows = () => false;
export const forgiven = []; export const forgive = (el) => { forgiven.push(el.value); }; export const guardField = (el) => { el.typedByHand = () => true; return el; };""",
}
START = """
const matches = (n, s) => s.split(',').some((one) => { const [tag, ...cls] = one.trim().split('.'); return (!tag || n.tagName === tag.toUpperCase()) && cls.every((c) => n.classList.contains(c)); });
Node.prototype.querySelectorAll = function (s) { return s.endsWith(':checked') ? this.all((n) => n.checked) : this.all((n) => matches(n, s)); };
document.querySelectorAll = (s) => document.body.querySelectorAll(s);
globalThis.requestAnimationFrame = () => 0;
import { sent } from './api.js'; import { armKey, forgiven } from './ui/gesture.js';
import { keyTarget } from './ui/answerkeys.js'; import { approvalCard, questionCard } from './views/run.js';
const ask = (id, options, more = {}) => ({ id, kind: 'question', question: 'Which?', options, ...more });
const allow = (id) => ({ id, kind: 'approval', tool: 'shell_run', args: { command: 'dir' } });
let pending = [];
const show = (...qs) => { pending = qs; sent.length = 0; document.activeElement = null; document.body.replaceChildren(...qs.map((q) => (q.kind === 'approval' ? approvalCard(q) : questionCard(q)))); return document.body.children; };
const LATER = () => performance.now() + 1000;
const press = async (key, now = LATER()) => { const b = keyTarget(key, pending, document, now); if (!b) return false; armKey({}, b);
  if (b.tagName === 'INPUT') { b.checked = !b.checked; await b.emit('change'); } else await b.click(); await tick(); return true; };
const out = {};
"""


@pytest.fixture(params=["", "classic/"], ids=["new", "classic"])
def run(request, tmp_path):
    source = (ui_node.UI / f"{request.param}views/run.js").read_text(encoding="utf-8")
    return lambda script: ui_node.run(tmp_path, ["dom.js", "ui/answerkeys.js"], {**STUBS, "views/run.js": source},
                                      START + script + "\nconsole.log(JSON.stringify(out));")


def test_a_digit_picks_the_option_with_that_number(run):
    out = run("""
const [card] = show(ask('q1', ['Short', 'Full']));
out.words = card.all((n) => n.classList.contains('choice')).map(words);
out.none = [await press('3'), sent.length]; out.two = await press('2'); out.sent = [...sent];
""")
    assert out["words"] == ["Short 1", "Full 2"]            # the key is shown on its option
    assert out["none"] == [False, 0]
    assert out["two"] and out["sent"] == [["/api/requests/q1", {"text": "Full"}]]


def test_a_tenth_option_has_no_key(run):
    out = run("""
const [card] = show(ask('q1', 'abcdefghij'.split('')));
out.words = card.all((n) => n.classList.contains('choice')).map(words); await press('9'); out.sent = [...sent];
""")
    assert out["words"][8:] == ["i 9", "j"] and out["sent"][0][1] == {"text": "i"}


def test_a_digit_ticks_and_unticks_where_several_may_be_picked(run):
    out = run("""
const [card] = show(ask('q1', ['a', 'b', 'c'], { multi: true }));
const ticked = () => card.all((n) => n.checked).map((n) => n.value);
await press('1'); await press('3'); out.both = ticked(); await press('1'); out.left = ticked(); out.sent = sent.length; out.forgiven = forgiven;
""")
    assert out["both"] == ["a", "c"] and out["left"] == ["c"] and out["sent"] == 0
    # The keyed tick is the person's own: else the page takes it for a program's and refuses Send.
    assert out["forgiven"] == ["a", "c", "a"]


def test_a_key_in_the_first_moment_after_the_card_appears_does_nothing(run):
    out = run("show(ask('q1', ['a', 'b'])); out.early = [await press('1', performance.now() + 300), sent.length];")
    assert out["early"] == [False, 0]


def test_an_approval_still_takes_its_keys(run):
    out = run("show(ask('q0', null), allow('p1')); await press('1'); out.sent = [...sent];")
    assert out["sent"] == [["/api/requests/p1", {"answer": "once"}]]


def test_the_card_with_the_focus_gets_the_key_never_the_other(run):
    out = run("""
let cards = show(allow('p1'), ask('q1', ['a', 'b'])); cards[1].focus(); await press('1'); out.question = [...sent];
cards = show(allow('p2'), ask('q2', ['a', 'b'])); cards[1].focus(); out.unknown = [await press('4'), sent.length];
cards = show(ask('q3', ['a', 'b']), allow('p3')); cards[1].focus(); await press('1'); out.approval = [...sent];
""")
    assert out["question"] == [["/api/requests/q1", {"text": "a"}]]
    assert out["unknown"] == [False, 0]                     # the question has no 4: "Don't allow" is not pressed
    assert out["approval"] == [["/api/requests/p3", {"answer": "once"}]]

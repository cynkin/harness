"""The new look's logic (docs/designs/app-looks.md): the first message as the title, the sidebar's
groups, lists updated in place, and which module is one line. Its styling is looked at, not tested."""
import json

import pytest

from tests.harness.ui_node import NODE, UI, run

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")


def _js(tmp_path, files, script):
    return run(tmp_path, files, {}, script)


@pytest.mark.parametrize("goal,title,rest,long", [
    ("Compare the prices", "Compare the prices", "", False),
    ("  # Fix **stats.py**\n\nand run `it`\n", "Fix stats.py", "and run `it`", False),       # nothing is said twice
    ("\n\nFirst\nsecond\nthird", "First", "second\nthird", False),
    ("word " * 60, ("word " * 60).strip(), "", True),                                        # long: all of it, in small type
    ("", "Untitled task", "", False),
])
def test_the_first_message_is_the_title_and_nothing_is_lost(tmp_path, goal, title, rest, long):
    out = _js(tmp_path, ["ui/title.js"], f"""
import {{ splitGoal }} from './ui/title.js';
console.log(JSON.stringify(splitGoal({goal!r})));""")
    assert (out["title"], out["rest"], out["long"]) == (title, rest, long)


NAMES = [                                          # nothing here is a mark: each stays as it is
    "Run bash_run twice", "Fix test_stats.py and my_module/some_file_name.py", "Move __init__.py to pkg/__init__.py",
    "Call __init__() again", "Tidy ~/x and ~/y", "What is 2 * 3 * 4 or 2*3*4", "Delete *.txt and *.md", "Delete *.txt,*.md",
    "Look in src/**/*.js and lib/**", "Rename test_* to spec_*", "Use _private and _hidden", "def f(*args, **kwargs)",
    "2**8 and 3**4", "Open C:\\my_dir\\_old_\\a_b.txt", "\u043f\u0440\u0438_\u043c\u0435\u0440_\u0434\u0430", "about ~5 or ~6 files",
]
MARKS = [
    ("Fix **bold** words", "Fix bold words"), ("An _em_ and *em*, __strong__.", "An em and em, strong."),
    ("Run `bash_run` on `*.txt`", "Run bash_run on *.txt"), ("**Fix `__init__.py` _now_**", "Fix __init__.py now"),
    ("***both*** and **a *b* c** and *a **b** c*", "both and a b c and a b c"), ("_snake_case_ is ~~out~~", "snake_case is out"),
    ("(**bash_run**)", "(bash_run)"), ("# **stats_a.py**", "stats_a.py"), ("- **bash_run**: go", "bash_run: go"), ("* item", "item"),
    ("``a ` b``", "a ` b"), ("***\n___\n```\nfirst_line\n```", "first_line"), ("```\n~~~\n|---|---|\nx", "x"), ("**", "Untitled task"),
]


@pytest.mark.parametrize("look", ["", "classic/"])
def test_only_real_markdown_marks_leave_a_name(tmp_path, look):
    """The large title, and the name in the sidebar and the bar of both looks."""
    at = f"{look}views/run.js"
    source = (UI / at).read_text(encoding="utf-8")
    names = source[source.index("export const firstLine"):source.index("export const pct")]
    assert "from '../ui/title.js'" in source
    out = run(tmp_path, ["ui/title.js"], {"names.js": "import { plain, says } from './ui/title.js';\n" + names}, f"""
import {{ splitGoal }} from './ui/title.js';
import {{ taskName }} from './names.js';
console.log(JSON.stringify({json.dumps(NAMES + [m for m, _ in MARKS])}.map((g) => [splitGoal(g).title, taskName(g)])));""")
    assert out == [[n, n] for n in NAMES] + [[p, p] for _, p in MARKS]


SESSIONS = r"""
import { arrange, line2 } from './ui/tasklist.js';
const now = new Date(2026, 11, 24, 20, 0).getTime(), h = 3600e3;
const s = (id, kind, ago, workdir = 'C:\\Work') => ({ id, kind, started: (now - ago * h) / 1000, workdir });
const kindOf = (x) => x.kind;
const show = (g) => g.map((x) => [x.name, x.now, x.rows.map((r) => r.id)]);
"""


def test_now_holds_what_goes_waits_or_stopped_today(tmp_path):
    out = _js(tmp_path, ["ui/tasklist.js"], SESSIONS + r"""
const list = [s('run', 'work', 1), s('ask', 'need', 40), s('fine', 'done', 2), s('bad', 'stop', 3), s('oldbad', 'stop', 30), s('held', 'paused', 50), s('unsure', 'unsure', 26)];
console.log(JSON.stringify(show(arrange(list, { kindOf, now }))));""")
    assert out == [["Now", True, ["run", "ask", "bad", "held"]], ["Earlier today", False, ["fine"]], ["Yesterday", False, ["oldbad", "unsure"]]]


def test_several_workspaces_keep_their_own_groups_and_pins_lead_the_finished(tmp_path):
    out = _js(tmp_path, ["ui/tasklist.js"], SESSIONS + r"""
const list = [s('a', 'done', 1), s('b', 'done', 2, 'C:/Home/'), s('c', 'done', 3, 'c:\\work\\'), s('p', 'done', 90), s('q', 'work', 90)];
const spaces = [{ name: 'Work', folder: 'C:\\Work' }, { name: 'House', folder: 'C:\\Home' }];
console.log(JSON.stringify([show(arrange(list, { kindOf, now, spaces, pinned: ['p', 'q'] })), show(arrange(list.slice(0, 1), { kindOf, now, spaces }))]));""")
    assert out[0] == [["Now", True, ["q"]], ["Pinned", False, ["p"]], ["Work", False, ["a", "c"]], ["House", False, ["b"]]]
    assert out[1] == [["Today", False, ["a"]]]          # one workspace says nothing as a heading: days do


def test_the_second_line_says_what_the_task_wants(tmp_path):
    out = _js(tmp_path, ["ui/tasklist.js"], SESSIONS + r"""
console.log(JSON.stringify([
  line2('work', 'running', { step: 4 }), line2('work', 'running', {}),
  line2('need', 'waiting', { ask: 'approval', title: 'Run a command?' }), line2('need', 'waiting', { ask: 'question' }),
  line2('need', 'waiting', {}), line2('need', 'plan', {}), line2('paused', 'paused', {}),
  line2('stop', 'stopped', {}), line2('stop', 'error', {}), line2('stop', 'out_of_budget', {}), line2('done', 'done', {})]));""")
    assert out == ["Working, step 4", "Working", "Wants to run a command", "Asks you something", "Needs you", "Plan ready", "Paused",
                   "Stopped by you", "Failed, can carry on", "Stopped at a limit", ""]


def test_a_list_keeps_what_did_not_change(tmp_path):
    out = _js(tmp_path, ["ui/keep.js"], r"""
import { keep } from './ui/keep.js';
const box = document.createElement('div');
Node.prototype.insertBefore = function (n, ref) { n.remove(); n.parentNode = this; const i = ref ? this.children.indexOf(ref) : this.children.length; this.children.splice(i, 0, n); };
const row = (key, words, update) => { const n = document.createElement('div'); n.dataset.key = key; n.append(words); n._sig = words; n.name = words; if (update) n._update = update; return n; };
const see = () => box.children.map((c) => c.name);
let came = [];
const enter = (n) => came.push(n.name);
keep(box, [row('a', 'a1'), row('b', 'b1'), row('c', 'c1')], { enter });
const [a, b, c] = box.children; came = [];
keep(box, [row('a', 'a1'), row('b', 'b2'), row('d', 'd1'), row('c', 'c1')], { enter });
const second = { see: see(), sameA: box.children[0] === a, sameC: box.children[3] === c, came }; came = [];
let told = '';
const live = row('g', 'g1', (n) => { told = n._sig; });
keep(box, [live], { enter }); came = [];
keep(box, [row('g', 'g2')], { enter });
console.log(JSON.stringify({ second, told, inPlace: box.children[0] === live, count: box.children.length, sig: live._sig, came }));""")
    assert out["second"] == {"see": ["a1", "b2", "d1", "c1"], "sameA": True, "sameC": True, "came": ["d1"]}
    assert (out["told"], out["inPlace"], out["count"], out["sig"], out["came"]) == ("g2", True, 1, "g2", [])

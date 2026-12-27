"""The Document module and its renderers (docs/designs/doc-viewer.md), run under node: what a file
turns into, what stays out of the page, and which file changed. Its looks are checked with dev/shoot.py."""
import json
import re

import pytest

from tests.harness import ui_node

pytestmark = pytest.mark.skipif(ui_node.NODE is None, reason="node is not installed")

REAL = ["views/docbody.js", "views/doc.js", "dom.js", "ui/markdown.js", "ui/highlight.js", "ui/docquote.js"]
STUBS = {
    "icons.js": "export const icon = () => document.createElement('svg');",
    "store.js": "export const state = {}; export const on = () => {}; export const run = () => ({ events: [] });",
    "app.js": "export const toast = () => {};",
    "api.js": """export const enc = encodeURIComponent; export const net = { get: null, asked: [] };
export const get = (u) => { net.asked.push(u); return net.get(u); }; export const post = async () => ({});
export const fetchStream = async (u) => { net.asked.push(u); return net.raw(u); };""",
    "ui/segmented.js": "export const segmented = () => document.createElement('div');",
    "ui/select.js": "export const createSelect = () => document.createElement('div');",
    "ui/pop.js": "export const zoomOf = () => 1;",
    "ui/motion.js": "export const calm = () => true; export const spring = () => ({});",
    "ui/pdfview.js": "globalThis.pdfLoaded = true; export const openPdf = async () => null;",
}
HEAD = """
Node.prototype.removeAttribute = function (k) { delete this.attrs[k]; };
globalThis.IntersectionObserver = class { observe() {} disconnect() {} };
document.createDocumentFragment ||= () => document.createElement('div');
const { drawDoc, passage, sameLine, colName, wordBlocks } = await import('./views/docbody.js');
const { net } = await import('./api.js');
const { groups, touched } = await import('./views/doc.js');
const box = document.createElement('div'); document.body.append(box);
const say = (v) => console.log(JSON.stringify(v));
"""


def node(tmp_path, script):
    return ui_node.run(tmp_path, REAL, STUBS, HEAD + script)


def test_a_passage_knows_its_lines_and_leaves_out_one_only_touched(tmp_path):
    out = node(tmp_path, """
const L = ['int a;', '  b();', '', 'end'];
say([passage(L, {n:0,c:4}, {n:0,c:5}), passage(L, {n:0,c:0}, {n:2,c:0}), passage(L, {n:0,c:6}, {n:1,c:3}),
     passage(L, {n:0,c:0}, {n:9,c:0}), passage(L, {n:1,c:2}, {n:1,c:2})]);""")
    assert out == [{"text": "a", "where": "line 1"}, {"text": "int a;\n  b();\n", "where": "lines 1-2"},
                   {"text": "\n  b", "where": "line 2"}, {"text": "int a;\n  b();\n\nend", "where": "lines 1-4"}, None]


def test_the_line_in_sight_is_found_again_near_where_it_was(tmp_path):
    out = node(tmp_path, """
const L = ['new', 'x', 'same', 'y', 'same'];
say([sameLine(L, {n:1,line:'same'}), sameLine(L, {n:4,line:'same'}), sameLine(L, {n:1,line:'gone'}), sameLine(L, {n:1,line:'  '}), [0,25,26,701,702].map(colName)]);""")
    assert out == [2, 4, -1, -1, ["A", "Z", "AA", "ZZ", "AAA"]]


def test_word_blocks_nest_lists_and_let_nothing_unsafe_in(tmp_path):
    out = node(tmp_path, """
const r = (s, m = {}) => ({ s, ...m });
const n = wordBlocks([
  { t: 'h', level: 1, runs: [r('Title')] },
  { t: 'li', level: 0, ordered: true, runs: [r('one')] }, { t: 'li', level: 1, ordered: true, runs: [r('inner')] }, { t: 'li', level: 0, ordered: true, runs: [r('two')] },
  { t: 'p', runs: [r('<img src=x onerror=alert(1)>'), r('bad', { href: 'javascript:alert(1)' }), r('good', { href: 'https://example.com', b: true })] },
  { t: 'img', src: 'https://evil.example/x.png', alt: 'Far' }, { t: 'img', src: '', alt: 'Plan' }, { t: 'img', src: 'data:image/png;base64,AA', alt: 'Near' },
  { t: 'table', rows: [[[r('a\\nb')]]] }]);
const all = (t) => n.flatMap((x) => [x, ...x.all(() => true)]).filter((x) => x.tagName === t);
say({ tops: n.map((x) => x.tagName), items: n[1].children.length, inner: words(n[1].children[0].children[1]), links: all('A').map((a) => a.attrs.href),
  imgs: all('IMG').map((i) => i.attrs.src), text: n[2].textContent, notes: [words(n[3]), words(n[4])], cell: all('TD')[0].textContent });""")
    assert out["tops"] == ["H3", "OL", "P", "P", "P", "IMG", "DIV"]
    assert out["items"] == 2 and out["inner"] == "inner"
    assert out["links"] == ["https://example.com"] and out["imgs"] == ["data:image/png;base64,AA"]
    assert out["text"] == "<img src=x onerror=alert(1)>badgood"
    assert out["notes"] == ["A picture that cannot be shown here: Far", "A picture that cannot be shown here: Plan"]
    assert out["cell"] == "a\nb"


def test_a_late_answer_never_draws_over_a_newer_file(tmp_path):
    out = node(tmp_path, """
const wait = {}; net.get = (u) => new Promise((ok) => { wait[u.includes('slow') ? 'slow' : 'quick'] = ok; });
const a = drawDoc(box, 's1', 'C:\\\\w\\\\slow.txt', { tools: false }), b = drawDoc(box, 's1', 'C:\\\\w\\\\quick.txt', { tools: false });
wait.quick({ kind: 'text', size: 5, content: 'quick' }); const two = await b;
wait.slow({ kind: 'text', size: 4, content: 'slow' }); const one = await a;
say([one, two.name, words(box), net.asked[0]]);""")
    assert out == [None, "quick.txt", "quick", "/api/sessions/s1/file?path=C%3A%5Cw%5Cslow.txt&view=1"]


def test_line_numbers_are_not_text_and_a_cut_file_says_so(tmp_path):
    out = node(tmp_path, """
net.get = async () => ({ kind: 'text', size: 4096, truncated: true, content: 'one\\r\\ntwo\\r\\n' });
const c = await drawDoc(box, 's1', 'a.log', { tools: false });
say([c.body.textContent, c.meta, words(box)]);""")
    assert out[0] == "one\ntwo\n" and out[1] == "2 lines"
    assert "only the first 10 B of 4 KB is shown" in out[2]


def test_a_refused_file_shows_the_servers_sentence_and_no_pdf_reader_loads(tmp_path):
    out = node(tmp_path, """
net.get = async () => ({ kind: 'pdf', size: 9 });
net.raw = async () => ({ ok: false, status: 403, json: async () => ({ error: 'A PDF is shown on the PC only.' }) });
let failed = 0; const c = await drawDoc(box, 's1', 'a.pdf', { tools: false, onFail: () => { failed++; } });
say([c, words(box), failed, !!globalThis.pdfLoaded]);""")
    assert out == [None, "This file is not shown here. A PDF is shown on the PC only.", 1, False]


def test_the_same_file_read_again_is_not_drawn_again(tmp_path):
    out = node(tmp_path, """
let content = 'one'; net.get = async () => ({ kind: 'text', size: 3, content });
const a = await drawDoc(box, 's1', 'a.log', { tools: false }), b = await drawDoc(box, 's1', 'a.log', { tools: false, was: a });
say([a === b]);""")
    assert out == [True]


def test_a_documents_picture_is_its_words_and_is_never_fetched(tmp_path):
    out = node(tmp_path, """
const { md } = await import('./ui/markdown.js');
const s = '![Wiring](https://evil.example/x.png)'; const f = document.createElement('div'); f.append(md(s, { pictures: true }));
say([words(f), f.all((n) => n.tagName === 'IMG' || n.tagName === 'A').length]);""")
    assert out == ["Wiring", 0]


def test_the_list_is_the_runs_files_newest_first_without_screenshots(tmp_path):
    out = node(tmp_path, r"""
const art = (path, how = 'write_file') => ({ path, name: path.split('\\').pop(), how, exists: true });
const ev = [{ type: 'change', paths: ['C:\\w\\old.md'] }, { type: 'tool', name: 'write_file', changed: true, args: { path: 'C:/w/new.md' }, data: {} },
  { type: 'tool', name: 'read_file', args: { path: 'C:\\w\\old.md' } }];
say([groups([art('C:\\w\\old.md'), art('C:\\w\\shot.png', 'screenshot'), art('C:\\w\\src\\a.c'), art('C:\\w\\new.md')], ev).map((g) => [g.folder, g.files.map((f) => f.name)]), ev.map(touched)]);""")
    assert out[0] == [["C:\\w", ["new.md", "old.md"]], ["C:\\w\\src", ["a.c"]]]
    assert out[1] == [["C:\\w\\old.md"], ["C:/w/new.md"], []]


def test_a_quoted_line_runs_no_command_and_keeps_its_spaces(tmp_path):
    out = ui_node.run(tmp_path, ["ui/compose.js", "dom.js"], STUBS, r"""
const { splitLater } = await import('./ui/compose.js');
console.log(JSON.stringify([splitLater('> run /cost  first\n\nwhy?'), splitLater('>    x  = 1\nwhy  so? /cost')]));""")
    assert out == [["> run /cost  first\n\nwhy?", []], [">    x  = 1\nwhy so?", ["/cost"]]]


def test_the_page_builds_no_html_from_a_document():
    for name in ("views/docbody.js", "views/doc.js", "ui/docquote.js"):
        source = (ui_node.UI / name).read_text(encoding="utf-8")
        assert not re.search(r"innerHTML|insertAdjacentHTML|outerHTML|document\.write", source), name


def test_ctrl_7_and_the_link_to_the_styles_are_there():
    app = (ui_node.UI / "app.js").read_text(encoding="utf-8")
    assert "[1-7]" in app
    for page in ("index.html", "classic/index.html"):
        html = (ui_node.UI / page).read_text(encoding="utf-8")
        assert "doc.css" in html and "pdf.css" in html, json.dumps(page)

"""The document viewer's page half (docs/designs/doc-viewer.md): the code colours, the quote for
"Ask cuse", and the one door every file opens through."""
import json

import pytest

from tests.harness import ui_node

pytestmark = pytest.mark.skipif(not ui_node.NODE, reason="node is not installed")


def colours(tmp_path, name, text):
    return ui_node.run(tmp_path, ["ui/highlight.js"], {}, f"""
import {{ langOf, highlight }} from './ui/highlight.js';
console.log(JSON.stringify(highlight({json.dumps(text)}, langOf({json.dumps(name)}))));""")


def kinds(lines, k):
    return [p["s"] for line in lines for p in line if p["k"] == k]


def whole(lines):
    return "\n".join("".join(p["s"] for p in line) for line in lines)


C = '#include <stdio.h>\n/* two\n   lines */\nint main(void) { // go\n  return printf("a \\"b\\" // no", 0x1F);\n}\n'


def test_c_is_coloured_and_no_character_is_lost(tmp_path):
    lines = colours(tmp_path, "main.c", C)
    assert whole(lines) == C
    assert {"/* two", "   lines */", "// go"} <= set(kinds(lines, "com"))
    assert '"a \\"b\\" // no"' in kinds(lines, "str")
    assert "return" in kinds(lines, "key") and "0x1F" in kinds(lines, "num")


@pytest.mark.parametrize("name, text, k, piece", [
    ("a.cpp", "class A {};", "key", "class"),
    ("a.py", "x = 1  # note", "com", "# note"),
    ("a.py", 's = """a\nb"""', "str", 'b"""'),
    ("a.js", "const a = `x`;", "str", "`x`"),
    ("a.rs", "fn main() {}", "key", "fn"),
    ("a.sql", "SELECT 1 -- all", "com", "-- all"),
    ("Dockerfile", "FROM x # y", "com", "# y"),
    ("a.toml", "a = 12", "num", "12"),
    ("a.html", "<p>hi</p>", "tag", "p"),
])
def test_the_languages_a_person_meets(tmp_path, name, text, k, piece):
    lines = colours(tmp_path, name, text)
    assert whole(lines) == text
    assert any(piece in s for s in kinds(lines, k)), lines


def test_an_unknown_name_is_plain_and_a_big_file_is_quick(tmp_path):
    assert colours(tmp_path, "notes.txt", "if (a) // b") == [[{"s": "if (a) // b", "k": ""}]]
    ms = ui_node.run(tmp_path, ["ui/highlight.js"], {}, """
import { highlight, langOf } from './ui/highlight.js';
const text = 'int a = "un/*closed; \\\\\\n'.repeat(20000), t = performance.now();
highlight(text, langOf('a.c')); console.log(JSON.stringify(performance.now() - t));""")
    assert ms < 1500


def test_the_quote_names_its_file_and_place(tmp_path):
    out = ui_node.run(tmp_path, ["ui/docquote.js"], {}, """
import { quoteFor } from './ui/docquote.js';
console.log(JSON.stringify([
  quoteFor({ name: 'notes.md', where: 'lines 3-5', text: 'one\\r\\n\\ntwo\\n' }),
  quoteFor({ name: 'a.docx', where: '', text: 'x' }),
  quoteFor({ name: 'a.txt', where: 'line 1', text: 'y'.repeat(5000) }),
  quoteFor({ name: 'a.txt', where: '', text: '  \\n ' })]));""")
    assert out[0] == "From `notes.md`, lines 3-5:\n> one\n>\n> two\n"
    assert out[1] == "From `a.docx`:\n> x\n"
    assert len(out[2]) < 2100 and out[2].endswith("…\n")
    assert out[3] == ""


STUBS = {
    "icons.js": "export const icon = () => document.createElement('svg');",
    "store.js": "export const state = {};",
    "api.js": "export const get = async () => ({}), post = get, put = get, fetchStream = get; export const enc = encodeURIComponent;",
    "app.js": "export const toast = () => {}; export const refreshInfo = () => {};",
    "ui/select.js": "export const createSelect = () => document.createElement('select');",
    "ui/segmented.js": "export const segmented = () => document.createElement('div');",
    "ui/drawer.js": "export const drawers = []; export const openDrawer = (o) => { drawers.push(o); return { close() {} }; };",
    "views/docbody.js": "export const drawn = []; export const drawDoc = async (box, sid, path) => { drawn.push([sid, path]); };",
}


def test_a_file_opens_in_the_module_when_there_is_one_and_else_in_the_drawer(tmp_path):
    out = ui_node.run(tmp_path, ["views/sheets.js", "dom.js"], STUBS, """
import { openPreview, setViewer } from './views/sheets.js'; import { drawers } from './ui/drawer.js'; import { drawn } from './views/docbody.js';
globalThis.innerWidth = 1280;
await openPreview('s1', 'C:\\\\w\\\\a.md'); await tick();
const first = { drawers: drawers.length, drawn: [...drawn] };
const seen = []; setViewer((sid, path) => { seen.push([sid, path]); });
await openPreview('s1', 'C:\\\\w\\\\b.md'); await tick();
console.log(JSON.stringify({ ...first, after: drawers.length, seen }));""")
    assert out == {"drawers": 1, "drawn": [["s1", "C:\\w\\a.md"]], "after": 1, "seen": [["s1", "C:\\w\\b.md"]]}


def test_a_release_carries_what_the_page_loads():
    """packaging/minify_ui.ps1 names each stylesheet itself, and pdf.js is loaded by address, not bundled."""
    import re
    root = ui_node.UI.parents[2]
    script = (root / "packaging" / "minify_ui.ps1").read_text(encoding="utf-8-sig")
    for page in ("index.html", "classic/index.html"):
        for css in re.findall(r'<link[^>]*href="([^":]+\.css)"', (ui_node.UI / page).read_text(encoding="utf-8")):
            assert f'"{css.split("/")[-1]}"' in script, css
    assert "vendor\\pdfjs" in script

"""The code colours of the document viewer (ui/highlight.js): whatever the text, no character is lost
and no text takes long; and what each language's colours say."""
import json
import re

import pytest

from tests.harness import ui_node

pytestmark = pytest.mark.skipif(not ui_node.NODE, reason="node is not installed")
IMPORT = "import { langOf, langOfFence, highlight } from './ui/highlight.js';\n"
LANGS = sorted(set(re.findall(r"^  (\w+): \{", (ui_node.UI / "ui/highlight.js").read_text(encoding="utf-8")
                              .split("const TABLE = {")[1].split("\n};")[0], re.M)) | {"c", "js", "shell", "css", "tsx", "scss"})


def node(tmp_path, script):
    return ui_node.run(tmp_path, ["ui/highlight.js"], {}, IMPORT + script)


def pieces(tmp_path, cases):
    """[(name, text)] -> for each, its lines of (s, k)."""
    out = node(tmp_path, f"console.log(JSON.stringify({json.dumps(cases)}.map(([n, t]) => highlight(t, langOf(n)))));")
    return [[[(p["s"], p["k"]) for p in line] for line in lines] for lines in out]


SEEDS = ["", "\n", "\r\n", "a\r\nb\r\n", "a\rb", "\ufeffx", "\t \u00a0x", "caf\u00e9 \u4e2d\u6587 \U0001f600", "a\u2028b", "\0\x01", "$", "${", "`${`${", "'", '"', '"""', "'''",
         "\\", '"\\', "'\\\r\nx", "/*", "/*/", "*/", "//", "#", "--", "--[[", "[==[", "]]", "<!--", "<", "</", "<a", "<a b='", "<a/>", "&amp;", "&", "<?php", "<?", "?>", "<![CDATA[",
         "<<EOF\nx\nEOF\ny", "<<EOF", "<<<X\n", "<<~A\n b\n A\n", "<style>a{", "<script>`${", "r#\"", 'R"x(', "@\"a\"\"b", "$\"{a}\"", "|\n  a\n b", "k: >-\r\n  x\r\n\r\ny: 1",
         "@@ -1 +1 @@", "+a\n-b", "0x", "1'000", ".5", "1..2", "%PATH%", "!x!", "{%", "=begin\nx\n=end\n", "a: 'b", "[a]\nb=c", "<T,>(x)", "a < b > c", "return <A b={c}>d {e} f</A>;", "/[/]/g / 2", "\ud800"]


def test_the_pieces_are_the_text_in_every_language(tmp_path):
    out = node(tmp_path, f"""
const seeds = {json.dumps(SEEDS)}, langs = {json.dumps(LANGS)}, bad = [], kinds = new Set();
let r = 7; const next = (n) => (r = (r * 48271) % 2147483647) % n;
const texts = [...seeds];
for (let i = 0; i < 250; i++) texts.push(Array.from({{ length: 1 + next(9) }}, () => seeds[next(seeds.length)] + ['', ' ', '\\n', 'x', '('][next(5)]).join(''));
for (const lang of [...langs, '', 'nothing', 'constructor', undefined]) for (const text of texts) {{
  const lines = highlight(text, lang), rows = text.split('\\n');
  if (lines.slice(0, -1).some((l) => l.length && l.at(-1).k && l.at(-1).s.endsWith('\\r'))) bad.push([lang, text, 'a coloured line end']);
  lines.flat().forEach((p) => {{ kinds.add(p.k); if (!p.s) bad.push([lang, text, 'empty piece']); }});
  if (lines.length !== rows.length || lines.some((l, i) => l.map((p) => p.s).join('') !== rows[i])) bad.push([lang, text]);
}}
console.log(JSON.stringify({{ bad: bad.slice(0, 5), kinds: [...kinds].sort(), langs: langs.length }}));""")
    assert out["bad"] == []
    assert out["kinds"] == ["", "com", "fn", "key", "num", "str", "tag", "typ"]
    assert out["langs"] >= 30


HARD = ["a", "/", "\\", "'", '"', "`", "(", "{", "}", "<", ">", "$", "#", "-", "=", "[", " ", "\t", "0", ":", "@", "%", "&", "!", ".", "|", "\r", "/*", "<!--", "<a ", "<a b=", "</a", "${", "$(", "`${", "<<A ", "<<A\n", "{a", "/[", "/(", "$a$",
        "--[[", "[=", "r#", "R\"(", "@\"", "a:", "a: |\n", "- ", '"a\\', "<script>", "<script>/*</script>", "<style>", "<?php ", "<?php /*?>", "url(", "a!", "0x", "1'", "1e", "\n", "\n ", "#[", "<A>{", "\"a\"\t", "%a"]


def test_no_text_takes_long(tmp_path):
    out = node(tmp_path, f"""
const langs = {json.dumps(LANGS)}, slow = [];
for (const lang of langs) for (const s of {json.dumps(HARD)}) {{
  const time = (n) => {{ const text = s.repeat(Math.ceil(n / s.length)), t = performance.now(); highlight(text, lang); return performance.now() - t; }};
  let ms = time(30000);
  if (ms > 60) ms = Math.min(ms, time(30000));
  if (ms > 60) slow.push([lang, s, Math.round(ms), Math.round(time(60000))]);
}}
console.log(JSON.stringify(slow));""")
    assert out == []


def test_a_large_file_on_one_line_is_quick(tmp_path):
    ms = node(tmp_path, """
const text = 'function a(b){return b?"x":/y/g.test(`z${b}`)}var c=[1,2,{d:3}];'.repeat(16000);      // 1 MB, as a minified file
const t = performance.now(); highlight(text, 'js'); console.log(JSON.stringify(performance.now() - t));""")
    assert ms < 3000


@pytest.mark.parametrize("name, text, want", [
    ("a.cs", 'var p = @"c:\\"; // x', [('@"c:\\"', "str"), ("// x", "com")]),
    ("a.cs", 'string s = """a "b" c""";', [("string", "typ"), ('"""a "b" c"""', "str")]),
    ("A.java", "@Override\npublic int go() {", [("@Override", "fn"), ("public", "key"), ("int", "typ"), ("go", "fn")]),
    ("a.kt", 'val s = "a ${m["k"]} b"', [("val", "key"), ('"a ', "str"), ('"k"', "str"), (' b"', "str")]),
    ("a.swift", 'let s = "a \\(f("k")) b"', [("let", "key"), ('"k"', "str"), (' b"', "str")]),
    ("a.go", "s := `a\n\"b`", [("`a", "str"), ('"b`', "str")]),
    ("a.rs", "fn f<'a>(x: &'a str) -> char { 'x' }", [("'a", "typ"), ("str", "typ"), ("'x'", "str")]),
    ("a.rs", "/* a /* b */ c */ let", [("/* a /* b */ c */", "com"), ("let", "key")]),
    ("a.js", "x = a / b / c; y = /[/]\"/g;", [('/[/]"/g', "str")]),
    ("a.js", "`a ${b ? `c` : ''} d`", [("`a ", "str"), ("`c`", "str"), (" d`", "str")]),
    ("a.tsx", "return <Card size={2} on>Don't {n} // no</Card>;", [("Card", "tag"), ("size", "fn"), ("2", "num"), ("on", "fn"), (">Don't {n} // no</", "")]),
    ("a.ts", "const a = <T,>(x: T) => x as string;", [("const", "key"), ("string", "typ")]),
    ("a.py", "@dec\ndef f(self): return f'{x}'", [("@dec", "fn"), ("def", "key"), ("f'{x}'", "str")]),
    ("a.rb", 'puts "a #{b["c"]}" # d', [('"c"', "str"), ("# d", "com")]),
    ("a.php", "<p>Don't</p><?php $a = 'b'; // c\n?><b>", [("p", "tag"), ("$a", "typ"), ("'b'", "str"), ("// c", "com"), ("b", "tag")]),
    ("a.lua", "--[[ a\nb ]] local x = [[y]]", [("b ]]", "com"), ("local", "key"), ("[[y]]", "str")]),
    ("a.sh", "echo ${a#b} \"x\" # c\ncat <<EOF\nif\nEOF\nfi", [("${a#b}", "typ"), ("# c", "com"), ("if", "str"), ("fi", "key")]),
    ("a.ps1", "if ($a -eq 'b') { <# c #> Get-Item }", [("$a", "typ"), ("-eq", "key"), ("<# c #>", "com")]),
    ("a.bat", "REM a b\r\nset X=%Y%", [("REM a b", "com"), ("set", "key"), ("%Y%", "typ")]),
    ("a.sql", "select 'it''s' from t -- x", [("select", "key"), ("'it''s'", "str"), ("-- x", "com")]),
    ("a.html", "<a href=\"x\">&amp;</a><script>let a = '<b>';</script><!-- c -->", [("href", "fn"), ('"x"', "str"), ("&amp;", "num"), ("let", "key"), ("'<b>'", "str"), ("script", "tag"), ("<!-- c -->", "com")]),
    ("a.svg", "<svg:g id='a'/>", [("svg:g", "tag"), ("'a'", "str")]),
    ("a.css", ".a:hover { color: #fff; width: 10px } /* x */", [(".a", "typ"), ("color", "key"), ("#fff", "num"), ("10px", "num"), ("/* x */", "com")]),
    ("a.json", '{"a": ["b", 1, true]}', [('"a"', "key"), ('"b"', "str"), ("1", "num"), ("true", "num")]),
    ("a.yaml", "a: Don't # c\nrun: |\n  it's\nb: 1", [("a", "key"), (": Don't ", ""), ("# c", "com"), ("  it's", "str"), ("b", "key"), ("1", "num")]),
    ("a.toml", "[a.b]\nk = \"v\" # c", [("[a.b]", "tag"), ("k", "key"), ('"v"', "str"), ("# c", "com")]),
    (".env", "# a\nKEY=va'l", [("# a", "com"), ("KEY", "key")]),
    ("a.diff", "@@ -1 +1 @@\n-a\n+b", [("@@ -1 +1 @@", "fn"), ("-a", "tag"), ("+b", "str")]),
    ("Makefile", "all: a.o\n\techo $(CC) # x", [("all", "fn"), ("$(CC)", "typ"), ("# x", "com")]),
    ("Dockerfile", "FROM a AS b\nRUN echo from", [("FROM", "key"), ("RUN", "key"), (" echo from", "")]),
    ("CMakeLists.txt", 'set(A "${B}") # c', [("set", "fn"), ('"${B}"', "str"), ("# c", "com")]),
])
def test_what_each_language_colours(tmp_path, name, text, want):
    got = [p for line in pieces(tmp_path, [(name, text)])[0] for p in line]
    left = iter(got)
    assert all(w in left for w in want), got


def test_the_name_says_the_language(tmp_path):
    names = {"C:\\w\\main.CPP": "cpp", "/a/b/Dockerfile": "docker", "Dockerfile.dev": "docker", "makefile": "make", ".env.local": "ini", ".bashrc": "shell", "CMakeLists.txt": "cmake",
             "a.b/readme": "", "notes.txt": "", "LICENSE": "", "": "", "a.": "", "constructor": "", "x.__proto__": "", "a.tar.gz": ""}
    fences = {"python": "python", "C++": "cpp", "js {1,2}": "js", "bash": "shell", "c#": "csharp", "text": "", "": "", "toString": "", "mermaid": ""}
    out = node(tmp_path, f"console.log(JSON.stringify([{json.dumps(list(names))}.map(langOf), {json.dumps(list(fences))}.map(langOfFence), langOf(null), langOfFence(undefined)]));")
    assert out == [list(names.values()), list(fences.values()), "", ""]

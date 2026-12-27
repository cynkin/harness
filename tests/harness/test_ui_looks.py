"""The old and the new look (docs/designs/app-looks.md): which page a window opens, what goes along
on a switch, and that every file the old look asks for is there."""
import posixpath
import re
from pathlib import Path

import pytest

from tests.harness.ui_node import NODE, UI, run

needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
PAGE = r"""
const box = () => { const m = new Map(); return { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => m.set(k, String(v)), removeItem: (k) => m.delete(k) }; };
globalThis.localStorage = box(); globalThis.sessionStorage = box();
const went = [];
globalThis.location = { pathname: '/', search: '?token=t', hash: '', assign: (u) => went.push(u), replace: (u) => went.push(u) };
"""


@needs_node
def test_a_switch_goes_to_the_other_look_and_is_remembered(tmp_path):
    out = run(tmp_path, ["look.js"], {}, PAGE + r"""
const L = await import('./look.js');
L.switchLook({ current: 's1', view: 'run', tab: 'overview', text: 'half a note' });
const saved = JSON.parse(localStorage.getItem('cuse.look'));
location.pathname = '/classic/';
const carried = L.takeCarried(), again = L.takeCarried();
L.switchLook({});
console.log(JSON.stringify({ went, saved, last: JSON.parse(localStorage.getItem('cuse.look')), carried, again }));
""")
    assert out["went"] == ["/classic/?token=t", "/?token=t"]
    assert (out["saved"], out["last"]) == ("classic", "new")
    assert out["carried"] == {"current": "s1", "view": "run", "tab": "overview", "text": "half a note"}
    assert out["again"] is None                       # once: a reload later opens as usual


@needs_node
def test_a_second_window_keeps_its_look_and_changes_no_default(tmp_path):
    out = run(tmp_path, ["look.js"], {}, PAGE + r"""
const L = await import('./look.js');
const asked = [];
globalThis.window = { pywebview: { api: { open_beside: (look) => asked.push(look) } } };
const inShell = L.openBeside();
delete window.pywebview;
window.__TAURI__ = { event: { emit: (name, look) => { asked.push([name, look]); return Promise.resolve(); } } };
L.openBeside();
delete window.__TAURI__;
window.open = (u) => { asked.push(u); return {}; };
L.openBeside();
location.search = '?token=t&beside=1';
L.switchLook({});
console.log(JSON.stringify({ asked, went, saved: localStorage.getItem('cuse.look'), beside: L.isBeside() }));
""")
    assert out["asked"] == ["classic", ["cuse-open-beside", "classic"], "/classic/?token=t&beside=1"]
    assert out["went"] == ["/classic/?token=t&beside=1"] and out["saved"] is None and out["beside"] is True


@needs_node
@pytest.mark.parametrize("path,search,saved,goes", [
    ("/", "?token=t", '"classic"', ["/classic/?token=t"]),       # the choice holds at the next start
    ("/", "?token=t", '"new"', []), ("/", "?token=t", None, []),
    ("/", "?token=t&beside=1", '"classic"', []),                 # a second window shows what it was opened with
    ("/classic/", "?token=t", '"classic"', []),
])
def test_the_first_script_opens_the_chosen_look(tmp_path, path, search, saved, goes):
    out = run(tmp_path, ["theme.js"], {}, PAGE + f"""
location.pathname = {path!r}; location.search = {search!r};
const saved = {('null' if saved is None else repr(saved))};
if (saved) localStorage.setItem('cuse.look', saved);
await import('./theme.js');
console.log(JSON.stringify(went));
""")
    assert out == goes


def _asked(path: Path, text: str):
    if path.suffix == ".js":
        return re.findall(r"""(?:from|import)\s*\(?\s*['"](\.[^'"]+)['"]""", text)
    if path.suffix == ".html":
        return re.findall(r"""(?:src|href)="([^"#:]+)\"""", text)
    return [u for u in re.findall(r"url\(([^)\"']+)\)", text) if not u.startswith(("data:", "#"))]


@pytest.mark.parametrize("look", ["new", "classic"])
def test_every_file_a_look_asks_for_is_there(look):
    """From index.html on, as the server finds them: the old look's own file, else the shared one."""
    base = UI / "classic"
    find = lambda rel: next((p for p in ([base / rel] if look == "classic" else []) + [UI / rel] if p.is_file()), None)
    seen, todo = set(), ["index.html"]
    while todo:
        rel = todo.pop()
        if rel in seen:
            continue
        seen.add(rel)
        path = find(rel)
        assert path, f"{look}: {rel} is missing"
        if path.suffix in (".js", ".css", ".html"):
            for a in _asked(path, path.read_text(encoding="utf-8")):
                todo.append(_join(rel, a))
    assert {"app.js", "app.css", "tokens.css", "look.js"} <= seen


def _join(rel, a):
    out = posixpath.normpath(posixpath.join(posixpath.dirname(rel), a))
    assert not out.startswith(".."), f"{rel} asks for {a}, outside the UI"
    return out


def test_both_looks_show_the_way_to_the_other():
    """Settings > Appearance in each look, Ctrl+K and the shortcuts sheet: not only Ctrl+Shift+L."""
    ui = Path(__file__).resolve().parents[2] / "cuse" / "app" / "ui"
    for look in (ui, ui / "classic"):
        assert "  lookSection()," in (look / "views" / "settings.js").read_text(encoding="utf-8"), look
    block = (ui / "views" / "looks.js").read_text(encoding="utf-8")
    assert "changeLook()" in block and "openBeside()" in block
    assert "...lookCommands()" in (ui / "views" / "palette.js").read_text(encoding="utf-8")
    assert "'Ctrl+Shift+L'" in (ui / "ui" / "shortcuts.js").read_text(encoding="utf-8")
    for shared in ("views/looks.js", "views/palette.js", "ui/shortcuts.js"):
        assert not (ui / "classic" / shared).exists(), f"{shared} is one file for both looks"

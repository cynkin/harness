"""Run one of the app's own scripts under node, with the page and its neighbours stood in for.

`run(tmp_path, real, stubs, script)` copies the `real` files of cuse/app/ui into a folder of the same
shape, writes `stubs` (path -> source) for the modules they import, and runs `script` there; it prints
one JSON value. `DOM` gives `document` with the few things views use: no layout, no styles.
"""
import json
import shutil
import subprocess
from pathlib import Path

UI = Path(__file__).resolve().parents[2] / "cuse" / "app" / "ui"
NODE = shutil.which("node")

DOM = r"""
class Node {
  constructor(tag) { this.tagName = tag.toUpperCase(); this.children = []; this.parentNode = null; this.dataset = {}; this.attrs = {}; this.on = {};
    this.className = ''; this.hidden = this.disabled = this.checked = false; this.value = ''; this.style = { setProperty() {}, getPropertyValue: () => '' };
    const el = this;
    this.classList = { contains: (c) => el.className.split(' ').includes(c), add: (c) => el.classList.toggle(c, true), remove: (c) => el.classList.toggle(c, false),
      toggle(c, on = !el.classList.contains(c)) { el.className = [...el.className.split(' ').filter((x) => x && x !== c), ...(on ? [c] : [])].join(' '); } }; }
  append(...kids) { for (const k of kids) { const n = k instanceof Node ? k : text(k); n.remove(); n.parentNode = this; this.children.push(n); } }
  replaceChildren(...kids) { for (const k of this.children) k.parentNode = null; this.children = []; this.append(...kids); }
  remove() { const p = this.parentNode; if (p) p.children = p.children.filter((x) => x !== this); this.parentNode = null; }
  replaceWith(n) { const p = this.parentNode, i = p.children.indexOf(this); n.remove(); this.parentNode = null; n.parentNode = p; p.children[i] = n; }
  get firstChild() { return this.children[0] || null; }
  get isConnected() { let n = this; while (n.parentNode) n = n.parentNode; return n === document.body; }
  get textContent() { return this.data ?? this.children.map((c) => c.textContent).join(''); }
  set textContent(t) { this.replaceChildren(text(t)); }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k === 'class') this.className = String(v); }
  getAttribute(k) { return this.attrs[k] ?? null; }
  addEventListener(k, f) { (this.on[k] ||= []).push(f); }
  emit(k, ev = {}) { return Promise.all((this.on[k] || []).map((f) => f({ target: this, currentTarget: this, isTrusted: true, preventDefault() { this.defaultPrevented = true; }, stopPropagation() {}, ...ev, type: k }))); }
  click() { return this.disabled ? undefined : this.emit('click'); }
  focus() { document.activeElement = this; }
  contains(o) { while (o) { if (o === this) return true; o = o.parentNode; } return false; }
  all(f, out = []) { for (const c of this.children) { if (f(c)) out.push(c); c.all(f, out); } return out; }
  querySelector(s) { return this.all((n) => n.className.split(' ').includes(s.replace(/^\./, '')))[0] || null; }
  getBoundingClientRect() { return { left: 0, top: 0, width: 0, height: 0 }; }
  getContext() { return { drawImage() {} }; }
}
const text = (t) => { const n = new Node('#text'); n.data = String(t); return n; };
const document = { createElement: (t) => new Node(t), createTextNode: text, createElementNS: (_, t) => new Node(t), activeElement: null };
document.body = new Node('body');
document.documentElement = new Node('html');
Object.assign(globalThis, { Node, document });
/** What a person sees: the words of a node, without anything hidden. */
globalThis.words = (n) => (n.hidden ? '' : n.data ?? n.children.map(words).filter(Boolean).join(' ')).replace(/\s+/g, ' ').trim();
globalThis.named = (root, label) => root.all((n) => n.attrs['aria-label'] === label)[0];
globalThis.press = (root, label) => root.all((n) => n.tagName === 'BUTTON' && !n.hidden && words(n) === label)[0].click();
globalThis.tick = () => new Promise((r) => setTimeout(r, 5));
"""


def run(tmp_path, real, stubs, script):
    # A folder with a package.json, so .js files are modules in every node.
    (tmp_path / "package.json").write_text('{"type": "module"}', encoding="utf-8")
    files = {**{p: (UI / p).read_text(encoding="utf-8") for p in real}, **stubs, "dom_stub.js": DOM,
             "run.js": "import './dom_stub.js';\n" + script}
    for name, source in files.items():
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(source, encoding="utf-8")
    r = subprocess.run([NODE, str(tmp_path / "run.js")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)

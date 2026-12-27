"""The file inputs of a page, for browser_upload (docs/designs/harness.md, "Files given to a page").

observe.js names each file input in state["uploads"], shown or hidden behind a styled button. This
module adds what it holds, says it in a read, and tells when a click only asked for a file. The page
is asked only when it has a file input. The scripts are apart from agent/web/page.py's SCRIPTS on
purpose: control is built with a copy of those (page_scripts.py), and these run through any driver.
"""
from __future__ import annotations

import json
import mimetypes
from pathlib import Path

from agent.native import stop
from agent.web.page import script

from .. import limits

# What observe.js leaves out: the files held, whether the node is still a file input, and, for one
# without words of its own, the words of the button beside it.
DETAILS_JS = script("""(ids => {
  const c = window.__cuse, squash = s => (s || '').replace(/\\s+/g, ' ').trim();
  if (!c) return null;
  c.mark ||= Math.random().toString(36).slice(2);       // this document: another one starts its ids again
  return ids.map(id => {
    const e = c.nodes.get(id);
    if (!e || !e.isConnected || e.tagName !== 'INPUT' || e.type !== 'file') return {id, gone: true};
    const own = e.getAttribute('aria-label') || e.getAttribute('aria-labelledby') || e.title ||
      squash([...(e.labels || [])].map(l => l.innerText).join(' '));
    let by = '';
    for (let box = e.parentElement, n = 0; !own && !by && box && n < 4; box = $(box).parentElement, n++)
      for (const b of $(box).querySelectorAll('button,[role="button"],label,a[href]'))
        if (c.shown(b) && (by = squash(b.innerText || b.getAttribute('aria-label')).slice(0, 80))) break;
    return {id, mark: c.mark, by, holds: [...e.files].map(f => f.name), required: e.required, folder: !!e.webkitdirectory};
  });
})""")

# For the click about to be made: whether it asks for a file. The input's own click event says so,
# whoever caused it (the input, its label, a button's script). Its dialog is not opened: it would
# stay on the person's screen, and nothing here can answer it. Only for the seconds of that click,
# told by the clock, so in a page that is left behind the person's own click opens it again.
WATCH_JS = script("""(([ids, ms]) => {
  const c = window.__cuse, until = Date.now() + ms, off = [];
  if (!c) return false;
  if (c.unwatch) c.unwatch();
  c.asked = null;
  for (const id of ids) {
    const e = c.nodes.get(id);
    if (!e) continue;
    const seen = ev => { if (Date.now() <= until) { c.asked = id; ev.preventDefault(); } };
    e.addEventListener('click', seen, true);
    off.push(() => e.removeEventListener('click', seen, true));
  }
  c.unwatch = () => { off.forEach(f => f()); c.unwatch = null; };
  return true;
})""")
ASKED_JS = script("""(() => { const c = window.__cuse;
  if (!c || !c.unwatch) return null;
  c.unwatch();
  return c.asked ?? null; })""")
WATCH_MS = 3000


def _ask(page, source: str, arg=None):
    """`source` run in the page, or None: a read or a click goes on without the answer."""
    try:
        return page.evaluate(f"({source})({'' if arg is None else json.dumps(arg)})")
    except stop.ControlStopped:
        raise
    except Exception:
        return None


def reachable(uploads) -> list[dict]:
    """The file inputs browser_upload can give a file to: not one in a frame from another site."""
    return [u for u in uploads or () if not u.get("frame")]


def details(page, ids: list[int]) -> dict[int, dict]:
    """{id: what DETAILS_JS says}; {} when the page cannot say. `mark` is the document's: an id is
    only good in the document it was read in."""
    return {d["id"]: d for d in _ask(page, DETAILS_JS, ids) or ()} if ids else {}


def add_details(page, state: dict) -> None:
    """What each file input of a fresh read holds, put into it. No call for a page without one."""
    rows = reachable(state.get("uploads"))
    said = details(page, [u["id"] for u in rows])
    for u in rows:
        if (d := said.get(u["id"])) and not d.get("gone"):
            u.update({k: d[k] for k in ("mark", "by", "holds", "required", "folder")})


def watch(page, state: dict | None) -> bool:
    """Before a click: notice when it asks for a file. False: this page has no file input, or its
    driver cannot attach one, and then the click is as ever."""
    ids = [u["id"] for u in reachable((state or {}).get("uploads"))]
    return bool(ids and getattr(page, "gives_files", False) and _ask(page, WATCH_JS, [ids, WATCH_MS]))


def asked(page) -> str:
    """After it: the line for the model when the click asked for a file, else ""."""
    got = _ask(page, ASKED_JS)
    return "" if got is None else ("That asks for a file; its file dialog was not opened, since no tool can answer it. "
                                   f"Attach the file with {call(got)}.")


def call(upload_id) -> str:
    return f'browser_upload({upload_id}, ["path of the file"])'


def lines(uploads) -> list[str]:
    """One line per file input for a read."""
    from . import browser_render as render
    rows = list(uploads or ())
    cap = limits.get(None, "browser.new_shown") or len(rows)
    out = []
    for u in rows[:cap]:
        if u.get("frame"):
            out.append(f"FILE INPUT {render.quote(u.get('label'))} is in a frame from another site: no tool can attach "
                       "a file there; ask_user so the person does")
            continue
        says = ["a folder, which browser_upload cannot give" if u.get("folder") else
                "several files" if u.get("multiple") else "one file"]
        if u.get("accept"):
            says.append("accepts " + render.quote(u["accept"], 60))
        if u.get("required"):
            says.append("required")
        if u.get("holds") is not None:
            says.append("holds " + names(u["holds"]) if u["holds"] else "empty")
        by = f" by {render.quote(u['by'])}" if u.get("by") else ""
        out.append(f"FILE INPUT [{u['id']}] {render.quote(u.get('label'))}{by} ({'; '.join(says)})")
    if any(not u.get("frame") for u in rows[:cap]):
        out.append("A file is attached with browser_upload(id, paths), not by clicking.")
    if len(rows) > cap:
        out.append(f"... {len(rows) - cap} more file inputs")
    return out


def names(files) -> str:
    from . import browser_render as render
    files = list(files)
    return ", ".join(render.quote(f) for f in files[:8]) + (f" and {len(files) - 8} more" if len(files) > 8 else "")


def other_type(accept: str, files: list[Path]) -> list[str]:
    """The files whose type the input's `accept` does not name. The input takes them all the same,
    as it does from a person who picks "All files", but the site may refuse them."""
    wanted = [w.strip().lower() for w in (accept or "").split(",") if w.strip()]

    def fits(p: Path) -> bool:
        mime = (mimetypes.guess_type(p.name)[0] or "").lower()
        return any(p.name.lower().endswith(w) if w.startswith(".") else
                   w == "*/*" or (mime.startswith(w[:-1]) if w.endswith("/*") else mime == w) for w in wanted)
    return [p.name for p in files if wanted and not fits(p)]

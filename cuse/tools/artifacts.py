"""publish: a self-contained page written into <workdir>/artifacts/, shown by the app in a sandboxed
frame (internal notes section 10). Off by default: the "artifacts" tool set is
not in config.DEFAULT_TOOLSETS. The page is never run by cuse; the app serves it with a strict CSP."""
from __future__ import annotations

import re
from pathlib import Path

from .. import limits as catalogue, platform_paths
from ..types import Context, Tool, ToolResult
from .files import safe
from .registry import params, register

FOLDER = "artifacts"


def _plain(title) -> str:
    """The title is plain text; a model often passes it HTML-escaped ("Veg &amp; Nuts")."""
    import html
    return html.unescape(str(title or "")).strip()


def _slug(title: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", _plain(title).lower()).strip("-")[:40].strip("-")
    return s or "page"


def _target(args: dict, ctx: Context) -> Path:
    folder = Path(ctx.workdir).resolve() / FOLDER
    slug, n = _slug(str(args.get("title", ""))), 1
    while (folder / f"{slug}-{n}.html").exists():
        n += 1
    return folder / f"{slug}-{n}.html"


def publish_facts(args: dict, ctx: Context) -> dict:
    if platform_paths.away(ctx.workdir):          # not looked at before the verdict (issue 114)
        return {"path": str(platform_paths.resolved(ctx.workdir) / FOLDER / f"{_slug(str(args.get('title', '')))}-1.html"), "exists": True}
    p = _target(args, ctx)
    return {"path": str(p), "exists": False}


@safe("Check that the working folder may be written.")
def publish(args: dict, ctx: Context) -> ToolResult:
    title = _plain(args.get("title"))[:120] or "Untitled"
    html = str(args.get("html") or "")
    data = html.encode("utf-8")
    if not html.strip():
        return ToolResult("html is empty: give a whole page.", ok=False)
    cap = catalogue.get(ctx.config, "artifacts.max_bytes")     # None: no limit (the default)
    if cap and len(data) > cap:
        return ToolResult(f"the page is {len(data)} bytes; the limit is {cap} ({cap / 1024 / 1024:g} MB, "
                          f"Settings › Limits). Make it smaller (inline only what it needs) and call publish "
                          f"again.", ok=False)
    p = _target(args, ctx)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    ctx.session.append("artifact", title=title, path=str(p), name=p.name)
    return ToolResult(f"published {p}. The app shows it in a sandboxed frame without network access.",
                      changed=True, data={"path": str(p), "title": title})


register(Tool(
    name="publish",
    description="Publish a self-contained HTML page (inline CSS and JS, images as data: URLs, no network) "
                "that the person can open in the app. Up to 2 MB. Saved in the working folder's artifacts/.",
    parameters=params({"title": {"type": "string", "description": "A short title for the page."},
                       "html": {"type": "string", "description": "The whole page, one self-contained document."}}),
    run=publish, toolset="artifacts", effect="write", facts=publish_facts))

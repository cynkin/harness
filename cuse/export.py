"""A session as one HTML page (docs/designs/session-tree.md).

    text = html(session, result_chars=4000)
    path = write(session)                 # <session>/session.html

Self-contained: inline CSS, no script, no outside link. Every piece of text is escaped. It
writes only what the log holds: secrets the person gave are already masked there, and the
session's held values are never read. Images are left out (the log describes them).
"""
from __future__ import annotations

import html as _html
import json
import time
from pathlib import Path

CSS = """
body{font:15px/1.5 system-ui,Segoe UI,sans-serif;max-width:920px;margin:2rem auto;padding:0 1rem;
background:#14110f;color:#ece4d8}
h1{font-size:1.3rem;margin:0 0 .3rem}.meta{color:#a39888;font-size:.85rem;margin-bottom:1.5rem}
.row{margin:.7rem 0;padding:.6rem .8rem;border-radius:6px;background:#1d1916}
.user{border-left:3px solid #d9a35b}.assistant{border-left:3px solid #7fa3c9}
.tool{border-left:3px solid #6e8f6a}.tool.fail{border-left-color:#c96a5b}
.quiet{background:none;color:#8a8071;font-size:.85rem;padding:.2rem .8rem}
.end{border:1px solid #d9a35b}.label{font-size:.75rem;text-transform:uppercase;letter-spacing:.05em;
color:#a39888}pre{white-space:pre-wrap;word-break:break-word;margin:.3rem 0 0;
font:13px/1.45 ui-monospace,Consolas,monospace}
.tl{margin:.15rem 0;position:relative;height:1.3rem;background:#1d1916;border-radius:3px;overflow:hidden}
.tl i{position:absolute;top:0;bottom:0;background:#6e8f6a;min-width:2px}.tl i.bad{background:#c96a5b}
.tl span{position:relative;padding-left:.4rem;font-size:.75rem;white-space:nowrap}
table.tot{border-collapse:collapse;margin-top:.8rem;font-size:.85rem}
.tot td,.tot th{padding:.1rem .8rem .1rem 0;text-align:left}
"""
MAX_TIMELINE = 2000


def _e(text) -> str:
    return _html.escape(str(text if text is not None else ""), quote=True)


def _cut(text: str, n: int, where: str) -> str:
    text = str(text or "")
    if n and len(text) > n:
        return text[:n] + f"\n… {len(text) - n} more characters in {where}"
    return text


def _args(args) -> str:
    try:
        return json.dumps(args, ensure_ascii=False, indent=1, default=str)
    except (TypeError, ValueError):
        return str(args)


def timeline(session) -> list[dict]:
    """One row per model call and tool call: kind, name, start (seconds from the first event),
    seconds, ok. An event is written when its call ends, so it began `seconds` earlier; one
    with no duration gets the gap to the next event, or 0."""
    events = session.events()
    stamps = [e.get("t") for e in events if isinstance(e.get("t"), (int, float))]
    if not stamps:
        return []
    t0 = stamps[0]
    rows = []
    for i, e in enumerate(events):
        kind = {"assistant": "model", "tool": "tool"}.get(e.get("type"))
        t = e.get("t")
        if not kind or not isinstance(t, (int, float)):
            continue
        sec = e.get("seconds")
        if not isinstance(sec, (int, float)) or isinstance(sec, bool):
            nxt = next((x.get("t") for x in events[i + 1:] if isinstance(x.get("t"), (int, float))), None)
            sec = max(0.0, nxt - t) if nxt is not None else 0.0
            start = t - t0
        else:
            sec = max(0.0, float(sec))
            start = max(0.0, t - sec - t0)
        name = e.get("name") if kind == "tool" else (e.get("model") or "model")
        rows.append({"kind": kind, "name": str(name or kind), "start": round(start, 3),
                     "seconds": round(sec, 3), "ok": bool(e.get("ok", True))})
    return rows


def totals(rows: list[dict]) -> list[dict]:
    """Per tool name: calls, total seconds, failures (tool rows only)."""
    out: dict[str, dict] = {}
    for r in rows:
        if r["kind"] != "tool":
            continue
        t = out.setdefault(r["name"], {"name": r["name"], "calls": 0, "seconds": 0.0, "failures": 0})
        t["calls"] += 1
        t["seconds"] = round(t["seconds"] + r["seconds"], 3)
        t["failures"] += 0 if r["ok"] else 1
    return sorted(out.values(), key=lambda t: -t["seconds"])


def timeline_text(session) -> str:
    rows = timeline(session)
    if not rows:
        return "No calls in this session."
    lines = [f"+{r['start']:.1f}s  {r['seconds']:.1f}s  {r['kind']}  {r['name']}  "
             f"{'ok' if r['ok'] else 'failed'}" for r in rows]
    lines.append("")
    lines += [f"{t['name']}  {t['calls']} calls  {t['seconds']:.1f}s  {t['failures']} failed"
              for t in totals(rows)]
    return "\n".join(lines)


def _timeline_html(session) -> str:
    rows = timeline(session)
    if not rows:
        return ""
    span = max(r["start"] + r["seconds"] for r in rows) or 1.0
    out = ['<h2 class="label">Timeline</h2>']
    for r in rows[:MAX_TIMELINE]:
        left = min(100.0, r["start"] / span * 100)
        width = min(100.0 - left, r["seconds"] / span * 100)
        out.append(f'<div class="tl"><i class="{"" if r["ok"] else "bad"}" '
                   f'style="left:{left:.2f}%;width:{width:.2f}%"></i>'
                   f'<span>{_e(r["name"])} {r["seconds"]:.1f}s</span></div>')
    if len(rows) > MAX_TIMELINE:
        out.append(f'<div class="row quiet">{len(rows) - MAX_TIMELINE} more not shown</div>')
    out.append('<table class="tot"><tr><th>Tool</th><th>Calls</th><th>Seconds</th><th>Failures</th></tr>')
    for t in totals(rows):
        out.append(f'<tr><td>{_e(t["name"])}</td><td>{t["calls"]}</td><td>{t["seconds"]:.1f}</td>'
                   f'<td>{t["failures"]}</td></tr>')
    out.append("</table>")
    return "\n".join(out)


def html(session, result_chars: int = 4000) -> str:
    events = session.events()
    where = str(Path(session.dir) / "events.jsonl")
    goal = session.goal
    started = next((e.get("t") for e in events if e.get("type") == "start"), None)
    when = time.strftime("%d %b %Y %H:%M", time.localtime(started)) if started else ""
    rows: list[str] = []
    for e in events:
        kind = e.get("type")
        if kind == "user":
            text = e.get("request") or e.get("content")
            rows.append(f'<div class="row user"><div class="label">Request</div><pre>{_e(text)}</pre></div>')
        elif kind == "assistant":
            msg = e.get("message") or {}
            text = msg.get("content") if isinstance(msg, dict) else ""
            if text:
                rows.append(f'<div class="row assistant"><div class="label">Agent</div><pre>{_e(text)}</pre></div>')
        elif kind in ("tool", "substep"):
            ok = e.get("ok", True)
            label = f"{_e(e.get('name'))}" + ("" if ok else " (failed)") + (" — inside a step" if kind == "substep" else "")
            body = _cut(e.get("content"), result_chars, e.get("saved") or where)
            rows.append(f'<div class="row tool{"" if ok else " fail"}"><div class="label">{label}</div>'
                        f'<pre>{_e(_args(e.get("args")))}</pre><pre>{_e(body)}</pre></div>')
        elif kind == "reminder":
            rows.append(f'<div class="row quiet">harness: {_e(_cut(e.get("content"), 400, where))}</div>')
        elif kind == "fork":
            rows.append(f'<div class="row quiet">forked from {_e(e.get("source"))} at event {_e(e.get("at"))}</div>')
        elif kind == "end":
            usage = e.get("usage") or {}
            cost = usage.get("cost")
            facts = f"{_e(e.get('status'))} · {_e(e.get('steps'))} steps · {_e(e.get('seconds'))} s" + \
                    (f" · ${float(cost):.4f}" if cost else "")
            rows.append(f'<div class="row end"><div class="label">End: {facts}</div>'
                        f'<pre>{_e(e.get("answer"))}</pre></div>')
    return ("<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
            f"<title>{_e(goal[:80])}</title><style>{CSS}</style></head><body>"
            f"<h1>{_e(goal)}</h1><div class=\"meta\">Session {_e(session.id)} · {_e(when)}</div>"
            + "\n".join(rows) + _timeline_html(session) + "</body></html>\n")


def write(session, out: Path | None = None, result_chars: int = 4000) -> Path:
    path = Path(out) if out else Path(session.dir) / "session.html"
    path.write_text(html(session, result_chars), encoding="utf-8")
    return path

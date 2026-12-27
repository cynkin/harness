"""browser_devtools: the page's console, network, one response body, load timings and a trace
(docs/designs/browser-devtools.md).

Read-only, over the CDP connection the browser tools already hold. Capture (Runtime, Log and
Network enabled for the tab) starts on the first console, network or response call; agent/web/
cdp.py keeps the recorded events by session. Headers and cookies are shown only with [limits]
devtools.headers on (off by default).
"""
from __future__ import annotations

import json

from .. import limits
from ..types import Context, Tool, ToolResult
from . import browser as web
from . import browser_trace
from .registry import params, register

ACTIONS = ("console", "network", "response", "performance", "heap", "trace")
TEXT_TYPES = ("json", "text", "javascript", "xml", "html", "csv")


def _events(page) -> list[dict]:
    return list(getattr(page.cdp, "events", {}).get(page.session, ()))


def _start(page, ctx: Context) -> bool:
    """Turn capture on for this tab; True when it was off (nothing seen yet)."""
    on = ctx.state.setdefault("devtools_on", set())
    if page.session in on:
        return False
    for method in ("Runtime.enable", "Log.enable", "Network.enable"):
        try:
            page.call(method)
        except Exception:
            pass
    on.add(page.session)
    return True


def _drain(page) -> None:
    """Events that came while no call waited are read by the next call: make one."""
    try:
        page.call("Runtime.evaluate", expression="0", returnByValue=True)
    except Exception:
        pass


def _cut(text, n: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def _arg(a: dict) -> str:
    if "value" in a:
        v = a["value"]
        return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
    return str(a.get("description") or a.get("type") or "")


def _console(events: list[dict], word: str) -> list[str]:
    lines = []
    for e in events:
        m, p = e["method"], e["params"]
        if m == "Runtime.consoleAPICalled":
            text = " ".join(_arg(a) for a in p.get("args", []))
            frame = ((p.get("stackTrace") or {}).get("callFrames") or [{}])[0]
            where = f"{frame.get('url', '')}:{frame.get('lineNumber', 0) + 1}" if frame.get("url") else ""
            lines.append(f"{p.get('type', 'log')}: {_cut(text, 500)}" + (f"  ({_cut(where, 120)})" if where else ""))
        elif m == "Runtime.exceptionThrown":
            d = p.get("exceptionDetails") or {}
            text = (d.get("exception") or {}).get("description") or d.get("text") or "exception"
            where = f"{d.get('url', '')}:{d.get('lineNumber', 0) + 1}" if d.get("url") else ""
            lines.append(f"uncaught error: {_cut(text, 500)}" + (f"  ({_cut(where, 120)})" if where else ""))
        elif m == "Log.entryAdded":
            entry = p.get("entry") or {}
            lines.append(f"{entry.get('level', 'info')} ({entry.get('source', 'browser')}): {_cut(entry.get('text'), 500)}"
                         + (f"  ({_cut(entry.get('url'), 120)})" if entry.get("url") else ""))
    return [l for l in lines if not word or word.lower() in l.lower()]


def _requests(events: list[dict]) -> dict:
    """requestId -> {method, url, type, status, mime, size, failed}, in the order first seen."""
    reqs: dict[str, dict] = {}
    for e in events:
        m, p = e["method"], e["params"]
        rid = p.get("requestId")
        if not rid:
            continue
        r = reqs.setdefault(rid, {"method": "", "url": "", "type": "", "status": None, "mime": "", "size": None,
                                  "failed": ""})
        if m == "Network.requestWillBeSent":
            req = p.get("request") or {}
            r.update(method=req.get("method", ""), url=req.get("url", ""), type=p.get("type", r["type"]),
                     sent=req.get("headers") or {})
        elif m == "Network.responseReceived":
            res = p.get("response") or {}
            r.update(status=res.get("status"), mime=res.get("mimeType", ""), type=p.get("type", r["type"]),
                     got=res.get("headers") or {})
        elif m == "Network.loadingFinished":
            r["size"] = p.get("encodedDataLength")
        elif m == "Network.loadingFailed":
            r["failed"] = p.get("errorText") or "failed"
    return reqs


def _ids(ctx: Context, page) -> dict:
    """Short ids (r1, r2 ...) for this tab's request ids, kept for the run."""
    return ctx.state.setdefault("devtools_ids", {}).setdefault(page.session, {})


def _short(ctx, page, rid: str) -> str:
    ids = _ids(ctx, page)
    for short, full in ids.items():
        if full == rid:
            return short
    short = f"r{len(ids) + 1}"
    ids[short] = rid
    return short


def _heap(page) -> str:
    """The page's JavaScript heap (multimodal/compare-four: devtools extras), after a garbage
    collection so the number is what the page really holds."""
    mb = lambda b: f"{(b or 0) / 1048576:.1f} MB"
    try:
        page.call("HeapProfiler.collectGarbage")
    except Exception:  # noqa: BLE001 - the number is still useful without it
        pass
    used = page.call("Runtime.getHeapUsage")
    nodes = page.call("Runtime.evaluate", returnByValue=True,
                      expression="document.getElementsByTagName('*').length").get("result", {}).get("value")
    return (f"JavaScript heap: {mb(used.get('usedSize'))} used of {mb(used.get('totalSize'))}"
            + (f"; {nodes} elements in the page" if nodes is not None else "") + ".")


def _performance(page) -> str:
    nav = page.call("Runtime.evaluate", returnByValue=True, expression=(
        "(()=>{const n=performance.getEntriesByType('navigation')[0];if(!n)return null;"
        "const r=x=>Math.round(x);return {dns:r(n.domainLookupEnd-n.domainLookupStart),"
        "connect:r(n.connectEnd-n.connectStart),first_byte:r(n.responseStart-n.requestStart),"
        "dom_ready:r(n.domContentLoadedEventEnd),load:r(n.loadEventEnd),transfer:n.transferSize}})()"))
    big = page.call("Runtime.evaluate", returnByValue=True, expression=(
        "performance.getEntriesByType('resource').map(e=>[e.name,Math.round(e.transferSize||0),"
        "Math.round(e.duration)]).sort((a,b)=>b[1]-a[1]).slice(0,10)"))
    try:
        page.call("Performance.enable")
        metrics = {m["name"]: m["value"] for m in page.call("Performance.getMetrics").get("metrics", [])}
    except Exception:
        metrics = {}
    lines = []
    n = (nav.get("result") or {}).get("value")
    if n:
        lines.append("load (ms): " + ", ".join(f"{k} {v}" for k, v in n.items() if k != "transfer")
                     + (f"; page {n['transfer']} bytes" if n.get("transfer") else ""))
    keep = ("Nodes", "JSEventListeners", "JSHeapUsedSize", "JSHeapTotalSize", "LayoutDuration", "ScriptDuration",
            "TaskDuration", "Documents", "Frames")
    if metrics:
        lines.append("metrics: " + ", ".join(f"{k} {round(metrics[k], 3)}" for k in keep if k in metrics))
    for url, size, ms in (big.get("result") or {}).get("value") or []:
        lines.append(f"  {size:>9} bytes {ms:>6} ms  {_cut(url, 160)}")
    return "\n".join(lines) or "no timings: the page has not loaded"


def _trace(ctx: Context, page) -> ToolResult:
    """The first call starts a trace of this tab, the next one ends it, saves it and sums it up."""
    going = ctx.state.pop("devtools_trace", None)
    if going is None:
        if getattr(page, "shared", False) or getattr(page, "cdp", None) is None:     # everyday, or cuse's extension
            return ToolResult("A trace is not taken in the person's own browser: it could hold their other tabs. Open "
                              "the page in cuse's own browser for one.", ok=False)
        t = browser_trace.Trace(page)
        t.start()
        ctx.state["devtools_trace"] = t
        return ToolResult(f"A trace of this tab is running; it stops by itself after {browser_trace.SECONDS:g} s. Act or "
                          "reload the page now, then call browser_devtools with trace again for the result.", changed=False)
    try:
        events = going.finish(ctx.cancel)
    except browser_trace.TraceError as e:
        return ToolResult(f"The trace was lost: {e}. Call trace again to start another.", ok=False)
    events = browser_trace.clean(events, headers=bool(int(limits.value(ctx.config, "devtools.headers") or 0)))
    text = browser_trace.summary(events, going.target)
    path = browser_trace.save(events, ctx.workdir)
    from ..gate import made_by_tool
    made_by_tool(ctx, path)
    notes = ([f"it stopped by itself after {browser_trace.SECONDS:g} s"] if going.by_itself else []) + \
            (["the browser's buffer was full, so its end is missing"] if going.full else []) + \
            ([f"it was cut at {browser_trace.MAX_BYTES / 1048576:.0f} MB"] if going.cut else [])
    return ToolResult(text + ("\nnote: " + "; ".join(notes) if notes else "")
                      + f"\nraw trace ({path.stat().st_size / 1048576:.1f} MB, for Chrome's Performance panel): {path}",
                      changed=False, data={"new": True})


def _seen(ctx: Context, page, args: dict, text: str) -> ToolResult:
    """A console or network list; data["new"] when it differs from the last one for the same call,
    so the loop's stall check does not take a repeat that found new events for being stuck."""
    last = ctx.state.setdefault("devtools_last", {})
    key = (page.session, json.dumps(args, sort_keys=True))
    new = key in last and last[key] != text
    last[key] = text
    return ToolResult(text, changed=False, data={"new": True} if new else {})


def browser_devtools(args: dict, ctx: Context) -> ToolResult:
    action = str(args.get("action") or "").lower()
    if action not in ACTIONS:
        return ToolResult(f"action is {action!r}: use one of {', '.join(ACTIONS)}.", ok=False)
    page = web._page(ctx)
    if page is None:
        return ToolResult("No page is open: open one with browser_open first.", ok=False)
    if action == "performance":
        return ToolResult(_performance(page), changed=False)
    if action == "heap":
        return ToolResult(_heap(page), changed=False)
    if action == "trace":
        return _trace(ctx, page)
    if _start(page, ctx):
        return _seen(ctx, page, args, "Capture is on for this tab from now: its console and network are recorded. Act "
                          "or reload the page, then call browser_devtools again.")
    _drain(page)
    events, word = _events(page), str(args.get("filter") or "").strip()
    if action == "console":
        lines = _console(events, word)
        return _seen(ctx, page, args, "\n".join(lines[-100:]) or "no console messages since capture began")
    reqs = _requests(events)
    if action == "network":
        rows = []
        for rid, r in reqs.items():
            line = (f"{_short(ctx, page, rid)} {r['method'] or '?'} {r['status'] if r['status'] is not None else '…'} "
                    f"{r['type'] or ''} {r['size'] if r['size'] is not None else ''} {_cut(r['url'], 200)}"
                    + (f"  FAILED: {r['failed']}" if r["failed"] else ""))
            if not word or word.lower() in line.lower():
                rows.append(" ".join(line.split()))
        return _seen(ctx, page, args, "\n".join(rows[-150:]) or "no requests since capture began")
    short = str(args.get("id") or "").strip()
    rid = _ids(ctx, page).get(short)
    if not rid:
        return ToolResult(f"No request {short!r}: call browser_devtools with action network for the ids.", ok=False)
    r = reqs.get(rid, {})
    if r.get("mime") and not any(t in r["mime"] for t in TEXT_TYPES):
        return ToolResult(f"{short} is {r['mime']}, not text: its body is not shown.", ok=False)
    try:
        body = page.call("Network.getResponseBody", requestId=rid)
    except Exception as e:
        return ToolResult(f"The body of {short} is no longer held by the browser ({e}).", ok=False)
    if body.get("base64Encoded"):
        return ToolResult(f"{short} has a binary body: it is not shown.", ok=False)
    n = int(limits.value(ctx.config, "devtools.body_chars") or 0) or 20_000
    text = str(body.get("body") or "")
    more = f"\n… {len(text) - n} more characters" if len(text) > n else ""
    return ToolResult(f"{short} {r.get('status')} {_cut(r.get('url'), 200)}\n{_headers(ctx, r)}{text[:n]}{more}",
                      changed=False)


def _headers(ctx: Context, r: dict) -> str:
    """The request's and the response's headers, cookies included, only with [limits]
    devtools.headers on (off by default: they can hold sign-in cookies and tokens)."""
    if not int(limits.value(ctx.config, "devtools.headers") or 0):
        return ""

    def block(title: str, h: dict) -> str:
        return f"{title}:\n" + "".join(f"  {k}: {_cut(v, 500)}\n" for k, v in sorted(h.items())) if h else ""
    return block("request headers", r.get("sent") or {}) + block("response headers", r.get("got") or {}) + "body:\n"


register(Tool(
    name="browser_devtools",
    description="The open tab's developer view. action 'console': its console messages and script errors; "
                "'network': its requests (ids, status, type, size, URL; failures); 'response': the body of one "
                "request by `id` from network (often the page's data, as JSON); 'performance': load timings, "
                "page metrics and the largest files; 'heap': the JavaScript heap after a garbage collection; 'trace': a performance trace, one call to start it and, after you "
                "act or reload, one to end it (long tasks, layout shifts, main-thread time, largest paint). Capture starts on the first console/network call, so act "
                "or reload after it. `filter`: keep lines with this word.",
    parameters=params({"action": {"type": "string", "enum": list(ACTIONS)},
                       "id": {"type": "string", "description": "a request id from network, for response"},
                       "filter": {"type": "string"}}, ("id", "filter")),
    run=web._safe("browser_devtools", browser_devtools), toolset="browser", effect="read",
    available=web.available))

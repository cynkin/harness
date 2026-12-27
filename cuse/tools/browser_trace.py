"""A performance trace of the open tab, for browser_devtools' action 'trace'
(docs/designs/browser-devtools.md, "Performance trace").

`Trace.start()` begins it and `finish()` ends it; in between the run acts or reloads. A trace runs on
a connection of its own to the same browser (as the browser pane's does), so it works whoever drives
the page, cuse or control, and a thread ends it at SECONDS when nobody else does. The browser stops
recording at BUFFER_KB, and at most MAX_BYTES of it are read.

`summary()` is what the model gets; the raw events go to a file that Chrome's own Performance panel
opens. Both are made of the events as clean() leaves them: no URL's query, fragment, user or password,
no details a page gave its own marks, and no headers, cookies or posted data unless [limits]
devtools.headers is on.
"""
from __future__ import annotations

import functools
import json
import re
import threading
import time
from pathlib import Path

from agent.web.cdp import CDP

SECONDS = 30.0                          # a trace nobody ended stops here
BUFFER_KB = 64 * 1024                   # what the browser records before it stops
MAX_BYTES = 40 * 1024 * 1024            # what is read of it, and so the largest file
READ_SECONDS = 60.0                     # how long finish() waits for the trace to arrive
PIECE = 1024 * 1024
LONG_MS = 50                            # a task longer than this holds up input (the web's own measure)
SHOWN = 5                               # long tasks listed
CATEGORIES = ["devtools.timeline", "disabled-by-default-devtools.timeline", "loading", "blink.user_timing", "v8.execute"]
_HEADERS = re.compile(r"header|cookie|post_?data", re.I)
_DETAIL = "detail"                      # what a page attached to performance.mark or measure
# In any string, also inside a longer one and with JSON's escaped slashes. The page chooses these texts,
# so each step passes over one once: no pattern here may look ahead from many places.
_CONTENT = re.compile(r"\b(data:|javascript:).*", re.I | re.S)      # what such a URL holds, and all after it
_USER = re.compile(r"((?:\\?/){2})[^\s/\\?#]*@")                    # user:password@
_WORD = re.compile(r"\S+")

KINDS = (
    ("garbage collection", re.compile(r"GC(Event)?$|^V8\.GC|^BlinkGC")),
    ("style and layout", re.compile(r"^(UpdateLayoutTree|RecalculateStyles|Layout|InvalidateLayout|HitTest|IntersectionObserverController::.*)$")),
    ("paint", re.compile(r"^(Paint|PrePaint|PaintSetup|PaintImage|Layerize|Commit|CompositeLayers|UpdateLayer|UpdateLayerTree|RasterTask|ImageDecodeTask|Decode Image|Decode LazyPixelRef)$")),
    ("parsing", re.compile(r"^(ParseHTML|ParseAuthorStyleSheet)$")),
    ("script", re.compile(r"^(EvaluateScript|FunctionCall|EventDispatch|TimerFire|FireAnimationFrame|FireIdleCallback|RunMicrotasks|XHRReadyStateChange|XHRLoad|"
                          r"v8\.(compile|run|evaluateModule|compileModule|callFunction|produceCache)|V8\.(Execute|RunMicrotasks))$")),
)
ORDER = ("script", "style and layout", "paint", "parsing", "garbage collection", "other")


class TraceError(RuntimeError):
    """The trace could not be made; the message is one line for the model."""


class Trace:
    def __init__(self, page):
        self.url, self.target = page.cdp.url, page.target
        self.cdp = self.session = None
        self.text, self.full, self.cut, self.by_itself, self.error = "", False, False, False, None
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True, name="browser-trace")

    def start(self) -> None:
        self.cdp = CDP(self.url)
        try:
            self.session = self.cdp.call("Target.attachToTarget", targetId=self.target, flatten=True)["sessionId"]
            self.cdp.call("Tracing.start", session=self.session, transferMode="ReturnAsStream", traceConfig={
                "recordMode": "recordUntilFull", "traceBufferSizeInKb": BUFFER_KB,
                "includedCategories": CATEGORIES, "excludedCategories": ["*"]})
        except Exception:
            self.cdp.close()
            raise
        self.thread.start()

    def _run(self) -> None:
        """From here on the connection is this thread's alone."""
        self.by_itself = not self.stop.wait(SECONDS)
        try:
            self.cdp.call("Tracing.end", session=self.session)
            done = self.cdp.wait("Tracing.tracingComplete", session=self.session, timeout=READ_SECONDS)
            self.full = bool(done.get("dataLossOccurred"))
            pieces, size, eof = [], 0, False
            while not eof and size < MAX_BYTES:
                got = self.cdp.call("IO.read", session=self.session, handle=done["stream"], size=PIECE)
                pieces.append(got.get("data") or "")
                size += len(pieces[-1])
                eof = bool(got.get("eof"))
            self.text, self.cut = "".join(pieces)[:MAX_BYTES], not eof or size > MAX_BYTES
        except Exception as e:                      # noqa: BLE001 - finish() says it
            self.error = (str(e).strip().splitlines() or [type(e).__name__])[0][:200]
        finally:
            try:
                self.cdp.close()                    # the stream, and a trace that did not end, go with it
            except Exception:                       # noqa: BLE001
                pass

    def finish(self, cancel=None) -> list[dict]:
        """End it and give its events. The person's Stop (`cancel`) ends the wait, not the thread: that
        one closes its connection by itself."""
        self.stop.set()
        until = time.monotonic() + READ_SECONDS
        while self.thread.is_alive() and time.monotonic() < until:
            if cancel is not None and cancel.is_set():
                raise TraceError("the run was stopped")
            self.thread.join(0.1)
        if self.thread.is_alive():
            raise TraceError(f"the browser did not hand the trace over in {READ_SECONDS:.0f} s")
        if self.error is not None:
            raise TraceError(self.error)
        return events_of(self.text)


def events_of(text: str) -> list[dict]:
    """The events of a trace; of one that was cut, those that came whole."""
    try:
        data = json.loads(text)
        found = data.get("traceEvents") if isinstance(data, dict) else data
        return [e for e in found or [] if isinstance(e, dict)]
    except ValueError:
        pass
    out, at, decode = [], text.find("[") + 1, json.JSONDecoder().raw_decode
    while at:
        while at < len(text) and text[at] in " \r\n\t,":
            at += 1
        try:
            e, at = decode(text, at)
        except ValueError:
            break
        if isinstance(e, dict):
            out.append(e)
    return out


@functools.lru_cache(maxsize=20_000)
def _clean_text(text: str) -> str:
    return _WORD.sub(_clean_word, _USER.sub(r"\1", _CONTENT.sub(r"\1", text)))


def _clean_word(m) -> str:
    """A word up to its query or fragment. A ? or # that ends it stays, and so does a # that is no
    URL's: with no / before it and no = after it ("#fff")."""
    word = m.group()
    at = word.find("?")
    if 0 <= at < len(word) - 1:
        word = word[:at]
    at, slash = word.find("#"), word.find("/")
    if 0 <= at and word.find("=", at) < 0:
        at = word.find("#", slash) if slash >= 0 else -1
    return word[:at] if 0 <= at < len(word) - 1 else word


@functools.lru_cache(maxsize=20_000)
def _is_header(key: str) -> bool:
    return bool(_HEADERS.search(key))


def clean(value, headers: bool = False):
    """The events without what a file in the person's project must not hold; `headers` keeps headers,
    cookies and posted data, the rest goes always."""
    if isinstance(value, str):
        return _clean_text(value) if ":" in value or "?" in value or "#" in value else value
    if isinstance(value, dict):
        return {clean(k): clean(v, headers) for k, v in value.items() if k != _DETAIL and (headers or not _is_header(k))}
    if isinstance(value, list):
        return [clean(v, headers) for v in value]
    return value


def save(events: list[dict], workdir) -> Path:
    folder = Path(workdir or ".") / ".cuse" / "traces"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / ".gitignore").write_text("*\n", encoding="utf-8")     # a trace names pages and paths: not into the project's git by accident
    path = folder / f"trace-{int(time.time() * 1000)}.json"
    path.write_text(json.dumps({"traceEvents": events}, separators=(",", ":"), ensure_ascii=False), encoding="utf-8", errors="replace")
    return path


# ---- the summary

def _data(e: dict) -> dict:
    d = (e.get("args") or {}).get("data") if isinstance(e.get("args"), dict) else None
    return d if isinstance(d, dict) else {}


def _main_threads(events, target) -> set:
    """The main threads of the processes that showed the page's own frame; every page's when none is named."""
    pids = set()
    for e in events:
        if e.get("name") == "TracingStartedInBrowser":
            pids |= {f.get("processId") for f in _data(e).get("frames") or [] if isinstance(f, dict) and f.get("frame") == target}
        elif e.get("name") == "FrameCommittedInBrowser" and _data(e).get("frame") == target:
            pids.add(_data(e).get("processId"))
    mains = {(e.get("pid"), e.get("tid")) for e in events if e.get("ph") == "M" and e.get("name") == "thread_name"
             and (e.get("args") or {}).get("name") == "CrRendererMain"}
    return {m for m in mains if m[0] in pids} or mains


def _kind(name: str):
    return next((k for k, pattern in KINDS if pattern.search(name)), None)


def _tasks(events, threads) -> list[dict]:
    """The top-level pieces of work: {ts, dur, kinds: kind -> own time, url}, in µs. Time inside a nested
    event counts for that event's kind, or for the kind around it when its name says nothing."""
    out, stack, thread = [], [], None
    work = [e for e in events if e.get("ph") == "X" and (e.get("pid"), e.get("tid")) in threads
            and isinstance(e.get("ts"), (int, float)) and isinstance(e.get("dur"), (int, float))]
    for e in sorted(work, key=lambda e: (str((e.get("pid"), e.get("tid"))), e["ts"], -e["dur"])):
        here = (e.get("pid"), e.get("tid"))
        if here != thread:
            stack, thread = [], here
        while stack and stack[-1][0] <= e["ts"]:
            stack.pop()
        if stack:
            end, around, task = stack[-1]
            dur = min(e["dur"], end - e["ts"])
            task["kinds"][around] -= dur
        else:
            dur, around = e["dur"], "other"
            task = {"ts": e["ts"], "dur": dur, "kinds": {}, "url": "", "url_dur": 0}
            out.append(task)
        kind = _kind(str(e.get("name"))) or around
        task["kinds"][kind] = task["kinds"].get(kind, 0) + dur
        url = _data(e).get("url")
        if isinstance(url, str) and url and dur > task["url_dur"]:
            task["url"], task["url_dur"] = url, dur
        stack.append((e["ts"] + dur, kind, task))
    return sorted(out, key=lambda t: t["ts"])


def _shifts(events) -> tuple[int, float]:
    """How many layout shifts came without input just before, and their score as the web measures it: the
    worst burst (shifts under 1 s apart, 5 s at most)."""
    found = sorted((e["ts"], float(_data(e).get("weighted_score_delta") or _data(e).get("score") or 0)) for e in events
                   if e.get("name") == "LayoutShift" and not _data(e).get("had_recent_input"))
    worst = burst = 0.0
    first = last = None
    for ts, score in found:
        if last is None or ts - last > 1_000_000 or ts - first > 5_000_000:
            burst, first = 0.0, ts
        burst, last = burst + score, ts
        worst = max(worst, burst)
    return len(found), worst


def _largest_paint(events, target) -> str:
    own = [e for e in events if e.get("name") == "largestContentfulPaint::Candidate"
           and ((e.get("args") or {}).get("frame") == target or _data(e).get("isOutermostMainFrame") is True)]
    starts = [e for e in events if e.get("name") == "navigationStart"]
    if own:
        last = max(own, key=lambda e: e["ts"])
        d, frame = _data(last), last["args"].get("frame")
        began = [s["ts"] for s in starts if (s.get("args") or {}).get("frame") == frame and s["ts"] <= last["ts"]
                 and _data(s).get("navigationId") == d.get("navigationId")]
        if began:
            what = ", ".join(str(v) for v in (d.get("nodeName"), d.get("type"), f"{d['size']} px²" if d.get("size") else "") if v)
            return f"{(last['ts'] - max(began)) / 1000:.0f} ms after the navigation" + (f" ({what})" if what else "")
    return "none seen (the page did not load during the trace: reload it while one runs)"


def _short(text: str, n: int = 160) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


def summary(events: list[dict], target: str) -> str:
    timed = [e for e in events if e.get("ph") != "M" and isinstance(e.get("ts"), (int, float)) and e["ts"] > 0]
    if not timed:
        return "The trace holds no events."
    zero = min(e["ts"] for e in timed)
    length = max(e["ts"] + (e["dur"] if isinstance(e.get("dur"), (int, float)) else 0) for e in timed) - zero
    ms = lambda us: f"{us / 1000:.0f}"
    tasks = _tasks(timed, _main_threads(events, target))
    kinds = {k: sum(t["kinds"].get(k, 0) for t in tasks) for k in ORDER}
    busy = sum(t["dur"] for t in tasks)
    lines = [f"recorded {length / 1e6:.1f} s",
             f"main thread: busy {ms(busy)} ms" + (": " + ", ".join(f"{k} {ms(v)}" for k, v in kinds.items() if v >= 500) if busy else "")]
    slow = [t for t in tasks if t["dur"] > LONG_MS * 1000]
    if slow:
        lines.append(f"long tasks (over {LONG_MS} ms): {len(slow)}, {ms(sum(t['dur'] for t in slow))} ms in all, "
                     f"{ms(sum(t['dur'] - LONG_MS * 1000 for t in slow))} ms of it past {LONG_MS} ms")
        for t in sorted(slow, key=lambda t: -t["dur"])[:SHOWN]:
            named = {k: v for k, v in t["kinds"].items() if k != "other"} or t["kinds"]
            lines.append(f"  at {ms(t['ts'] - zero)} ms: {ms(t['dur'])} ms, mostly {max(named, key=named.get)}"
                         + (f" ({_short(t['url'])})" if t["url"] else ""))
    else:
        lines.append(f"long tasks (over {LONG_MS} ms): none")
    n, score = _shifts(timed)
    lines.append(f"layout shifts: {n}, score {score:.3f} (under 0.1 is good)" if n else "layout shifts: none")
    lines.append("largest contentful paint: " + _largest_paint(timed, target))
    return "\n".join(lines)

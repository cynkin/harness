"""The read-only tools: everything the investigator can find out, and nothing else.

Each tool reads: the screen, a window's accessibility tree, a terminal's last
lines, a file, a folder, the processes, the network table, the event log, a
browser's console. None runs a command, clicks, types, or writes outside the
investigation's folder (tests/test_investigate.py checks this source for it).
Agent Y asks for evidence only by these names, with these arguments; there is
no tool that runs something it names.

Each returns {"text": what Agent Y reads, "files": [paths in the workspace]}.
"""
import ctypes
import ctypes.wintypes as wt
import fnmatch
import os
import platform
import re
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import psutil
from PIL import ImageGrab

from .. import clipboard, config
from ..native import stop
from . import redact

user32 = ctypes.windll.user32
dwmapi = ctypes.windll.dwmapi

TERMINAL_CLASSES = {"CASCADIA_HOSTING_WINDOW_CLASS", "ConsoleWindowClass"}
DIALOG_CLASS = "#32770"
ERRORISH = re.compile(r"(?i)\b(error|exception|traceback|failed|failure|fatal|crash(ed)?|denied|"
                      r"not responding|stopped working|status code|\b[45]\d\d\b|cannot|could not|unable)")
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".idea", ".vs", "$recycle.bin"}
UIA_SECONDS = 8                 # a window's tree read for at most this long
UIA_ELEMENTS = 1500


class Refused(Exception):
    """The request asked for something this investigator does not read."""


# ------------------------------------------------------------------ windows

def _title(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _class(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _cloaked(hwnd):
    value = ctypes.c_int(0)
    dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(value), ctypes.sizeof(value))   # DWMWA_CLOAKED
    return bool(value.value)


def _pid(hwnd):
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _proc_name(pid):
    try:
        return psutil.Process(pid).name()
    except psutil.Error:
        return "?"


def all_windows():
    """The visible top-level windows with a title, front to back."""
    found = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def each(hwnd, _):
        if user32.IsWindowVisible(hwnd) and not _cloaked(hwnd) and _title(hwnd).strip():
            r = wt.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            if r.right - r.left > 1 and r.bottom - r.top > 1:
                pid = _pid(hwnd)
                found.append({"hwnd": hwnd, "title": _title(hwnd).strip(), "class": _class(hwnd),
                              "pid": pid, "process": _proc_name(pid),
                              "rect": (r.left, r.top, r.right, r.bottom),
                              "minimised": bool(user32.IsIconic(hwnd)),
                              "not_responding": bool(user32.IsHungAppWindow(hwnd))})
        return True

    user32.EnumWindows(each, 0)
    return found


def find_window(words):
    """The frontmost window whose title or process holds every word of `words`."""
    wanted = [w for w in re.findall(r"\w+", (words or "").lower())]
    if not wanted:
        raise Refused("name the window: words from its title or its program's name")
    for w in all_windows():
        hay = f"{w['title']} {w['process']}".lower()
        if all(word in hay for word in wanted):
            return w
    raise Refused(f"no open window matches {words!r}; the 'windows' tool lists them")


def windows(ws, folder, args):
    lines = []
    for n, w in enumerate(all_windows(), 1):
        flags = [f for f, on in (("minimised", w["minimised"]), ("NOT RESPONDING", w["not_responding"]),
                                 ("dialog", w["class"] == DIALOG_CLASS)) if on]
        lines.append(f"{n}. '{w['title']}' - {w['process']} (pid {w['pid']}), at {w['rect']}"
                     + (f" [{', '.join(flags)}]" if flags else ""))
    return {"text": "Open windows, front to back:\n" + "\n".join(lines)}


# ------------------------------------------------------------------ screen

def _ocr(image, origin=(0, 0)):
    from ..native import ocr
    return "\n".join(t for t, _ in ocr.items(image, origin))


def screenshot(ws, folder, args):
    """The whole screen, a window (even behind others), or a region of the screen."""
    stop.refuse()
    if args.get("window"):
        w = find_window(args["window"])
        from .. import primitives
        drawn = None if w["minimised"] else primitives.window_pixels(w["hwnd"], steady=True)
        image = drawn[0] if drawn else ImageGrab.grab(bbox=w["rect"], all_screens=True)
        what = f"the window '{w['title']}' ({w['process']})" + (" - minimised, so its last place on screen"
                                                               if w["minimised"] else "")
    elif args.get("region"):
        left, top, right, bottom = (int(v) for v in args["region"])
        image = ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True)
        what = f"the screen region {left},{top} to {right},{bottom}"
    else:
        image = ImageGrab.grab(all_screens=True)
        what = "the whole screen"
    name = args.get("name") or re.sub(r"\W+", "_", what)[:50]
    path = ws.save_image(image, folder, f"{name}.png")
    if args.get("unread"):
        # The first sweep's picture of everything: kept for the person, its
        # text not sent, so other apps' contents (chats, mail) stay here.
        return {"text": f"Screenshot of {what} saved for the person as {path.name}; its text is not "
                        f"sent. Ask for a window's screenshot or window_text to read one window.",
                "files": [path]}
    text = _ocr(image)
    return {"text": f"Screenshot of {what}, {image.width}x{image.height}, saved as {path.name}. "
                    f"Text read from it (OCR):\n{text or '(no text found)'}",
            "files": [path]}


# ------------------------------------------------------------------ a window's own text

def _uia_lines(hwnd):
    import uiautomation as auto
    from ..native.window import _text_of
    root = auto.ControlFromHandle(hwnd)
    lines, count, start = [], 0, time.monotonic()

    def walk(element, depth):
        nonlocal count
        if count >= UIA_ELEMENTS or time.monotonic() - start > UIA_SECONDS or depth > 25:
            return
        try:
            children = element.GetChildren()
        except Exception:
            return
        for c in children:
            count += 1
            stop.often()
            try:
                ct = c.ControlTypeName.replace("Control", "").lower()
                name = (c.Name or "").strip()
                value = ""
                if ct in ("edit", "document", "text") or c.ClassName == "TermControl":
                    value = (_text_of(c) or "").strip()
                    value = value[-3000:] if c.ClassName == "TermControl" else value[:3000]
                if name or value:
                    state = "" if c.IsEnabled else " (disabled)"
                    lines.append(f"{'  ' * min(depth, 8)}{ct}: {name}{state}"
                                 + (f" = {value!r}" if value and value != name else ""))
            except Exception:
                continue
            walk(c, depth + 1)

    walk(root, 0)
    cut = count >= UIA_ELEMENTS or time.monotonic() - start > UIA_SECONDS
    return lines, cut


def window_text(ws, folder, args):
    """What a window shows in words: its accessibility tree's names and values."""
    stop.refuse()
    w = find_window(args.get("window"))
    head = f"Window '{w['title']}' - {w['process']} (pid {w['pid']})"
    if w["not_responding"]:
        return {"text": head + ": NOT RESPONDING, so its tree is not read (it would hang the read); "
                               "a screenshot shows what it last drew."}
    lines, cut = _uia_lines(w["hwnd"])
    errors = [l.strip() for l in lines if ERRORISH.search(l)]
    text = head + ":\n" + "\n".join(lines)
    if cut:
        text += "\n(the tree was cut: too large to read whole)"
    if len(lines) < 15 and not w["minimised"]:
        # A Chromium app (Electron, a WebView) gives its tree only to a
        # screen reader: what it draws is read by OCR instead.
        from .. import primitives
        drawn = primitives.window_pixels(w["hwnd"], steady=True)
        image = drawn[0] if drawn else ImageGrab.grab(bbox=w["rect"], all_screens=True)
        text += "\n\nIts accessibility tree is nearly empty; text read from its picture (OCR):\n" + _ocr(image)
    if errors:
        text = "Lines that look like errors:\n" + "\n".join(errors[:30]) + "\n\n" + text
    return {"text": text}


def terminals(ws, folder, args):
    """The last lines of every terminal window (Windows Terminal's open tab, consoles)."""
    import uiautomation as auto
    from ..native.window import _text_of
    keep = int(args.get("lines") or 80)
    out = []
    for w in all_windows():
        if w["class"] not in TERMINAL_CLASSES or w["not_responding"]:
            continue
        root = auto.ControlFromHandle(w["hwnd"])
        areas = []

        def find(element, depth):
            if depth > 12 or len(areas) >= 4:
                return
            for c in element.GetChildren():
                if c.ClassName == "TermControl" or c.ControlTypeName == "DocumentControl" \
                        or (w["class"] == "ConsoleWindowClass" and c.ControlTypeName == "EditControl"):
                    areas.append(c)
                else:
                    find(c, depth + 1)

        try:
            find(root, 0)
            texts = [_text_of(a) or "" for a in areas]
        except Exception as e:
            texts = [f"(could not be read: {e})"]
        if w["class"] == "ConsoleWindowClass" and not any(texts):
            texts = [_text_of(root) or ""]
        for t in texts:
            lines = [l.rstrip() for l in t.rstrip().splitlines()]
            out.append(f"=== '{w['title']}' ({w['process']}, pid {w['pid']}), last {keep} lines:\n"
                       + "\n".join(lines[-keep:]))
    return {"text": "\n\n".join(out) or "No terminal window is open."}


# ------------------------------------------------------------------ processes and system

def _proc_row(p):
    i = p.info
    mem = (i.get("memory_info").rss // 2**20) if i.get("memory_info") else 0
    cpu = (i.get("cpu_percent") or 0) / (psutil.cpu_count() or 1)     # of the whole machine
    return f"{i['pid']:>6}  {i['name'][:32]:<32} cpu {cpu:>5.1f}%  {mem:>6} MB  {i.get('status')}"


def processes(ws, folder, args):
    """The running processes: the busiest first, or those whose name holds `name`."""
    wanted = (args.get("name") or "").lower()
    procs = [p for p in psutil.process_iter(["pid", "name"]) if p.pid]     # not the idle process
    for p in procs:
        try:
            p.cpu_percent(None)
        except psutil.Error:
            pass
    time.sleep(0.5)
    rows = []
    for p in procs:
        try:
            p.info.update(p.as_dict(["cpu_percent", "memory_info", "status"]))
        except psutil.Error:
            continue
        if wanted and wanted not in (p.info["name"] or "").lower():
            continue
        rows.append(p)
    key = (lambda p: p.info.get("memory_info").rss if p.info.get("memory_info") else 0) \
        if args.get("sort") == "memory" else (lambda p: p.info.get("cpu_percent") or 0)
    rows.sort(key=key, reverse=True)
    limit = int(args.get("limit") or 25)
    return {"text": f"{len(rows)} processes{' named ' + repr(wanted) if wanted else ''}, "
                    f"by {'memory' if args.get('sort') == 'memory' else 'CPU'}:\n"
                    + "\n".join(_proc_row(p) for p in rows[:limit])}


def process(ws, folder, args):
    """One process in detail, by `pid` or `name` (up to 3 that match)."""
    if args.get("pid"):
        targets = [psutil.Process(int(args["pid"]))]
    else:
        name = (args.get("name") or "").lower()
        if not name:
            raise Refused("give the process's pid or name")
        targets = [p for p in psutil.process_iter(["name"]) if name in (p.info["name"] or "").lower()][:3]
        if not targets:
            raise Refused(f"no process is named like {name!r}")
    out = []
    for p in targets:
        with p.oneshot():
            def get(f, default="(not readable)"):
                try:
                    return f()
                except Exception:           # denied, gone, or no parent
                    return default
            lines = [f"pid {p.pid}: {get(p.name)}",
                     f"  program: {get(p.exe)}",
                     f"  command line: {redact.text(' '.join(get(p.cmdline, [])))}",
                     f"  working folder: {get(p.cwd)}",
                     f"  status: {get(p.status)}, started {time.ctime(get(p.create_time, 0))}",
                     f"  memory: {get(lambda: p.memory_info().rss // 2**20, '?')} MB, "
                     f"threads: {get(p.num_threads)}, cpu: {get(lambda: p.cpu_percent(0.3))}%",
                     f"  parent: {get(lambda: f'{p.parent().pid} {p.parent().name()}', 'none')}",
                     f"  children: {', '.join(f'{c.pid} {get(c.name)}' for c in get(p.children, [])) or 'none'}"]
            titles = [w["title"] for w in all_windows() if w["pid"] == p.pid]
            if titles:
                lines.append(f"  windows: {titles}")
            files = get(p.open_files, [])
            if files:
                lines.append("  open files: " + ", ".join(f.path for f in files[:30]))
            conns = get(lambda: p.net_connections("inet"), [])
            for c in conns[:20]:
                lines.append(f"  connection: {_conn(c)}")
        out.append("\n".join(lines))
    return {"text": "\n\n".join(out)}


def _conn(c):
    local = f"{c.laddr.ip}:{c.laddr.port}" if c.laddr else "-"
    remote = f"{c.raddr.ip}:{c.raddr.port}" if c.raddr else "-"
    return f"{c.type.name if hasattr(c.type, 'name') else c.type} {local} -> {remote} {c.status}"


def network(ws, folder, args):
    """The network connections: listening ports and open connections, of one process or all."""
    pid = int(args["pid"]) if args.get("pid") else None
    try:
        conns = psutil.net_connections("inet")
    except psutil.AccessDenied:
        conns = []
    rows = []
    for c in conns:
        if pid and c.pid != pid:
            continue
        rows.append(f"{c.pid or '-':>6} {_proc_name(c.pid) if c.pid else '?':<24} {_conn(c)}")
    rows.sort(key=lambda r: ("LISTEN" not in r, r))
    return {"text": f"{len(rows)} connections{f' of pid {pid}' if pid else ''}:\n" + "\n".join(rows[:150])}


def system(ws, folder, args):
    """The machine: Windows version, CPU, memory, disks, uptime, screens, Python."""
    vm, boot = psutil.virtual_memory(), psutil.boot_time()
    disks = []
    for part in psutil.disk_partitions():
        try:
            u = psutil.disk_usage(part.mountpoint)
            disks.append(f"{part.mountpoint} {u.free // 2**30} GB free of {u.total // 2**30} GB")
        except OSError:
            continue
    screen = ImageGrab.grab(all_screens=True).size
    lines = [f"Windows: {platform.platform()} ({platform.version()})",
             f"Machine: {platform.machine()}, {psutil.cpu_count(False)} cores / {psutil.cpu_count()} threads, "
             f"CPU busy {psutil.cpu_percent(0.5)}%",
             f"Memory: {vm.available // 2**20} MB free of {vm.total // 2**20} MB ({vm.percent}% used)",
             f"Disks: {'; '.join(disks)}",
             f"Up since: {time.ctime(boot)} ({(time.time() - boot) / 3600:.1f} h)",
             f"Screens (all together): {screen[0]}x{screen[1]}",
             f"Time zone: {time.tzname[0]}, now {time.ctime()}",
             f"Python here: {sys.version.split()[0]}"]
    return {"text": "\n".join(lines)}


# ------------------------------------------------------------------ event log

wevt = ctypes.WinDLL("wevtapi")
wevt.EvtQuery.restype = wt.HANDLE
wevt.EvtQuery.argtypes = [wt.HANDLE, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD]
wevt.EvtNext.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE), wt.DWORD, wt.DWORD,
                         ctypes.POINTER(wt.DWORD)]
wevt.EvtRender.argtypes = [wt.HANDLE, wt.HANDLE, wt.DWORD, wt.DWORD, ctypes.c_void_p,
                           ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD)]
wevt.EvtOpenPublisherMetadata.restype = wt.HANDLE
wevt.EvtOpenPublisherMetadata.argtypes = [wt.HANDLE, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, wt.DWORD]
wevt.EvtFormatMessage.argtypes = [wt.HANDLE, wt.HANDLE, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD,
                                  wt.DWORD, ctypes.c_void_p, ctypes.POINTER(wt.DWORD)]
wevt.EvtClose.argtypes = [wt.HANDLE]
EVENT_NS = {"e": "http://schemas.microsoft.com/win/2004/08/events/event"}
LEVELS = {"1": "critical", "2": "error", "3": "warning", "4": "information"}


def _render(event):
    used, count = wt.DWORD(), wt.DWORD()
    wevt.EvtRender(None, event, 1, 0, None, ctypes.byref(used), ctypes.byref(count))
    buf = ctypes.create_unicode_buffer(used.value // 2 + 1)
    if not wevt.EvtRender(None, event, 1, used, buf, ctypes.byref(used), ctypes.byref(count)):
        return None
    return buf.value


def _message(event, provider, publishers):
    if provider not in publishers:
        publishers[provider] = wevt.EvtOpenPublisherMetadata(None, provider, None, 0, 0)
    meta = publishers[provider]
    if not meta:
        return None
    used = wt.DWORD()
    wevt.EvtFormatMessage(meta, event, 0, 0, None, 1, 0, None, ctypes.byref(used))
    if not used.value:
        return None
    buf = ctypes.create_unicode_buffer(used.value + 1)
    if not wevt.EvtFormatMessage(meta, event, 0, 0, None, 1, used, buf, ctypes.byref(used)):
        return None
    return buf.value


def event_log(ws, folder, args):
    """Windows' own log of errors (Application or System), the newest first."""
    log = args.get("log") or "Application"
    if log not in ("Application", "System"):
        raise Refused("the logs read are Application and System")
    minutes = int(args.get("minutes") or 60)
    levels = "Level=1 or Level=2 or Level=3" if args.get("level") == "warning" else "Level=1 or Level=2"
    query = f"*[System[({levels}) and TimeCreated[timediff(@SystemTime) <= {minutes * 60000}]]]"
    provider_wanted = (args.get("provider") or "").lower()
    results = wevt.EvtQuery(None, log, query, 0x1 | 0x200)         # channel path, newest first
    if not results:
        return {"text": f"The {log} log could not be read here."}
    rows, publishers = [], {}
    try:
        handles = (wt.HANDLE * 16)()
        got = wt.DWORD()
        while len(rows) < int(args.get("limit") or 30) and wevt.EvtNext(results, 16, handles, 1000, 0,
                                                                      ctypes.byref(got)):
            for i in range(got.value):
                event = handles[i]
                try:
                    xml = _render(event)
                    root = ET.fromstring(xml) if xml else None
                    if root is None:
                        continue
                    s = root.find("e:System", EVENT_NS)
                    provider = s.find("e:Provider", EVENT_NS).get("Name")
                    if provider_wanted and provider_wanted not in provider.lower():
                        continue
                    when = s.find("e:TimeCreated", EVENT_NS).get("SystemTime", "")[:19].replace("T", " ")
                    level = LEVELS.get(s.findtext("e:Level", "", EVENT_NS), "?")
                    message = _message(event, provider, publishers) or " | ".join(
                        d.text or "" for d in root.iter(f"{{{EVENT_NS['e']}}}Data"))
                    rows.append(f"{when} UTC  {level}  {provider} (event {s.findtext('e:EventID', '', EVENT_NS)}):"
                                f" {' '.join((message or '').split())[:800]}")
                finally:
                    wevt.EvtClose(event)
    finally:
        wevt.EvtClose(results)
        for meta in publishers.values():
            if meta:
                wevt.EvtClose(meta)
    return {"text": f"{log} log, {'errors and warnings' if args.get('level') == 'warning' else 'errors'} "
                    f"in the last {minutes} minutes, newest first ({len(rows)}):\n" + "\n".join(rows)
                    or "none"}


# ------------------------------------------------------------------ files

def _readable(path):
    p = Path(os.path.expandvars(os.path.expanduser(str(path))))
    why = redact.refused(p)
    if why:
        raise Refused(why)
    return p


def _decode(data):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", "replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def read_file(ws, folder, args):
    """A text file: its last `tail` lines (the default, 200), or its first `head` lines."""
    p = _readable(args.get("path") or "")
    if not p.is_file():
        raise Refused(f"{p} is not a file")
    size = p.stat().st_size
    with open(p, "rb") as f:
        if args.get("head"):
            data = f.read(512 * 1024)
        else:
            f.seek(max(0, size - 512 * 1024))
            data = f.read()
    if b"\x00" in data[:4096] and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return {"text": f"{p}: a binary file of {size} bytes, not shown as text."}
    lines = _decode(data).splitlines()
    if args.get("head"):
        part, where = lines[:int(args["head"])], f"first {int(args['head'])} lines"
    else:
        n = int(args.get("tail") or 200)
        part, where = lines[-n:], f"last {n} lines"
    modified = time.ctime(p.stat().st_mtime)
    return {"text": f"{p} ({size} bytes, modified {modified}), {where}:\n" + redact.text("\n".join(part), p)}


def list_dir(ws, folder, args):
    """A folder's entries, newest first: name, size, when modified."""
    p = _readable(args.get("path") or "")
    if not p.is_dir():
        raise Refused(f"{p} is not a folder")
    pattern = args.get("pattern") or "*"
    rows = []
    for e in p.iterdir():
        if not fnmatch.fnmatch(e.name.lower(), pattern.lower()):
            continue
        try:
            st = e.stat()
        except OSError:
            continue
        rows.append((st.st_mtime, f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(st.st_mtime))}  "
                                  f"{'<dir>' if e.is_dir() else st.st_size:>10}  {e.name}"))
    rows.sort(reverse=True)
    return {"text": f"{p}, {len(rows)} entries, newest first:\n" + "\n".join(r for _, r in rows[:200])}


def _walk(root, limit=20000):
    seen = 0
    for top, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d.lower() not in SKIP_DIRS and not redact.refused(Path(top, d, "x"))]
        for name in files:
            seen += 1
            if seen > limit:
                return
            yield Path(top, name)


def recent_files(ws, folder, args):
    """Files changed in the last `minutes` under a folder: logs a bug just wrote."""
    root = _readable(args.get("path") or "")
    minutes = int(args.get("minutes") or 60)
    since = time.time() - minutes * 60
    pattern = (args.get("pattern") or "*").lower()
    rows = []
    for f in _walk(root):
        try:
            st = f.stat()
        except OSError:
            continue
        if st.st_mtime >= since and fnmatch.fnmatch(f.name.lower(), pattern) and not redact.refused(f):
            rows.append((st.st_mtime, f"{time.strftime('%H:%M:%S', time.localtime(st.st_mtime))} "
                                      f"{st.st_size:>10}  {f}"))
    rows.sort(reverse=True)
    return {"text": f"Files under {root} changed in the last {minutes} minutes ({len(rows)}):\n"
                    + "\n".join(r for _, r in rows[:60])}


def find_text(ws, folder, args):
    """Lines holding `text` (or the regex `regex`) in a file, or in the files under a folder."""
    root = _readable(args.get("path") or "")
    if args.get("regex"):
        needle = re.compile(args["regex"])
    elif args.get("text"):
        needle = re.compile(re.escape(args["text"]), re.I)
    else:
        raise Refused("give the text (or regex) to look for")
    glob = (args.get("glob") or "*").lower()
    files = [root] if root.is_file() else (f for f in _walk(root, 5000) if fnmatch.fnmatch(f.name.lower(), glob))
    hits = []
    for f in files:
        if redact.refused(f):
            continue
        try:
            if f.stat().st_size > 5 * 2**20:
                continue
            with open(f, "rb") as fh:
                data = fh.read()
        except OSError:
            continue
        if b"\x00" in data[:4096]:
            continue
        for n, line in enumerate(_decode(data).splitlines(), 1):
            if needle.search(line):
                hits.append(f"{f}:{n}: {redact.text(line.strip()[:300], f)}")
                if len(hits) >= 100:
                    break
        if len(hits) >= 100:
            break
    return {"text": f"{len(hits)} lines matching under {root}:\n" + "\n".join(hits)}


# ------------------------------------------------------------------ browser

BROWSERS = {"chrome": (r"%LOCALAPPDATA%\Google\Chrome\User Data", "chrome.exe"),
            "edge": (r"%LOCALAPPDATA%\Microsoft\Edge\User Data", "msedge.exe")}


def _devtools(browser):
    folder, exe = BROWSERS[browser]
    try:
        port, path = Path(os.path.expandvars(folder), "DevToolsActivePort").read_text().split()[:2]
        port = int(port)
    except (OSError, ValueError):
        return None
    try:
        held = {_proc_name(c.pid) for c in psutil.net_connections("tcp")
                if c.laddr and c.laddr.port == port and c.status == psutil.CONN_LISTEN}
    except psutil.AccessDenied:
        held = set()
    return f"ws://127.0.0.1:{port}{path}" if exe in held else None


def browser_console(ws, folder, args):
    """A browser tab's console messages and failed requests, read over the
    browser's own debugging port. With `seconds`, it also watches that long
    for new ones and for requests that fail (status 400 and up), while the
    bug is reproduced."""
    import json
    from websockets.sync.client import connect
    browser = (args.get("browser") or "chrome").lower()
    if browser not in BROWSERS:
        raise Refused("the browsers read are chrome and edge")
    url = _devtools(browser)
    if url is None:
        raise Refused(f"{browser}'s debugging port is not open: the person turns it on at "
                      f"chrome://inspect/#remote-debugging (or edge://inspect), then asks again")
    seconds = min(int(args.get("seconds") or 2), 90)
    words = (args.get("tab") or "").lower().split()
    ws_conn = connect(url, max_size=None, open_timeout=30)
    ids = iter(range(1, 10**6))
    pending = []

    def call(method, session=None, **params):
        msg_id = next(ids)
        ws_conn.send(json.dumps({"id": msg_id, "method": method, "params": params,
                                 **({"sessionId": session} if session else {})}))
        while True:
            m = json.loads(ws_conn.recv(timeout=30))
            if m.get("id") == msg_id:
                return m.get("result", {})
            pending.append(m)

    out = []
    try:
        tabs = [t for t in call("Target.getTargets")["targetInfos"] if t["type"] == "page"
                and not t["url"].startswith(("chrome://", "edge://", "devtools://"))]
        if words:
            tabs = [t for t in tabs if all(w in f"{t['title']} {t['url']}".lower() for w in words)]
        tabs = tabs[:3]
        if not tabs:
            raise Refused("no open tab matches; name the tab by words from its title or address")
        sessions = {}
        for t in tabs:
            s = call("Target.attachToTarget", targetId=t["targetId"], flatten=True)["sessionId"]
            sessions[s] = t
            for domain in ("Runtime", "Log", "Network"):
                call(f"{domain}.enable", session=s)
        print(f"  .. watching {browser}'s tab(s) for {seconds} s: reproduce the bug there now",
              file=sys.stderr)     # stdout is the MCP channel (server.py)
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            try:
                pending.append(json.loads(ws_conn.recv(timeout=max(0.05, deadline - time.monotonic()))))
            except TimeoutError:
                break
        lines = {s: [] for s in sessions}
        for m in pending:
            s, p, method = m.get("sessionId"), m.get("params", {}), m.get("method")
            if s not in lines:
                continue
            if method == "Runtime.consoleAPICalled":
                text = " ".join(str(a.get("value", a.get("description", ""))) for a in p.get("args", []))
                lines[s].append(f"console.{p.get('type')}: {text[:600]}")
            elif method == "Runtime.exceptionThrown":
                d = p.get("exceptionDetails", {})
                lines[s].append(f"uncaught: {d.get('text')} {d.get('exception', {}).get('description', '')[:800]}")
            elif method == "Log.entryAdded":
                e = p.get("entry", {})
                lines[s].append(f"log {e.get('level')}: {e.get('text', '')[:600]} {e.get('url', '')}")
            elif method == "Network.responseReceived" and p.get("response", {}).get("status", 0) >= 400:
                r = p["response"]
                lines[s].append(f"request failed: {r.get('status')} {r.get('statusText')} {r.get('url', '')[:300]}")
            elif method == "Network.loadingFailed":
                lines[s].append(f"request failed: {p.get('errorText')} ({p.get('type')})")
        for s, t in sessions.items():
            call("Target.detachFromTarget", sessionId=s)
            out.append(f"=== tab '{t['title']}' {t['url']}:\n" + ("\n".join(lines[s][-150:]) or "(nothing logged)"))
    finally:
        ws_conn.close()
    return {"text": "\n\n".join(out)}


# ------------------------------------------------------------------ the rest

def clipboard_text(ws, folder, args):
    text = clipboard.read()
    return {"text": f"The clipboard holds:\n{text}" if text else "The clipboard holds no text."}


def environment(ws, folder, args):
    """The environment's variable names, and the values of those asked for (secrets hidden)."""
    names = args.get("names") or ["PATH", "PYTHONPATH", "JAVA_HOME", "NODE_ENV", "TEMP", "USERPROFILE"]
    shown = [f"{n} = {redact.text(os.environ.get(n, '(not set)'))}" for n in names]
    return {"text": "Variables set: " + ", ".join(sorted(os.environ)) + "\n\n" + "\n".join(shown)}


TOOLS = {
    "windows": (windows, {}, "every open window, front to back, with its program and pid; flags NOT RESPONDING"),
    "screenshot": (screenshot, {"window": "words of its title or program (optional)",
                                "region": "[left, top, right, bottom] of the screen (optional)"},
                   "a picture of the screen, a window or a region; its text comes back read by OCR"),
    "window_text": (window_text, {"window": "words of its title or program"},
                    "every name and value in a window's accessibility tree: messages, fields, lists"),
    "terminals": (terminals, {"lines": "how many last lines (default 80)"},
                  "the last lines of every open terminal"),
    "processes": (processes, {"name": "part of a name (optional)", "sort": "cpu or memory", "limit": "n"},
                  "running processes with CPU and memory"),
    "process": (process, {"pid": "n", "name": "or part of its name"},
                "one process: program, command line, folder, files, connections, windows"),
    "network": (network, {"pid": "n (optional)"}, "listening ports and open connections"),
    "system": (system, {}, "Windows version, CPU, memory, disks, uptime"),
    "event_log": (event_log, {"log": "Application or System", "minutes": "n (default 60)",
                              "level": "error or warning", "provider": "part of the source's name (optional)"},
                  "Windows' event log: app crashes, service failures"),
    "read_file": (read_file, {"path": "full path", "tail": "last n lines (default 200)",
                              "head": "first n lines instead"}, "a text file such as a log or a config"),
    "list_dir": (list_dir, {"path": "full path", "pattern": "e.g. *.log (optional)"}, "a folder's entries"),
    "recent_files": (recent_files, {"path": "folder", "minutes": "n", "pattern": "e.g. *.log"},
                     "files changed lately under a folder"),
    "find_text": (find_text, {"path": "file or folder", "text": "words", "regex": "or a regex",
                              "glob": "e.g. *.py"}, "lines holding some text, with file and line number"),
    "browser_console": (browser_console, {"browser": "chrome or edge", "tab": "words of its title or address",
                                          "seconds": "watch this long while the bug is reproduced (max 90)"},
                        "a tab's console errors, uncaught exceptions and failed requests with status codes"),
    "clipboard": (clipboard_text, {}, "the text on the clipboard"),
    "environment": (environment, {"names": "[variable names]"}, "environment variables (secrets hidden)"),
}


def run(ws, folder, tool, args):
    """Collect one piece of evidence; never raises. Returns {"tool", "args", "text", "files"}."""
    args = args if isinstance(args, dict) else {}
    item = {"tool": tool, "args": args, "files": []}
    if tool not in TOOLS:
        item["text"] = (f"No tool '{tool}'. This investigator only reads, with these tools: "
                        f"{', '.join(TOOLS)}. It never runs commands.")
        return item
    try:
        got = TOOLS[tool][0](ws, folder, args)
        item["text"], item["files"] = got["text"], [str(p) for p in got.get("files", ())]
    except Refused as e:
        item["text"] = f"Not collected: {e}"
    except Exception as e:
        item["text"] = f"Not collected: {type(e).__name__}: {e}"
    item["text"] = redact.text(item["text"])
    if len(item["text"]) > config.EVIDENCE_CHARS:
        cut = config.EVIDENCE_CHARS
        item["text"] = item["text"][:cut // 3] + f"\n... ({len(item['text']) - cut} characters cut) ...\n" \
            + item["text"][-2 * cut // 3:]
    return item

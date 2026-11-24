"""Read speed: one window read through UI Automation, bulk (one cache request) against the old
element-by-element walk (docs/designs/computer-use-next.md item 1; head-to-head, section 9).

    python scripts/bench_reads.py [--apps excel,settings,calculator,electron,browser] [--n 10]

For each app: 10 cold reads (a new Window each time) and 10 warm reads (one Window read again),
bulk and walk, OCR off so only the tree is timed. Windows the script opens it closes again by
handle (WM_CLOSE); windows that were already open (an Electron app, a browser) are only read.
Prints a table and writes runs/bench_reads/<stamp>.json. Never prints a control's label: counts only.
"""
import argparse
import ctypes
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

os.environ.setdefault("CUSE_WINDOW_OCR", "0")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.native import bulk  # noqa: E402
from agent.native.window import Window, _pid, process_name  # noqa: E402

user32 = ctypes.windll.user32
EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def tops():
    out = []

    def each(h, _):
        if user32.IsWindowVisible(h) and user32.GetWindowTextLengthW(h) > 0 and not user32.GetWindow(h, 4):
            out.append(h)
        return True
    user32.EnumWindows(EnumProc(each), 0)
    return out


def title(h):
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(h, buf, 512)
    return buf.value


def wait_new(before, test, seconds=40):
    end = time.time() + seconds
    while time.time() < end:
        for h in tops():
            if h not in before and test(h):
                time.sleep(2.0)         # let it draw its controls
                return h
        time.sleep(0.3)
    return 0


def excel_book():
    path = Path(tempfile.gettempdir()) / "cuse_bench_reads.xlsx"
    if not path.exists():
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        for r in range(1, 31):
            for c in range(1, 16):
                ws.cell(r, c, r * c)
        wb.save(path)
    return path


def find_existing(names):
    for h in tops():
        if process_name(_pid(h)) in names:
            return h
    return 0


def open_app(app):
    """(hwnd, opened_by_us)."""
    before = set(tops())
    if app == "excel":
        os.startfile(str(excel_book()))
        return wait_new(before, lambda h: "cuse_bench_reads" in title(h), 90), True
    if app == "settings":
        os.startfile("ms-settings:")
        return wait_new(before, lambda h: title(h) == "Settings"), True
    if app == "calculator":
        subprocess.Popen(["calc.exe"])
        return wait_new(before, lambda h: title(h) == "Calculator"), True
    if app == "electron":
        return find_existing({"claude.exe", "code.exe", "slack.exe", "discord.exe", "whatsapp.root.exe"}), False
    if app == "browser":
        return find_existing({"chrome.exe", "msedge.exe"}), False
    raise SystemExit(f"unknown app {app}")


def window_for(hwnd):
    w = Window(_pid(hwnd), bring_to_front=False, anchor=hwnd, only_anchor=True, quiet_read=True)
    w.background = True
    return w


def timed(win, use_bulk):
    win.bulk = use_bulk
    t = time.perf_counter()
    state = win.observe()
    return time.perf_counter() - t, len(state["controls"]) + int(state.get("omitted") or 0), win.read_how


def measure(hwnd, n):
    out = {}
    for mode, use_bulk in (("bulk", True), ("walk", False)):
        cold = [timed(window_for(hwnd), use_bulk) for _ in range(n)]
        w = window_for(hwnd)
        warm = [timed(w, use_bulk) for _ in range(n)]
        out[mode] = {
            "cold_median": statistics.median(c[0] for c in cold),
            "warm_median": statistics.median(c[0] for c in warm),
            "cold_p90": sorted(c[0] for c in cold)[max(0, int(n * 0.9) - 1)],
            "controls": cold[-1][1], "how": sorted({c[2] for c in cold + warm}),
        }
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apps", default="excel,settings,calculator,electron,browser")
    ap.add_argument("--n", type=int, default=10)
    a = ap.parse_args()
    results = {}
    for app in a.apps.split(","):
        hwnd, ours = open_app(app)
        if not hwnd:
            results[app] = {"error": "no window"}
            print(f"{app:11s} no window", flush=True)
            continue
        try:
            results[app] = {"process": process_name(_pid(hwnd)), **measure(hwnd, a.n)}
        except Exception as e:
            results[app] = {"error": f"{type(e).__name__}: {e}"}
        finally:
            if ours and user32.IsWindow(hwnd):
                user32.PostMessageW(hwnd, 0x10, 0, 0)       # WM_CLOSE, this window only
                time.sleep(1.0)
        r = results[app]
        if "bulk" in r:
            b, w = r["bulk"], r["walk"]
            print(f"{app:11s} {r['process']:22s} controls {b['controls']:4d}/{w['controls']:4d} "
                  f"cold {b['cold_median']:.3f}s vs {w['cold_median']:.3f}s  "
                  f"warm {b['warm_median']:.3f}s vs {w['warm_median']:.3f}s  {b['how']}", flush=True)
        else:
            print(f"{app:11s} {r['error']}", flush=True)
    out = ROOT / "runs" / "bench_reads"
    out.mkdir(parents=True, exist_ok=True)
    path = out / (time.strftime("%Y%m%d-%H%M%S") + ".json")
    path.write_text(json.dumps(results, indent=1))
    print("written", path.relative_to(ROOT))


if __name__ == "__main__":
    main()

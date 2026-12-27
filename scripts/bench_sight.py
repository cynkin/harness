"""The sight bench (docs/designs/vision-click.md): screen_click by words on a window that draws
its own targets, so no target has a control UI Automation can name. Every click is checked by
what the window itself recorded, not by what the tool said.

    python scripts/bench_sight.py --desktop person --rounds 3
    python scripts/bench_sight.py --desktop own --rounds 3

`person` uses the real pointer on the person's desktop (do not touch the mouse meanwhile);
`own` runs on cuse's own desktop (UI Automation or posted clicks, the pointer never moves).
Writes bench/sight/results-<desktop>.json and prints the success rate per route.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

TEXT = ["Alpha", "Bravo", "Save draft", "Send later", "Archive", "Print"]
SHAPES = [("circle", "Red"), ("rectangle", "Blue"), ("triangle", "Green"), ("rectangle", "Orange")]


def layout(seed: int) -> list[dict]:
    """Text boxes and coloured shapes placed without overlap, at places that change per round."""
    rnd, items, taken = random.Random(seed), [], []
    def place(w, h):
        for _ in range(400):
            x, y = rnd.randint(10, 750 - w), rnd.randint(10, 510 - h)
            if all(x + w + 20 < a or a + c + 20 < x or y + h + 20 < b or b + d + 20 < y for a, b, c, d in taken):
                taken.append((x, y, w, h))
                return x, y
        raise RuntimeError("no room")
    for t in rnd.sample(TEXT, 4):
        x, y = place(150, 44)
        items.append({"name": t, "text": t, "shape": "rectangle", "color": "WhiteSmoke", "x": x, "y": y, "w": 150, "h": 44,
                      "ask": f'"{t}"' if rnd.random() < 0.5 else f"the {t} box"})
    for shape, color in rnd.sample(SHAPES, 2):
        x, y = place(56, 56)
        word = "square" if shape == "rectangle" else shape
        items.append({"name": f"{color} {word}", "text": "", "shape": shape, "color": color, "x": x, "y": y,
                      "w": 56, "h": 56, "ask": f"the {color.lower()} {word}"})
    return items


def last_hit(hits: Path, n_before: int, wait: float = 3.0) -> str:
    end = time.time() + wait
    while time.time() < end:
        lines = hits.read_text(encoding="utf-8-sig").split()  if False else \
            [l.strip() for l in hits.read_text(encoding="utf-8-sig").splitlines() if l.strip()]
        if len(lines) > n_before:
            return lines[-1]
        time.sleep(0.1)
    return ""


def count(hits: Path) -> int:
    return len([l for l in hits.read_text(encoding="utf-8-sig").splitlines() if l.strip()])


def run_round(seed: int, desktop: str, work: Path) -> list[dict]:
    from cuse.config import load
    from cuse.tools import app, screen
    items = layout(seed)
    lay, hits = work / f"layout-{seed}.json", work / f"hits-{seed}.txt"
    lay.write_text(json.dumps(items), encoding="utf-8")
    ps = str(Path(os.environ["SystemRoot"]) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")
    args = ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "bench" / "sight" / "canvas.ps1"),
            str(lay), str(hits)]
    proc = None
    if desktop == "own":
        app.DESKTOP.launch({"how": "exe", "path": ps, "args": args})
    else:
        import subprocess
        proc = subprocess.Popen([ps, *args], creationflags=0x08000000)
    try:
        for _ in range(120):
            if hits.exists():
                break
            time.sleep(0.25)
        time.sleep(1.0)
        cfg = load(workdir=ROOT)
        cfg.screen = {**(cfg.screen or {}), "passwords": "uncensored"}      # benches measure without the password search (owner, 24 Dec)
        ctx = NS(state={}, config=cfg, workdir=work, cancel=threading.Event(), depth=0,
                 session=NS(dir=work, id="bench-sight"))
        listing = app.app_list({}, ctx).text
        m = re.search(r"\[(\d+)\][^\n]*cuse sight bench", listing)
        if not m:
            raise RuntimeError("the bench window is not listed:\n" + listing[:600])
        out = []
        for it in items:
            ctx.state.pop("screen", None)       # every target found from a fresh look
            screen.screen_find({"window": int(m.group(1))}, ctx)
            before = count(hits)
            started = time.monotonic()
            r = screen.screen_click({"target": it["ask"]}, ctx)
            got = last_hit(hits, before) if r.ok else ""
            route = (r.data or {}).get("route", "") if r.ok else "refused"
            out.append({"seed": seed, "ask": it["ask"], "want": it["name"], "got": got, "ok": got == it["name"],
                        "route": route, "seconds": round(time.monotonic() - started, 2),
                        "said": r.text[:200]})
            print(f"  {'ok ' if got == it['name'] else 'NO '} {it['ask']!r:28} -> {got or '-':16} [{route}] "
                  f"{out[-1]['seconds']}s", flush=True)
        return out
    finally:
        if proc is not None:
            proc.terminate()            # by the handle this script started, never by name


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--desktop", choices=("person", "own"), default="own")
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    from cuse.tools import app
    work = Path(tempfile.mkdtemp(prefix="cuse-sight-"))
    if a.desktop == "own":
        why = app.use_own_desktop()
        if why:
            print("own desktop:", why)
            return 1
    rows = []
    try:
        for r in range(a.rounds):
            print(f"round {r + 1} (seed {a.seed + r})", flush=True)
            rows += run_round(a.seed + r, a.desktop, work)
    finally:
        if a.desktop == "own":
            app.leave_own_desktop()
    ok = sum(x["ok"] for x in rows)
    by = {}
    for x in rows:
        k = x["route"].split(",")[0] or "none"
        by.setdefault(k, [0, 0])
        by[k][0] += x["ok"]
        by[k][1] += 1
    shapes = [x for x in rows if not any(x["want"] == t for t in TEXT)]
    summary = {"desktop": a.desktop, "clicks": len(rows), "ok": ok, "rate": round(ok / max(1, len(rows)), 3),
               "by_route": by, "shapes_ok": f"{sum(x['ok'] for x in shapes)}/{len(shapes)}",
               "median_seconds": sorted(x["seconds"] for x in rows)[len(rows) // 2] if rows else 0}
    (ROOT / "bench" / "sight" / f"results-{a.desktop}.json").write_text(
        json.dumps({"summary": summary, "rows": rows}, indent=1), encoding="utf-8")
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())

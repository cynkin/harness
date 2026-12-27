"""Whole goals by the driver on self-drawn windows (docs/designs/vision-click.md): the sight
bench's fixture at a new layout per goal, and a goal of two or three clicks in words. A goal
passes when the window recorded exactly the asked targets, in order; misses are counted.

    python scripts/bench_sight_goals.py --goals 6
"""
from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import bench_sight  # noqa: E402

PS = str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")


def goal_for(items, rnd) -> tuple[str, list[str]]:
    texts = [i for i in items if i["text"]]
    shapes = [i for i in items if not i["text"]]
    picks = rnd.sample(texts, rnd.choice((1, 2))) + rnd.sample(shapes, 1)
    rnd.shuffle(picks)
    words = [f"the box that says {p['text']}" if p["text"] else f"the {p['name'].lower()}" for p in picks]
    return ("In the open window titled 'cuse sight bench', click " + ", then ".join(words) + ", in that order.",
            [p["name"] for p in picks])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--goals", type=int, default=6)
    ap.add_argument("--seed", type=int, default=100)
    ap.add_argument("--seconds", type=int, default=360)
    ap.add_argument("--desktop", choices=("person", "own"), default="person",
                    help="own: the run opens the window itself on cuse's own desktop ([desktop] own = on)")
    a = ap.parse_args()
    work = Path(tempfile.mkdtemp(prefix="cuse-sight-goals-"))
    wd = work / "wd"
    wd.mkdir()
    env = dict(os.environ)
    if a.desktop == "own":
        cfg = ROOT / "overrides" / f"bench-sight-{os.getpid()}.toml"     # the only folder CUSE_CONFIG is read from
        cfg.parent.mkdir(exist_ok=True)
        from cuse.app import store
        text = store.set_value((ROOT / "cuse.toml").read_text(encoding="utf-8"), "desktop", "own", "on")
        cfg.write_text(store.set_value(text, "screen", "passwords", "uncensored"), encoding="utf-8")   # as every bench (owner, 24 Dec)
        env["CUSE_CONFIG"] = str(cfg)
    rows = []
    for g in range(a.goals):
        seed = a.seed + g
        rnd = random.Random(seed)
        items = bench_sight.layout(seed)
        goal, want = goal_for(items, rnd)
        lay, hits = work / f"l{seed}.json", work / f"h{seed}.txt"
        lay.write_text(json.dumps(items), encoding="utf-8")
        line = [PS, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                str(ROOT / "bench" / "sight" / "canvas.ps1"), str(lay), str(hits)]
        win = None
        if a.desktop == "own":            # the run opens it, so it starts on cuse's own desktop
            opener = wd / "open-bench.cmd"
            opener.write_text("@" + subprocess.list2cmdline(line) + "\r\n", encoding="utf-8")
            goal = f"Open the file {opener.name} with app_open (it opens a window). Then: " + goal
        else:
            win = subprocess.Popen(line, creationflags=0x08000000)
        try:
            for _ in range(80 if win else 0):
                if hits.exists():
                    break
                time.sleep(0.25)
            time.sleep(1 if win else 0)
            started = time.monotonic()
            try:
                out = subprocess.run([sys.executable, "-m", "cuse", "--mode", "goal", "--workdir", str(wd), goal],
                                     cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                     timeout=a.seconds, stdin=subprocess.DEVNULL)
                out = out.stdout + "\n--- stderr\n" + out.stderr
            except subprocess.TimeoutExpired as e:
                out = (e.stdout or b"").decode("utf-8", "replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
            secs = round(time.monotonic() - started)
            (work / f"run{seed}.txt").write_text(out, encoding="utf-8")
            got = [] if not hits.exists() else [l.strip() for l in hits.read_text(encoding="utf-8-sig").splitlines() if l.strip() and l.strip() != "ready"]
            named = [x for x in got if not x.startswith("miss")]
            cost = next((l for l in out.splitlines() if l.startswith("DONE") or l.startswith("STOPPED")), "")
            sight = sum(1 for l in out.splitlines() if "-> screen_click" in l)
            row = {"seed": seed, "goal": goal, "want": want, "got": got, "ok": named == want,
                   "misses": len(got) - len(named), "screen_clicks": sight, "seconds": secs, "end": cost[:120] or out.strip().splitlines()[-1][:160] if out.strip() else ""}
            rows.append(row)
            print(f"{'ok ' if row['ok'] else 'NO '} {secs:4}s misses={row['misses']} screen_click={sight} "
                  f"want={want} got={got} | {cost[:80]}", flush=True)
        finally:
            if win is not None:
                win.terminate()         # by the handle this script started; the own desktop's end with its run
    ok = sum(r["ok"] for r in rows)
    summary = {"desktop": a.desktop, "goals": len(rows), "ok": ok, "rate": round(ok / max(1, len(rows)), 3),
               "clicks_asked": sum(len(r["want"]) for r in rows), "misses": sum(r["misses"] for r in rows),
               "median_seconds": sorted(r["seconds"] for r in rows)[len(rows) // 2] if rows else 0}
    (ROOT / "bench" / "sight" / f"results-goals-{a.desktop}.json").write_text(json.dumps({"summary": summary, "rows": rows}, indent=1),
                                                                 encoding="utf-8")
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())

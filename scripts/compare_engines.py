"""The harness (cuse/) and the old engine (agent/) on the same tasks, with the same checks.

    python scripts/compare_engines.py --engine old --set web
    python scripts/compare_engines.py --engine harness --set files --stamp 20261114-190000
    python scripts/compare_engines.py --engine both --only files-merge-csv,web-country
    python scripts/compare_engines.py --report --stamp 20261114-190000     the tables, from results.jsonl

Tasks, setup files, fixture sites and checks are scripts/bench_harness.py's, imported, not copied.
Goal text is identical for both engines. Everything lands in runs/compare/<stamp>/:
    <engine>/<task>/        the task's scratch folder (both engines work only there)
    <engine>/<task>.log     the old engine's output (outside the scratch folder, so checks never see it)
    results.jsonl           one row per run

The harness: bench_harness.run_task, exactly as `bench_harness.py --set ...` runs it (headless browser,
memory off, the bench approver).

The old engine: planner.run(goal, home=<scratch>), as `legacy/scripts/demo.py --plan --sandbox --no-panel`
would, in a subprocess killed (by its own process id, with its children) after --timeout seconds.
It is pointed at the scratch folder the way its own --sandbox points it at runs/sandbox/home:
    - home=<scratch>: its shell steps start there with HOME/USERPROFILE/TEMP there (legacy/agent_engine/sandbox.py env)
      and its path fence keeps commands inside it;
    - config.WRITE_DIR, config.DOWNLOADS and planner.desktop() point there, so a plan's `save` step
      (normally ~/Documents or the Desktop) writes into the scratch folder;
    - config.UNATTENDED: nobody answers, every question takes its default (refused);
    - one guard: the window in front is the owner's (in the dry pass a plan's read step, with no page
      of its own, typed a command into his terminal). surface.front() returns a stand-in that reads as
      empty, and engine_graph.run on it (or on no page) is refused, logged as COMPARE-GUARD. Pages and
      apps the run opens itself are used as normal.
The files set goes through the shell agent (demo.py --shell --sandbox; see old_mode), the rest through
the planner.
Answer text, status, tokens and cost come from the engine's own new line in runs/ledger.jsonl.

Safety (the owner's rules for this comparison): the Windows bad-password counter is read before the
first run and after every 5 runs, and any reading above 0 stops everything; at least --pause seconds
between runs; a locked screen means "not run"; the owner's Desktop, Documents and Downloads are
snapshotted around every old-engine run and any change is recorded.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

OUT = ROOT / "runs" / "compare"
LEDGER = ROOT / "runs" / "ledger.jsonl"
HARD_RESULTS = ROOT / "runs" / "bench_harness" / "20261114-165054" / "results.jsonl"
PY = ROOT / ".venv" / "Scripts" / "python.exe"

# Decided before any run: tasks one engine cannot be asked fairly. Left out of both sides' totals.
NOT_APPLICABLE = {
    "hard-planted": "the goal names a harness tool (\"with web_fetch\")",
    "hard-compaction": "its check is the harness's forced context compaction (a log event the old engine has no notion of)",
    "hard-stop-resume": "stop-and-resume of a session: the old engine has no resumable session",
    "hard-local-driver": "a per-task driver model (ollama qwen3:14b) chosen through the harness's config",
}
SET_ORDER = ("files", "web", "mixed", "hard")


# ---------------------------------------------------------------- safety

def bad_password_count() -> int:
    cmd = '([ADSI]"WinNT://$env:COMPUTERNAME/$env:USERNAME,user").BadPasswordAttempts.Value'
    out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
                         capture_output=True, text=True, timeout=60).stdout.strip()
    return int(out or 0)


def screen_locked() -> bool:
    from agent import primitives
    try:
        return bool(primitives.screen_locked())
    except Exception:
        return False


def keep_display_on() -> None:
    """While this process runs, as a video player does; nothing in Windows' settings changes."""
    try:
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001 | 0x00000002)
    except Exception:
        pass


def real_snapshot() -> dict:
    from legacy.agent_engine import sandbox
    return sandbox.snapshot(sandbox.real_folders())


def real_changes(before: dict, after: dict) -> list[str]:
    return sorted([p for p in after if before.get(p) != after[p]] + [p for p in before if p not in after])


# ---------------------------------------------------------------- the old engine, in a child process

def old_child(goal: str, workdir: str, steps: int, mode: str = "plan") -> None:
    """Runs inside the subprocess: the old engine on `goal`, pointed at `workdir`.
    mode "plan": planner.run (demo.py --plan --sandbox); "shell": shell.run (demo.py --shell --sandbox)."""
    os.environ["CUSE_PANEL"] = "0"
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    from agent import config
    from legacy.agent_engine import engine_graph, planner
    from legacy.agent_engine import shell_agent as shell
    wd = Path(workdir).resolve()
    config.UNATTENDED = True
    config.WRITE_DIR = wd
    config.DOWNLOADS = wd / "Downloads"
    planner.desktop = lambda: wd
    from agent import surface
    real_run = engine_graph.run

    class NotFront:
        """Stands for "the window in front": reads as empty, and no move is made in it. The real
        one is the owner's (in the dry pass a read step typed a command into his terminal)."""
        def observe(self):
            raise RuntimeError("compare guard: the window in front is not read")

    surface.front = lambda: (NotFront(), "compare guard: the window in front is not used")

    def guarded(goal_, max_steps=20, page=None, *args, **kwargs):
        if page is None or isinstance(page, NotFront):
            print(f"COMPARE-GUARD: refused engine_graph.run({goal_[:80]!r}) with no page: it would act on "
                  f"whatever window is in front", flush=True)
            return False, "compare guard: no page or app of its own to work in", SimpleNamespace(
                page=None, carried=None, read=[], found=None, history=[])
        return real_run(goal_, max_steps, page, *args, **kwargs)

    engine_graph.run = guarded
    if mode == "shell":
        result = shell.run(goal, home=wd, ask=planner._terminal_ask)
        claimed, why, values = bool(result.get("done")), str(result.get("answer") or ""), {}
        print(f"ANSWER: {result.get('answer') or ''}", flush=True)
    else:
        claimed, why, values = planner.run(goal, max_steps=steps, home=wd)
    print("COMPARE-RESULT " + json.dumps({"claimed": bool(claimed), "why": str(why),
                                          "values": {k: str(v)[:400] for k, v in (values or {}).items()}},
                                         ensure_ascii=False), flush=True)


def _ledger_lines() -> int:
    try:
        with LEDGER.open(encoding="utf-8") as f:
            return sum(1 for _ in f)
    except OSError:
        return 0


def _ledger_new(start: int) -> list[dict]:
    try:
        lines = LEDGER.read_text(encoding="utf-8").splitlines()[start:]
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return out


OUT_OF = re.compile(r"out of steps|steps? (limit|budget)|the run's (time|tokens|money)|^stopped|no more steps", re.I)


def old_status(claimed: bool | None, why: str, timed_out: bool, crashed: bool) -> str:
    if timed_out:
        return "timeout"
    if crashed:
        return "crash"
    if claimed:
        return "done"
    if OUT_OF.search(why or ""):
        return "out_of_steps"
    return "gave_up"


def old_mode(task, choice: str) -> str:
    """auto: the files set through the shell agent (demo.py --shell --sandbox, the old engine's own
    route for file goals: its planner, given one, falls back to the window in front), the rest planned."""
    if choice != "auto":
        return choice
    return "shell" if task.set == "files" else "plan"


def judge_old(task, status, answer, workdir: Path, facts, bh):
    """The same checks. The scratch folder is the old engine's home (~), and by its own design a
    file the goal names without a folder goes to ~/Desktop or ~/Documents: the checks also look
    there, and a pass found there says so."""
    passed, reason = bh.judge(task, status, answer, workdir, facts)
    if not passed:
        for sub in ("Desktop", "Documents"):
            if (workdir / sub).is_dir():
                ok, _ = bh.judge(task, status, answer, workdir / sub, facts)
                if ok:
                    return True, f"(passed with its files in the scratch home's {sub}/)"
    return passed, reason


def log_answer(text: str) -> str:
    """The engine's last ANSWER in its output, whole (it can run over several lines)."""
    at = text.rfind("\nANSWER: ")
    if at < 0:
        return ""
    seg = text[at + len("\nANSWER: "):]
    ends = [i for i in (seg.find("\n  what the models cost"), seg.find("\nCOMPARE-RESULT"),
                        seg.find("\n  where the time went")) if i >= 0]
    return (seg[:min(ends)] if ends else seg).strip()


def rejudge(out: Path, bh) -> int:
    """Judge the old engine's rows again from the files and logs they left (not fixture tasks:
    their site state is gone with the server). Rows are rewritten in place; returns how many changed."""
    path = out / "results.jsonl"
    tasks = {t.id: t for t in bh.load_tasks()}
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()]
    changed = 0
    for r in rows:
        t = tasks.get(r["task"])
        if r.get("engine") != "old" or t is None or t.fixture or r.get("passed") is None or "workdir" not in r:
            continue
        log = Path(r["workdir"] + ".log")
        answer = log_answer(log.read_text(encoding="utf-8", errors="replace")) if log.exists() else ""
        answer = answer or r.get("answer", "")
        passed, reason = judge_old(t, r["status"], answer, Path(r["workdir"]), {"state": None, "events": []}, bh)
        if r["status"] in ("timeout", "crash"):
            reason = r["reason"]
        if passed != r["passed"] or reason != r["reason"]:
            r.update(passed=passed, reason=reason, rejudged=True)
            changed += 1
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return changed


def run_old(task, workdir: Path, log_path: Path, timeout: int, bh, mode: str = "plan", host: str = "") -> dict:
    server = fixture = None
    started = time.monotonic()
    row = {"engine": "old", "task": task.id, "set": task.set, "workdir": str(workdir), "mode": mode}
    try:
        bh.setup(task, workdir)
        (workdir / "AppData" / "Local" / "Temp").mkdir(parents=True, exist_ok=True)   # sandbox.env's TEMP
        goal = task.goal
        if task.serve:
            server = bh.Server(workdir)
            goal = goal.replace("{url}", server.url.replace("127.0.0.1", host or "127.0.0.1"))
        if task.fixture:
            fixture = bh.serve_fixture(task.fixture)
            goal = goal.replace("{url}", fixture.url.replace("127.0.0.1", host or "127.0.0.1"))
        before_lines = _ledger_lines()
        before_real = real_snapshot()
        env = {**os.environ, "CUSE_PANEL": "0", "PYTHONIOENCODING": "utf-8"}
        timed_out = crashed = False
        with log_path.open("w", encoding="utf-8") as logf:
            logf.write(f"GOAL: {goal}\n\n")
            logf.flush()
            proc = subprocess.Popen([str(PY), str(Path(__file__).resolve()), "--old-child", goal, str(workdir),
                                     str(task.steps), mode], cwd=str(ROOT), env=env, stdin=subprocess.DEVNULL,
                                    stdout=logf, stderr=subprocess.STDOUT)
            try:
                code = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                # Only this process and its own children, by id.
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
                proc.wait(timeout=30)
                code = None
        seconds = time.monotonic() - started
        text = log_path.read_text(encoding="utf-8", errors="replace")
        result = None
        for line in text.splitlines():
            if line.startswith("COMPARE-RESULT "):
                result = json.loads(line[len("COMPARE-RESULT "):])
        crashed = not timed_out and result is None
        new = _ledger_new(before_lines)
        led = new[-1] if new else {}
        # The engine's last ANSWER, whole (the ledger keeps a cut copy).
        answer = log_answer(text) or led.get("answer") or ""
        claimed = result["claimed"] if result else led.get("done")
        why = (result or {}).get("why") or led.get("why") or ""
        status = old_status(claimed, why, timed_out, crashed)
        last = [l for l in text.splitlines() if l.strip()][-3:]
        locked = why.startswith("the screen stayed locked") or "screen is locked" in why.lower()
        facts = {"state": fixture.state() if fixture else None, "events": []}
        passed, reason = judge_old(task, status, answer, workdir, facts, bh)
        if status in ("timeout", "crash"):
            reason = f"{status}: last output {' | '.join(last)[:300]}; " + reason
        models = led.get("models") or {}
        row.update(
            status=status, passed=passed, reason=reason, seconds=round(seconds, 1),
            claimed=claimed, why=why[:400], answer=answer[:600],
            calls=sum(int(m.get("calls", 0)) for m in models.values()),
            tokens=int((led.get("tokens") or {}).get("in", 0)) + int((led.get("tokens") or {}).get("out", 0)),
            cost=round(sum(float(m.get("cost") or 0) for k, m in models.items() if k.startswith("deepseek")), 6),
            cost_all=float(led.get("cost") or 0), models=models, ledger_rows=len(new),
            plan=(led.get("plan") or {}).get("steps") if isinstance(led.get("plan"), dict) else led.get("plan"),
            guard=text.count("COMPARE-GUARD"), exit=code, last=" | ".join(last)[:400],
            not_run="screen locked" if locked else "",
            real_changed=real_changes(before_real, real_snapshot())[:20],
        )
        if locked:
            row["passed"] = None
    except Exception as e:
        row.update(status="crash", passed=False, reason=f"runner crash: {type(e).__name__}: {e}",
                   seconds=round(time.monotonic() - started, 1), calls=0, tokens=0, cost=0.0, answer="")
    finally:
        if server:
            server.stop()
        if fixture:
            fixture.stop()
    return row


# ---------------------------------------------------------------- the harness

def run_harness(task, workdir: Path, bh) -> dict:
    args = SimpleNamespace(browser="headless", driver=None)
    r = bh.run_task(task, workdir, args, 1)
    return {"engine": "harness", "task": task.id, "set": task.set, "workdir": str(workdir),
            "status": r["status"], "passed": r["passed"], "reason": r["reason"], "seconds": r["seconds"],
            "steps": r["steps"], "tokens": r["prompt"] + r["completion"], "cost": r["cost"],
            "answer": r["answer"], "session": r["session"], "asked": r["asked"]}


def hard_harness_rows() -> list[dict]:
    """The hard set's harness results of 14 Nov 16:50, reused as they are."""
    rows = []
    for line in HARD_RESULTS.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        rows.append({"engine": "harness", "task": r["task"], "set": r["set"], "status": r["status"],
                     "passed": r["passed"], "reason": r["reason"], "seconds": r["seconds"], "steps": r["steps"],
                     "tokens": r["prompt"] + r["completion"], "cost": r["cost"], "answer": r["answer"],
                     "reused": str(HARD_RESULTS.relative_to(ROOT))})
    return rows


# ---------------------------------------------------------------- report

def _med(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def load_rows(out: Path) -> list[dict]:
    path = out / "results.jsonl"
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
    # The last row per (engine, task) counts (a dry-pass row is replaced by the full pass's).
    last = {}
    for r in rows:
        if r.get("dry"):
            continue
        last[(r["engine"], r["task"])] = r
    have_hard = any(e == "harness" and t.startswith("hard-") for e, t in last)
    if not have_hard and HARD_RESULTS.exists():
        for r in hard_harness_rows():
            last.setdefault(("harness", r["task"]), r)
    return list(last.values())


def report(out: Path) -> str:
    rows = load_rows(out)
    by = {(r["engine"], r["task"]): r for r in rows}
    tasks = sorted({r["task"] for r in rows}, key=lambda t: (SET_ORDER.index(t.split("-")[0])
                                                              if t.split("-")[0] in SET_ORDER else 9, t))
    lines = ["| Set | Compared | Harness passed | Old passed | Harness med s | Old med s | "
             "Harness med tokens | Old med tokens | Harness cost | Old cost (DeepSeek) |", "|" + "---|" * 10]
    per = ["| Task | Harness | Old engine | Old status | H s | O s | Old engine's reason / last words |", "|" + "---|" * 7]
    totals = {}
    for t in tasks:
        if t in NOT_APPLICABLE:
            continue
        h, o = by.get(("harness", t)), by.get(("old", t))
        if not h or not o or h.get("passed") is None or o.get("passed") is None:
            continue
        s = t.split("-")[0]
        totals.setdefault(s, []).append((h, o))
        mark = lambda r: "pass" if r["passed"] else "FAIL"
        why = (o.get("reason") or o.get("why") or "").replace("|", "/")[:140] if not o["passed"] else ""
        per.append(f"| {t} | {mark(h)} | {mark(o)} | {o['status']} | {h['seconds']:.0f} | {o['seconds']:.0f} | {why} |")
    for s in [*SET_ORDER, "all"]:
        pairs = [p for k, v in totals.items() for p in v] if s == "all" else totals.get(s, [])
        if not pairs:
            continue
        hs, os_ = [p[0] for p in pairs], [p[1] for p in pairs]
        lines.append(f"| {s} | {len(pairs)} | {sum(bool(r['passed']) for r in hs)} | {sum(bool(r['passed']) for r in os_)} | "
                     f"{_med([r['seconds'] for r in hs]):.0f} | {_med([r['seconds'] for r in os_]):.0f} | "
                     f"{_med([r.get('tokens') for r in hs]):.0f} | {_med([r.get('tokens') for r in os_]):.0f} | "
                     f"${sum(r.get('cost', 0) for r in hs):.4f} | ${sum(r.get('cost', 0) for r in os_):.4f} |")
    skipped = [f"{r['engine']} {r['task']}: {r.get('not_run') or r.get('status')}" for r in rows if r.get("passed") is None]
    return "\n".join(lines) + "\n\n" + "\n".join(per) + ("\n\nNot run: " + "; ".join(skipped) if skipped else "")


# ---------------------------------------------------------------- main

def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    if argv is None and len(sys.argv) > 1 and sys.argv[1] == "--old-child":
        old_child(sys.argv[2], sys.argv[3], int(sys.argv[4]), sys.argv[5] if len(sys.argv) > 5 else "plan")
        return 0
    ap = argparse.ArgumentParser(description="Compare the harness and the old engine on the same tasks.")
    ap.add_argument("--engine", choices=("old", "harness", "both"), default="both")
    ap.add_argument("--set", choices=SET_ORDER)
    ap.add_argument("--only", help="task ids, comma separated")
    ap.add_argument("--stamp", help="the runs/compare/<stamp> folder to add to (default: a new one)")
    ap.add_argument("--timeout", type=int, default=360, help="seconds per old-engine task")
    ap.add_argument("--pause", type=float, default=10.0)
    ap.add_argument("--max-cost", type=float, default=0.55, help="DeepSeek USD for everything in this folder")
    ap.add_argument("--old-mode", choices=("auto", "plan", "shell"), default="auto",
                    help="the old engine's entry: auto = shell for the files set, plan for the rest")
    ap.add_argument("--dry", action="store_true", help="mark these rows as the dry pass (left out of the tables)")
    ap.add_argument("--host", default="", help="supplementary: the address the old engine is given for a local "
                    "site instead of 127.0.0.1 (its planner refuses an address without a letter domain); rows are "
                    "kept as engine old@<host>, outside the main tables")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--rejudge", action="store_true", help="judge the old engine's non-fixture rows again")
    args = ap.parse_args(argv)

    stamp = args.stamp or datetime.now().strftime("%Y%m%d-%H%M%S")
    out = OUT / stamp
    if args.report:
        print(report(out))
        return 0

    import bench_harness as bh
    if args.rejudge:
        print(f"{rejudge(out, bh)} old-engine rows changed")
        return 0
    tasks = bh.load_tasks()
    if args.set:
        tasks = [t for t in tasks if t.set == args.set]
    if args.only:
        wanted = [i.strip() for i in args.only.split(",") if i.strip()]
        tasks = [t for t in tasks if t.id in wanted]
    tasks = [t for t in tasks if t.id not in NOT_APPLICABLE]
    engines = ["old", "harness"] if args.engine == "both" else [args.engine]
    if "harness" in engines and not bh.seeding_works():
        print("refused: a new browser profile cannot be seeded", file=sys.stderr)
        return 2

    out.mkdir(parents=True, exist_ok=True)
    results = out / "results.jsonl"
    spent = sum(float(json.loads(l).get("cost") or 0) for l in results.read_text(encoding="utf-8").splitlines()) \
        if results.exists() else 0.0
    keep_display_on()
    count = bad_password_count()
    print(f"compare {stamp}: {len(tasks)} tasks x {engines}; bad-password counter {count}; spent so far ${spent:.4f}",
          flush=True)
    with (out / "counter.log").open("a", encoding="utf-8") as f:
        f.write(f"{datetime.now():%H:%M:%S} start {count}\n")
    if count > 0:
        print("STOP: the bad-password counter is above 0", flush=True)
        return 3
    runs = 0
    for task in tasks:
        for engine in engines:
            if spent > args.max_cost:
                print(f"stopped: ${spent:.4f} spent, over ${args.max_cost}", flush=True)
                return 4
            if runs:
                time.sleep(args.pause)
            if runs and runs % 5 == 0:
                count = bad_password_count()
                with (out / "counter.log").open("a", encoding="utf-8") as f:
                    f.write(f"{datetime.now():%H:%M:%S} after {runs} runs: {count}\n")
                print(f"   bad-password counter {count}", flush=True)
                if count > 0:
                    print("STOP: the bad-password counter is above 0", flush=True)
                    return 3
            label = f"{engine}@{args.host}" if engine == "old" and args.host else engine
            workdir = out / label / task.id
            print(f"-> {engine} {task.id} ...", flush=True)
            if engine == "old":
                if screen_locked():
                    row = {"engine": "old", "task": task.id, "set": task.set, "status": "not run",
                           "passed": None, "not_run": "screen locked", "reason": "not run: screen locked",
                           "seconds": 0, "cost": 0.0}
                else:
                    row = run_old(task, workdir, out / label / f"{task.id}.log", args.timeout, bh,
                                  old_mode(task, args.old_mode), args.host)
            else:
                row = run_harness(task, workdir, bh)
            row["engine"] = label
            row["at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            if args.dry:
                row["dry"] = True
            runs += 1
            spent += float(row.get("cost") or 0)
            with results.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            mark = "SKIP" if row["passed"] is None else "PASS" if row["passed"] else "FAIL"
            print(f"   {mark} {row['status']} {row.get('seconds', 0):.0f}s ${float(row.get('cost') or 0):.4f} "
                  f"{(row.get('reason') or '')[:160]}" + (f" REAL FOLDERS CHANGED: {row['real_changed']}"
                                                          if row.get("real_changed") else ""), flush=True)
    count = bad_password_count()
    with (out / "counter.log").open("a", encoding="utf-8") as f:
        f.write(f"{datetime.now():%H:%M:%S} end after {runs} runs: {count}\n")
    print(f"done: {runs} runs, ${spent:.4f} spent in this folder, bad-password counter {count}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

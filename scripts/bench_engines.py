"""cuse's engines, one set of tasks, one verdict rule.

    python scripts/bench_engines.py --arm web
    python scripts/bench_engines.py --arm graph --arm web --task form --task cookies

The arms:

  graph    cuse as it was: vision describes, planner plans in words, vision
           grounds the words onto a numbered control. The control.
  web      JEV's architecture rebuilt inside cuse (agent/web), with Jev as the
           decision model and the engine owning the instrumental steps.
           (docs/jev/04-rework.md)
  native   the same engine on a Windows app: UI Automation instead of CDP
           (agent/native). Desktop tasks only.

Every arm is judged the same way: the fixture page says in its own title what
state it is in, and only that decides pass or fail. The agent's own claim is
never trusted; it is used only to tell a failure from a false claim.

The `graph` arm drives the real screen with pyautogui, so it takes over the
machine while it runs. The `web` arm drives a Chrome tab over CDP and brings it
to the front so the run can be watched; it takes no mouse or keyboard. The
`native` arm brings the app to the front and posts its clicks to the app's
windows: the mouse stays where it is.

The JEV arms (`jev`, `jev+`) and the `indexed` engine were measured and removed:
docs/jev/03-results.md has their numbers.
"""
import argparse
import contextlib
import io
import json
import os
import pathlib
import subprocess
import sys
import time
import traceback
from typing import NamedTuple, Optional

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from agent import config, graph, primitives, profile, timing  # noqa: E402

import bench  # noqa: E402  the task list, the fixtures and the verdict rule

ARMS = ("graph", "web", "native")
CDP_ARMS = ("web",)         # browser tasks only
APP_ARMS = ("native",)      # desktop tasks only
RESULTS = config.RUNS_DIR / "engine-bench"
DEBUG_PORT = 9222


class Row(NamedTuple):
    task: str
    arm: str
    verdict: str
    seconds: float
    title: Optional[str]
    steps: int
    calls: int          # model calls of every kind
    note: str = ""


# ---------------------------------------------------------------- local arms

class ScreenGone(RuntimeError):
    """The session has no grabbable desktop, so the graph arm cannot run."""


def screen_ready():
    """Can the screen be grabbed at all?

    A locked workstation fails every ImageGrab, and cuse's own retry is three
    tries over a second — right for a UAC prompt, useless for a lock. Without
    this check a locked machine silently turns a 40-minute benchmark into 40
    minutes of identical stack traces, which is how the first run of this
    experiment was lost.
    """
    try:
        primitives.screenshot(attempts=1)
        return True
    except OSError:
        return False


def graph_trial(chrome, task, n):
    """A `graph` run, on the real screen, judged by the window title."""
    arm = "graph"
    if not screen_ready():
        raise ScreenGone("the screen cannot be grabbed — is the machine locked?")
    browser_dir = config.RUNS_DIR / f"chrome-bench-{task.name}-{arm}-{n}"
    workspace = (bench.fresh_workspace(task, config.RUNS_DIR / f"ws-{task.name}-{arm}-{n}")
                 if task.workspace else None)
    before = bench.snapshot(workspace) if workspace else None
    app = bench.open_app(task, workspace) if bench.is_app(task) else None
    if app is None:
        bench.open_page(chrome, task, browser_dir)
    try:
        if not bench.wait_ready(task):
            return Row(task.name, arm, "setup failed", 0.0, None, 0, 0)
        transcript = io.StringIO()
        failed = False
        graph._choose = bench._scripted(task.answers)
        timing.reset()
        t0 = time.time()
        try:
            with contextlib.redirect_stdout(bench._Tee(sys.stdout, transcript)), \
                    profile.use(task.facts or {}), bench.standing_in(task):
                claimed = graph.run(task.goal, max_steps=task.steps)
        except primitives.FailSafeException:
            raise
        except Exception:
            traceback.print_exc(file=bench._Tee(sys.stdout, transcript))
            claimed, failed = None, True
        seconds = time.time() - t0 - timing.waited()

        w = bench.fixture_window()
        title = w.Name if w is not None else None
        verdict = "error" if failed else bench.judge(title, task.expect, claimed, ready=task.ready)
        if verdict == "pass" and workspace and not bench.files_ok(task, workspace, before):
            verdict = "false claim" if claimed else "fail"
        totals = timing.totals()
        calls = sum(count for kind, (_, count) in totals.items()
                    if "vision" in kind or "planner" in kind)
        steps = transcript.getvalue().count("\nstep ")
        row = Row(task.name, arm, verdict, seconds, bench.page_title(title), steps, calls)
        if verdict != "pass":
            shot = None
            with contextlib.suppress(Exception):
                shot = primitives.screenshot()
            print(f"      saved {bench.record(bench.Result(task.name, arm, verdict, seconds, title), task, transcript.getvalue(), shot, RESULTS)}")
        return row
    finally:
        graph._choose = bench._REAL_CHOOSE
        if app is not None:
            bench.close_app(app)
        else:
            bench.close_chrome(browser_dir)


# ------------------------------------------------------------------ web arm

def start_debug_chrome(chrome):
    """A throwaway Chrome with remote debugging, for the web engine to attach to.

    Its own profile, like the local arms get, so no state carries over and the
    person's own Chrome is never touched.
    """
    import json
    import shutil
    import urllib.request
    folder = config.RUNS_DIR / "chrome-engine-cdp"
    shutil.rmtree(folder, ignore_errors=True)
    process = subprocess.Popen(
        [chrome, f"--user-data-dir={folder}", f"--remote-debugging-port={DEBUG_PORT}",
         "--no-first-run", "--no-default-browser-check",
         "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
         "--disable-backgrounding-occluded-windows", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.time() + 30
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{DEBUG_PORT}/json/version", timeout=2) as r:
                os.environ["BU_CDP_WS"] = json.loads(r.read())["webSocketDebuggerUrl"]
                return process, folder
        except Exception:
            time.sleep(0.5)
    process.kill()
    raise SystemExit(f"Chrome did not open a debugging port on {DEBUG_PORT}")


def _stand_in(task):
    """The bench, standing in for the person at a handover, as bench.standing_in
    does for the graph engine: it does what the task declares, then hands back."""
    def hand_back(page, why):
        print(f"\n  !! handing over: {why}")
        kind, _, name = task.handover.partition(":")
        if kind != "toggle":
            print("  (nobody is here to take over)")
            return False
        found = page.evaluate(f"(n => {{ const e = [...document.querySelectorAll('[aria-label]')]"
                              f".find(e => e.getAttribute('aria-label') === n);"
                              f" if (e) e.click(); return !!e; }})({json.dumps(name)})")
        print(f"  (the bench, standing in for the person, "
              f"{'ticked' if found else 'found no'} {name!r})")
        time.sleep(1)
        return bool(found)
    return hand_back


def web_trial(task, n):
    """A run of the web engine, in its own tab, judged by the page's title."""
    import PIL.Image
    from agent.web import cdp as web_cdp, engine as web_engine
    from agent.web.page import Page
    url = (bench.FIXTURES / task.page).as_uri()
    transcript = io.StringIO()
    connection = web_cdp.CDP(os.environ["BU_CDP_WS"])
    page = None
    timing.reset()
    t0 = time.time()
    try:
        page = Page(connection, url)
        t0 = time.time()
        with contextlib.redirect_stdout(bench._Tee(sys.stdout, transcript)), \
                profile.use(task.facts or {}):
            claimed, stop, r = web_engine.run(page, task.goal, max_steps=task.steps,
                                              handover=_stand_in(task))
        seconds = time.time() - t0
        title = page.evaluate("document.title")
    except Exception as e:
        traceback.print_exc(file=bench._Tee(sys.stdout, transcript))
        if page is not None:
            page.close()
        connection.close()
        return Row(task.name, "web", "error", time.time() - t0, None, 0, 0, str(e)[:60])
    verdict = bench.judge(title, task.expect, claimed, ready=task.ready)
    calls = r.decisions + timing.totals().get("value calls", (0, 0))[1]
    if verdict != "pass":
        shot = None
        with contextlib.suppress(Exception):
            shot = PIL.Image.open(io.BytesIO(page.screenshot()))
        result = bench.Result(task.name, "web", verdict, seconds, title)
        print(f"      saved {bench.record(result, task, transcript.getvalue(), shot, RESULTS)}")
    page.close()
    connection.close()
    return Row(task.name, "web", verdict, seconds, bench.page_title(title), r.steps, calls,
               stop if stop != "done" else "")


# --------------------------------------------------------------- native arm

def native_trial(task, n):
    """A run of the engine on a desktop fixture, judged by its window title."""
    from agent.native.window import Window
    from agent.web import engine as web_engine
    workspace = (bench.fresh_workspace(task, config.RUNS_DIR / f"ws-{task.name}-native-{n}")
                 if task.workspace else None)
    before = bench.snapshot(workspace) if workspace else None
    app = bench.open_app(task, workspace)
    transcript = io.StringIO()
    try:
        if not bench.wait_ready(task):
            return Row(task.name, "native", "setup failed", 0.0, None, 0, 0)
        timing.reset()
        t0 = time.time()
        try:
            with contextlib.redirect_stdout(bench._Tee(sys.stdout, transcript)),                     profile.use(task.facts or {}):
                claimed, stop, r = web_engine.run(Window(app.pid), task.goal, max_steps=task.steps)
        except Exception as e:
            traceback.print_exc(file=bench._Tee(sys.stdout, transcript))
            return Row(task.name, "native", "error", time.time() - t0, None, 0, 0, str(e)[:60])
        seconds = time.time() - t0
        w = bench.fixture_window()
        title = w.Name if w is not None else None
        verdict = bench.judge(title, task.expect, claimed, ready=task.ready)
        if verdict == "pass" and workspace and not bench.files_ok(task, workspace, before):
            verdict = "false claim" if claimed else "fail"
        calls = r.decisions + timing.totals().get("value calls", (0, 0))[1]
        if verdict != "pass":
            shot = None
            with contextlib.suppress(Exception):
                shot = primitives.screenshot()
            result = bench.Result(task.name, "native", verdict, seconds, title)
            print(f"      saved {bench.record(result, task, transcript.getvalue(), shot, RESULTS)}")
        return Row(task.name, "native", verdict, seconds, bench.page_title(title), r.steps, calls,
                   stop if stop != "done" else "")
    finally:
        bench.close_app(app)


# -------------------------------------------------------------------- driver

def summarize(rows, arms):
    tasks = sorted({r.task for r in rows}, key=lambda t: [x.name for x in bench.TASKS].index(t))
    width = max(len(t) for t in tasks) + 2
    print("\n" + "=" * (width + 13 * len(arms)))
    print(f"{'task':<{width}}" + "".join(f"{a:>13}" for a in arms))
    print("-" * (width + 13 * len(arms)))
    mark = {"pass": "pass", "fail": "fail", "false claim": "FALSE", "error": "err",
            "setup failed": "skip", "n/a": "-"}
    for task in tasks:
        line = f"{task:<{width}}"
        for arm in arms:
            runs = [r for r in rows if r.task == task and r.arm == arm]
            if not runs:
                line += f"{'-':>13}"
                continue
            passes = sum(r.verdict == "pass" for r in runs)
            secs = sum(r.seconds for r in runs) / len(runs)
            cell = (f"{passes}/{len(runs)} {secs:.0f}s" if len(runs) > 1
                    else f"{mark.get(runs[0].verdict, runs[0].verdict)} {secs:.0f}s")
            line += f"{cell:>13}"
        print(line)
    print("-" * (width + 13 * len(arms)))
    for label, pick in (("pass rate", lambda r: r.verdict == "pass"),
                        ("false claims", lambda r: r.verdict == "false claim")):
        line = f"{label:<{width}}"
        for arm in arms:
            runs = [r for r in rows if r.arm == arm and r.verdict != "setup failed"]
            line += f"{(f'{sum(map(pick, runs))}/{len(runs)}' if runs else '-'):>13}"
        print(line)
    for label, value in (("median seconds", lambda rs: sorted(r.seconds for r in rs)[len(rs) // 2]),
                         ("model calls/run", lambda rs: sum(r.calls for r in rs) / len(rs))):
        line = f"{label:<{width}}"
        for arm in arms:
            runs = [r for r in rows if r.arm == arm and r.verdict not in ("setup failed", "error")]
            line += f"{(f'{value(runs):.1f}' if runs else '-'):>13}"
        print(line)
    print("=" * (width + 13 * len(arms)))


def offered(arm, task):
    """The web arm takes browser tasks, the native arm desktop ones, graph both."""
    if arm in CDP_ARMS:
        return not bench.is_app(task)
    if arm in APP_ARMS:
        return bench.is_app(task)
    return True


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--arm", action="append", choices=ARMS + ("all",), default=None)
    p.add_argument("--reps", type=int, default=1)
    p.add_argument("--task", action="append", choices=[t.name for t in bench.TASKS])
    p.add_argument("--chrome")
    args = p.parse_args()

    arms = list(ARMS) if not args.arm or "all" in args.arm else args.arm
    tasks = [t for t in bench.TASKS if not args.task or t.name in args.task]
    chrome = args.chrome or bench.find_chrome()

    config.UNATTENDED = True

    local = [a for a in arms if a not in CDP_ARMS + APP_ARMS]
    cloud = [a for a in arms if a in CDP_ARMS]
    desktop = [t for t in tasks if bench.is_app(t)]
    runs = sum(1 for t in tasks for a in arms if offered(a, t)) * args.reps
    print(f"{runs} runs: {len(tasks)} tasks x {args.reps} reps across {', '.join(arms)}")
    if desktop and cloud:
        print(f"  ({len(desktop)} desktop tasks are not offered to {', '.join(cloud)}: "
              f"it drives Chrome over CDP and cannot see a Win32 window)")
    if local and not screen_ready():
        raise SystemExit(
            "The screen cannot be grabbed, so the graph arm cannot run.\n"
            "Unlock the machine (and keep it awake) and try again, or use\n"
            "  --arm web   which drives Chrome over CDP and does not need it.")
    if local:
        print(f"  !! {', '.join(local)} drive the real mouse and keyboard. "
              f"Do not touch the machine while they run.")
    print("  Ctrl+C now costs nothing.\n")
    for remaining in range(5, 0, -1):
        print(f"  starting in {remaining}...", end="\r")
        time.sleep(1)
    print(" " * 30)

    rows = []
    chrome_process = None
    try:
        if cloud:
            chrome_process, _ = start_debug_chrome(chrome)
        for n in range(args.reps):
            for task in tasks:
                for arm in arms:
                    if not offered(arm, task):
                        rows.append(Row(task.name, arm, "n/a", 0.0, None, 0, 0,
                                        "not this arm's kind of task"))
                        continue
                    print(f"\n===== {task.name}  [{arm}]  run {n + 1}/{args.reps}")
                    try:
                        row = (web_trial(task, n) if arm == "web"
                               else native_trial(task, n) if arm == "native"
                               else graph_trial(chrome, task, n))
                    except ScreenGone as e:
                        print(f"\n!! {e}")
                        print("   The graph arm drives the real screen and "
                              "cannot run while it is locked.")
                        print("   Unlock the machine and run again; results so far are kept.")
                        raise KeyboardInterrupt from None
                    rows.append(row)
                    print(f"----- {row.verdict.upper()}  ({row.seconds:.0f}s, "
                          f"{row.steps} steps)  title: {row.title!r}"
                          + (f"  [{row.note}]" if row.note else ""))
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        if chrome_process is not None:
            chrome_process.kill()
        if rows:
            summarize([r for r in rows if r.verdict != "n/a"], arms)
            out = RESULTS / "rows.csv"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text("task,arm,verdict,seconds,steps,calls,title,note\n" + "\n".join(
                f'{r.task},{r.arm},{r.verdict},{r.seconds:.1f},{r.steps},{r.calls},'
                f'"{r.title}","{r.note}"' for r in rows), encoding="utf-8")
            print(f"\nrows: {out}")


if __name__ == "__main__":
    main()

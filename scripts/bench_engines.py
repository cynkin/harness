"""cuse's engines, one set of tasks, one verdict rule.

    python scripts/bench_engines.py --arm jev
    python scripts/bench_engines.py --arm jev --arm uia --task form --task cookies

The arms:

  graph    cuse as it was: vision describes, planner plans in words, vision
           grounds the words onto a numbered control. The control.
  jev      cuse's agent now (agent/engine_graph.py): the engine, JEV's architecture
           rebuilt inside cuse with Jev deciding, as a LangGraph graph. A browser
           task is read over CDP (agent/web), a desktop one through UI Automation
           (agent/native). (docs/jev/04-rework.md)
  uia      the same graph, with every page opened in a plain Chrome that has no
           debugging port — the person's everyday browser — and so read through
           UI Automation like any app. Desktop tasks run as in `jev`.
  ext      the same graph in the person's everyday browser as it is now read:
           through cuse's extension (extension/, agent/web/tab.py), the DOM as
           over CDP, with real clicks and typing through Windows. The throwaway
           Chrome is given a debugging port only to install the extension;
           the run never uses it. Takes over the mouse. Desktop tasks as in `jev`.

One task goes from app to app: chat-notes sends a prompt in a chat page (over
CDP), waits for the reply, copies it, opens the Notes fixture the goal mentions,
pastes it there and saves it through the Save As dialog. It is judged by the
file saved, and runs only in the `jev` arm. It uses the machine's clipboard, as
a person's copy and paste would.

Every arm is judged the same way: the fixture page says in its own title what
state it is in, and only that decides pass or fail. The agent's own claim is
never trusted; it is used only to tell a failure from a false claim.

The `graph` arm drives the real screen with pyautogui, so it takes over the
machine while it runs. The `jev` arm drives a Chrome tab over CDP, brought to
the front so the run can be watched, or brings a desktop app to the front and
posts its clicks to the app's windows: the mouse stays where it is.

JEV UltraFast itself (its `jev` and `jev+` arms, as shipped) and the `indexed`
engine were measured and removed: docs/jev/03-results.md has their numbers.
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
sys.path.insert(0, str(ROOT / "tests"))

from agent import config, graph, primitives, profile, timing  # noqa: E402

import bench  # noqa: E402  the task list, the fixtures and the verdict rule

ARMS = ("graph", "jev", "uia", "ext")
RESULTS = config.RUNS_DIR / "engine-bench"
# Not 9222: that is cuse's own Chrome (config.CDP_PORT), which may be open.
DEBUG_PORT = 9229


# Tasks that go from app to app, run only through the graph (`jev`). The bench
# stands in for the Start menu — these are the only apps a run may open — and
# for the person's yes to exactly the steps listed.
PROMPT = "name the three primary colours"
CHAT_NOTES = bench.Task(
    "chat-notes", "chat/index.html",
    f"send the prompt '{PROMPT}' in this chat, copy the answer into a new Notes file "
    f"and save it as 'answer.txt'",
    ready="Chat", expect="Saved: answer.txt", steps=20,
    workspace="files/desktop-save/workspace",
    expect_file=("answer.txt", f'You asked: "{PROMPT}". Red, yellow and blue are the three '
                               f'primary colours of paint.'))
CROSS = {"chat-notes": {"apps": {"Notes": bench.Task("notes", "desktop/save.ps1", "", "Notes", "", 0)},
                        "allow": {("launch", "Notes"), ("click", "Send")}}}
TASKS = bench.TASKS + [CHAT_NOTES]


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


def answers_for(task):
    """The task's known answers to a question, as bench._scripted gives graph.py;
    to anything else, the question's default, which is what nobody being there gives."""
    def choose(request):
        for label in task.answers:
            picked = next((o for o in request["options"] if o.startswith(label)), None)
            if picked:
                print(f"\n  ?? {request['question']}\n  > {picked}   (answered by the bench)")
                return picked
        return request.get("default")
    return choose


def approver(allowed):
    """The person's yes to exactly the (verb, what) pairs in `allowed`, and no to
    anything else, as nobody being there gives."""
    def approve(request):
        ok = (request["verb"], request["arg"]) in allowed
        print(f"\n  !! {request.get('reason', 'RISKY')}: {request['verb']}: {request['arg']}"
              f"\n  > {'yes' if ok else 'no'}   (answered by the bench)")
        return ok
    return approve


def through_graph(page, task, stand_in=None, apps=None, allow=()):
    """engine_graph.run on `page`, with the bench standing in for the person.

    `apps`: {name: a function that starts it and returns its Window}, the only
    apps the run may open — the goal's words are matched against these names
    alone, and nothing on this machine's Start menu is ever started.
    """
    from agent import engine_graph, surface
    apps = apps or {}
    saved = (engine_graph._handover, engine_graph._choose, engine_graph._answer,
             engine_graph._approve, surface.apps_named, surface.apps_mentioned, surface.open_app)
    named, mentioned = surface.apps_named, surface.apps_mentioned
    if stand_in:
        engine_graph._handover = lambda request: stand_in(page, request["why"])
    engine_graph._choose = answers_for(task)
    engine_graph._answer = lambda request: request.get("default", "")
    engine_graph._approve = approver(allow)
    surface.apps_named = lambda goal, installed=None: named(goal, {n: n for n in apps})
    surface.apps_mentioned = lambda goal, installed=None: mentioned(goal, {n: n for n in apps})
    surface.open_app = lambda app_id: apps[app_id]()
    try:
        # Nothing learned here reaches the person's memory: a bench page is not their site.
        return engine_graph.run(task.goal, max_steps=task.steps, page=page, learn=False)
    finally:
        (engine_graph._handover, engine_graph._choose, engine_graph._answer,
         engine_graph._approve, surface.apps_named, surface.apps_mentioned, surface.open_app) = saved


def web_trial(task, n):
    """A browser task, in its own tab over CDP, judged by the page's title."""
    import PIL.Image
    from agent.web import cdp as web_cdp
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
            claimed, stop, r = through_graph(page, task, _stand_in(task))
        seconds = time.time() - t0
        title = page.evaluate("document.title")
    except Exception as e:
        traceback.print_exc(file=bench._Tee(sys.stdout, transcript))
        if page is not None:
            page.close()
        connection.close()
        return Row(task.name, "jev", "error", time.time() - t0, None, 0, 0, str(e)[:60])
    verdict = bench.judge(title, task.expect, claimed, ready=task.ready)
    calls = r.decisions + timing.totals().get("value calls", (0, 0))[1]
    if verdict != "pass":
        shot = None
        with contextlib.suppress(Exception):
            shot = PIL.Image.open(io.BytesIO(page.screenshot()))
        result = bench.Result(task.name, "jev", verdict, seconds, title)
        print(f"      saved {bench.record(result, task, transcript.getvalue(), shot, RESULTS)}")
    page.close()
    connection.close()
    return Row(task.name, "jev", verdict, seconds, bench.page_title(title), r.steps, calls,
               stop if stop != "done" else "")


def _window_of(pid):
    """The top-level window of process `pid` that shows a fixture, or None."""
    import uiautomation as auto
    for w in auto.GetRootControl().GetChildren():
        try:
            if w.ProcessId == pid and (w.Name or "").startswith(bench.MARK):
                return w
        except Exception:
            continue
    return None


def cross_trial(task, n):
    """A task that starts in a page over CDP and goes on in a desktop fixture it
    opens. Judged by that app's title and the file it saved."""
    from agent.native.window import Window
    from agent.web import cdp as web_cdp
    from agent.web.page import Page
    spec = CROSS[task.name]
    workspace = bench.fresh_workspace(task, config.RUNS_DIR / f"ws-{task.name}-jev-{n}")
    before = bench.snapshot(workspace)
    started = []            # the apps this run opened: the only processes the bench closes

    def opener(app_task):
        def start():
            process = bench.open_app(app_task, workspace)
            started.append(process)
            deadline = time.time() + 30
            while time.time() < deadline:
                w = _window_of(process.pid)
                if w is not None and bench.page_title(w.Name) == app_task.ready:
                    time.sleep(1.0)         # let its controls fill in
                    return Window(process.pid)
                time.sleep(0.5)
            return None
        return start
    apps = {name: opener(app_task) for name, app_task in spec["apps"].items()}
    connection = web_cdp.CDP(os.environ["BU_CDP_WS"])
    page = Page(connection, (bench.FIXTURES / task.page).as_uri())
    transcript = io.StringIO()
    timing.reset()
    t0 = time.time()
    try:
        try:
            with contextlib.redirect_stdout(bench._Tee(sys.stdout, transcript)), \
                    profile.use(task.facts or {}):
                claimed, stop, r = through_graph(page, task, apps=apps, allow=spec["allow"])
        except Exception as e:
            traceback.print_exc(file=bench._Tee(sys.stdout, transcript))
            return Row(task.name, "jev", "error", time.time() - t0, None, 0, 0, str(e)[:60])
        seconds = time.time() - t0
        w = _window_of(started[0].pid) if started else None
        title = w.Name if w is not None else page.evaluate("document.title")
        verdict = bench.judge(title, task.expect, claimed, ready=task.ready)
        if verdict == "pass" and not bench.files_ok(task, workspace, before):
            verdict = "false claim" if claimed else "fail"
        calls = r.decisions + timing.totals().get("value calls", (0, 0))[1]
        if verdict != "pass":
            shot = None
            with contextlib.suppress(Exception):
                shot = primitives.screenshot()
            result = bench.Result(task.name, "jev", verdict, seconds, title)
            print(f"      saved {bench.record(result, task, transcript.getvalue(), shot, RESULTS)}")
        return Row(task.name, "jev", verdict, seconds, bench.page_title(title), r.steps, calls,
                   stop if stop != "done" else "")
    finally:
        for process in started:
            bench.close_app(process)
        page.close()
        connection.close()


def native_trial(task, n):
    """A desktop task, through UI Automation, judged by its window title."""
    from agent.native.window import Window
    workspace = (bench.fresh_workspace(task, config.RUNS_DIR / f"ws-{task.name}-jev-{n}")
                 if task.workspace else None)
    before = bench.snapshot(workspace) if workspace else None
    app = bench.open_app(task, workspace)
    transcript = io.StringIO()
    try:
        if not bench.wait_ready(task):
            return Row(task.name, "jev", "setup failed", 0.0, None, 0, 0)
        timing.reset()
        t0 = time.time()
        try:
            with contextlib.redirect_stdout(bench._Tee(sys.stdout, transcript)), \
                    profile.use(task.facts or {}):
                claimed, stop, r = through_graph(Window(app.pid), task)
        except Exception as e:
            traceback.print_exc(file=bench._Tee(sys.stdout, transcript))
            return Row(task.name, "jev", "error", time.time() - t0, None, 0, 0, str(e)[:60])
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
            result = bench.Result(task.name, "jev", verdict, seconds, title)
            print(f"      saved {bench.record(result, task, transcript.getvalue(), shot, RESULTS)}")
        return Row(task.name, "jev", verdict, seconds, bench.page_title(title), r.steps, calls,
                   stop if stop != "done" else "")
    finally:
        bench.close_app(app)


def uia_trial(chrome, task, n):
    """A browser task in a Chrome with no debugging port, through UI Automation."""
    from agent.native.window import Window
    browser_dir = config.RUNS_DIR / f"chrome-bench-{task.name}-uia-{n}"
    bench.open_page(chrome, task, browser_dir)
    transcript = io.StringIO()
    try:
        if not bench.wait_ready(task):
            return Row(task.name, "uia", "setup failed", 0.0, None, 0, 0)
        window = Window(bench.fixture_window().ProcessId)

        def stand_in(page, why):
            # As bench.standing_in does for graph.py: the box ticked through UI
            # Automation, as the person would tick it.
            kind, _, name = task.handover.partition(":")
            control = bench._find(bench.fixture_window(), name) if kind == "toggle" else None
            if control is None:
                print("  (nobody is here to take over)")
                return False
            control.GetTogglePattern().Toggle()
            print(f"  (the bench, standing in for the person, ticked {name!r})")
            time.sleep(1)
            return True
        timing.reset()
        t0 = time.time()
        try:
            with contextlib.redirect_stdout(bench._Tee(sys.stdout, transcript)), \
                    profile.use(task.facts or {}):
                claimed, stop, r = through_graph(window, task, stand_in if task.handover else None)
        except Exception as e:
            traceback.print_exc(file=bench._Tee(sys.stdout, transcript))
            return Row(task.name, "uia", "error", time.time() - t0, None, 0, 0, str(e)[:60])
        seconds = time.time() - t0
        w = bench.fixture_window()
        title = w.Name if w is not None else None
        verdict = bench.judge(title, task.expect, claimed, ready=task.ready)
        calls = r.decisions + timing.totals().get("value calls", (0, 0))[1]
        if verdict != "pass":
            shot = None
            with contextlib.suppress(Exception):
                shot = primitives.screenshot()
            result = bench.Result(task.name, "uia", verdict, seconds, title)
            print(f"      saved {bench.record(result, task, transcript.getvalue(), shot, RESULTS)}")
        return Row(task.name, "uia", verdict, seconds, bench.page_title(title), r.steps, calls,
                   stop if stop != "done" else "")
    finally:
        bench.close_chrome(browser_dir)


def ext_trial(task, n):
    """A browser task in a Chrome window through cuse's extension, judged by the page's title."""
    import PIL.Image
    import web_chrome
    from agent.web.tab import Tab
    url = (bench.FIXTURES / task.page).as_uri()
    transcript = io.StringIO()

    def stand_in(page, why):
        # The box ticked through UI Automation, as the person would tick it.
        kind, _, name = task.handover.partition(":")
        control = bench._find(bench.fixture_window(), name) if kind == "toggle" else None
        if control is None:
            print("  (nobody is here to take over)")
            return False
        control.GetTogglePattern().Toggle()
        print(f"  (the bench, standing in for the person, ticked {name!r})")
        time.sleep(1)
        return True
    # The page in UI Automation too, as uia_trial's Chrome has it, so the stand-in
    # can find the box a person would tick at a handover (captcha).
    with web_chrome.with_extension("--force-renderer-accessibility", show=True) as (_, link):
        tab = None
        timing.reset()
        t0 = time.time()
        try:
            tab = Tab.open(link, url)
            t0 = time.time()
            with contextlib.redirect_stdout(bench._Tee(sys.stdout, transcript)),                     profile.use(task.facts or {}):
                claimed, stop, r = through_graph(tab, task, stand_in if task.handover else None)
            seconds = time.time() - t0
            title = tab.title()
        except Exception as e:
            traceback.print_exc(file=bench._Tee(sys.stdout, transcript))
            return Row(task.name, "ext", "error", time.time() - t0, None, 0, 0, str(e)[:60])
        verdict = bench.judge(title, task.expect, claimed, ready=task.ready)
        calls = r.decisions + timing.totals().get("value calls", (0, 0))[1]
        if verdict != "pass":
            shot = None
            with contextlib.suppress(Exception):
                shot = PIL.Image.open(io.BytesIO(tab.screenshot()))
            result = bench.Result(task.name, "ext", verdict, seconds, title)
            print(f"      saved {bench.record(result, task, transcript.getvalue(), shot, RESULTS)}")
        return Row(task.name, "ext", verdict, seconds, bench.page_title(title), r.steps, calls,
                   stop if stop != "done" else "")


# -------------------------------------------------------------------- driver

def summarize(rows, arms):
    tasks = sorted({r.task for r in rows}, key=lambda t: [x.name for x in TASKS].index(t))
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


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--arm", action="append", choices=ARMS + ("all",), default=None)
    p.add_argument("--reps", type=int, default=1)
    p.add_argument("--task", action="append", choices=[t.name for t in TASKS])
    p.add_argument("--chrome")
    args = p.parse_args()

    arms = list(ARMS) if not args.arm or "all" in args.arm else args.arm
    # chat-notes only when asked for: it opens an app and uses the clipboard.
    tasks = [t for t in TASKS if t.name in (args.task or [x.name for x in bench.TASKS])]
    chrome = args.chrome or bench.find_chrome()

    config.UNATTENDED = True

    local = [a for a in arms if a in ("graph", "ext")]
    cloud = [a for a in arms if a == "jev"] if any(not bench.is_app(t) for t in tasks) else []
    runs = len(tasks) * len(arms) * args.reps
    print(f"{runs} runs: {len(tasks)} tasks x {args.reps} reps across {', '.join(arms)}")
    if local and not screen_ready():
        raise SystemExit(
            "The screen cannot be grabbed, so the graph arm cannot run.\n"
            "Unlock the machine (and keep it awake) and try again, or use\n"
            "  --arm jev   which reads the pages and apps rather than the screen.")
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
                    print(f"\n===== {task.name}  [{arm}]  run {n + 1}/{args.reps}")
                    try:
                        if task.name in CROSS and arm != "jev":
                            rows.append(Row(task.name, arm, "n/a", 0.0, None, 0, 0))
                            print("----- only the jev arm goes from app to app")
                            continue
                        row = (cross_trial(task, n) if task.name in CROSS
                               else graph_trial(chrome, task, n) if arm == "graph"
                               else native_trial(task, n) if bench.is_app(task)
                               else uia_trial(chrome, task, n) if arm == "uia"
                               else ext_trial(task, n) if arm == "ext"
                               else web_trial(task, n))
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

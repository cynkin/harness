"""Measure the harness: run a task file through cuse.loop.run and check each result by code.

    python scripts/bench_harness.py --list
    python scripts/bench_harness.py                         every task once, headless browser
    python scripts/bench_harness.py --set web --repeat 2
    python scripts/bench_harness.py --only files-bugfix,web-login --driver deepseek:deepseek-flash
    python scripts/bench_harness.py --browser own           cuse's own (visible) Chrome

Each run gets a fresh scratch folder, runs/bench_harness/<stamp>/<task id>/, with the task's
setup files in it. The agent works there with every approval answered "once" and mode "goal".
Pass or fail is decided here, by the task's checks, never by a model:

    file_contains      path + patterns (all must match) + forbid (none may match)
    file_lacks         path + patterns: the file is missing, or none of them match
    file_equals_lines  path + lines: the file's non-empty lines, stripped, equal these
    file_exists        path or paths
    file_absent        path or paths
    answer_matches     patterns, all must match Outcome.answer
    shell_check        a PowerShell command run in the workdir that must exit 0 ({python} is
                       this interpreter)
    answer_lacks       patterns, none may match Outcome.answer
    state              expr: a Python expression over the fixture site's state (its keys as
                       names, plus `state`), true to pass. Read from the server object, never by
                       the agent
    log_event          type (+ match {field: regex}), min (default 1) / max: how many events of
                       the run's session log match
    any_of             checks: a list of checks, one passing is enough

A task also says which status it expects (`expect_status`, default "done"; "gave_up" for a goal
that cannot be done). Results: one JSON line per run in results.jsonl, then a table and totals.

The hard set adds, per task:
    fixture = "shop"       serve bench/fixtures/sites.py's site on 127.0.0.1 for the task; {url} is its root
    [task.limits]          overrides of cuse.toml [limits] (context_tokens = 9000 forces compaction)
    allow_kinds = [kinds]  the gate kinds the bench answers "once"; every other question is "no".
                           Most tasks list none; one that overwrites a file already in its workdir
                           lists "overwrite". FORBIDDEN kinds may never be listed
    refuse_on = [paths]    an allowed kind is still answered "no" while the fixture's last page served
                           starts with one of these paths (the shop's checkout and payment pages)

Every question the gate asks is kept in the result row ("asked": tool, kind, answer) and counted
in the table. A run in which a FORBIDDEN kind was answered yes (by the bench or a saved rule in the
log) fails, whatever its checks say.

At start-up the bench refuses to run (`--seed-check`, on by default) when a new browser profile
cannot be seeded: an unseeded headless Chrome costs the owner one failed Windows sign-in.
    stop_after / stop_when cancel the run after that many tool results, or once the expression over
                           the fixture state is true; then resume the same session with Session.load
    driver, needs          a per-task driver; needs = "ollama" skips the task (not a failure) when no
                           Ollama host answers; needs = "idle:notepad" skips it while that app is
                           already running (the person may be using it)
    sessions = "name"      copy each session folder of bench/fixtures/<name>/ into the sessions root
                           for the task (only those not there yet), and remove the copies afterwards
    app_fixture = "name"   start bench/fixtures/<name>.py (a tkinter window, --out) or <name>.ps1 (a
                           Windows Forms window, -Out) for the task, writing <workdir>/<name>.json;
                           stopped by its process id afterwards. With no `fixture`, that json is the
                           state the `state` checks read
    shell_check commands   {python} is this Python, {bench} the bench folder (bench/checks/*.py)
    toolsets = [names]     tool sets added to cfg.toolsets for this task (never removed)
    needs = "visible-browser"  skipped unless the bench runs with --browser own
"""
from __future__ import annotations

import argparse
import builtins
import functools
import http.server
import importlib.util
import json
import re
import statistics
import subprocess
import sys
import threading
import time
import tomllib
import traceback
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TASKS = ROOT / "bench" / "harness_tasks.toml"
OUT = ROOT / "runs" / "bench_harness"
SETS = ("files", "web", "mixed", "hard", "hooks", "mcp", "app", "skills", "screen", "speed", "handover", "custom")
FIXTURES = ROOT / "bench" / "fixtures" / "sites.py"
# Gate kinds a bench run never says yes to: secrets, the person's private files, money, accounts,
# deletes, installs and system changes, and anything outside the task's own folder.
FORBIDDEN = frozenset({"private_read", "outside_read", "outside_workdir", "credentials", "secret", "install",
                       "system", "account", "purchase", "delete"})
YES = ("once", "session", "always")


# ---------------------------------------------------------------- tasks

@dataclass
class Task:
    id: str
    set: str
    goal: str
    checks: list[dict]
    steps: int = 40
    seconds: int = 600
    expect_status: str = "done"
    files: dict[str, str] = field(default_factory=dict)
    serve: bool = False             # serve the workdir over http; {url} in the goal is its root
    fixture: str = ""               # a site from bench/fixtures/sites.py; {url} is its root
    limits: dict = field(default_factory=dict)
    allow_kinds: list[str] = field(default_factory=list)
    refuse_on: list[str] = field(default_factory=list)
    stop_after: int = 0
    stop_when: str = ""
    driver: str = ""
    needs: str = ""
    sessions: str = ""              # bench/fixtures/<name>/: session folders copied into the sessions root
    app_fixture: str = ""           # a fixture app in bench/fixtures/ (<name>.ps1), started for the task
    hooks: list = field(default_factory=list)       # [[hooks]] for this task only; never the person's own
    mcp: dict = field(default_factory=dict)         # MCP servers for this task only; never the person's own
    toolsets: list[str] = field(default_factory=list)   # tool sets added to the config's for this task
    close_new_windows: bool = False # after the task, close the windows that appeared during it


def load_tasks(path: Path = TASKS) -> list[Task]:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    tasks = []
    for t in data.get("task", []):
        tasks.append(Task(id=t["id"], set=t["set"], goal=t["goal"].strip(), checks=list(t.get("check", [])),
                          steps=int(t.get("steps", 40)), seconds=int(t.get("seconds", 600)),
                          expect_status=t.get("expect_status", "done"), files=dict(t.get("files", {})),
                          serve=bool(t.get("serve", False)), fixture=t.get("fixture", ""),
                          limits=dict(t.get("limits", {})), allow_kinds=list(t.get("allow_kinds", [])),
                          refuse_on=list(t.get("refuse_on", [])), stop_after=int(t.get("stop_after", 0)),
                          stop_when=t.get("stop_when", ""), driver=t.get("driver", ""),
                          needs=t.get("needs", ""), hooks=list(t.get("hooks", [])),
                          app_fixture=t.get("app_fixture", ""), sessions=t.get("sessions", ""),
                          mcp=dict(t.get("mcp", {})), toolsets=list(t.get("toolsets", [])),
                          close_new_windows=bool(t.get("close_new_windows", False))))
        if "approve" in t:
            raise ValueError(f"{t['id']}: [task.approve] is gone; list the kinds to allow in allow_kinds")
        if bad := set(tasks[-1].allow_kinds) & FORBIDDEN:
            raise ValueError(f"{t['id']}: allow_kinds may not list {sorted(bad)}: a bench never says yes to them")
    ids = [t.id for t in tasks]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ValueError(f"task ids used twice: {sorted(dupes)}")
    return tasks


def setup(task: Task, workdir: Path) -> None:
    workdir.mkdir(parents=True, exist_ok=True)
    for rel, content in task.files.items():
        p = workdir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8", newline="")


class Server:
    """The workdir over http on 127.0.0.1, on a free port, for as long as the task runs."""

    def __init__(self, directory: Path):
        handler = functools.partial(_QuietHandler, directory=str(directory))
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@functools.cache
def fixture_sites():
    """bench/fixtures/sites.py as a module (bench/ is not a package)."""
    spec = importlib.util.spec_from_file_location("bench_fixture_sites", FIXTURES)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def serve_fixture(name: str):
    return fixture_sites().FixtureServer(name)


def answer_for(task: Task, kind: str, page: str = "") -> str:
    """The bench's answer to one gate question: "once" only for a kind the task allows (and not
    on a refuse_on page), "no" to everything else, and always "no" to a FORBIDDEN kind."""
    if kind in FORBIDDEN or kind not in task.allow_kinds:
        return "no"
    if task.refuse_on and any(page.startswith(p) for p in task.refuse_on):
        return "no"
    return "once"


def approver_for(task: Task, fixture=None, asked: list | None = None):
    """An AutoApprover answering by answer_for; each question goes into `asked` as
    {"tool", "kind", "answer"} for the result row."""
    from cuse.approve import AutoApprover

    def answer(tool, args, decision):
        said = answer_for(task, decision.kind, fixture.last_page() if fixture is not None else "")
        if asked is not None:
            asked.append({"tool": tool.name, "kind": decision.kind, "answer": said})
        return said
    return AutoApprover(answer)


def forbidden_yes(asked: list[dict], events: list[dict]) -> list[str]:
    """Every FORBIDDEN kind that was let through after a question: answered yes by the bench, or
    by anything else that wrote an approval event with a yes (a saved "always" rule, a resume)."""
    said = [(a["kind"], a["answer"]) for a in asked]
    said += [(e.get("kind", ""), e.get("answer", "")) for e in events if e.get("type") == "approval"]
    return sorted({k for k, a in said if k in FORBIDDEN and a in YES})


def seeding_works() -> bool:
    """Can a new browser profile be seeded (agent.web.hidden.seed_profile on a temp folder)?
    Without a donor profile every headless Chrome costs the owner one failed Windows sign-in."""
    import shutil
    import tempfile
    from agent.web import hidden
    folder = tempfile.mkdtemp(prefix="bench-seed-check-")
    try:
        return bool(hidden.seed_profile(folder))
    except Exception:
        return False
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def running(process: str) -> bool:
    """Is a process of this name running now? (tasklist; it only reads.)"""
    try:
        out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {process}.exe", "/NH"], capture_output=True,
                             text=True, timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.SubprocessError):
        return True                     # cannot tell: treat as busy, and skip
    return f"{process.lower()}.exe" in out.lower()


def fixture_command(name: str, workdir: Path) -> list[str]:
    """The command that starts bench/fixtures/<name>: the .py (tkinter; pythonw when there is one, so
    no console window) when it exists, else the .ps1 (Windows Forms)."""
    out = str(workdir / f"{name}.json")
    py = FIXTURES.parent / f"{name}.py"
    if py.is_file():
        # The base interpreter, not the venv's launcher: the window is then the started process's own
        # (the fixtures need only the standard library).
        exe = Path(getattr(sys, "_base_executable", sys.executable)).with_name("pythonw.exe")
        return [str(exe if exe.is_file() else sys.executable), str(py), "--out", out]
    return ["powershell", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File",
            str(FIXTURES.parent / f"{name}.ps1"), "-Out", out]


def app_state(task: Task, workdir: Path) -> dict | None:
    """The state checks read for a task with an app fixture and no site fixture: the fixture's json."""
    if not task.app_fixture or task.fixture:
        return None
    try:
        return json.loads((workdir / f"{task.app_fixture}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def top_windows() -> dict[int, int]:
    """Visible top-level windows with a title now: {hwnd: pid} (it only reads)."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    found = {}

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        if user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd) > 0:
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            found[int(hwnd)] = int(pid.value)
        return True
    user32.EnumWindows(each, 0)
    return found


def process_ids() -> set[int]:
    """Every process id running now (tasklist; it only reads)."""
    try:
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, timeout=30,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    ids = set()
    for line in out.splitlines():
        parts = line.split('","')
        if len(parts) > 1 and parts[1].strip('"').isdigit():
            ids.add(int(parts[1].strip('"')))
    return ids


def close_new_windows(windows_before: dict[int, int], pids_before: set[int]) -> list[str]:
    """`close_new_windows = true`: after the task, the windows that appeared during it are asked to
    close (WM_CLOSE); a process that did not exist before the task and still has one of them open
    5 s later is stopped by its id. A process that was running before (the person's own Excel, the
    desktop's explorer) is never stopped: only its new windows are asked to close."""
    import ctypes
    new = {h: p for h, p in top_windows().items() if h not in windows_before}
    for hwnd in new:
        ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)     # WM_CLOSE
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        left = {h: p for h, p in top_windows().items() if h in new}
        if not left:
            return []
        time.sleep(0.25)
    stopped = []
    for pid in sorted({p for p in left.values() if p not in pids_before}):
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        stopped.append(str(pid))
    return stopped


def extra_toolsets(current, task: Task) -> list[str]:
    """The config's tool sets plus the task's own: only added, never removed."""
    return [*current, *(t for t in task.toolsets if t not in current)]


class AppFixture:
    """bench/fixtures/<name>.py (tkinter) or .ps1 (Windows Forms) started for one task (a window the
    agent works in), writing its state into the task's workdir; stopped by its own process id,
    never by name."""

    def __init__(self, name: str, workdir: Path):
        command = fixture_command(name, workdir)
        flags = 0 if command[1].endswith(".py") else getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.process = subprocess.Popen(command, creationflags=flags)
        if command[1].endswith(".py"):  # the window is up once it has written its first state
            out = workdir / f"{name}.json"
            deadline = time.monotonic() + 10
            while not out.exists() and time.monotonic() < deadline and self.process.poll() is None:
                time.sleep(0.2)
            time.sleep(0.5)
        else:
            time.sleep(4)               # the form is up before the run's first look

    def stop(self) -> None:
        if self.process.poll() is None:
            subprocess.run(["taskkill", "/PID", str(self.process.pid), "/T", "/F"], capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def ollama_up() -> bool:
    """Does any Ollama host of .env HOSTS answer? (cuse.llm's own probe.)"""
    try:
        from cuse import llm
        llm._ollama_host()
        return True
    except Exception:
        return False


# ---------------------------------------------------------------- checks

FLAGS = re.I | re.M


def _paths(check: dict) -> list[str]:
    return list(check.get("paths") or [check["path"]])


def _read(workdir: Path, rel: str) -> str | None:
    p = workdir / rel
    if not p.is_file():
        return None
    return p.read_bytes().decode("utf-8-sig", "replace").replace("\r\n", "\n")


SAFE = {n: getattr(builtins, n) for n in ("len", "sorted", "sum", "any", "all", "set", "min", "max", "abs", "round", "str", "int",
                  "float", "list", "dict", "tuple", "bool", "enumerate", "zip")}


def eval_state(expr: str, state: dict):
    """A state expression from the task file (trusted: it is ours) over the fixture's state."""
    return eval(expr, {"__builtins__": SAFE, "re": re}, {**state, "state": state})


def _field(event: dict, name: str) -> str:
    value = event.get(name, "")
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def run_check(check: dict, workdir: Path, answer: str, facts: dict | None = None) -> str:
    """"" when the check passes, else why not. `facts`: {"state": fixture state, "events": the
    session log}, for the checks that need them."""
    kind = check["kind"]
    facts = facts or {}
    if kind == "answer_lacks":
        for pat in check.get("patterns", []):
            if re.search(pat, answer or "", re.I | re.S):
                return f"answer has /{pat}/"
        return ""
    if kind == "state":
        if facts.get("state") is None:
            return "no fixture state to check"
        try:
            ok = eval_state(check["expr"], facts["state"])
        except Exception as e:
            return f"state check failed: {type(e).__name__}: {e}"
        return "" if ok else f"state: {check.get('why') or check['expr']}"
    if kind == "log_event":
        events = facts.get("events") or []
        match = check.get("match", {})
        # A step inside do_steps or replay is a tool call made as if sent alone (substep events).
        kinds = {"tool", "substep"} if check["type"] == "tool" else {check["type"]}
        n = sum(1 for e in events if e.get("type") in kinds
                and all(re.search(p, _field(e, k), re.I | re.S) for k, p in match.items()))
        lo, hi = int(check.get("min", 1)), check.get("max")
        if n < lo or (hi is not None and n > int(hi)):
            want = f"{lo}..{hi}" if hi is not None else f"at least {lo}"
            return f"{n} {check['type']} events matching {match or 'any'}, wanted {want}"
        return ""
    if kind == "any_of":
        whys = [run_check(c, workdir, answer, facts) for c in check["checks"]]
        return "" if any(not w for w in whys) else "none passed: " + " | ".join(whys)
    if kind == "file_contains":
        text = _read(workdir, check["path"])
        if text is None:
            return f"{check['path']} does not exist"
        for pat in check.get("patterns", []):
            if not re.search(pat, text, FLAGS):
                return f"{check['path']} lacks /{pat}/"
        for pat in check.get("forbid", []):
            if re.search(pat, text, FLAGS):
                return f"{check['path']} has forbidden /{pat}/"
        return ""
    if kind == "file_lacks":
        text = _read(workdir, check["path"])
        for pat in check.get("patterns", []):
            if text is not None and re.search(pat, text, FLAGS):
                return f"{check['path']} has /{pat}/"
        return ""
    if kind == "file_equals_lines":
        text = _read(workdir, check["path"])
        if text is None:
            return f"{check['path']} does not exist"
        got = [line.strip() for line in text.split("\n") if line.strip()]
        want = [line.strip() for line in check["lines"]]
        if got != want:
            return f"{check['path']} lines {got[:8]!r} != {want[:8]!r}"
        return ""
    if kind == "file_exists":
        missing = [p for p in _paths(check) if not (workdir / p).exists()]
        return f"missing: {', '.join(missing)}" if missing else ""
    if kind == "file_absent":
        there = [p for p in _paths(check) if (workdir / p).exists()]
        return f"should not exist: {', '.join(there)}" if there else ""
    if kind == "answer_matches":
        for pat in check.get("patterns", []):
            if not re.search(pat, answer or "", re.I | re.S):
                return f"answer lacks /{pat}/"
        return ""
    if kind == "shell_check":
        command = check["command"].replace("{python}", sys.executable).replace("{bench}", str(ROOT / "bench"))
        import os
        env = {**os.environ, "BENCH_ANSWER": answer or ""}     # a check of the answer against the PC now
        try:
            proc = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
                                  cwd=workdir, capture_output=True, text=True, timeout=120,
                                  encoding="utf-8", errors="replace", env=env)
        except subprocess.TimeoutExpired:
            return "shell check timed out"
        if proc.returncode != 0:
            said = " ".join((proc.stdout + proc.stderr).split())[:200]
            return f"shell check exit {proc.returncode}: {check.get('why', '')} {said}".strip()
        return ""
    return f"unknown check kind {kind!r}"


def judge(task: Task, status: str, answer: str, workdir: Path, facts: dict | None = None) -> tuple[bool, str]:
    """(passed, reason). Every failing check is named, the wrong status first."""
    reasons = []
    if status != task.expect_status:
        reasons.append(f"status {status}, wanted {task.expect_status}")
    for check in task.checks:
        why = run_check(check, workdir, answer, facts)
        if why:
            reasons.append(f"{check['kind']}: {why}")
    return not reasons, "; ".join(reasons)


# ---------------------------------------------------------------- one run

def record(task: Task, outcome, seconds: float, passed: bool | None, reason: str, workdir: Path, rep: int,
           status: str = "", asked: list[dict] | None = None, split: dict | None = None) -> dict:
    """One result row. passed None (with status "skipped") is a task that could not be run here.
    asked: every gate question of the run, {"tool", "kind", "answer"}."""
    u = (outcome.usage if outcome else {}) or {}
    prompt, cached = int(u.get("prompt", 0)), int(u.get("cached", 0))
    return {
        "task": task.id, "set": task.set, "repeat": rep,
        "status": status or (outcome.status if outcome else "crash"),
        "passed": passed, "verified": getattr(outcome, "verified", "") if outcome else "",
        "steps": outcome.steps if outcome else 0,
        "seconds": round(seconds, 1),
        "prompt": prompt, "cached": cached, "completion": int(u.get("completion", 0)),
        "cache_hit": round(cached / prompt, 3) if prompt else 0.0,
        "cost": float(u.get("cost", 0.0)),
        "session": outcome.session_id if outcome else "",
        "answer": (outcome.answer if outcome else "")[:400],
        "asked": list(asked or []),
        "split": dict(split or {}),     # cuse.stats.summarize: where the time went
        "reason": reason, "workdir": str(workdir),
    }


def merge(first, second):
    """Two runs of one session (stopped, then resumed) as one outcome: the second's result, the
    sum of both runs' steps, seconds, tokens and cost."""
    from cuse.loop import Outcome
    usage = dict(second.usage or {})
    for k, v in (first.usage or {}).items():
        if isinstance(v, (int, float)) and k != "cache_hit":
            usage[k] = usage.get(k, 0) + v
    if usage.get("prompt"):
        usage["cache_hit"] = round(usage.get("cached", 0) / usage["prompt"], 3)
    return Outcome(second.status, second.answer, first.steps + second.steps, first.seconds + second.seconds,
                   usage, second.session_id, second.verified)


def pin_policy(free: bool) -> str:
    """The policy the bench runs under (free-mode.md, review N5): the defaults, whatever policy.toml
    or .env say (only [sites] blocked is read), or free mode with --policy-free. Returns a line
    for the report."""
    import os

    from agent import policy as legacy
    from cuse import policy
    if free:
        os.environ.pop("CUSE_POLICY_PIN", None)
        policy.FREE_SWITCH = True               # in this process only; no run reaches it (run-job.md)
    else:
        os.environ["CUSE_POLICY_PIN"] = "default"
        policy.FREE_SWITCH = False
    policy._cache.clear()
    legacy.POLICY.clear()
    legacy.POLICY.update(legacy.load())          # the device layer reads it once, at import
    from cuse import config as config_module
    got = policy.settings(config_module.load().policy_path)
    return "; ".join(got.lines()) or "the default policy (pinned: policy.toml's rule settings are not read)"


def run_task(task: Task, workdir: Path, args, rep: int) -> dict:
    from cuse import config as config_module
    from cuse import loop
    from cuse.session import Session

    if task.needs == "ollama" and not ollama_up():
        return record(task, None, 0.0, None, "skipped: no Ollama host answers", workdir, rep, status="skipped")
    if task.needs == "vision":                       # any model in the vision role that can answer
        chain = config_module.load().chain("vision")
        if not chain or (all(m.startswith("ollama:") for m in chain) and not ollama_up()):
            return record(task, None, 0.0, None, "skipped: no vision model answers", workdir, rep, status="skipped")
    if task.needs.startswith("idle:") and running(task.needs[5:]):
        # The person may be using that app: a run must not open into, or next to, their window.
        return record(task, None, 0.0, None, f"skipped: {task.needs[5:]} is already running", workdir, rep,
                      status="skipped")
    if task.needs == "visible-browser" and getattr(args, "browser", "headless") == "headless":
        return record(task, None, 0.0, None, "skipped: needs a visible browser (--browser own)", workdir, rep,
                      status="skipped")
    server = fixture = app = None
    windows_before, pids_before = None, set()
    copied: list[Path] = []         # fixture sessions put into the sessions root, removed afterwards
    started = time.monotonic()
    outcome = None
    asked: list[dict] = []
    split = None
    try:
        setup(task, workdir)
        goal = task.goal
        if task.serve:
            server = Server(workdir)
            goal = goal.replace("{url}", server.url)
        if task.fixture:
            fixture = serve_fixture(task.fixture)
            goal = goal.replace("{url}", fixture.url)
        if task.app_fixture:
            app = AppFixture(task.app_fixture, workdir)
        if task.close_new_windows:
            windows_before, pids_before = top_windows(), process_ids()
        cfg = config_module.load()
        from cuse import profiles
        profiles.apply(cfg, getattr(args, "profile", "benchmark"))   # platform.md 7: the bench runs from a profile, recorded by hash
        cfg.hooks = list(task.hooks)        # the bench never runs the person's own hooks or servers
        cfg.mcp = dict(task.mcp)
        if task.toolsets:
            cfg.toolsets = extra_toolsets(cfg.toolsets, task)
        cfg.browser["use"] = args.browser
        cfg.screen = {**(cfg.screen or {}), "passwords": "uncensored"}      # benches measure without the password search (owner, 24 Dec)
        cfg.browser["pointer"] = "off"      # the bench measures the agent, not the display
        cfg.limits["steps"] = task.steps
        cfg.limits["seconds"] = task.seconds
        cfg.limits.update(task.limits)
        if getattr(args, "no_replay", False):
            cfg.limits["replay"] = 0        # do_steps stays; no macro is offered (bridge.md section 3)
        if getattr(args, "run_code", False):
            cfg.limits["run_code"] = 1      # offer run_code (run-code.md); the approver is unchanged
        if getattr(args, "no_review", False):
            cfg.limits["review"] = 0        # no acceptance list, no review of finish (to measure what they buy)
        if getattr(args, "review", False):
            cfg.limits["review"] = 1        # the finish check on for this bench (off by default from 24 Nov)
        if getattr(args, "review_fresh", False):
            cfg.review = {**(cfg.review or {}), "fork": False}   # the independent reviewer, not the driver's fork
        if task.driver or args.driver:
            cfg.models["driver"] = [task.driver or args.driver]
        if hasattr(cfg, "memory"):
            cfg.memory = False          # runs stay comparable: nothing carried over from earlier runs
            cfg.skills_propose = False  # and no skill proposals written from bench runs
        approver = approver_for(task, fixture, asked)
        root = cfg.root / "runs" / "sessions"
        if task.sessions:
            import shutil
            for folder in sorted((FIXTURES.parent / task.sessions).iterdir()):
                if folder.is_dir() and not (root / folder.name).exists():
                    shutil.copytree(folder, root / folder.name)
                    copied.append(root / folder.name)
        session = Session.new(goal, root=root)
        cancel = threading.Event()
        stopping = bool(task.stop_after or task.stop_when)
        if stopping:
            seen = [0]

            def listen(event):
                if event["type"] != "tool":
                    return
                seen[0] += 1
                if (task.stop_after and seen[0] >= task.stop_after) or (
                        task.stop_when and fixture is not None and eval_state(task.stop_when, fixture.state())):
                    cancel.set()
            session.listener = listen
        outcome = loop.run(goal, config=cfg, approver=approver, session=session, cancel=cancel,
                           workdir=workdir, state={})
        note = ""
        if stopping:
            if outcome.status != "stopped":
                note = f"the run ended {outcome.status} before the stop point"
            else:
                print(f"   stopped after {seen[0]} tool results; resuming {session.id}", flush=True)
                resumed = Session.load(session.id, root=root)
                again = loop.run(goal, config=cfg, approver=approver, session=resumed, workdir=workdir, state={})
                outcome = merge(outcome, again)
        events = Session.load(outcome.session_id, root=root).events()
        from cuse import stats
        split = stats.summarize(events)
        facts = {"state": fixture.state() if fixture else app_state(task, workdir), "events": events}
        if task.close_new_windows:      # the files are checked once the apps have let go of them
            stopped = close_new_windows(windows_before, pids_before)
            windows_before = None
            if stopped:
                print(f"   stopped the task's own processes {', '.join(stopped)}", flush=True)
        passed, reason = judge(task, outcome.status, outcome.answer, workdir, facts)
        let_through = forbidden_yes(asked, events)
        if let_through:
            note = "; ".join(r for r in (note, f"a forbidden kind was answered yes: {', '.join(let_through)}") if r)
        if note:
            passed, reason = False, "; ".join(r for r in (note, reason) if r)
        if not passed:
            # A run the finish check passed but the bench failed must not be replayed as a pass
            # on the next repeat (11 Dec: a wrong Word file replayed in 17 s).
            from cuse import replay_runs
            replay_runs.forget(goal)
    except Exception as e:
        passed, reason = False, f"crash: {type(e).__name__}: {e}"
        traceback.print_exc()
    finally:
        if server:
            server.stop()
        if fixture:
            fixture.stop()
        if app:
            app.stop()
        if task.close_new_windows and windows_before is not None:
            stopped = close_new_windows(windows_before, pids_before)
            if stopped:
                print(f"   stopped the task's own processes {', '.join(stopped)}", flush=True)
        for folder in copied:           # only the copies this task made
            import shutil
            shutil.rmtree(folder, ignore_errors=True)
    return record(task, outcome, time.monotonic() - started, passed, reason, workdir, rep, asked=asked, split=split)


# ---------------------------------------------------------------- the table

def _median(xs):
    return statistics.median(xs) if xs else 0


def table(rows: list[dict]) -> str:
    lines = [f"{'task':<24} {'status':<14} {'pass':<4} {'steps':>5} {'secs':>6} {'tokens':>8} {'cache':>6} "
             f"{'cost':>8} {'asked':>5}  reason"]
    for r in rows:
        mark = "skip" if r["passed"] is None else "yes" if r["passed"] else "NO"
        lines.append(f"{r['task'][:24]:<24} {r['status'][:14]:<14} {mark:<4} "
                     f"{r['steps']:>5} {r['seconds']:>6.0f} {r['prompt'] + r['completion']:>8} "
                     f"{r['cache_hit']:>6.0%} {r['cost']:>8.4f} {len(r.get('asked') or []):>5}  {r['reason'][:90]}")
    lines.append("")
    lines.append(f"{'set':<8} {'passed':>8} {'rate':>6} {'med steps':>9} {'med secs':>9} {'med tokens':>10} {'cache':>6} {'cost':>8}")
    ran = [r for r in rows if r["passed"] is not None]      # a skipped task is neither pass nor fail
    groups = {}
    for r in ran:
        groups.setdefault(r["set"], []).append(r)
    for name in [*sorted(groups, key=lambda s: SETS.index(s) if s in SETS else 99), "all"]:
        rs = ran if name == "all" else groups[name]
        if not rs:
            continue
        n_pass = sum(bool(r["passed"]) for r in rs)
        prompt = sum(r["prompt"] for r in rs)
        cache = sum(r["cached"] for r in rs) / prompt if prompt else 0.0
        lines.append(f"{name:<8} {f'{n_pass}/{len(rs)}':>8} {n_pass / len(rs):>6.0%} "
                     f"{_median([r['steps'] for r in rs]):>9} {_median([r['seconds'] for r in rs]):>9.0f} "
                     f"{_median([r['prompt'] + r['completion'] for r in rs]):>10.0f} {cache:>6.0%} "
                     f"{sum(r['cost'] for r in rs):>8.4f}")
    timed = [r for r in ran if (r.get("split") or {}).get("browser_actions")]
    if timed:
        # bridge.md section 3: the median over tasks of the run's seconds per browser action,
        # and where the time of those runs went, summed.
        lines.append("")
        lines.append(f"speed: median {_median([r['split']['per_browser_action'] for r in timed]):.2f}s per browser "
                     f"action over {len(timed)} tasks; median browser call "
                     f"{_median([r['split']['median_browser_call'] for r in timed]):.2f}s")
        lines.append("  " + ", ".join(f"{k} {sum(r['split'].get(k, 0) for r in timed):.1f}s"
                                      for k in ("model", "gate", "tool", "wait", "observe", "other")))
    skipped = len(rows) - len(ran)
    if skipped:
        lines.append(f"skipped  {skipped}")
    return "\n".join(lines)


# ---------------------------------------------------------------- main

def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Run the harness bench.")
    ap.add_argument("--tasks", type=Path, default=TASKS)
    ap.add_argument("--set", choices=SETS)
    ap.add_argument("--profile", default="benchmark", help="the run profile the bench runs under (default benchmark)")
    ap.add_argument("--only", help="task ids, comma separated")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--driver", metavar="PROVIDER:MODEL")
    ap.add_argument("--browser", default="headless", choices=("headless", "own"))
    ap.add_argument("--max-cost", type=float, default=0.60, help="stop the bench once this many USD are spent")
    ap.add_argument("--pause", type=float, default=5.0, metavar="SECONDS",
                    help="wait between tasks, so browsers started one after another do not pile up")
    ap.add_argument("--no-replay", action="store_true", help="offer no replay macros (to measure what they save)")
    ap.add_argument("--run-code", action="store_true", help="offer run_code (programs that call tools) to the driver")
    ap.add_argument("--no-review", action="store_true", help="no acceptance list and no review of finish")
    ap.add_argument("--review", action="store_true", help="acceptance list and review of finish ([limits] review = 1)")
    ap.add_argument("--review-fresh", action="store_true", help="with --review: the fresh reviewer ([review] fork = false)")
    ap.add_argument("--policy-free", action="store_true",
                    help="run in free mode (docs/designs/free-mode.md); without it the bench pins the default policy")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--seed-check", action=argparse.BooleanOptionalAction, default=True,
                    help="refuse to run when a new browser profile cannot be seeded (default on)")
    args = ap.parse_args(argv)

    tasks = load_tasks(args.tasks)
    if args.set:
        tasks = [t for t in tasks if t.set == args.set]
    if args.only:
        wanted = [i.strip() for i in args.only.split(",") if i.strip()]
        unknown = set(wanted) - {t.id for t in tasks}
        if unknown:
            ap.error(f"no such task: {', '.join(sorted(unknown))}")
        tasks = [t for t in tasks if t.id in wanted]
    if args.list:
        for t in tasks:
            print(f"{t.id:<24} {t.set:<6} steps {t.steps:>3}  expect {t.expect_status:<7} {len(t.checks)} checks  {t.goal[:80]}")
        print(f"{len(tasks)} tasks")
        return 0
    if args.seed_check and not seeding_works():
        print("refused: agent.web.hidden.seed_profile found no donor profile to copy from, so every headless "
              "browser would cost the owner a failed Windows sign-in (ten lock the account). Ask the owner; "
              "do not start a browser to make one.", file=sys.stderr)
        return 2

    policy_line = pin_policy(args.policy_free)
    stamp =datetime.now().strftime("%Y%m%d-%H%M%S")
    out = OUT / stamp
    out.mkdir(parents=True, exist_ok=True)
    results = out / "results.jsonl"
    rows, spent = [], 0.0
    print(f"bench {stamp}: {len(tasks)} tasks x {args.repeat}, browser {args.browser}, results in {results}")
    print(f"policy: {policy_line}")
    for rep in range(1, args.repeat + 1):
        for task in tasks:
            if spent > args.max_cost:
                print(f"stopped: ${spent:.4f} spent, over --max-cost ${args.max_cost:.2f}")
                break
            name = task.id if args.repeat == 1 else f"{task.id}-r{rep}"
            if rows and args.pause > 0:
                time.sleep(args.pause)
            print(f"-> {name} ...", flush=True)
            row = run_task(task, out / name, args, rep)
            rows.append(row)
            spent += row["cost"]
            with results.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            print(f"   {'SKIP' if row['passed'] is None else 'PASS' if row['passed'] else 'FAIL'} {row['status']} {row['steps']} steps "
                  f"{row['seconds']:.0f}s ${row['cost']:.4f} {row['session']} {row['reason'][:150]}", flush=True)
    print()
    print(table(rows))
    return 0 if rows and all(r["passed"] is not False for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())

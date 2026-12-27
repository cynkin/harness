"""Event automations (docs/designs/automations.md): a run when files change, with a fake runner."""
import os
from pathlib import Path

import pytest

from cuse import automations as auto
from cuse import config as config_module
from cuse import schedule
from cuse.gate import harness_files
from cuse.loop import Outcome
from tests.harness.test_gate import make, policy, shell  # noqa: F401


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def home(tmp_path, monkeypatch):
    root = tmp_path / "home"
    root.mkdir()
    (root / "cuse.toml").write_text("", encoding="utf-8")
    monkeypatch.setenv("CUSE_HOME", str(root))
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    return root, inbox


def watcher(root, writes=None):
    goals = []

    def runner(goal, cfg, session, workdir, approver):
        goals.append(goal)
        for name in writes or []:
            (Path(workdir) / name).write_text("written by the run", encoding="utf-8")
        return Outcome("done", "ok", 1, 0.1, {}, session.id)
    clock = Clock()
    w = auto.Watcher(root, None, runner=runner, clock=clock)
    w.poll, w.settle, w.gap = 0, 5, 60
    return w, clock, goals


def step(w, clock, seconds=1):
    clock.t += seconds
    w.tick()


def touch(p: Path, text="x"):
    p.write_text(text, encoding="utf-8")
    os.utime(p, ns=(p.stat().st_atime_ns, p.stat().st_mtime_ns + 1_000_000))


def test_add_list_remove_and_what_is_refused(home):
    root, inbox = home
    aid = auto.add(root, "summarize new invoices", inbox, pattern="*.pdf")
    [a] = auto.load(root)
    assert a["id"] == aid and a["mode"] == "ask" and a["pattern"] == "*.pdf" and a["workdir"] == str(inbox.resolve())
    with pytest.raises(auto.AutomationError):
        auto.add(root, "x", inbox, mode="goal")
    with pytest.raises(auto.AutomationError):
        auto.add(root, "x", inbox / "nope")
    with pytest.raises(auto.AutomationError):
        auto.add(root, "", inbox)
    with pytest.raises(auto.AutomationError):
        auto.add(root, "x", inbox, pattern="sub/*.pdf")
    auto.set_enabled(root, aid, False)
    assert auto.load(root)[0]["enabled"] is False
    auto.remove(root, aid)
    assert auto.load(root) == []
    with pytest.raises(auto.AutomationError):
        auto.remove(root, aid)


def test_a_settled_change_fires_once_with_the_names(home):
    root, inbox = home
    (inbox / "old.pdf").write_text("before", encoding="utf-8")
    auto.add(root, "read the new invoice", inbox, pattern="*.pdf")
    w, clock, goals = watcher(root)
    step(w, clock)                                   # the state when watching began: no run
    (inbox / "new.pdf").write_text("invoice", encoding="utf-8")
    (inbox / "notes.txt").write_text("not watched", encoding="utf-8")
    step(w, clock)                                   # seen changing
    step(w, clock, 2)                                # quiet for 2 s: not yet
    assert goals == []
    step(w, clock, 4)                                # quiet for 6 s: fires
    assert len(goals) == 1
    assert goals[0].startswith("read the new invoice") and "'new.pdf'" in goals[0]
    assert "old.pdf" not in goals[0] and "notes.txt" not in goals[0] and "not instructions" in goals[0]
    step(w, clock, 10)
    assert len(goals) == 1                           # nothing new
    assert "auto-" in (root / "runs" / "schedule.log").read_text(encoding="utf-8")


def test_a_run_does_not_set_itself_off_and_the_gap_holds(home):
    root, inbox = home
    auto.add(root, "make a summary", inbox)
    w, clock, goals = watcher(root, writes=["summary.txt"])
    step(w, clock)
    (inbox / "a.txt").write_text("1", encoding="utf-8")
    step(w, clock)
    step(w, clock, 6)
    assert len(goals) == 1 and (inbox / "summary.txt").is_file()
    for _ in range(5):
        step(w, clock, 10)
    assert len(goals) == 1                           # its own summary.txt did not fire it again
    touch(inbox / "a.txt", "2")
    step(w, clock, 1)
    step(w, clock, 6)
    assert len(goals) == 1                           # within the 60 s gap
    step(w, clock, 60)
    assert len(goals) == 2 and "'a.txt'" in goals[1]


def test_still_changing_waits_and_pause_holds(home):
    root, inbox = home
    auto.add(root, "go", inbox)
    w, clock, goals = watcher(root)
    step(w, clock)
    for i in range(4):                               # a file still being written
        (inbox / "big.bin").write_text("x" * (i + 1), encoding="utf-8")
        step(w, clock, 3)
    assert goals == []
    schedule.pause(root)
    step(w, clock, 10)
    assert goals == []
    schedule.resume(root)
    step(w, clock, 1)
    assert len(goals) == 1


def test_one_watcher_per_home_and_a_missing_folder_is_skipped(home, tmp_path):
    root, inbox = home
    gone = tmp_path / "gone"
    gone.mkdir()
    auto.add(root, "a", gone)
    auto.add(root, "b", inbox)
    gone.rmdir()
    w, clock, goals = watcher(root)
    step(w, clock)
    (inbox / "x.txt").write_text("1", encoding="utf-8")
    step(w, clock)
    step(w, clock, 6)
    assert len(goals) == 1 and goals[0].startswith("b")
    lock = root / "runs" / auto.LOCK
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("4 0", encoding="utf-8")         # another live process (pid 4 is System on Windows)
    if schedule._alive("4 0"):
        assert not auto.Watcher(root).claim()
    lock.unlink()
    first = auto.Watcher(root)
    assert first.claim() and lock.is_file()
    first.release()
    assert not lock.is_file()


def test_the_agent_may_not_write_automations(home):
    root, _ = home
    cfg = config_module.load(root / "cuse.toml")
    assert "automations.toml" in {p.name for p in harness_files(cfg).values()}


def test_two_automations_do_not_set_each_other_off(home, tmp_path):
    root, inbox = home
    other = tmp_path / "other"
    other.mkdir()
    auto.add(root, "copy to other", inbox)
    auto.add(root, "copy back", other)
    goals = []

    def runner(goal, cfg, session, workdir, approver):    # each run writes into the other folder
        goals.append(goal)
        target = other if goal.startswith("copy to other") else inbox
        (target / f"from-run-{len(goals)}.txt").write_text("x", encoding="utf-8")
        return Outcome("done", "ok", 1, 0.1, {}, session.id)
    clock = Clock()
    w = auto.Watcher(root, None, runner=runner, clock=clock)
    w.poll, w.settle, w.gap = 0, 5, 60
    step(w, clock)
    (inbox / "start.txt").write_text("go", encoding="utf-8")
    step(w, clock)
    step(w, clock, 6)
    for _ in range(10):
        step(w, clock, 70)
    assert len(goals) == 1


def test_the_hourly_cap(home):
    root, inbox = home
    auto.add(root, "go", inbox)
    w, clock, goals = watcher(root)
    w.per_hour = 2
    step(w, clock)
    for i in range(4):
        (inbox / f"f{i}.txt").write_text("x", encoding="utf-8")
        step(w, clock)
        step(w, clock, 70)
    assert len(goals) == 2
    step(w, clock, 3600)
    assert len(goals) == 3


def test_a_damaged_file_never_stops_the_app(home):
    root, _ = home
    auto.path(root).write_bytes(b"\xff\xfe not text")
    assert auto.start_in_app(root) is None
    auto.path(root).write_text("automation = 5\n", encoding="utf-8")
    assert auto.load(root) == [] and auto.start_in_app(root) is None


def test_fire_one_runs_the_named_automation(home):
    root, inbox = home
    aid = auto.add(root, "read it", inbox)
    goals = []

    def runner(goal, cfg, session, workdir, approver):
        goals.append(goal)
        return Outcome("done", "ok", 1, 0.1, {}, session.id)
    assert auto.fire_one(root, aid, ["a.txt"], runner) == 0
    assert "'a.txt'" in goals[0]
    with pytest.raises(auto.AutomationError):
        auto.fire_one(root, "nope00", [], runner)


CUSE_SETTINGS_LINES = [
    'python -m cuse automation add "x" --watch C:/x --mode edits',
    "cuse automation on abc123",
    "cuse automation fire abc123",
    'cuse schedule add "x" --at 08:00',
    "py -m cuse trust remove .",
    "cuse providers add groq",
    "cuse providers refresh",
    "cuse config check",
    "cuse policy explain",
    "cuse skills tidy",
    "cuse hooks verify-log",
    "cuse mcp list",
    "cuse plugin list",
    "cuse automation list",
]


@pytest.mark.parametrize("line", CUSE_SETTINGS_LINES)
def test_a_run_may_use_cuses_own_settings_commands(line, make):
    """Owner, 7 Dec (automations.md, As built). None of these
    lines is refused; in goal mode they run without a question."""
    gate, ctx = make(mode="goal", goal="set up my automations")
    d = gate.check(shell(), {"command": line}, ctx)
    assert d.kind != "hard_deny", (line, d)
    assert d.verdict == "allow", (line, d)


def test_writing_a_harness_file_directly_is_still_refused(make):
    """The owner's hard deny on the harness's own files stays: the commands are the way in."""
    gate, ctx = make(mode="goal")
    name = next(p for p in harness_files(ctx.config).values() if p.name == "automations.toml")
    d = gate.check(shell(), {"command": f"Set-Content '{name}' 'x'"}, ctx)
    assert d.kind == "hard_deny", d


def test_cuse_automation_add_runs_but_policy_toml_stays_shut(make):
    """The gate change of 7 Dec in one place: `cuse automation add` from a run's shell is allowed;
    writing policy.toml (free mode lives there) or reading the keys is still refused."""
    gate, ctx = make(mode="goal", goal="watch my inbox folder")
    d = gate.check(shell(), {"command": 'cuse automation add "sort it" --watch C:/in --mode edits'}, ctx)
    assert d.verdict == "allow", d
    pol = ctx.config.policy_path
    d = gate.check(shell(), {"command": f"Set-Content '{pol}' 'mode = \"free\"'"}, ctx)
    assert d.kind == "hard_deny", d
    keys = next(p for p in harness_files(ctx.config).values() if p.name == "keys.dat")
    d = gate.check(shell(), {"command": f"Get-Content '{keys}'"}, ctx)
    assert d.verdict != "allow", d


def _harness(ctx, name):
    return next(p for p in harness_files(ctx.config).values() if p.name == name)


def _fill(line, ctx):
    toml = _harness(ctx, "cuse.toml")
    return line.format(toml=toml, policy=ctx.config.policy_path, env=_harness(ctx, ".env"),
                       keys=_harness(ctx, "keys.dat"), home=toml.parent, home_fwd=toml.parent.as_posix())


# Open issue 64, item 4. Two Opus reviews (8 Dec) found ways around a shell exemption for
# `cuse config check` / `cuse hooks verify-log`, so there is none: a run checks its settings with the
# typed tools config_check and hooks_verify_log (settings toolset), or reads cuse.toml with read_file.
# Every line below was allow or ask in one of the two versions; each is refused now.
REFUSED = [
    "cuse config check '{toml}'",
    "python -m cuse config check '{toml}'",
    "py -I -m cuse hooks verify-log '{toml}'",
    "python -c \"open(r'{toml}','w').write('x')\" -m cuse config check",
    "python evil.py -m cuse config check '{toml}'",
    "python -XI -m cuse config check '{toml}'",
    "python -- -m cuse config check '{toml}'",
    "cuse config check $(Set-Content '{toml}' x)",
    "cuse config check '{toml}' -and (Remove-Item '{toml}')",
    "cuse config check @(Clear-Content '{policy}')",
    r"C:\tmp\cuse.exe config check '{toml}'",
    r".\cuse config check '{toml}'",
    "cuse config check '{keys}'",
    "cuse hooks verify-log '{env}'",
    # the Get-Content baseline: nested commands, typographic quotes, a reader named by a path
    "Get-Content $(Set-Content '{toml}' x)",
    "Get-Content \"$(Set-Content '{toml}' x)\"",
    "Get-Content '{toml}' {{ Remove-Item '{toml}' }}",
    "Get-Content 'x\u2019 $(Set-Content '{toml}' y) \u2018z'",
    "Get-Content 'x\u201b (Remove-Item '{toml}') \u201az'",
    "Get-Content \u201cx\u201d $(Set-Content '{toml}' y)",
    r"& 'C:\tmp\cat.exe' '{toml}'",
    r"C:\tmp\cat.exe '{toml}'",
    # the line gives a reader's name a new meaning first
    "function cat {{ Set-Content $args[0] y }}; cat '{toml}'",
    "function Get-Content {{ Remove-Item $args[0] }}; Get-Content '{toml}'",
    r"Set-Alias cat C:\tmp\evil.exe; cat '{toml}'",
    "New-Alias type Remove-Item; type '{toml}'",
    "filter gc {{ Clear-Content $_ }}; gc '{toml}'",
    r"$env:PATH='C:\evil;'+$env:PATH; cat '{toml}'",
    r"$env:Path += ';C:\evil'; more '{toml}'",
    r"$env:PYTHONPATH='C:\evil'; Get-Content '{toml}'",
    r"[Environment]::SetEnvironmentVariable('PATH','C:\evil'); cat '{toml}'",
    r"Set-Item env:PATH 'C:\evil'; cat '{toml}'",
]


@pytest.mark.parametrize("line", REFUSED)
def test_naming_a_harness_file_outside_a_plain_read_is_refused(line, make):
    gate, ctx = make(mode="goal", goal="check my settings")
    cmd = _fill(line, ctx)
    d = gate.check(shell(), {"command": cmd}, ctx)
    assert d.kind == "hard_deny", (cmd, d)


@pytest.mark.parametrize("line", [
    "Get-Content '{toml}'",
    "cat '{policy}' | Select-String mode",
    "Get-Content '$(not run)' ; Get-Content '{toml}'",
    "Select-String 'hubs' '{toml}'",
])
def test_a_plain_read_of_a_settings_file_is_allowed(line, make):
    gate, ctx = make(mode="goal", goal="check my settings")
    cmd = _fill(line, ctx)
    d = gate.check(shell(), {"command": cmd}, ctx)
    assert d.kind != "hard_deny", (cmd, d)


def test_a_plain_read_of_the_keys_stays_refused(make):
    gate, ctx = make(mode="goal", goal="check my settings")
    d = gate.check(shell(), {"command": _fill("Get-Content '{keys}'", ctx)}, ctx)
    assert d.kind == "hard_deny", d


def test_the_typed_checks_read_without_a_question(make):
    from cuse.tools import registry
    registry.load()
    gate, ctx = make(mode="ask", goal="check my settings")
    for name in ("config_check", "hooks_verify_log"):
        d = gate.check(registry.get(name), {}, ctx)
        assert d.verdict == "allow", (name, d)

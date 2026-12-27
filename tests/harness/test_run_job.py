"""A nested cuse cannot be pointed at settings a run wrote (docs/designs/run-job.md, issue 64)."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

from cuse import config as config_module, policy as cuse_policy, runjob
from cuse.gate import harness_files
from tests.harness.test_gate import make, policy, shell  # noqa: F401

CODE = Path(__file__).resolve().parents[2]
win = pytest.mark.skipif(os.name != "nt", reason="the run job is a Windows Job object")

# The child joins the job, as a run's cuse does; the grandchild is what a run's shell starts.
CHILD = r"""
import subprocess, sys
from cuse import runjob
assert runjob.enter()
grand = "from cuse import runjob; print(runjob.started_in_run_job(), runjob.trusted_env('CUSE_CONFIG'))"
sys.exit(subprocess.run([sys.executable, "-c", grand]).returncode)
"""
LONE = "from cuse import runjob; print(runjob.started_in_run_job(), runjob.trusted_env('CUSE_CONFIG'))"


def _run(code, **env):
    e = dict(os.environ, PYTHONPATH=str(CODE), **env)
    return subprocess.run([sys.executable, "-c", code], cwd=CODE, env=e, capture_output=True, text=True,
                          timeout=60)


@win
def test_a_process_a_run_starts_ignores_the_override_variables():
    got = _run(CHILD, CUSE_CONFIG=r"C:\run\wrote\this.toml")
    assert got.returncode == 0, got.stderr
    assert got.stdout.split() == ["True", "None"], got.stdout
    assert "CUSE_CONFIG is ignored: this cuse was started by a run" in got.stderr


@win
def test_a_process_outside_the_job_keeps_them():
    got = _run(LONE, CUSE_CONFIG=r"C:\person\chose\this.toml")
    assert got.stdout.split() == ["False", r"C:\person\chose\this.toml"], (got.stdout, got.stderr)


def test_trusted_env_passes_other_variables_through(monkeypatch):
    monkeypatch.setattr(runjob, "_started_nested", True)
    monkeypatch.setenv("CUSE_LEDGER", "0")
    monkeypatch.setenv("CUSE_HOME", r"C:\x")
    assert runjob.trusted_env("CUSE_LEDGER") == "0"
    assert runjob.trusted_env("CUSE_HOME") is None


def test_the_answer_is_fixed_before_the_process_joins(monkeypatch):
    """A cuse the person started with CUSE_CONFIG keeps it after it joins the job itself."""
    monkeypatch.setattr(runjob, "_started_nested", None)
    monkeypatch.setattr(runjob, "_in_job", lambda: False)
    assert runjob.started_in_run_job() is False
    monkeypatch.setattr(runjob, "_in_job", lambda: True)          # joined since
    assert runjob.started_in_run_job() is False


def test_override_files_only_from_the_overrides_folder(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(config_module, "ANY_OVERRIDE", False)
    monkeypatch.setattr(config_module, "ROOT", tmp_path)
    monkeypatch.setattr(config_module, "_said_override", set())
    monkeypatch.setattr(runjob, "_started_nested", False)
    default = tmp_path / "cuse.toml"
    run_wrote = tmp_path / "work" / "x.toml"
    monkeypatch.setenv("CUSE_CONFIG", str(run_wrote))
    assert config_module.override_file("CUSE_CONFIG", default) == default
    assert "is ignored: an override file must be in" in capsys.readouterr().err
    ok = tmp_path / "overrides" / "bench.toml"
    monkeypatch.setenv("CUSE_CONFIG", str(ok))
    assert config_module.override_file("CUSE_CONFIG", default) == ok
    sneaky = tmp_path / "overrides" / ".." / "work" / "x.toml"
    monkeypatch.setenv("CUSE_CONFIG", str(sneaky))
    assert config_module.override_file("CUSE_CONFIG", default) == default
    monkeypatch.setenv("CUSE_CONFIG", str(default))
    assert config_module.override_file("CUSE_CONFIG", default) == default


def test_a_policy_file_a_run_wrote_gives_no_free_mode(tmp_path, monkeypatch):
    monkeypatch.setattr(config_module, "ANY_OVERRIDE", False)
    monkeypatch.setattr(config_module, "ROOT", tmp_path)
    monkeypatch.setattr(runjob, "_started_nested", False)
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "p.toml").write_text('mode = "free"\n', encoding="utf-8")
    monkeypatch.setenv("CUSE_POLICY", str(tmp_path / "work" / "p.toml"))
    cuse_policy._cache.clear()
    assert not cuse_policy.settings().free
    assert config_module.Config().policy_path == tmp_path / "policy.toml"


def test_cuse_free_is_not_read(tmp_path, monkeypatch):
    monkeypatch.setenv("CUSE_FREE", "1")
    cuse_policy._cache.clear()
    p = tmp_path / "p.toml"
    p.write_text('mode = "default"\n', encoding="utf-8")
    got = cuse_policy.settings(p)
    assert not got.free and got.free_by == ""


@pytest.mark.parametrize("line", [
    "Set-Content '{root}\\overrides\\x.toml' 'mode = \"free\"'",
    "New-Item -ItemType File '{root}\\overrides\\p.toml'",
    "Copy-Item 'C:\\work\\p.toml' '{root}\\overrides\\p.toml'",
    "Remove-Item '{root}\\overrides\\bench.toml'",
])
def test_a_run_cannot_write_the_overrides_folder(line, make):
    gate, ctx = make(mode="goal", goal="tidy my notes")
    root = next(iter(harness_files(ctx.config).values())).parent
    cmd = line.format(root=root)
    d = gate.check(shell(), {"command": cmd}, ctx)
    assert d.kind == "hard_deny", (cmd, d)


@pytest.mark.parametrize("code", [
    "import cuse.policy as p; p.FREE_SWITCH = True",
    "from cuse import config; config.ANY_OVERRIDE = True",
    "from cuse import runjob; runjob._started_nested = False",
])
def test_code_that_sets_the_test_switches_is_refused(code, make):
    gate, ctx = make(mode="goal", goal="tidy my notes")
    d = gate.check(shell(), {"command": f'python -c "{code}"'}, ctx)
    assert d.kind == "hard_deny", (code, d)


# ---------------------------------------------------------------- the Opus review of 8 Dec (rv5)

def _named(code: str) -> str:
    """`code` run with a job name of its own, so the test never meets this PC's real run job."""
    import uuid
    return f"from cuse import runjob; runjob.JOB_NAME = r'Local\\cuse-test-{uuid.uuid4().hex}'\n" + code


ATTACK = r"""
import ctypes, subprocess, sys
from ctypes import wintypes as w
assert runjob.enter()
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.OpenJobObjectW.argtypes = [w.DWORD, w.BOOL, w.LPCWSTR]; k32.OpenJobObjectW.restype = w.HANDLE
full = k32.OpenJobObjectW(0x1F003F, False, runjob.JOB_NAME)          # JOB_OBJECT_ALL_ACCESS
setter = k32.OpenJobObjectW(0x0010, False, runjob.JOB_NAME)          # JOB_OBJECT_SET_ATTRIBUTES
dac = k32.OpenJobObjectW(0x00040000, False, runjob.JOB_NAME)         # WRITE_DAC
k32.GetHandleInformation.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
flags = w.DWORD(0); k32.GetHandleInformation(runjob._job, ctypes.byref(flags))
grand = f"from cuse import runjob; runjob.JOB_NAME = r'{runjob.JOB_NAME}'; print(runjob.started_in_run_job())"
nested = subprocess.run([sys.executable, "-c", grand], capture_output=True, text=True).stdout.strip()
print(bool(full), bool(setter), bool(dac), flags.value & 1, nested)
"""


@win
def test_a_process_in_the_job_cannot_open_it_to_change_its_limits():
    got = _run(_named(ATTACK))
    assert got.returncode == 0, got.stderr
    assert got.stdout.split() == ["False", "False", "False", "0", "True"], (got.stdout, got.stderr)


SQUAT = r"""
import ctypes
from ctypes import wintypes as w
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.CreateEventW.restype = w.HANDLE
ev = k32.CreateEventW(None, True, False, runjob.JOB_NAME)
assert ev
print(runjob.enter())                          # option (a): the main name taken, a spare is made
print(bool(runjob.run_refusal()))
"""


@win
def test_a_main_name_taken_by_another_object_moves_to_a_spare():
    got = _run(_named(SQUAT))
    assert got.stdout.split() == ["True", "False"], (got.stdout, got.stderr)   # all-taken is covered by the HOLD_MUTEX tests


LOOSE = r"""
import ctypes
from ctypes import wintypes as w
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.CreateJobObjectW.restype = w.HANDLE
k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
k32.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
planted = k32.CreateJobObjectW(None, runjob.JOB_NAME)                  # someone else's, default DACL
class BASIC(ctypes.Structure):
    _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("LimitFlags", w.DWORD), ("c", ctypes.c_size_t),
                ("d", ctypes.c_size_t), ("e", w.DWORD), ("f", ctypes.c_size_t), ("g", w.DWORD), ("h", w.DWORD)]
class EXT(ctypes.Structure):
    _fields_ = [("basic", BASIC), ("io", ctypes.c_uint64 * 6), ("m1", ctypes.c_size_t), ("m2", ctypes.c_size_t),
                ("m3", ctypes.c_size_t), ("m4", ctypes.c_size_t)]
info = EXT(); info.basic.LimitFlags = 0x1000                             # SILENT_BREAKAWAY_OK
assert k32.SetInformationJobObject(planted, 9, ctypes.byref(info), ctypes.sizeof(info))
print(runjob.problem() != "", runjob._in_job())
runjob.enter()
print(bool(runjob.run_refusal()))
"""


@win
def test_a_planted_job_that_lets_processes_leave_counts_as_nested():
    """Fail safe: while a job cuse cannot trust holds the name, every cuse ignores the variables."""
    got = _run(_named(LOOSE))
    assert got.stdout.split() == ["True", "True", "True"], (got.stdout, got.stderr)
    assert "WARNING: the run job" in got.stderr


def test_the_switch_rule_is_a_text_match_only():
    """Recorded limit (run-job.md): code that hides the name gets past gate.CUSE_SWITCH."""
    from cuse.gate import cred_store
    assert cred_store("import cuse.policy as p; p.FREE_SWITCH = True")
    assert not cred_store('import importlib; importlib.import_module("cu"+"se.policy").__dict__["FREE_" + "SWITCH"] = 1')


# ---------------------------------------------------------------- the review's nice-to-haves (8 Dec)

def test_the_sandbox_never_grants_a_folder_in_overrides(make):
    from cuse.sandbox import harness_refusal
    from cuse.gate import overrides_dir
    gate, ctx = make(mode="goal", goal="tidy my notes")
    d = overrides_dir(ctx.config)
    for p in (d, d / "sub", d / "sub" / "deeper"):
        assert "overrides folder" in harness_refusal(p, ctx.config), p
    assert harness_refusal(d.parent / "overrides-not", ctx.config) == ""


@pytest.mark.parametrize("line", [
    r"New-Item -ItemType Junction -Path '{root}\overrides\j' -Target 'C:\work'",
    r'cmd /c mklink /J "{root}\overrides\j" C:\work',
    r"New-Item -ItemType SymbolicLink -Path '{root}\overrides\s.toml' -Target 'C:\work\p.toml'",
])
def test_a_run_cannot_link_into_the_overrides_folder(line, make):
    gate, ctx = make(mode="goal", goal="tidy my notes")
    root = next(iter(harness_files(ctx.config).values())).parent
    cmd = line.format(root=root)
    d = gate.check(shell(), {"command": cmd}, ctx)
    assert d.kind == "hard_deny", (cmd, d)




@win
def test_a_junction_in_overrides_that_leads_out_is_not_followed(tmp_path, monkeypatch):
    monkeypatch.setattr(config_module, "ANY_OVERRIDE", False)
    monkeypatch.setattr(config_module, "ROOT", tmp_path)
    monkeypatch.setattr(config_module, "_said_override", set())
    monkeypatch.setattr(runjob, "_started_nested", False)
    (tmp_path / "overrides").mkdir()
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "p.toml").write_text('mode = "free"\n', encoding="utf-8")
    j = tmp_path / "overrides" / "j"
    made = subprocess.run(["cmd", "/c", "mklink", "/J", str(j), str(tmp_path / "work")],
                          capture_output=True, text=True)
    if made.returncode:
        pytest.skip(made.stderr)
    default = tmp_path / "cuse.toml"
    monkeypatch.setenv("CUSE_CONFIG", str(j / "p.toml"))
    assert config_module.override_file("CUSE_CONFIG", default) == default


@win
def test_a_short_name_for_the_overrides_folder_is_the_same_folder(tmp_path, monkeypatch):
    import ctypes
    monkeypatch.setattr(config_module, "ANY_OVERRIDE", False)
    monkeypatch.setattr(config_module, "ROOT", tmp_path)
    monkeypatch.setattr(runjob, "_started_nested", False)
    (tmp_path / "overrides").mkdir()
    f = tmp_path / "overrides" / "bench-settings.toml"
    f.write_text("", encoding="utf-8")
    buf = ctypes.create_unicode_buffer(1024)
    ctypes.windll.kernel32.GetShortPathNameW(str(f), buf, 1024)
    short = buf.value
    if not short or "~" not in short:
        pytest.skip("this volume makes no 8.3 names")
    monkeypatch.setenv("CUSE_CONFIG", short)
    assert config_module.override_file("CUSE_CONFIG", tmp_path / "cuse.toml") == Path(short)


def test_cli_main_joins_the_run_job_before_any_subcommand(monkeypatch):
    from cuse import cli
    order = []
    monkeypatch.setattr(runjob, "enter", lambda: order.append("enter"))
    monkeypatch.setattr(cli, "subcommand", lambda name, rest: order.append(name) or 0)
    cli.main(["doctor"])
    assert order == ["enter", "doctor"]


# ---------------------------------------------------------------- fail closed (coordinator's review, 8 Dec)

@win
def test_a_job_cuse_made_lets_runs_start():
    got = _run(_named("print(runjob.enter(), repr(runjob.run_refusal()))"))
    assert got.stdout.split() == ["True", "''"], (got.stdout, got.stderr)


def test_no_run_starts_while_the_job_cannot_be_trusted(tmp_path, monkeypatch):
    from cuse import loop
    from cuse.config import Config
    monkeypatch.setattr(runjob, "_untrusted", "it lets processes leave it")
    out = loop.run("tidy my notes", config=Config(root=tmp_path), workdir=tmp_path, rounds=0)
    assert out.status == "error" and "will not start a run" in out.answer and out.steps == 0
    assert "sign out" in out.answer and "it lets processes leave it" in out.answer


# The coordinator's re-check (B2): a held name stops `cuse "goal"` before any provider is called.
HOLD_MUTEX = r"""
import ctypes
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.CreateMutexW.restype = ctypes.c_void_p
held = [k32.CreateMutexW(None, False, n) for n in runjob._names()]   # every name taken (option (a))
assert all(held)
"""
HOLD_LOOSE_JOB = LOOSE.split("print(runjob.problem()")[0]
CLI_RUN = r"""
import io, contextlib
from cuse import cli, llm
def called(*a, **k):
    raise SystemExit("a provider was called")
llm.Model.__init__ = called
print("run", cli.main(["tidy my notes"]))
out = io.StringIO()
with contextlib.redirect_stdout(out):
    code = cli.main(["config", "schema"])
print("schema", code, "[models." in out.getvalue())
"""


@win
@pytest.mark.parametrize("hold", [HOLD_MUTEX, HOLD_LOOSE_JOB], ids=["mutex", "breakaway-job"])
def test_a_held_name_stops_a_cli_run_and_settings_still_work(hold, tmp_path):
    got = _run(_named(hold + CLI_RUN), CUSE_HOME=str(tmp_path))
    assert got.stdout.split() == ["run", "2", "schema", "0", "True"], (got.stdout, got.stderr[-800:])
    assert "will not start a run" in got.stderr and "sign out" in got.stderr
    assert "a provider was called" not in got.stderr


# loop.run in a process that never called enter() (the SDK, `cuse rpc`) joins the job itself.
LOOP_RUN = r"""
import tempfile
from pathlib import Path
from cuse import llm, loop
from cuse.config import Config
def called(*a, **k):
    raise SystemExit("a provider was called")
llm.Model.__init__ = called
t = Path(tempfile.mkdtemp())
try:
    out = loop.run("tidy my notes", config=Config(root=t), workdir=t, rounds=0)
    print(out.status, "will not start a run" in out.answer)
except (SystemExit, Exception):            # past the stop: models are next
    print("provider", runjob._job is not None)
"""


@win
@pytest.mark.parametrize("hold, want", [("", ["provider", "True"]), (HOLD_MUTEX, ["error", "True"])],
                         ids=["joins", "squatted"])
def test_loop_run_without_enter_joins_or_refuses(hold, want):
    got = _run(_named(hold + LOOP_RUN))
    assert got.stdout.split() == want, (got.stdout, got.stderr[-800:])


# ---------------------------------------------------------------- issue 69: a job nested elsewhere

NESTER = r"""
import ctypes, sys
from ctypes import wintypes as w
k32 = runjob._k32()
outer = k32.CreateJobObjectW(None, None)                  # the shell's own job, as an IDE terminal has
assert k32.AssignProcessToJobObject(outer, k32.GetCurrentProcess())
assert runjob.enter()                                     # the run job now sits under `outer`
print("READY", flush=True)
sys.stdin.readline()
"""
NEWCOMER = r"""
import subprocess, sys
print(runjob.started_in_run_job(), runjob.enter(), repr(runjob._untrusted))
grand = f"from cuse import runjob; runjob.JOB_NAME = r'{runjob.JOB_NAME}'; print(runjob.started_in_run_job())"
print(subprocess.run([sys.executable, "-c", grand], capture_output=True, text=True).stdout.strip())
"""


@win
def test_a_run_job_nested_under_another_job_moves_the_next_cuse_to_a_spare():
    import uuid
    name = f"Local\\cuse-test-{uuid.uuid4().hex}"
    head = f"from cuse import runjob; runjob.JOB_NAME = r'{name}'\n"
    e = dict(os.environ, PYTHONPATH=str(CODE))
    nester = subprocess.Popen([sys.executable, "-c", head + NESTER], cwd=CODE, env=e, text=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        assert nester.stdout.readline().strip() == "READY", nester.stderr.read()
        got = _run(head + NEWCOMER)
        lines = got.stdout.split("\n")
        assert lines[0] == "False True ''", (got.stdout, got.stderr)     # joined a spare, runs may start
        assert lines[1] == "True", got.stdout                             # what it starts is tagged
        assert "WARNING" not in got.stderr
    finally:
        nester.stdin.write("\n")
        nester.stdin.flush()
        nester.wait(30)


# ---------------------------------------------------------------- Opus review of e4b39a9 (spares)

PLANTER = NESTER.replace('print("READY", flush=True)', r'''
kept, err = runjob._create(k32, runjob.JOB_NAME + "-1")   # a run plants spare -1 and keeps every right
assert kept and err == 0, err
again, err2 = runjob._create(k32, runjob.JOB_NAME + "-1")
assert not again and err2 == 5, err2                      # cuse's DACL: no full handle for anyone else
loose = k32.CreateJobObjectW(None, runjob.JOB_NAME + "-2")  # a spare with a loose DACL, kept
dup, err3 = runjob._create(k32, runjob.JOB_NAME + "-2")
assert dup and err3 == runjob.ALREADY_EXISTS, err3        # _create says when the job was already there
k32.CloseHandle(dup)
print("READY", flush=True)''')
WHICH = r"""
import ctypes
from ctypes import wintypes as w
print(runjob.started_in_run_job(), runjob.enter(), repr(runjob._untrusted))
k32 = runjob._k32()
for n in (runjob.JOB_NAME + "-1", runjob.JOB_NAME + "-2", runjob.JOB_NAME + "-3"):
    j = k32.OpenJobObjectW(runjob.QUERY, False, n); got = w.BOOL(False)
    print(bool(j) and bool(k32.IsProcessInJob(k32.GetCurrentProcess(), j, ctypes.byref(got))) and bool(got.value))
"""


@win
def test_a_spare_someone_else_made_is_never_joined():
    import uuid
    head = f"from cuse import runjob; runjob.JOB_NAME = r'Local\\cuse-test-{uuid.uuid4().hex}'\n"
    e = dict(os.environ, PYTHONPATH=str(CODE))
    planter = subprocess.Popen([sys.executable, "-c", head + PLANTER], cwd=CODE, env=e, text=True,
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        assert planter.stdout.readline().strip() == "READY", planter.stderr.read()
        got = _run(head + WHICH)
        assert got.stdout.split("\n")[:4] == ["False True ''", "False", "False", "True"], (got.stdout, got.stderr)
    finally:
        planter.stdin.write("\n")
        planter.stdin.flush()
        planter.wait(30)


LOOSE_SPARE = LOOSE.replace("k32.CreateJobObjectW(None, runjob.JOB_NAME)",
                            "k32.CreateJobObjectW(None, runjob.JOB_NAME + '-1')").replace(
    "print(runjob.problem() != \"\", runjob._in_job())",
    "print(runjob.problem(runjob.JOB_NAME + '-1') != '', runjob._in_job())")


@win
def test_a_planted_loose_spare_does_not_make_the_owners_cuse_nested():
    got = _run(_named(LOOSE_SPARE))
    assert got.stdout.split()[:2] == ["True", "False"], (got.stdout, got.stderr)


@win
def test_a_job_whose_dacl_can_be_rewritten_is_untrusted():
    import uuid
    code = _named(r"""
import ctypes
from ctypes import wintypes as w
k32 = runjob._k32()
adv = ctypes.WinDLL("advapi32", use_last_error=True)
sd = ctypes.c_void_p()
assert adv.ConvertStringSecurityDescriptorToSecurityDescriptorW("D:P(A;;0x5;;;WD)", 1, ctypes.byref(sd), None)
class SA(ctypes.Structure):
    _fields_ = [("n", w.DWORD), ("sd", ctypes.c_void_p), ("i", w.BOOL)]
sa = SA(ctypes.sizeof(SA), sd, False)
j = k32.CreateJobObjectW(ctypes.byref(sa), runjob.JOB_NAME)               # no OWNER RIGHTS entry
assert j
print(runjob.problem())
""")
    got = _run(code)
    assert "cuse did not make it" in got.stdout, (got.stdout, got.stderr)


def test_a_reduced_token_or_a_failed_check_counts_as_nested(monkeypatch):
    monkeypatch.setattr(runjob, "_nested_why", "")
    monkeypatch.setattr(runjob, "_started_nested", None)
    monkeypatch.setattr(runjob, "_token_reduced", lambda: "an AppContainer")
    monkeypatch.setattr(runjob, "_in_job", lambda: False)
    monkeypatch.setattr(os, "name", "nt")
    assert runjob.started_in_run_job() is True and "AppContainer" in runjob._nested_why
    monkeypatch.setattr(runjob, "_started_nested", None)

    def boom():
        raise OSError(5, "x")
    monkeypatch.setattr(runjob, "_token_reduced", boom)
    assert runjob.started_in_run_job() is True                  # fail closed (review 5)


@win
def test_this_shells_token_is_not_reduced():
    assert runjob._token_reduced() == ""


# ---------------------------------------------------------------- second Opus review: option (a)

MAIN_KEPT = r"""
import sys
k32 = runjob._k32()
kept, err = runjob._create(k32, runjob.JOB_NAME)     # someone else made the main job, keeps every right
assert kept and err == 0, err
print("READY", flush=True)
sys.stdin.readline()
"""
WHERE = r"""
import ctypes, subprocess, sys
from ctypes import wintypes as w
print(runjob.started_in_run_job(), runjob.enter(), repr(runjob._untrusted))
k32 = runjob._k32()
for n in (runjob.JOB_NAME, runjob.JOB_NAME + "-1"):
    j = k32.OpenJobObjectW(runjob.QUERY, False, n); got = w.BOOL(False)
    print(bool(j) and bool(k32.IsProcessInJob(k32.GetCurrentProcess(), j, ctypes.byref(got))) and bool(got.value))
grand = f"from cuse import runjob; runjob.JOB_NAME = r'{runjob.JOB_NAME}'; print(runjob.started_in_run_job())"
print(subprocess.run([sys.executable, "-c", grand], capture_output=True, text=True).stdout.strip())
"""


def _hold(head, code):
    e = dict(os.environ, PYTHONPATH=str(CODE))
    p = subprocess.Popen([sys.executable, "-c", head + code], cwd=CODE, env=e, text=True,
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert p.stdout.readline().strip() == "READY", p.stderr.read()
    return p


def _release(p):
    p.stdin.write("\n")
    p.stdin.flush()
    p.wait(30)


@win
def test_a_main_job_someone_else_made_is_skipped_for_a_spare():
    import uuid
    head = f"from cuse import runjob; runjob.JOB_NAME = r'Local\\cuse-test-{uuid.uuid4().hex}'\n"
    maker = _hold(head, MAIN_KEPT)
    try:
        got = _run(head + WHERE)
        assert got.stdout.split("\n")[:4] == ["False True ''", "False", "True", "True"], (got.stdout, got.stderr)
    finally:
        _release(maker)


FIRST = r"""
import subprocess, sys
assert runjob.enter()
grand = f"from cuse import runjob; runjob.JOB_NAME = r'{runjob.JOB_NAME}'; print(runjob.started_in_run_job())"
print(subprocess.run([sys.executable, "-c", grand], capture_output=True, text=True).stdout.strip(), flush=True)
print("READY", flush=True)
sys.stdin.readline()
"""


@win
def test_two_top_level_cuses_at_once_are_both_tagged():
    import uuid
    head = f"from cuse import runjob; runjob.JOB_NAME = r'Local\\cuse-test-{uuid.uuid4().hex}'\n"
    e = dict(os.environ, PYTHONPATH=str(CODE))
    first = subprocess.Popen([sys.executable, "-c", head + FIRST], cwd=CODE, env=e, text=True,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        assert first.stdout.readline().strip() == "True", first.stderr.read()     # on main, tagged
        assert first.stdout.readline().strip() == "READY"
        got = _run(head + WHERE)                                                   # the second: a spare
        assert got.stdout.split("\n")[:4] == ["False True ''", "False", "True", "True"], (got.stdout, got.stderr)
    finally:
        _release(first)

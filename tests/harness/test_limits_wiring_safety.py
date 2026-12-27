"""The safety-relevant limits read through the catalogue (docs/designs/limits.md): each of the gate's
own caps moves only stricter, the sandbox caps reach the job object, the administrator helper's
limits are fixed when it starts, and with no setting every module behaves as before."""
import ctypes
import json
import secrets
import sys
import threading
from types import SimpleNamespace

import pytest

from cuse import code, elevated, gate, hooks, limits, mcp, mcp_device, provenance
from cuse.config import Config
from cuse.tools import shell

MiB, GiB = 1024 ** 2, 1024 ** 3


def cfg_with(**values):
    cfg = Config()
    cfg.limits.update({k.replace("__", "."): v for k, v in values.items()})
    return cfg


@pytest.fixture(autouse=True)
def clean():
    limits.set_current(None)
    elevated._fixed = None
    yield
    limits.set_current(None)
    elevated._fixed = None


# ---------------------------------------------------------------- defaults unchanged

DEFAULTS = [
    ("gate.goal_sure", gate.GOAL_SURE), ("gate.raise_at", gate.RAISE_AT), ("gate.script_chars", 200_000),
    ("gate.pure_read_chars", 4000), ("gate.provenance_tokens", provenance.CAP),
    ("gate.provenance_min", provenance.MIN), ("gate.typed_chars", elevated.TYPED_KEPT),
    ("gate.scan_entries", code.SCAN_MAX),
    ("sandbox.processes", 64), ("sandbox.memory_bytes", 2 * GiB),
    ("elevated.idle", elevated.IDLE), ("elevated.lifetime", elevated.LIFETIME),
    ("elevated.output_chars", elevated.OUTPUT_CHARS), ("elevated.timeout", elevated.TIMEOUT),
    ("elevated.device_text", elevated.DEVICE_TEXT), ("elevated.device_wait", elevated.DEVICE_WAIT),
    ("elevated.accept_wait", elevated.ACCEPT_WAIT),
    ("hooks.note_chars", hooks.NOTE_CHARS), ("hooks.result_chars", hooks.RESULT_CHARS),
    ("mcp.start_seconds", mcp.START_SECONDS), ("mcp.idle_seconds", mcp.IDLE_SECONDS),
    ("mcp.restarts", mcp.RESTARTS), ("mcp.call_seconds", mcp.CALL_SECONDS),
    ("mcp.description_chars", mcp.DESCRIPTION_CHARS), ("mcp.schema_bytes", mcp.SCHEMA_BYTES),
    ("mcp.login_seconds", mcp.LOGIN_SECONDS), ("mcp.http_seconds", mcp.HTTP_SECONDS),
    ("code.memory_bytes", code.MEMORY), ("code.processes", code.PROCESSES), ("code.lines", code.LINES),
    ("code.line_chars", code.LINE), ("code.stderr_chars", code.STDERR), ("code.keep_bytes", code.KEEP),
    ("code.tail_bytes", code.TAIL), ("code.reply_chars", code.REPLY_MAX),
    ("shell.default_timeout", shell.DEFAULT_TIMEOUT), ("shell.max_timeout", shell.MAX_TIMEOUT),
    ("shell.output_chars", shell.OUTPUT_CHARS),
    ("device.elicit_wait", mcp_device.ELICIT_WAIT),
]


@pytest.mark.parametrize("key,constant", DEFAULTS)
def test_no_setting_is_todays_number(key, constant):
    assert limits.get_default(key) == constant
    assert limits.get(None, key) == constant and limits.get(Config(), key) == constant


def test_no_setting_behaves_as_before(tmp_path):
    assert gate.pure_read("Get-ChildItem -Filter " + "a" * 3970, str(tmp_path))      # 3992 characters
    assert not gate.pure_read("Get-ChildItem -Filter " + "a" * 3990, str(tmp_path))
    script = tmp_path / "s.ps1"
    script.write_text("x" * 250_000, encoding="utf-8")
    assert len(gate._script_text(script)) == 200_000
    assert len(shell.cut("y" * 50_000)) < 50_000 and shell.cut("y" * 40_000) == "y" * 40_000
    assert len(mcp.clean_description("s", "d" * 400)) == len('(from the MCP server "s") ') + 300
    assert elevated.device_refusal({"op": "fill", "hwnd": 1, "control": {"id": "1"}, "text": "a" * 4001})
    assert not elevated.device_refusal({"op": "fill", "hwnd": 1, "control": {"id": "1"}, "text": "a" * 4000})


# ---------------------------------------------------------------- the gate's caps: only stricter

class Checker:
    def __init__(self, conf):
        self.conf = conf

    def yes_no(self, question, facts):
        return True, self.conf, "it might"


def bare_gate(config, conf):
    g = gate.Gate.__new__(gate.Gate)
    g.config, g.checker = config, Checker(conf)
    return g


def goal_verdict(config, conf):
    ctx = SimpleNamespace(state={}, goal="look it up")
    call = SimpleNamespace(host="example.org", places=[], mode="")
    return bare_gate(config, conf)._by_mode("leave_site", call, ctx)[0]


def test_goal_sure_only_rises():
    goal = dict(mode="goal")
    assert goal_verdict(Config(**goal), 0.8) == "allow"
    stricter = cfg_with(gate__goal_sure=0.9)
    stricter.mode = "goal"
    assert goal_verdict(stricter, 0.8) == "ask"
    looser = cfg_with(gate__goal_sure=0.3)
    looser.mode = "goal"
    assert goal_verdict(looser, 0.6) == "ask"            # held at 0.7
    with pytest.raises(ValueError):
        limits.check("gate.goal_sure", 0.69)


def raised(config, conf):
    call = SimpleNamespace(question=(("click", "h", "Go"), "q?", "facts"), no_checker="allow")
    return bare_gate(config, conf)._raise(call, SimpleNamespace(state={}))[0]


def test_raise_at_only_falls():
    assert not raised(Config(), 0.4) and raised(Config(), 0.5)
    assert raised(cfg_with(gate__raise_at=0.3), 0.4)              # stricter: more raised to ask
    assert raised(cfg_with(gate__raise_at=0.0), 0.01)
    assert raised(cfg_with(gate__raise_at=0.9), 0.6)              # looser: held at 0.5
    with pytest.raises(ValueError):
        limits.check("gate.raise_at", 0.51)


def test_pure_read_chars_only_falls(tmp_path):
    line = "Get-ChildItem -Filter " + "a" * 300
    assert gate.pure_read(line, str(tmp_path))
    limits.set_current(cfg_with(gate__pure_read_chars=100))
    assert not gate.pure_read(line, str(tmp_path))                # stricter: fewer lines skip the checker
    limits.set_current(cfg_with(gate__pure_read_chars=0))
    assert not gate.pure_read("Get-ChildItem", str(tmp_path))
    limits.set_current(cfg_with(gate__pure_read_chars=99_999))
    assert not gate.pure_read("Get-ChildItem -Filter " + "a" * 4000, str(tmp_path))   # held at 4000


def test_script_chars_only_rises(tmp_path):
    script = tmp_path / "s.ps1"
    script.write_text("x" * 250_000 + "\ncmdkey /list\n", encoding="utf-8")
    assert "cmdkey" not in gate._script_text(script)
    limits.set_current(cfg_with(gate__script_chars=0))            # stricter: the whole script is judged
    assert "cmdkey" in gate._script_text(script)
    limits.set_current(cfg_with(gate__script_chars=300_000))
    assert "cmdkey" in gate._script_text(script)
    limits.set_current(cfg_with(gate__script_chars=100))          # looser: held at 200,000
    assert len(gate._script_text(script)) == 200_000


def test_provenance_min_only_falls():
    text = "see ab.com and example.org"
    assert [p for _, p in provenance.pieces(text)] == ["example.org"]
    limits.set_current(cfg_with(gate__provenance_min=4))          # stricter: shorter pieces traced
    assert "ab.com" in [p for _, p in provenance.pieces(text)]
    limits.set_current(cfg_with(gate__provenance_min=50))         # looser: held at 8
    assert [p for _, p in provenance.pieces(text)] == ["example.org"]
    # gate.py's person-words floor for run_code taint is the constant, never the setting.
    assert provenance.MIN == 8


def test_provenance_tokens_only_rises():
    text = " ".join(f"h{i}.example" for i in range(provenance.CAP + 5))

    def kept(cfg):
        limits.set_current(cfg)
        store = provenance.Store()
        store.saw("outside", text)
        return len(store.seen["outside"])
    assert kept(None) == provenance.CAP
    assert kept(cfg_with(gate__provenance_tokens=0)) == provenance.CAP + 5      # stricter: all kept
    assert kept(cfg_with(gate__provenance_tokens=10)) == provenance.CAP         # looser: held


def test_typed_chars_only_rises():
    typed = {7: "format c: /q" + " " * 2000}
    msg = {"op": "key", "hwnd": 7, "keys": "x"}
    assert elevated.typed_refusal(dict(typed), msg) == ""         # the command fell out of the window
    limits.set_current(cfg_with(gate__typed_chars=0))             # stricter: everything typed is judged
    assert "never allowed" in elevated.typed_refusal(dict(typed), msg)
    limits.set_current(cfg_with(gate__typed_chars=5))             # looser: held at 2000
    assert limits.get(None, "gate.typed_chars") == 2000
    assert elevated.typed_refusal(dict(typed), msg) == ""


def test_scan_entries_never_lowered(tmp_path):
    for i in range(5):
        (tmp_path / f"f{i}.txt").write_text("x")
    assert "more than 3 entries" in code.secret_in(tmp_path, 3)
    assert code.secret_in(tmp_path, None) == ""
    assert limits.get(cfg_with(gate__scan_entries=10), "gate.scan_entries") == 300_000
    assert limits.get(cfg_with(gate__scan_entries=0), "gate.scan_entries") is None     # checks all
    limits.set_current(cfg_with(gate__scan_entries=0))
    assert code.secret_in(tmp_path) == ""


def test_every_gate_cap_refuses_a_looser_save():
    looser = {"gate.goal_sure": 0.6, "gate.raise_at": 0.6, "gate.script_chars": 1000, "gate.pure_read_chars": 4001,
              "gate.typed_chars": 100, "gate.provenance_tokens": 100, "gate.provenance_min": 9,
              "gate.scan_entries": 1000, "gate.near_words": 5, "gate.outside_chars": 1000, "gate.copied_files": 10}
    assert set(looser) == {k for k in limits.CATALOG if k.startswith("gate.")}
    for key, bad in looser.items():
        with pytest.raises(ValueError):
            limits.check(key, bad)


# ---------------------------------------------------------------- the sandbox caps

def test_run_code_stays_one_process():
    """The one-process job is a wall (run-code.md: subprocess fails): it cannot be raised."""
    assert limits.get(cfg_with(code__processes=8), "code.processes") == 1
    with pytest.raises(ValueError):
        limits.check("code.processes", 2)
    assert limits.get(cfg_with(code__memory_bytes=1), "code.memory_bytes") == 64 * MiB
    assert limits.get(cfg_with(sandbox__memory_bytes=1), "sandbox.memory_bytes") == 64 * MiB
    assert limits.get(cfg_with(sandbox__processes=0), "sandbox.processes") == 1


@pytest.mark.skipif(sys.platform != "win32", reason="Windows job objects")
def test_sandbox_caps_reach_the_job_object():
    from cuse.sandbox import windows

    def job_settings(**ask):
        job = windows.Sandbox._job(**ask)
        try:
            info = windows.JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.QueryInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p,
                                                      ctypes.c_ulong, ctypes.c_void_p]
            assert k32.QueryInformationJobObject(job, windows.JobObjectExtendedLimitInformation,
                                                 ctypes.byref(info), ctypes.sizeof(info), None)
            return info.BasicLimitInformation.ActiveProcessLimit, info.JobMemoryLimit
        finally:
            windows.k32.CloseHandle(job)
    assert job_settings() == (64, 2 * GiB)
    limits.set_current(cfg_with(sandbox__processes=7, sandbox__memory_bytes=300 * MiB))
    assert windows.job_limits() == (7, 300 * MiB)
    assert job_settings() == (7, 300 * MiB)
    assert job_settings(processes=1, memory=512 * MiB) == (1, 512 * MiB)       # run_code asks its own


# ---------------------------------------------------------------- the administrator helper

def test_helper_limits_are_clamped_and_unknown_keys_dropped():
    fixed = elevated.fix_limits({"gate.typed_chars": 5, "gate.script_chars": 10, "gate.goal_sure": 0.1,
                                 "elevated.device_text": 50, "files.read_lines": 1, "nosuch": 3})
    assert "files.read_lines" not in fixed.limits and "nosuch" not in fixed.limits
    assert elevated._lim("gate.typed_chars") == 2000 and elevated._lim("gate.script_chars") == 200_000
    assert elevated._lim("gate.goal_sure") == 0.7 and elevated._lim("elevated.device_text") == 50
    assert limits.get(None, "gate.script_chars") == 200_000        # the gate in the helper reads them too
    elevated.fix_limits("not a table")
    assert elevated._lim("elevated.lifetime") == elevated.LIFETIME


class FakeWorker:
    calls = []

    def __init__(self):
        pass

    def call(self, msg):
        FakeWorker.calls.append(msg)
        return {"ok": True, "state": {}}

    def stop(self):
        pass


def marker_in(monkeypatch, folder):
    """The helper's marker for the key service, in `folder`: the real one's is closed without administrator rights."""
    write = elevated.write_admin_marker
    monkeypatch.setattr(elevated, "write_admin_marker", lambda: write(folder / "admin-session.marker"))


def _pipe():
    return rf"\\.\pipe\cuse-test-{secrets.token_hex(8)}"


def _client(pipe, key):
    import time
    from multiprocessing.connection import Client
    for _ in range(50):
        try:
            return Client(address=pipe, family="AF_PIPE", authkey=key)
        except (OSError, FileNotFoundError):
            time.sleep(0.1)
    raise AssertionError("no helper pipe")


@pytest.mark.skipif(sys.platform != "win32", reason="named pipes")
def test_helper_limits_are_fixed_at_start(monkeypatch, tmp_path):
    """serve reads the limits after the key once, removes the file, and a later change to the
    settings (here: the current config) never reaches it."""
    monkeypatch.setattr(elevated, "_is_admin", lambda: True)
    monkeypatch.setattr(elevated, "log_path", lambda: tmp_path / "admin-log.jsonl")
    monkeypatch.setattr(elevated, "Worker", FakeWorker)
    marker_in(monkeypatch, tmp_path)
    monkeypatch.setattr(elevated, "target_refusal", lambda hwnd, f=None: "")
    FakeWorker.calls = []
    pipe, key = _pipe(), secrets.token_bytes(elevated.KEY_BYTES)
    key_file = tmp_path / "k.key"
    key_file.write_bytes(elevated.key_file_bytes(key, elevated.passed_limits(cfg_with(elevated__device_text=10))))
    t = threading.Thread(target=elevated.serve, args=(pipe, str(key_file), __import__("os").getpid()))
    t.start()
    c = _client(pipe, key)
    fill = {"do": "device", "op": "fill", "hwnd": 5, "control": {"id": "1"}, "text": "a" * 20}
    c.send(fill)
    first = c.recv()
    limits.set_current(cfg_with(elevated__device_text=4000))       # the settings change after the start
    c.send(fill)
    second = c.recv()
    c.send({"do": "stop"})
    t.join(5)
    assert first["refused"] and "more than 10 characters" in first["text"]
    assert second["refused"] and "more than 10 characters" in second["text"]
    assert not key_file.exists() and FakeWorker.calls == []


@pytest.mark.skipif(sys.platform != "win32", reason="named pipes")
def test_a_key_file_without_limits_gives_the_defaults(monkeypatch, tmp_path):
    monkeypatch.setattr(elevated, "_is_admin", lambda: True)
    monkeypatch.setattr(elevated, "log_path", lambda: tmp_path / "admin-log.jsonl")
    monkeypatch.setattr(elevated, "Worker", FakeWorker)
    marker_in(monkeypatch, tmp_path)
    monkeypatch.setattr(elevated, "target_refusal", lambda hwnd, f=None: "")
    pipe, key = _pipe(), secrets.token_bytes(48)
    key_file = tmp_path / "k.key"
    key_file.write_bytes(key + b"{not json")
    t = threading.Thread(target=elevated.serve, args=(pipe, str(key_file), __import__("os").getpid()))
    t.start()
    c = _client(pipe, key)
    c.send({"do": "device", "op": "fill", "hwnd": 5, "control": {"id": "1"}, "text": "a" * 4001})
    got = c.recv()
    c.send({"do": "stop"})
    t.join(5)
    assert got["refused"] and "more than 4000 characters" in got["text"]


def test_the_parent_writes_its_limits_into_the_key_file(monkeypatch, tmp_path):
    """Helper.start: the key, then the limits through the catalogue (clamped), in the file the
    helper reads once. The Windows prompt is faked here: nothing is started."""
    seen = {}

    def shell_execute(hwnd, verb, exe, args, cwd, show):
        path = args.split('"')[3]
        seen["data"] = open(path, "rb").read()
        return 0                                        # as if the owner said no
    fake = SimpleNamespace(windll=SimpleNamespace(shell32=SimpleNamespace(ShellExecuteW=shell_execute)))
    monkeypatch.setattr(elevated, "ctypes", fake)
    cfg = cfg_with(elevated__lifetime=60, gate__typed_chars=5)
    helper = elevated.Helper(tmp_path, cfg)
    why = helper.start({"admin_auto": True, "visible": True})
    assert "declined" in why and not list(tmp_path.glob("*.key"))
    data = seen["data"]
    passed = json.loads(data[elevated.KEY_BYTES:])
    assert passed["elevated.lifetime"] == 60 and passed["gate.typed_chars"] == 2000
    assert set(passed) == set(elevated.passed_keys())


def test_the_worker_gets_the_helpers_limits_on_its_stdin(monkeypatch):
    import multiprocessing.connection as mpc
    written = []

    class Proc:
        def __init__(self, *a, **k):
            self.stdin = SimpleNamespace(write=written.append, close=lambda: None)

        def poll(self):
            return 1
    monkeypatch.setattr(elevated.subprocess, "Popen", Proc)
    monkeypatch.setattr(mpc, "Client", lambda **k: (_ for _ in ()).throw(OSError("no pipe")))
    elevated.fix_limits({"elevated.lifetime": 77})
    elevated.Worker()
    assert len(written) == 2 and written[0].endswith(b"\n")
    assert json.loads(written[1])["elevated.lifetime"] == 77


def test_the_parent_waits_as_the_running_helper_was_started():
    helper = elevated.Helper(".", cfg_with(elevated__timeout=30))
    helper.passed = elevated.passed_limits(cfg_with(elevated__timeout=20))
    assert helper._limit("elevated.timeout") == 20


# ---------------------------------------------------------------- a sample of the rest

def test_other_limits_follow_the_setting(tmp_path):
    ctx = SimpleNamespace(config=cfg_with(shell__output_chars=100))
    assert len(shell.cut("z" * 1000, ctx)) < 200
    assert shell.cut("z" * 50_000, SimpleNamespace(config=cfg_with(shell__output_chars=0))) == "z" * 50_000
    assert len(mcp.clean_description("s", "d" * 400, cfg_with(mcp__description_chars=20))) < 60
    ctx = SimpleNamespace(config=cfg_with(hooks__result_chars=5), state={}, goal="g", workdir=tmp_path, depth=0,
                          session=None)
    data = hooks._payload("after_tool", ctx, {"tool": "t", "result": SimpleNamespace(ok=True, changed=False,
                                                                                    text="abcdefghij")})
    assert data["result"]["text"] == "abcde"
    out = code._Output(keep=4, tail=3)
    out.add(b"0123456789")
    assert out.head == b"0123" and out.tail == b"789"

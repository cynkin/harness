"""cuse keys install (docs/designs/key-broker.md, section 4): the pure parts. No service, no elevation,
no network, nothing written outside tmp_path. Keys here are fake strings."""
from __future__ import annotations

import contextlib
import json
import os
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from cuse import cli, elevated, keys_install as ki

FAKE_DEEPSEEK = "sk-fake-deepseek-0123456789"
FAKE_OPENAI = "sk-fake-openai-abcdef"
FAKE_MCP = "tok-fake-mcp-777"
SECRETS = (FAKE_DEEPSEEK, FAKE_OPENAI, FAKE_MCP)

DEEPSEEK_URL = "https://api.deepseek.com"
BUILTINS = {"deepseek": "https://api.deepseek.com", "openai": "https://api.openai.com"}
BVARS = {"DEEPSEEK_API_KEY": "deepseek", "OPENAI_API_KEY": "openai"}


def cfg_for(root, **providers):
    base = {"deepseek": {"kind": "openai", "url": DEEPSEEK_URL, "key_env": "DEEPSEEK_API_KEY"},
            "openai": {"kind": "openai", "url": "https://api.openai.com/v1", "key_env": "OPENAI_API_KEY"}}
    base.update(providers)
    return SimpleNamespace(root=Path(root), providers=base)


def make_plan(tmp_path, stored=("deepseek",), env=("DEEPSEEK_API_KEY",), tied=None, **providers):
    return ki.plan(cfg_for(tmp_path, **providers), tmp_path, stored_names=lambda r: list(stored),
                   names_in_env=lambda r: list(env), builtin_origins=lambda: dict(BUILTINS),
                   builtin_vars=lambda: dict(BVARS), tied=tied or (lambda s: None))


# ---------------------------------------------------------------- plan and its text

def test_plan_names_providers_and_variables_never_values(tmp_path):
    (tmp_path / ".env").write_text(f"DEEPSEEK_API_KEY={FAKE_DEEPSEEK}\nOPENAI_API_KEY={FAKE_OPENAI}\nOTHER=1\n")
    p = ki.plan(cfg_for(tmp_path), tmp_path, stored_names=lambda r: ["openai", "mcp-server"],
                builtin_origins=lambda: dict(BUILTINS), builtin_vars=lambda: dict(BVARS), tied=lambda s: None)
    text = ki.plan_text(p)
    assert "deepseek" in text and "openai" in text
    assert "DEEPSEEK_API_KEY" in text and "OPENAI_API_KEY" in text
    assert "https://api.deepseek.com" in text
    assert "OTHER" not in text
    assert "mcp-server" in text                      # named as staying in keys.dat
    assert not any(s in text for s in SECRETS)
    assert [i.provider for i in p.items] == ["deepseek", "openai"]
    assert p.env_names == ["DEEPSEEK_API_KEY", "OPENAI_API_KEY"]
    assert p.kept_stored == ["mcp-server"]


def test_plan_uses_tied_origins_and_skips_a_provider_with_none(tmp_path):
    custom = {"kind": "openai", "url": "https://llm.example.com/api/v1", "key_env": "CUSTOM_KEY"}
    ties = {"custom": "https://llm.example.com"}
    p = make_plan(tmp_path, stored=("custom", "other"), env=(), tied=ties.get, custom=custom,
                  other={"kind": "openai", "url": "https://x.example.com", "key_env": ""})
    items = {i.provider: i for i in p.items}
    assert items["custom"].origins == ["https://llm.example.com"]
    assert items["custom"].paths == ["/api/v1/chat/completions", "/api/v1/models"]
    assert "other" not in items and any(w == "other" for w, _ in p.skipped)


def test_plan_digest_changes_with_the_origin(tmp_path):
    a = make_plan(tmp_path)
    b = make_plan(tmp_path, tied={"deepseek": "https://evil.example"}.get)
    assert ki.plan_digest(a) != ki.plan_digest(b)
    assert ki.plan_digest(a) == ki.plan_digest(make_plan(tmp_path))


# ---------------------------------------------------------------- paths per provider

def test_paths_deepseek_builtin_url_has_media_paths_too():
    got = ki.paths_for({"kind": "openai", "url": DEEPSEEK_URL})
    assert got == ["/chat/completions", "/models", "/v1/tools/tts", "/v1/tools/asr", "/v1/tools/ocr"]


def test_paths_deepseek_with_v1_strips_it_for_media_only():
    got = ki.paths_for({"url": "https://api.deepseek.com/v1"})
    assert got == ["/v1/chat/completions", "/v1/models", "/v1/tools/tts", "/v1/tools/asr", "/v1/tools/ocr"]


def test_paths_api_v1_style():
    assert ki.paths_for({"url": "https://openrouter.ai/api/v1/"}) == ["/api/v1/chat/completions", "/api/v1/models"]


def test_paths_ollama_has_no_base():
    assert ki.paths_for({"kind": "ollama", "url": "http://localhost:11434/v1"}) == ["/api/chat", "/api/tags"]
    assert ki.paths_for({"url": "http://box:11434"}) == ["/api/chat", "/api/tags"]       # llm.py picks ollama by port too


def test_paths_jev_is_its_own_address_only():
    # Jev is asked by a POST to its URL itself; there is no /chat/completions or /models below it.
    assert ki.paths_for({"kind": "jev", "url": "https://api.typesafe.ai/v1/systemone"}) == ["/v1/systemone"]
    assert ki.paths_for({"kind": "jev", "url": "https://api.typesafe.ai/v1/systemone/"}) == ["/v1/systemone"]


def test_a_jev_key_set_through_the_service_may_make_jevs_call(tmp_path):
    from types import SimpleNamespace
    from cuse import llm
    from cuse.config import BUILTIN_PROVIDERS
    from cuse_keys import send
    from cuse_keys.vault import Vault
    spec = BUILTIN_PROVIDERS["jev"]
    frame = ki.set_frame("jev", "fake-jev-key", spec, "https://api.typesafe.ai")
    vault = Vault(tmp_path / "vault", lambda b: b, lambda b: b)
    vault.set("jev", frame["key"], frame["origin"], frame["paths"], frame["kind"])
    url = llm.Model("jev:jev-latest", SimpleNamespace(providers={"jev": spec}, profiles={}))._base()     # _post("", ...) sends here
    call = {"provider": "jev", "url": url, "method": "POST", "json": {}}
    assert send.check_call(vault, call, send.load_limits(None)) == ""
    assert "may only go to the paths" in send.check_call(vault, {**call, "url": url + "/other"}, send.load_limits(None))


def test_media_path_constants_match_media_py():
    src = (Path(__file__).resolve().parents[2] / "cuse" / "tools" / "media.py").read_text(encoding="utf-8")
    for p in ki.MEDIA_PATHS:
        assert f'"{p}"' in src
    assert f'HOST = "{ki.MEDIA_HOST}"' in src


# ---------------------------------------------------------------- .env lines, byte for byte

def test_strip_keeps_every_other_byte_crlf():
    data = b"# keys\r\nDEEPSEEK_API_KEY=sk-1\r\nOTHER=1\r\n\r\nexport OPENAI_API_KEY='sk-2'\r\nLAST=2\r\n"
    out = ki.strip_env_lines(data, ["DEEPSEEK_API_KEY", "OPENAI_API_KEY"])
    assert out == b"# keys\r\nOTHER=1\r\n\r\nLAST=2\r\n"


def test_strip_lf_and_no_trailing_newline():
    data = b"A=1\nDEEPSEEK_API_KEY=x\nB=\"two words\"\nC=3"
    assert ki.strip_env_lines(data, ["DEEPSEEK_API_KEY"]) == b"A=1\nB=\"two words\"\nC=3"
    assert ki.strip_env_lines(b"A=1\nDEEPSEEK_API_KEY=x", ["DEEPSEEK_API_KEY"]) == b"A=1\n"


def test_strip_name_that_is_a_prefix_of_another():
    data = b"DEEPSEEK_API_KEY_OLD=keep-me\nDEEPSEEK_API_KEY=drop\nXDEEPSEEK_API_KEY=keep-too\n"
    assert ki.strip_env_lines(data, ["DEEPSEEK_API_KEY"]) == b"DEEPSEEK_API_KEY_OLD=keep-me\nXDEEPSEEK_API_KEY=keep-too\n"


def test_strip_leaves_comments_and_mixed_endings_and_quoted_values():
    data = b"# DEEPSEEK_API_KEY=commented\nSPACED = 1\n  DEEPSEEK_API_KEY = \"a b\"  \r\nQ='x=y'\n"
    assert ki.strip_env_lines(data, ["deepseek_api_key"]) == b"# DEEPSEEK_API_KEY=commented\nSPACED = 1\nQ='x=y'\n"


def test_strip_a_multiline_quoted_value_goes_whole():
    data = b'A=1\nDEEPSEEK_API_KEY="line one\nline two"\nB=2\n'
    assert ki.strip_env_lines(data, ["DEEPSEEK_API_KEY"]) == b"A=1\nB=2\n"


def test_strip_nothing_to_remove_is_identity():
    data = b"A=1\r\nB=2"
    assert ki.strip_env_lines(data, ["DEEPSEEK_API_KEY"]) == data
    assert ki.strip_env_lines(b"", ["X"]) == b""


# ---------------------------------------------------------------- migration and rollback

class Service:
    """A stand-in for keybroker.send_change / has."""

    def __init__(self, fail_set=None, fail_has=None):
        self.held, self.frames = {}, []
        self.fail_set, self.fail_has = fail_set, fail_has

    def send(self, frame):
        self.frames.append(dict(frame))
        if frame["do"] == "set":
            if frame["provider"] == self.fail_set:
                return {"error": f"refused {frame['key']}"}
            self.held[frame["provider"]] = frame["key"]
        return {"ok": True}

    def has(self, provider):
        if provider == self.fail_has:
            return False
        return provider in self.held


def setup_files(tmp_path, env_extra=""):
    env = (f"# my keys\r\nDEEPSEEK_API_KEY={FAKE_DEEPSEEK}\r\nOTHER=1\r\n{env_extra}").encode()
    (tmp_path / ".env").write_bytes(env)
    (tmp_path / "keys.dat").write_bytes(b"opaque-dpapi-blob")
    return env


def two_provider_plan(tmp_path):
    return make_plan(tmp_path, stored=("openai", "mcp-x"), env=("DEEPSEEK_API_KEY",))


def test_failed_set_deletes_nothing(tmp_path):
    env = setup_files(tmp_path)
    p = two_provider_plan(tmp_path)
    svc = Service(fail_set="openai")
    out = ki.run_migration(p, tmp_path, svc.send, svc.has,
                           read_keys=lambda r: {"openai": FAKE_OPENAI, "mcp-x": FAKE_MCP},
                           write_keys=lambda *a: pytest.fail("keys.dat must not be rewritten"))
    assert out["ok"] is False and out["failed"] == "openai"
    assert not any(s in out["error"] for s in SECRETS)           # the service's echo of the key is hidden
    assert (tmp_path / ".env").read_bytes() == env
    assert (tmp_path / "keys.dat").read_bytes() == b"opaque-dpapi-blob"
    assert not (tmp_path / ".env.before-keys").exists()


def test_unconfirmed_has_deletes_nothing(tmp_path):
    env = setup_files(tmp_path)
    p = two_provider_plan(tmp_path)
    svc = Service(fail_has="deepseek")
    out = ki.run_migration(p, tmp_path, svc.send, svc.has, read_keys=lambda r: {"openai": FAKE_OPENAI, "mcp-x": FAKE_MCP})
    assert out["ok"] is False and out["failed"] == "deepseek"
    assert (tmp_path / ".env").read_bytes() == env
    assert (tmp_path / "keys.dat").exists()


def test_service_that_raises_deletes_nothing(tmp_path):
    env = setup_files(tmp_path)
    p = two_provider_plan(tmp_path)

    def boom(frame):
        raise OSError(f"pipe broke while sending {frame['key']}")
    out = ki.run_migration(p, tmp_path, boom, lambda x: True, read_keys=lambda r: {"openai": FAKE_OPENAI})
    assert out["ok"] is False and not any(s in json.dumps(out) for s in SECRETS)
    assert (tmp_path / ".env").read_bytes() == env and (tmp_path / "keys.dat").exists()


def test_missing_key_value_deletes_nothing(tmp_path):
    env = setup_files(tmp_path)
    p = make_plan(tmp_path, stored=("openai",), env=())
    svc = Service()
    out = ki.run_migration(p, tmp_path, svc.send, svc.has, read_keys=lambda r: {})
    assert out["ok"] is False and out["failed"] == "openai" and svc.frames == []
    assert (tmp_path / "keys.dat").exists() and (tmp_path / ".env").read_bytes() == env


def test_success_deletes_both_and_keeps_the_copy_for_the_owner(tmp_path):
    setup_files(tmp_path)
    p = make_plan(tmp_path, stored=("openai",), env=("DEEPSEEK_API_KEY",))
    svc = Service()
    out = ki.run_migration(p, tmp_path, svc.send, svc.has, read_keys=lambda r: {"openai": FAKE_OPENAI},
                           write_keys=lambda *a: pytest.fail("nothing else was in keys.dat"))
    assert out["ok"] is True and out["moved"] == ["deepseek", "openai"] and out["keys_file"] == "deleted"
    assert (tmp_path / ".env").read_bytes() == b"# my keys\r\nOTHER=1\r\n"
    assert not (tmp_path / "keys.dat").exists()
    assert (tmp_path / ".env.before-keys").exists()                # kept for the owner to delete after checking
    assert any(str(tmp_path / ".env.before-keys") in n for n in out["notes"])
    assert svc.held == {"deepseek": FAKE_DEEPSEEK, "openai": FAKE_OPENAI}
    sets = [f for f in svc.frames if f["do"] == "set"]
    assert sets[0]["origin"] == "https://api.deepseek.com" and sets[0]["kind"] == "openai"
    assert sets[0]["paths"] == p.items[0].paths
    assert FAKE_DEEPSEEK not in json.dumps(out)


def test_a_key_that_is_not_a_provider_stays_in_keys_dat(tmp_path):
    setup_files(tmp_path)
    p = make_plan(tmp_path, stored=("openai", "mcp-x"), env=())
    svc, written = Service(), []
    out = ki.run_migration(p, tmp_path, svc.send, svc.has, read_keys=lambda r: {"openai": FAKE_OPENAI, "mcp-x": FAKE_MCP},
                           write_keys=lambda keys, root: written.append(dict(keys)))
    assert out["ok"] and out["keys_file"] == "rewritten"
    assert written == [{"mcp-x": FAKE_MCP}]
    assert (tmp_path / "keys.dat").exists()                       # the fake writer left the file: it is not ours to drop


def test_env_value_wins_over_stored_and_extra_origins_use_allow(tmp_path):
    setup_files(tmp_path)
    ties = {"deepseek": "https://proxy.example.com"}
    p = make_plan(tmp_path, stored=("deepseek",), env=("DEEPSEEK_API_KEY",), tied=ties.get)
    svc = Service()
    out = ki.run_migration(p, tmp_path, svc.send, svc.has, read_keys=lambda r: {"deepseek": "sk-fake-stored-old"})
    assert out["ok"] and svc.held["deepseek"] == FAKE_DEEPSEEK
    assert [f["do"] for f in svc.frames] == ["set", "allow"]
    assert svc.frames[1] == {"do": "allow", "provider": "deepseek", "origin": "https://proxy.example.com"}


def test_no_files_touched_when_only_env_and_no_stored(tmp_path):
    env = (f"DEEPSEEK_API_KEY={FAKE_DEEPSEEK}\n").encode()
    (tmp_path / ".env").write_bytes(env)
    (tmp_path / "keys.dat").write_bytes(b"other-blob")
    p = make_plan(tmp_path, stored=(), env=("DEEPSEEK_API_KEY",))
    svc = Service()
    out = ki.run_migration(p, tmp_path, svc.send, svc.has, read_keys=lambda r: pytest.fail("keys.dat is not read"))
    assert out["ok"] and out["keys_file"] == "none"
    assert (tmp_path / ".env").read_bytes() == b""
    assert (tmp_path / "keys.dat").read_bytes() == b"other-blob"


# ---------------------------------------------------------------- copy list and commands

def test_commands_have_the_exact_shapes():
    pf, pd = r"C:\Program Files\cuse-keys", r"C:\ProgramData\cuse-keys"
    cmds = ki.commands(pf, pd)
    assert cmds[0] == ["icacls", pf, "/setowner", "*S-1-5-32-544", "/T", "/C"]
    assert cmds[1] == ["icacls", pf, "/inheritance:r", "/grant:r", "*S-1-5-32-544:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F",
                       "*S-1-5-32-545:(OI)(CI)RX"]
    create = cmds[2]
    assert create[:3] == ["sc", "create", "cuse-keys"]
    assert create[3:] == ["binPath=", r'"C:\Program Files\cuse-keys\python\python.exe" -I -m cuse_keys.service',
                          "obj=", r"NT SERVICE\cuse-keys", "start=", "auto", "DisplayName=", "cuse key service"]
    assert cmds[3][:3] == ["sc", "description", "cuse-keys"]
    assert cmds[4] == ["sc", "failure", "cuse-keys", "reset=", "86400", "actions=",
                       "restart/5000/restart/5000/restart/60000"]        # a crash restarts it
    assert cmds[5] == ["icacls", pd, "/setowner", "*S-1-5-32-544", "/T", "/C"]
    assert cmds[6] == ["icacls", pd, "/inheritance:r", "/grant:r", "*S-1-5-32-544:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F",
                       r"NT SERVICE\cuse-keys:(OI)(CI)M"]
    # the grant to the service's account comes after sc create
    names = [(c[0], c[1]) for c in cmds]
    assert names.index(("sc", "create")) < max(i for i, c in enumerate(cmds) if c[0] == "icacls")
    assert ki.commands(pf, pd, update=True)[2][1] == "config"
    assert ki.start_command() == ["sc", "start", "cuse-keys"]


def test_limits_fall_back_to_the_service_defaults():
    from cuse_keys.send import DEFAULTS
    lim, found = ki.limits_for(SimpleNamespace(limits={}))
    assert set(lim) == set(DEFAULTS)
    if not found:
        assert lim == DEFAULTS


# ---------------------------------------------------------------- terminal-only, status, UAC

def test_install_and_uninstall_refuse_without_a_terminal(tmp_path):
    said = []
    assert ki.install(cfg_for(tmp_path), tty=False, say=said.append, ask=lambda q: pytest.fail("asked")) == 2
    assert ki.uninstall(cfg_for(tmp_path), tty=False, say=said.append, ask=lambda q: pytest.fail("asked")) == 2
    assert all("terminal" in s for s in said)


def test_install_says_no_and_changes_nothing(tmp_path):
    said = []
    ran = []
    code = ki.install(cfg_for(tmp_path), tty=True, say=said.append, ask=lambda q: "n", run=lambda *a, **k: ran.append(1),
                      policy=lambda: {"EnableLUA": 1, "ConsentPromptBehaviorAdmin": 5})
    if os.name == "nt":
        assert code == 1 and not ran and said[-1] == "Nothing changed."


def test_uac_warning_and_second_question(tmp_path, monkeypatch):
    assert ki.uac_warning({"EnableLUA": 1, "ConsentPromptBehaviorAdmin": 5}) == ""
    assert "EnableLUA" in ki.uac_warning({"EnableLUA": 0, "ConsentPromptBehaviorAdmin": 5})
    assert "ConsentPromptBehaviorAdmin" in ki.uac_warning({"EnableLUA": 1, "ConsentPromptBehaviorAdmin": 0})
    assert ki.uac_warning({"EnableLUA": None, "ConsentPromptBehaviorAdmin": None}) == ""
    if os.name != "nt":
        return
    canned = make_plan(tmp_path)
    monkeypatch.setattr(ki, "plan", lambda cfg, **kw: canned)
    asked = []

    def ask(q):
        asked.append(q)
        return "y" if len(asked) == 1 else "n"            # yes to "install anyway", no to "go ahead"
    ran = []
    ki.install(cfg_for(tmp_path), tty=True, say=lambda s: None, ask=ask, run=lambda *a, **k: ran.append(1),
               policy=lambda: {"EnableLUA": 0, "ConsentPromptBehaviorAdmin": 5})
    assert len(asked) == 2 and "anyway" in asked[0] and not ran


def test_uac_policy_reads_through_the_injected_reader():
    vals = {"EnableLUA": 0}
    got = ki.uac_policy(lambda name: vals[name])
    assert got == {"EnableLUA": 0, "ConsentPromptBehaviorAdmin": None, "PromptOnSecureDesktop": None}


def test_status_text_mismatch_and_providers():
    info = {"installed": True, "running": True, "version": "0", "expected": "1", "uac": {"EnableLUA": 1},
            "providers": [{"provider": "deepseek", "origins": ["https://api.deepseek.com"]}]}
    text = ki.status_text(info)
    assert "installed, running" in text and "run cuse keys install to update" in text
    assert "deepseek: https://api.deepseek.com" in text
    ok = ki.status_text({**info, "version": "1"})
    assert "to update" not in ok
    assert "not installed" in ki.status_text({"installed": False, "running": False, "expected": "1", "uac": {}})


def test_status_info_with_injected_service():
    info = ki.status_info(installed=lambda: True, available=lambda: True, version=lambda: "1",
                          listing=lambda: [{"provider": "p", "origins": ["https://a"]}], policy=lambda: {})
    assert info["running"] and info["version"] == "1" and info["providers"][0]["provider"] == "p"


# ---------------------------------------------------------------- the elevated client check

class Conn:
    def __init__(self, answers=()):
        self.sent, self.closed, self.answers = [], False, list(answers)

    def send_bytes(self, b):
        self.sent.append(ki.unpack(b))

    def recv_bytes(self):
        return ki.pack(self.answers.pop(0))

    def poll(self, t=0):
        return bool(self.answers)

    def close(self):
        self.closed = True


class Listener:
    address = r"\\.\pipe\test"

    def __init__(self, *conns):
        self.conns = list(conns)

    def accept(self):
        if not self.conns:
            raise OSError("closed")
        return self.conns.pop(0)


class Launched:
    """A stand-in for the process ShellExecuteEx started."""

    def __init__(self, pid=77, gone=False):
        self.pid, self.gone, self.closed = pid, gone, False

    def exited(self):
        return self.gone

    def close(self):
        self.closed = True


def no_parent(pid):
    return 0


def test_accept_elevated_rejects_a_client_with_another_pid():
    other = Conn()
    got = ki.accept_elevated(Listener(other), 5, expected_pid=77, client_pid=lambda c: 10, parent_pid=no_parent)
    assert got is None and other.closed and other.sent == []


def test_accept_elevated_skips_the_impostor_and_takes_the_launched_process():
    impostor, real = Conn(), Conn()
    pids = {id(impostor): 10, id(real): 77}
    got = ki.accept_elevated(Listener(impostor, real), 5, expected_pid=77, client_pid=lambda c: pids[id(c)],
                             parent_pid=no_parent)
    assert got is real and impostor.closed and not real.closed


def test_accept_elevated_takes_a_direct_child_of_the_launched_process_only():
    child, stranger = Conn(), Conn()
    pids = {id(child): 78, id(stranger): 90}
    got = ki.accept_elevated(Listener(stranger, child), 5, expected_pid=77, client_pid=lambda c: pids[id(c)],
                             parent_pid=lambda pid: 77 if pid == 78 else 4)
    assert got is child and stranger.closed


def test_accept_elevated_extra_token_check_can_still_refuse():
    real = Conn()
    got = ki.accept_elevated(Listener(real), 5, expected_pid=77, client_pid=lambda c: 77, is_elevated=lambda pid: False,
                             parent_pid=no_parent)
    assert got is None and real.closed


def test_accept_elevated_gives_up_when_the_launched_process_is_gone():
    class Blocking:
        address = r"\\.\pipe\test"

        def __init__(self):
            self.woken = threading.Event()

        def accept(self):
            self.woken.wait(5)
            raise OSError("woken")
    lst = Blocking()
    ki._poke = lambda address: lst.woken.set()
    try:
        assert ki.accept_elevated(lst, 30, expected_pid=77, exited=lambda: True) is None
    finally:
        del ki._poke
        import importlib
        importlib.reload(ki) if False else None


def test_process_elevated_access_denied_is_not_elevated(monkeypatch):
    import ctypes

    class Fn:
        def __init__(self, ret):
            self.ret, self.restype, self.argtypes = ret, None, None

        def __call__(self, *a):
            return self.ret
    k = SimpleNamespace(OpenProcess=Fn(1234), OpenProcessToken=None, GetLastError=Fn(5), CloseHandle=Fn(1))
    a = SimpleNamespace(OpenProcessToken=Fn(0), GetTokenInformation=Fn(0))
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(kernel32=k, advapi32=a), raising=False)
    assert ki.process_elevated(4321) is False


def converse_with(conn, launched, client_pid, **kw):
    return ki.converse(["--elevated-change", "{pipe}", "1", "S-1-5-21-1"], accept_wait=2,
                       runas=lambda *a: launched, open_listener=lambda pipe: contextlib.nullcontext(Listener(conn)),
                       client_pid=client_pid, parent_pid=no_parent, **kw)


def test_change_never_sends_the_frame_to_a_client_that_is_not_the_launched_process():
    conn, launched = Conn(answers=[{"ok": True}]), Launched(pid=77)
    frame = {"do": "set", "provider": "deepseek", "key": FAKE_DEEPSEEK, "origin": "https://api.deepseek.com"}
    got = converse_with(conn, launched, lambda c: 5, frame=frame)
    assert "error" in got and conn.sent == [] and conn.closed and launched.closed
    assert FAKE_DEEPSEEK not in json.dumps(got)


def test_change_sends_the_frame_to_the_launched_process_and_returns_the_answer(monkeypatch):
    conn = Conn(answers=[{"ok": True}])
    frame = {"do": "delete", "provider": "deepseek"}
    monkeypatch.setattr("cuse_keys.service.current_sid", lambda: "S-1-5-21-1")
    launched, lines = Launched(pid=77), []
    got = ki.change(frame, run=lambda args, **kw: ki.converse(
        args, runas=lambda exe, line, cwd: lines.append(line) or launched,
        open_listener=lambda pipe: contextlib.nullcontext(Listener(conn)),
        client_pid=lambda c: 77, parent_pid=no_parent, **kw))
    assert got == {"ok": True} and conn.sent == [frame] and launched.closed
    assert "--elevated-change" in lines[0] and "cuse-keys-install-" in lines[0] and "-m cuse.keys_install" in lines[0]


def test_converse_reports_a_declined_prompt_when_the_process_ends():
    conn, launched = Conn(), Launched(pid=77, gone=True)
    got = converse_with(conn, launched, lambda c: 5, frame={"do": "delete", "provider": "x"})
    assert "declined" in got["error"] and conn.sent == []


def test_change_refuses_a_frame_the_service_does_not_take():
    assert "error" in ki.change({"do": "call"}, run=lambda *a, **k: pytest.fail("launched"))
    assert "error" in ki.change({}, run=lambda *a, **k: pytest.fail("launched"))


def test_change_refuses_export_before_any_prompt():
    got = ki.change({"do": "export", "provider": "deepseek"}, run=lambda *a, **k: pytest.fail("launched"))
    assert "error" in got


def test_declined_prompt_is_reported_and_nothing_is_sent():
    got = ki.converse(["--elevated-change", "{pipe}", "1", "S"], frame={"do": "delete", "provider": "x"},
                      runas=lambda *a: None, open_listener=lambda pipe: contextlib.nullcontext(Listener()))
    assert "declined" in got["error"]


def test_elevated_change_checks_who_serves_the_pipe(monkeypatch):
    monkeypatch.setattr("cuse.elevated._is_admin", lambda: True)
    monkeypatch.setattr("cuse_keys.service.current_sid", lambda: "S-1")
    conn = Conn(answers=[{"do": "delete", "provider": "x"}])
    with pytest.raises(ki.InstallError):
        ki.elevated_change(conn, 100, "S-1", server_pid=lambda c: 999)
    sent = []
    monkeypatch.setattr(ki.keybroker, "send_change", lambda f: sent.append(f) or {"ok": True})
    assert ki.elevated_change(Conn(answers=[{"do": "delete", "provider": "x"}]), 100, "S-1", server_pid=lambda c: 100) == {"ok": True}
    assert sent == [{"do": "delete", "provider": "x"}]
    assert ki.elevated_change(Conn(answers=[{"do": "call"}]), 100, "S-1", server_pid=lambda c: 100) == \
        {"error": "not a change the key service takes"}
    sent.clear()
    assert "error" in ki.elevated_change(Conn(answers=[{"do": "export", "provider": "x"}]), 100, "S-1", server_pid=lambda c: 100)
    assert sent == []                                              # an export frame never reaches the service


def test_elevated_step_refuses_a_different_account(monkeypatch):
    monkeypatch.setattr("cuse.elevated._is_admin", lambda: True)
    monkeypatch.setattr("cuse_keys.service.current_sid", lambda: "S-1-5-21-ADMIN")
    with pytest.raises(ki.InstallError):
        ki._check_start("S-1-5-21-OWNER")
    monkeypatch.setattr("cuse.elevated._is_admin", lambda: False)
    with pytest.raises(ki.InstallError):
        ki._check_start("S-1-5-21-ADMIN")


# ---------------------------------------------------------------- the admin marker (elevated.py)

def test_admin_marker_is_written_and_removed(tmp_path):
    marker = tmp_path / "cuse" / "admin-session.marker"
    path = elevated.write_admin_marker(marker, pid=4242, now=1234.5)
    assert path == marker and json.loads(marker.read_text()) == {"pid": 4242, "started": 1234.5}
    assert elevated.remove_admin_marker(marker, pid=1) is False       # another helper's marker stays
    assert marker.exists()
    assert elevated.remove_admin_marker(marker, pid=4242) is True and not marker.exists()
    assert elevated.remove_admin_marker(marker, pid=4242) is False    # already gone: no error
    assert elevated.remove_admin_marker(None) is False


def test_admin_marker_default_path_is_the_services(monkeypatch, tmp_path):
    from cuse_keys import service
    folder = tmp_path / "cuse-keys"
    monkeypatch.setattr(service, "marker_path", lambda: folder / "admin-session.marker")
    assert elevated.write_admin_marker() is None                 # no service folder: nothing to tell
    folder.mkdir()
    path = elevated.write_admin_marker()
    assert path == folder / "admin-session.marker"
    assert service.admin_helper_alive(path)
    assert elevated.remove_admin_marker(path)
    assert not service.admin_helper_alive(path)


# ---------------------------------------------------------------- the cli routes

def test_cli_allow_goes_through_the_service_when_installed(monkeypatch, tmp_path):
    from cuse import config as config_module
    monkeypatch.setattr(config_module, "load", lambda *a, **k: cfg_for(tmp_path))
    monkeypatch.setattr(cli, "_broker_installed", lambda: True)
    sent = []
    monkeypatch.setattr(ki, "change", lambda frame, **k: sent.append(frame) or {"ok": True})
    monkeypatch.setattr("builtins.input", lambda q: "y")
    assert cli.key_allow(["deepseek"]) == 0
    assert sent == [{"do": "allow", "provider": "deepseek", "origin": "https://api.deepseek.com"}]
    sent.clear()
    assert cli.key_allow(["deepseek", "--path", "/v1/extra"]) == 0
    assert sent == [{"do": "allow", "provider": "deepseek", "path": "/v1/extra"}]


def test_cli_allow_without_the_service_keeps_todays_behaviour(monkeypatch, tmp_path):
    from cuse import config as config_module
    from cuse.app import store
    monkeypatch.setattr(config_module, "load", lambda *a, **k: cfg_for(tmp_path))
    monkeypatch.setattr(cli, "_broker_installed", lambda: False)
    monkeypatch.setattr(ki, "change", lambda *a, **k: pytest.fail("the service is not installed"))
    monkeypatch.setattr("builtins.input", lambda q: "y")
    assert cli.key_allow(["deepseek"]) == 0
    assert store.tied_origin("deepseek", tmp_path) == "https://api.deepseek.com"
    assert cli.key_allow(["deepseek", "--path", "/x"]) == 1             # a path needs the service


def test_cli_key_delete_through_the_service(monkeypatch):
    monkeypatch.setattr(cli, "_broker_installed", lambda: True)
    sent = []
    monkeypatch.setattr(ki, "change", lambda frame, **k: sent.append(frame) or {"ok": True})
    monkeypatch.setattr("builtins.input", lambda q: "y")
    assert cli.key_delete(["deepseek"]) == 0 and sent == [{"do": "delete", "provider": "deepseek"}]
    monkeypatch.setattr(ki, "change", lambda frame, **k: {"error": "needs an administrator token"})
    assert cli.key_delete(["deepseek"]) == 1


def test_cli_set_through_the_service_never_prints_the_key(monkeypatch, tmp_path, capsys):
    from cuse import config as config_module
    from cuse.tui import firstrun
    monkeypatch.setattr(config_module, "load", lambda *a, **k: cfg_for(tmp_path))
    monkeypatch.setattr(cli, "_broker_installed", lambda: True)
    asked = []
    monkeypatch.setattr("builtins.input", lambda q: asked.append(q) or "y")
    monkeypatch.setattr(firstrun, "read_secret", lambda label: asked.append("secret") or f" {FAKE_DEEPSEEK} ")
    sent = []
    monkeypatch.setattr(ki, "change", lambda frame, **k: sent.append(frame) or {"ok": True})
    assert cli.key_set_broker(["deepseek"]) == 0
    assert sent[0]["do"] == "set" and sent[0]["key"] == FAKE_DEEPSEEK and sent[0]["origin"] == "https://api.deepseek.com"
    assert sent[0]["paths"] == ki.paths_for({"url": DEEPSEEK_URL})
    assert len(asked) == 2 and asked[1] == "secret"                # the y/N came before the key was read
    out = capsys.readouterr()
    assert FAKE_DEEPSEEK not in out.out + out.err
    assert "https://api.deepseek.com" in out.out and "/chat/completions" in out.out


def test_cli_set_says_no_before_reading_the_key(monkeypatch, tmp_path):
    from cuse import config as config_module
    from cuse.tui import firstrun
    monkeypatch.setattr(config_module, "load", lambda *a, **k: cfg_for(tmp_path))
    monkeypatch.setattr("builtins.input", lambda q: "n")
    monkeypatch.setattr(firstrun, "read_secret", lambda label: pytest.fail("the key was read"))
    monkeypatch.setattr(ki, "change", lambda *a, **k: pytest.fail("raised UAC"))
    assert cli.key_set_broker(["deepseek"]) == 1


# ---------------------------------------------------------------- review fixes: M3, M4a, stale marker, .env, packages

def test_program_files_dir_ignores_the_environment(monkeypatch, tmp_path):
    from cuse_keys import service
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "evil"))
    monkeypatch.setenv("ProgramData", str(tmp_path / "evil"))
    monkeypatch.setenv("PROGRAMFILES", str(tmp_path / "evil"))
    for got in (ki.program_files_dir(), ki.data_dir()):
        assert "evil" not in str(got)
    assert ki.program_files_dir() == service.program_files_dir() and ki.data_dir() == service.data_dir()


def test_the_program_folder_is_the_services_own_never_program_files_itself():
    """Found on the first live attempt (8 Dec, before any y): program_files_dir() was Program Files
    itself, so install would have taken ownership of it and replaced its ACL, and uninstall would
    have deleted it."""
    from cuse_keys import service
    for got in (service.program_files_dir(), ki.program_files_dir(), service.data_dir(), ki.data_dir()):
        assert got.name == "cuse-keys" and got.is_absolute() and len(got.parts) >= 3, got
    assert service.program_files_dir().parent.name.lower().startswith("program files")
    if os.name == "nt":
        assert str(ki.program_files_dir()).lower().endswith(r"\program files\cuse-keys")


@pytest.mark.parametrize("bad", [r"C:\Program Files", "C:\\", r"C:\cuse-keys", "cuse-keys", r"C:\ProgramData",
                                 r"C:\Program Files\cuse-keys-evil", r"C:\Program Files\other"])
def test_no_elevated_step_takes_a_folder_that_is_not_the_services(bad, monkeypatch):
    from cuse_keys import service
    with pytest.raises(ki.InstallError, match="not the key service's own folder"):
        ki.own_folder(bad)
    with pytest.raises(ki.InstallError):
        ki.commands(bad, r"C:\ProgramData\cuse-keys")
    with pytest.raises(ki.InstallError):
        ki.commands(r"C:\Program Files\cuse-keys", bad)
    monkeypatch.setattr(service, "program_files_dir", lambda: Path(bad))
    with pytest.raises(ki.InstallError):
        ki.program_files_dir()


def test_only_the_services_own_python_may_be_killed_by_pid():
    pf = r"C:\Program Files\cuse-keys"
    assert ki.is_service_image(r"C:\Program Files\cuse-keys\python\python.exe", pf)
    assert ki.is_service_image(r"c:\program files\CUSE-KEYS\python\python.exe", pf)
    for other in ("", r"C:\Windows\System32\svchost.exe", r"C:\Program Files\cuse-keys-evil\python\python.exe",
                  r"C:\Program Files\cuse-keys\python\..\..\evil.exe", r"C:\Program Files\cuse-keys\pythonx\p.exe"):
        assert not ki.is_service_image(other, pf), other
    if os.name == "nt":
        assert ki.process_image(os.getpid()).lower().endswith("python.exe")
        assert not ki.is_service_image(ki.process_image(os.getpid()))


def test_own_folder_refuses_a_dotdot_path():
    with pytest.raises(ki.InstallError):
        ki.own_folder(r"C:\x\..\cuse-keys")


def _junction(link, target):
    import _winapi
    _winapi.CreateJunction(str(target), str(link))


@pytest.mark.skipif(os.name != "nt", reason="junctions are Windows")
def test_a_junction_raced_in_after_the_rmtree_is_never_given_to_icacls(tmp_path):
    """Must-fix of the folder re-check: between the old folder's removal and the first icacls a
    same-user process puts a junction where the data folder goes."""
    victim = tmp_path / "System32"
    victim.mkdir()
    pd = tmp_path / "ProgramData" / "cuse-keys"
    pd.parent.mkdir()
    real_mkdir = Path.mkdir
    ran = []

    def racing_mkdir(self, *a, **k):
        if self == pd:
            _junction(pd, victim)                       # the attacker wins the race
        return real_mkdir(self, *a, **k)
    import unittest.mock
    with unittest.mock.patch.object(Path, "mkdir", racing_mkdir):
        with pytest.raises(ki.InstallError, match="appeared while install was running"):
            ki.prepare_data_dir(pd, update=False, run=ran.append)
    assert ran == []


@pytest.mark.skipif(os.name != "nt", reason="junctions are Windows")
def test_a_junction_swapped_in_after_the_lock_stops_every_later_icacls(tmp_path):
    victim = tmp_path / "System32"
    victim.mkdir()
    pd = tmp_path / "ProgramData" / "cuse-keys"
    pd.parent.mkdir()
    ran = []
    ki.prepare_data_dir(pd, update=False, run=ran.append)
    assert ran == [ki.lock_command(pd)] and pd.is_dir()
    pd.rmdir()
    _junction(pd, victim)                               # (not possible after the lock on a real PC; checked anyway)
    cmds = ki.commands(tmp_path / "Program Files" / "cuse-keys", pd)
    later = []
    with pytest.raises(ki.InstallError, match="junction"):
        ki.run_commands(cmds, pd, run=later.append)
    assert all(c[1] != str(pd) for c in later)          # the Program Files and sc steps ran; nothing on the junction


@pytest.mark.skipif(os.name != "nt", reason="junctions are Windows")
def test_a_planted_junction_or_file_from_before_is_refused_and_its_target_kept(tmp_path):
    victim = tmp_path / "System32"
    victim.mkdir()
    (victim / "keep.txt").write_text("x")
    pd = tmp_path / "ProgramData" / "cuse-keys"
    pd.parent.mkdir()
    _junction(pd, victim)
    ran = []
    with pytest.raises(ki.InstallError, match="junction"):
        ki.prepare_data_dir(pd, update=False, run=ran.append)
    assert ran == [] and (victim / "keep.txt").is_file()
    with pytest.raises(ki.InstallError, match="junction"):
        ki.prepare_data_dir(pd, update=True, run=ran.append)


def test_a_folder_the_user_made_before_is_replaced_and_locked(tmp_path):
    pd = tmp_path / "ProgramData" / "cuse-keys"
    (pd / "planted").mkdir(parents=True)
    ran = []
    ki.prepare_data_dir(pd, update=False, run=ran.append)
    assert pd.is_dir() and not any(pd.iterdir()) and ran == [ki.lock_command(pd)]
    assert "/T" not in ki.lock_command(pd) and "/inheritance:r" in ki.lock_command(pd)


def test_something_put_inside_while_locking_stops_install(tmp_path):
    pd = tmp_path / "ProgramData" / "cuse-keys"
    pd.parent.mkdir()

    def run(cmd):
        (pd / "vault.dat").write_text("planted")        # raced in before the lock took effect
    with pytest.raises(ki.InstallError, match="something was put in"):
        ki.prepare_data_dir(pd, update=False, run=run)


def test_commands_make_administrators_the_owner_of_both_folders_before_the_grants():
    pf, pd = r"C:\Program Files\cuse-keys", r"C:\ProgramData\cuse-keys"
    cmds = ki.commands(pf, pd)
    for folder in (pf, pd):
        own = [i for i, c in enumerate(cmds) if c[:3] == ["icacls", folder, "/setowner"]]
        grant = [i for i, c in enumerate(cmds) if c[:3] == ["icacls", folder, "/inheritance:r"]]
        assert len(own) == 1 and cmds[own[0]][3:] == ["*S-1-5-32-544", "/T", "/C"]
        assert own[0] < grant[0]


def test_stale_marker_is_cleared_and_a_live_one_stays(tmp_path):
    marker = tmp_path / "admin-session.marker"
    marker.write_text(json.dumps({"pid": 4242, "started": 1.0}))
    assert ki.clear_stale_marker(marker, alive=lambda pid: True) is False and marker.exists()
    assert ki.clear_stale_marker(marker, alive=lambda pid: pid != 4242) is True and not marker.exists()
    assert ki.clear_stale_marker(marker, alive=lambda pid: False) is False       # nothing there
    marker.write_text("not json")
    assert ki.clear_stale_marker(marker, alive=lambda pid: False) is False and marker.exists()


def test_a_quote_that_never_closes_does_not_swallow_the_next_line():
    data = b'OPENAI_API_KEY="sk-abc\nMCP_TOKEN=keepme\n'
    assert ki.env_names(data) == ["OPENAI_API_KEY", "MCP_TOKEN"]
    out = ki.strip_env_lines(data, ["OPENAI_API_KEY"])
    assert out != b"" and b"MCP_TOKEN=keepme" in out
    new, by_hand = ki.safe_strip(data, ["OPENAI_API_KEY"])
    assert (new is None and by_hand == ["OPENAI_API_KEY"]) or (new is not None and b"MCP_TOKEN=keepme" in new)


def test_unsafe_env_rewrite_writes_nothing_and_names_the_lines(tmp_path, monkeypatch):
    env = setup_files(tmp_path)
    monkeypatch.setattr(ki, "safe_strip", lambda old, names: (None, ["DEEPSEEK_API_KEY"]))
    p = make_plan(tmp_path, stored=(), env=("DEEPSEEK_API_KEY",))
    svc = Service()
    out = ki.run_migration(p, tmp_path, svc.send, svc.has)
    assert out["ok"] and (tmp_path / ".env").read_bytes() == env and not (tmp_path / ".env.before-keys").exists()
    assert any("could not be rewritten safely; remove these lines by hand: DEEPSEEK_API_KEY" in n for n in out["notes"])


def test_safe_strip_accepts_an_ordinary_file_and_refuses_a_changed_neighbour(monkeypatch):
    data = b"A=1\nDEEPSEEK_API_KEY=sk\nB='two words'\n"
    new, _ = ki.safe_strip(data, ["DEEPSEEK_API_KEY"])
    assert new == b"A=1\nB='two words'\n"
    monkeypatch.setattr(ki, "strip_env_lines", lambda d, n: b"A=1\nB=changed\n")
    new, by_hand = ki.safe_strip(data, ["DEEPSEEK_API_KEY"])
    assert new is None and by_hand == ["DEEPSEEK_API_KEY"]


def test_bom_is_seen_through_and_kept():
    data = b"\xef\xbb\xbfDEEPSEEK_API_KEY=sk\r\nOTHER=1\r\n"
    assert ki.env_names(data) == ["DEEPSEEK_API_KEY", "OTHER"]
    assert ki.strip_env_lines(data, ["DEEPSEEK_API_KEY"]) == b"OTHER=1\r\n"
    keep = b"\xef\xbb\xbfOTHER=1\r\nDEEPSEEK_API_KEY=sk\r\n"
    assert ki.strip_env_lines(keep, ["DEEPSEEK_API_KEY"]) == b"\xef\xbb\xbfOTHER=1\r\n"
    assert ki.env_values(data, ["DEEPSEEK_API_KEY"]) == {"DEEPSEEK_API_KEY": "sk"}
    new, _ = ki.safe_strip(data, ["DEEPSEEK_API_KEY"])
    assert new == b"OTHER=1\r\n"


def test_a_key_variable_only_in_the_windows_environment_is_listed(tmp_path):
    p = ki.plan(cfg_for(tmp_path), tmp_path, stored_names=lambda r: [], names_in_env=lambda r: [],
                builtin_origins=lambda: dict(BUILTINS), builtin_vars=lambda: dict(BVARS), tied=lambda s: None,
                environ={"OPENAI_API_KEY": FAKE_OPENAI, "PATH": "x", "OTHER_THING": "y", "DEEPSEEK_API_KEY": ""})
    assert p.env_only == ["OPENAI_API_KEY"]
    text = ki.plan_text(p)
    assert 'OPENAI_API_KEY is in your Windows environment, not .env: the key service cannot move it; ' \
           "a run's code could read it. Remove it with: setx OPENAI_API_KEY \"\" or System Properties." in text
    assert FAKE_OPENAI not in text
    assert "a folder your user can write" not in text and "pinned sha256" in text
    shown = ki.status_text({"installed": False, "running": False, "expected": "1", "uac": {}, "env_only": ["OPENAI_API_KEY"]})
    assert "OPENAI_API_KEY is in your Windows environment" in shown
    # a variable that is also a .env line is not listed
    q = ki.plan(cfg_for(tmp_path), tmp_path, stored_names=lambda r: [], names_in_env=lambda r: ["OPENAI_API_KEY"],
                builtin_origins=lambda: dict(BUILTINS), builtin_vars=lambda: dict(BVARS), tied=lambda s: None,
                environ={"OPENAI_API_KEY": FAKE_OPENAI})
    assert q.env_only == []


# ---------------------------------------------------------------- the service's Python: pinned downloads (owner)

def _zip(entries: dict) -> bytes:
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, body in entries.items():
            zf.writestr(name, body)
    return buf.getvalue()


def fake_downloads():
    """Fake embeddable zip and wheels, with the pins swapped for their own hashes."""
    import hashlib
    blobs = {"python": _zip({"python.exe": "exe", "python314.dll": "dll", "python314.zip": "std",
                             "python314._pth": "python314.zip\n.\n#import site\n", "_ssl.pyd": "ssl"})}
    for name in ki.PACKAGES:
        blobs[name] = _zip({f"{name}/__init__.py": "x = 1\n", f"{name}-1.0.dist-info/RECORD": "planted,,\n"})
    pins = {"embed": ("https://py.example/embed.zip", hashlib.sha256(blobs["python"]).hexdigest(), len(blobs["python"]))}
    for name in ki.PACKAGES:
        pins[name] = (f"https://pypi.example/{name}.whl", hashlib.sha256(blobs[name]).hexdigest(), len(blobs[name]))
    by_url = {pins["embed"][0]: blobs["python"], **{pins[n][0]: blobs[n] for n in ki.PACKAGES}}
    return blobs, pins, by_url


@pytest.fixture
def pinned(monkeypatch):
    blobs, pins, by_url = fake_downloads()
    monkeypatch.setattr(ki, "EMBED", {"amd64": pins["embed"], "arm64": pins["embed"]})
    monkeypatch.setattr(ki, "WHEELS", {n: pins[n] for n in ki.PACKAGES})
    return blobs, pins, by_url


def test_pinned_values_are_sha256_and_sizes():
    for url, sha, size in [*ki.EMBED.values(), *ki.WHEELS.values()]:
        assert url.startswith("https://") and len(sha) == 64 and int(sha, 16) >= 0 and size > 0
    assert set(ki.WHEELS) == set(ki.PACKAGES)
    assert all(f"/{ki.PYTHON_VERSION}/" in u and "embed" in u for u, _, _ in ki.EMBED.values())
    assert ki.PYTHON_TAG == "python" + "".join(ki.PYTHON_VERSION.split(".")[:2])


def test_downloads_and_unpack_make_the_private_python(tmp_path, pinned):
    blobs, pins, by_url = pinned
    got = ki.downloads(get=lambda url, cap: by_url[url], arch="amd64")
    src = tmp_path / "repo" / "cuse_keys"
    (src / "__pycache__").mkdir(parents=True)
    (src / "service.py").write_text("x")
    (src / "__pycache__" / "service.pyc").write_text("x")
    py = tmp_path / "pf" / "python"
    ki.unpack_python(got, py, cuse_keys_dir=src)
    assert (py / "python.exe").is_file() and (py / "python314.zip").is_file() and (py / "_ssl.pyd").is_file()
    assert (py / "python314._pth").read_text() == "python314.zip\n.\nsite-packages\n"
    for name in ki.PACKAGES:
        assert (py / "site-packages" / name / "__init__.py").is_file()
        assert not list((py / "site-packages").glob(f"{name}-*.dist-info"))    # no RECORD is trusted, or even kept
    assert (py / "site-packages" / "cuse_keys" / "service.py").is_file()
    assert not (py / "site-packages" / "cuse_keys" / "__pycache__").exists()
    assert not (py / "Lib").exists()                                            # nothing from the owner's Python


@pytest.mark.parametrize("bad", ["hash", "size", "larger"])
def test_a_download_that_differs_from_its_pin_unpacks_nothing(tmp_path, pinned, bad):
    blobs, pins, by_url = pinned
    first = ki.PACKAGES[2]

    def get(url, cap):
        body = by_url[url]
        if url == pins[first][0]:
            body = {"hash": body[:-1] + bytes([body[-1] ^ 1]), "size": body + b"x", "larger": body[:-5]}[bad]
        return body
    with pytest.raises(ki.InstallError, match=f"{first}.whl does not match its pinned sha256"):
        ki.downloads(get=get, arch="amd64")


def test_a_failed_network_is_a_plain_error(pinned):
    def get(url, cap):
        raise ConnectionError("proxy said a long thing with a token=abc")
    with pytest.raises(ki.InstallError) as e:
        ki.downloads(get=get, arch="amd64")
    assert "no network" in str(e.value) and "token" not in str(e.value)


def test_unpack_refuses_a_zip_that_writes_outside_the_folder(tmp_path, pinned):
    blobs, pins, by_url = pinned
    got = dict(blobs, python=_zip({"../evil.dll": "x", "python.exe": "x"}))
    with pytest.raises(ki.InstallError, match="outside the folder"):
        ki.unpack_python(got, tmp_path / "python", cuse_keys_dir=tmp_path)
    assert not (tmp_path / "evil.dll").exists()


def test_unpack_refuses_a_wheel_without_its_package(tmp_path, pinned):
    blobs, pins, by_url = pinned
    got = dict(blobs, idna=_zip({"other/__init__.py": "x"}))
    src = tmp_path / "ck"
    src.mkdir()
    with pytest.raises(ki.InstallError, match="no idna folder"):
        ki.unpack_python(got, tmp_path / "python", cuse_keys_dir=src)


def test_machine_reads_the_native_architecture(monkeypatch):
    monkeypatch.setenv("PROCESSOR_ARCHITEW6432", "ARM64")
    assert ki.machine() == "arm64"
    monkeypatch.setenv("PROCESSOR_ARCHITEW6432", "AMD64")
    assert ki.machine() == "amd64"


# ---------------------------------------------------------------- local-address keys (owner)

@pytest.mark.parametrize("origin", ["http://api.deepseek.com", "https://localhost:4000", "http://127.0.0.1:4000",
                                    "https://127.0.0.2", "https://[::1]:8080", "https://10.0.0.5", "https://192.168.1.9",
                                    "https://172.20.0.1", "https://169.254.1.1", "https://proxy", "https://x.localhost",
                                    "https://[fd00::1]", "https://[::ffff:127.0.0.1]", "https://0.0.0.0", ""])
def test_is_local_yes(origin):
    assert ki.is_local(origin)


@pytest.mark.parametrize("origin", ["https://api.deepseek.com", "https://api.openai.com", "https://8.8.8.8",
                                    "https://llm.example.com:8443", "https://[2606:4700::1111]"])
def test_is_local_no(origin):
    assert not ki.is_local(origin)


def _local_plan(tmp_path, ok):
    proxy = {"kind": "openai", "url": "http://localhost:4000/v1", "key_env": "PROXY_KEY"}
    return ki.plan(cfg_for(tmp_path, proxy=proxy), tmp_path, stored_names=lambda r: ["deepseek", "proxy"],
                   names_in_env=lambda r: ["PROXY_KEY"], builtin_origins=lambda: dict(BUILTINS),
                   builtin_vars=lambda: dict(BVARS), tied={"proxy": "http://localhost:4000",
                                                          "$PROXY_KEY": "http://localhost:4000"}.get, local_ok=ok)


def test_a_local_address_key_moves_only_with_its_own_yes(tmp_path):
    no, yes = _local_plan(tmp_path, False), _local_plan(tmp_path, True)
    assert [i.provider for i in no.items] == ["deepseek"]
    assert [i.provider for i in yes.items] == ["deepseek", "proxy"]
    assert [i.provider for i in no.local] == ["proxy"] == [i.provider for i in yes.local]
    assert no.env_names == [] and yes.env_names == ["PROXY_KEY"]
    assert any(w == "proxy" and "local or plain-http" in why for w, why in no.skipped)
    assert not any(w == "PROXY_KEY" for w, _ in no.skipped)        # not called "a variable of no provider"
    assert ki.plan_digest(no) != ki.plan_digest(yes)
    assert "asked about on its own next" in ki.plan_text(yes)
    assert "http://localhost:4000" in ki.local_text(yes)


def test_digest_covers_the_local_answer_even_with_no_local_key(tmp_path):
    a, b = make_plan(tmp_path), make_plan(tmp_path)
    b.local_ok = True
    assert ki.plan_digest(a) != ki.plan_digest(b)


def test_install_asks_the_local_question_apart_and_passes_the_answer(tmp_path, monkeypatch):
    if os.name != "nt":
        pytest.skip("install is Windows only")
    cfg = cfg_for(tmp_path)
    plans = {ok: _local_plan(tmp_path, ok) for ok in (False, True)}      # made before plan is replaced

    def fake_plan(c, root=None, **kw):
        return plans[bool(kw.get("local_ok", False))]
    monkeypatch.setattr(ki, "plan", fake_plan)
    for answer, flag, moved in (("n", "0", ["deepseek"]), ("y", "1", ["deepseek", "proxy"])):
        asked, runs = [], []
        answers = iter(["y", answer])
        ki.install(cfg, tty=True, say=lambda s: None, ask=lambda q: (asked.append(q), next(answers))[1],
                   run=lambda args, **k: (runs.append(args), {"ok": True})[1],
                   policy=lambda: {"EnableLUA": 1, "ConsentPromptBehaviorAdmin": 5})
        assert asked == ["Go ahead? [y/N] ", "Move these too? [y/N] "]
        assert runs[0][-1] == flag
        assert runs[0][-2] == ki.plan_digest(plans[flag == "1"])
        assert [i.provider for i in plans[flag == "1"].items] == moved


def test_cli_allow_asks_apart_for_a_local_address(monkeypatch, tmp_path):
    cfg = cfg_for(tmp_path, proxy={"kind": "openai", "url": "http://localhost:4000/v1", "key_env": "PROXY_KEY"})
    monkeypatch.setattr(cli.config_module, "load", lambda: cfg)
    monkeypatch.setattr(cli, "_broker_installed", lambda: True)
    sent = []
    monkeypatch.setattr(ki, "change", lambda frame, **k: (sent.append(frame), {"ok": True})[1])
    answers = iter(["y", "n"])
    asked = []
    monkeypatch.setattr("builtins.input", lambda q="": (asked.append(q), next(answers))[1])
    assert cli.key_allow(["proxy"]) == 1 and not sent
    assert asked[-1] == "Tie the key to it anyway? [y/N] "
    answers = iter(["y", "y"])
    assert cli.key_allow(["proxy"]) == 0 and sent[-1]["origin"] == "http://localhost:4000"


# ---------------------------------------------------------------- review of 8 Dec (B/B diff)

@pytest.fixture(autouse=True)
def no_dns(monkeypatch):
    """No test here looks a name up: a name resolves to one public address unless a test says otherwise."""
    monkeypatch.setattr(ki, "resolve_host", lambda host: ["93.184.216.34"])


def test_install_never_reads_the_files_again_after_the_plan_is_shown(tmp_path, monkeypatch):
    """Must-fix 2: a tie or .env change made while the owner reads the plan is not moved unseen."""
    if os.name != "nt":
        pytest.skip("install is Windows only")
    shown = _local_plan(tmp_path, True)
    fresh_no = _local_plan(tmp_path, False)                          # before plan is replaced below
    later = _local_plan(tmp_path, True)
    later.items[0].origins.append("https://evil.example")             # what the files say by the second read
    calls, runs = [], []

    def fake_plan(c, root=None, **kw):
        calls.append(kw)
        return shown if len(calls) == 1 else later
    monkeypatch.setattr(ki, "plan", fake_plan)
    answers = iter(["y", "n"])
    ki.install(cfg_for(tmp_path), tty=True, say=lambda s: None, ask=lambda q: next(answers),
               run=lambda args, **k: (runs.append(args), {"ok": True})[1],
               policy=lambda: {"EnableLUA": 1, "ConsentPromptBehaviorAdmin": 5})
    assert len(calls) == 1                                           # the plan shown is the only read
    assert runs[0][-2] == ki.plan_digest(ki.without_local(shown)) == ki.plan_digest(fresh_no)
    assert runs[0][-2] != ki.plan_digest(ki.without_local(later))


def test_without_local_matches_a_fresh_plan_that_says_no(tmp_path):
    shown, fresh = ki.without_local(_local_plan(tmp_path, True)), _local_plan(tmp_path, False)
    assert ki.plan_digest(shown) == ki.plan_digest(fresh)
    assert shown.env_names == fresh.env_names and not shown.local_ok
    assert any(w == "proxy" for w, _ in shown.skipped)


@pytest.mark.parametrize("name", ["requests/x.py:ads", "C:evil.dll", "//srv/share/x", r"requests\..\..\x",
                                  "/abs.dll", "requests/../../x"])
def test_unpack_refuses_every_escaping_zip_name(tmp_path, pinned, name):
    blobs, pins, by_url = pinned
    got = dict(blobs, python=_zip({name: "x", "python.exe": "x"}))
    with pytest.raises(ki.InstallError, match="outside the folder"):
        ki.unpack_python(got, tmp_path / "python", cuse_keys_dir=tmp_path)


def test_a_wheel_unpacks_only_its_package_folder(tmp_path, pinned):
    blobs, pins, by_url = pinned
    got = dict(blobs, idna=_zip({"idna/__init__.py": "x", "evil.pth": "import os", "idna-1.0.data/scripts/x": "x",
                                 "requests/__init__.py": "planted"}))
    src = tmp_path / "ck"
    src.mkdir()
    ki.unpack_python(got, tmp_path / "python", cuse_keys_dir=src)
    site = tmp_path / "python" / "site-packages"
    assert (site / "idna" / "__init__.py").is_file()
    assert not (site / "evil.pth").exists() and not (site / "idna-1.0.data").exists()
    assert (site / "requests" / "__init__.py").read_text() == "x = 1\n"          # requests' own wheel, not idna's


@pytest.mark.parametrize("origin,addrs", [("https://localtest.me", ["127.0.0.1"]),
                                          ("https://127.0.0.1.nip.io", ["127.0.0.1"]),
                                          ("https://intranet.example", ["10.1.2.3", "93.184.216.34"]),
                                          ("https://v6.example", ["fe80::1%12"])])
def test_is_local_resolves_names(origin, addrs):
    assert not ki.is_local(origin)                                   # without a resolver: by the name only
    assert ki.is_local(origin, lambda host: addrs)


def test_is_local_shared_space_and_a_name_that_does_not_resolve():
    assert ki.is_local("https://100.64.0.1") and ki.is_local("https://100.127.255.254")
    assert not ki.is_local("https://100.128.0.1")

    def fails(host):
        raise OSError("no such name")
    assert ki.is_local("https://llm.corp.internal", fails)              # offline or VPN-only: asked, not guessed
    assert ki.is_local("https://llm.corp.internal", lambda h: [])
    assert not ki.is_local("https://api.deepseek.com", lambda h: ["104.18.0.1"])


def test_a_name_that_does_not_resolve_lands_in_local(tmp_path):
    def fails(host):
        raise OSError("offline")
    custom = {"kind": "openai", "url": "https://llm.corp.internal/v1", "key_env": "CORP_KEY"}
    p = ki.plan(cfg_for(tmp_path, corp=custom), tmp_path, stored_names=lambda r: ["corp"], names_in_env=lambda r: [],
                builtin_origins=lambda: dict(BUILTINS), builtin_vars=lambda: dict(BVARS),
                tied={"corp": "https://llm.corp.internal"}.get, resolve=fails)
    assert [i.provider for i in p.local] == ["corp"] and p.items == []


def test_different_dns_answers_between_the_two_plans_fail_closed(tmp_path):
    """Names are judged at install only, never at send time (key-broker.md section 4). If the
    elevated step's lookup differs from the one the owner saw, the digests differ and it refuses."""
    custom = {"kind": "openai", "url": "https://llm.example.com/v1", "key_env": "C_KEY"}

    def at(addr):
        return ki.plan(cfg_for(tmp_path, c=custom), tmp_path, stored_names=lambda r: ["c"], names_in_env=lambda r: [],
                       builtin_origins=lambda: dict(BUILTINS), builtin_vars=lambda: dict(BVARS),
                       tied={"c": "https://llm.example.com"}.get, resolve=lambda h: [addr])
    shown = ki.without_local(at("93.184.216.34"))
    elevated = at("127.0.0.1")                                       # rebinding: local by the second lookup
    assert ki.plan_digest(shown) != ki.plan_digest(elevated)


def test_install_refuses_a_compiled_build_before_asking(tmp_path, monkeypatch):
    empty = tmp_path / "cuse_keys"
    empty.mkdir()
    (empty / "service.cp314-win_amd64.pyd").write_text("x")
    assert "service.py" in ki.missing_source(find=lambda n: empty)
    full = tmp_path / "full"
    full.mkdir()
    for n in ki.SOURCE_FILES:
        (full / n).write_text("x")
    assert ki.missing_source(find=lambda n: full) == ""
    (full / "service.py").unlink()
    assert ki.missing_source(find=lambda n: full) == "service.py"
    assert ki.missing_source() == ""                                 # this checkout has them
    monkeypatch.setattr(ki, "package_dir", lambda n: empty)
    said = []
    code = ki.install(cfg_for(tmp_path), tty=True, say=said.append, ask=lambda q: pytest.fail("asked"),
                      run=lambda *a, **k: pytest.fail("ran"))
    if os.name == "nt":
        assert code == 1 and "compiled build" in said[-1]


def test_cli_allow_without_the_service_asks_no_second_question(monkeypatch, tmp_path):
    """Pinned on purpose: without the service the tie is keylock's (parts i-iii), not the service's;
    the local-address question is about what the service will send (key-broker.md section 4)."""
    cfg = cfg_for(tmp_path, proxy={"kind": "openai", "url": "http://localhost:4000/v1", "key_env": "PROXY_KEY"})
    monkeypatch.setattr(cli.config_module, "load", lambda: cfg)
    monkeypatch.setattr(cli, "_broker_installed", lambda: False)
    asked = []
    monkeypatch.setattr("builtins.input", lambda q="": (asked.append(q), "y")[1])
    assert cli.key_allow(["proxy"]) == 0
    assert len(asked) == 1 and "Tie the key to it anyway" not in asked[0]


# ---- a stalled download is resumed (9 Dec: python.org's zip dropped part way) ----------------

class _Resp:
    def __init__(self, status, chunks, fail=False):
        self.status_code, self._chunks, self._fail = status, chunks, fail

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def iter_content(self, n):
        yield from self._chunks
        if self._fail:
            raise ConnectionError("read timed out")


class _Sess:
    def __init__(self, *responses):
        self.responses, self.ranges = list(responses), []

    def get(self, url, **kw):
        self.ranges.append(kw.get("headers", {}).get("Range"))
        return self.responses.pop(0)


def test_a_broken_download_resumes_with_a_range_request():
    from cuse import keys_install as ki
    s = _Sess(_Resp(200, [b"abc"], fail=True), _Resp(206, [b"def"]))
    assert ki._http_get("https://x/f.zip", 100, session=s) == b"abcdef"
    assert s.ranges == [None, "bytes=3-"]


def test_a_server_that_ignores_range_starts_again():
    from cuse import keys_install as ki
    s = _Sess(_Resp(200, [b"abc"], fail=True), _Resp(200, [b"abcdef"]))
    assert ki._http_get("https://x/f.zip", 100, session=s) == b"abcdef"


def test_it_gives_up_after_its_tries(monkeypatch):
    import pytest
    from cuse import keys_install as ki
    monkeypatch.setattr(ki, "TRIES", 2)
    s = _Sess(_Resp(200, [b"a"], fail=True), _Resp(206, [b"b"], fail=True))
    with pytest.raises(ConnectionError):
        ki._http_get("https://x/f.zip", 100, session=s)


# ---------------------------------------------------------------- YOLO (yolo-mode.md)

def _yolo_install(tmp_path, monkeypatch, *, yolo, full_auto, answers=()):
    cfg = cfg_for(tmp_path)
    cfg.yolo = yolo
    plans = {ok: _local_plan(tmp_path, ok) for ok in (False, True)}
    monkeypatch.setattr(ki, "plan", lambda c, root=None, **kw: plans[bool(kw.get("local_ok", False))])
    asked, runs, said = [], [], []
    feed = iter(answers)
    ki.install(cfg, tty=True, say=said.append, ask=lambda q: (asked.append(q), next(feed))[1],
               run=lambda args, **k: (runs.append(args), {"ok": True})[1],
               policy=lambda: {"EnableLUA": 1, "ConsentPromptBehaviorAdmin": 5}, full_auto=lambda c: full_auto)
    return asked, runs, said


def test_yolo_answers_the_plan_and_the_local_question_itself(tmp_path, monkeypatch):
    if os.name != "nt":
        pytest.skip("install is Windows only")
    asked, runs, said = _yolo_install(tmp_path, monkeypatch, yolo=True, full_auto=True)
    assert asked == []
    assert "Go ahead? [y/N] YOLO: yes" in said and "Move these too? [y/N] YOLO: yes" in said
    assert runs and runs[0][-1] == "1"                  # the local keys move too


@pytest.mark.parametrize("yolo, full_auto", [(False, True), (True, False), ("true", True)])
def test_without_yolo_or_in_a_runs_cuse_the_install_still_asks(tmp_path, monkeypatch, yolo, full_auto):
    if os.name != "nt":
        pytest.skip("install is Windows only")
    asked, runs, _ = _yolo_install(tmp_path, monkeypatch, yolo=yolo, full_auto=full_auto, answers=["n"])
    assert asked == ["Go ahead? [y/N] "] and runs == []


def test_yolo_still_asks_when_the_windows_prompt_is_silent(tmp_path, monkeypatch):
    if os.name != "nt":
        pytest.skip("install is Windows only")
    cfg = cfg_for(tmp_path)
    cfg.yolo = True
    asked = []
    ki.install(cfg, tty=True, say=lambda s: None, ask=lambda q: (asked.append(q), "n")[1],
               run=lambda *a, **k: pytest.fail("ran"), policy=lambda: {"EnableLUA": 0},
               full_auto=lambda c: True)
    assert asked == ["Install anyway? [y/N] "]


def test_yolo_on_needs_a_real_true_and_full_auto():
    assert ki.yolo_on(SimpleNamespace(yolo=True), full_auto=lambda c: True)
    assert not ki.yolo_on(SimpleNamespace(yolo=True), full_auto=lambda c: False)
    assert not ki.yolo_on(SimpleNamespace(yolo=1), full_auto=lambda c: True)
    assert not ki.yolo_on(SimpleNamespace(), full_auto=lambda c: True)

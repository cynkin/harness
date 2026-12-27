"""/share (docs/designs/share.md): cleaning, the yes, the gh command. No network, no upload."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from cuse import share


def test_keys_of_each_shape_and_known_values_go():
    text = ("a sk-abcdefghijklmnopqrstuv b ghp_" + "A" * 36 + " c github_pat_" + "x" * 30 +
            " d AKIAABCDEFGHIJKLMNOP e xoxb-1234567890-abc f AIza" + "Q" * 35 +
            " g Authorization: Bearer abcdefghijklmnop1234 h my-own-secret-value-9 "
            "-----BEGIN RSA PRIVATE KEY-----\nMIIE\n-----END RSA PRIVATE KEY-----")
    out, counts = share.clean(text, keys=["my-own-secret-value-9"], home="C:\\nobody-home", user="zz")
    for gone in ("sk-abc", "ghp_", "github_pat_", "AKIA", "xoxb-", "AIza", "abcdefghijklmnop1234",
                 "my-own-secret-value-9", "MIIE"):
        assert gone not in out, gone
    assert counts["keys"] == 9 and out.count(share.KEY_GONE) == 9


def test_personal_paths_in_every_spelling():
    home = "C:\\Users\\Ada"
    text = ('C:\\Users\\Ada\\work\\a.txt | C:/Users/Ada/work | {"p": "C:\\\\Users\\\\Ada\\\\x"} | '
            "c:\\users\\ada\\y | D:\\Users\\Bob\\z | /home/carol/q | /Users/dan/r | Ada wrote | Adam stays")
    out, counts = share.clean(text, keys=[], home=home, user="Ada")
    assert "Ada" not in out.replace("Adam", "") and "Bob" not in out and "carol" not in out and "dan/" not in out
    assert "~\\work\\a.txt" in out and "~/work" in out and "Adam stays" in out and "<user> wrote" in out
    assert counts["paths"] >= 8


def test_the_environments_key_values(monkeypatch):
    monkeypatch.setenv("SOME_API_KEY", "value-of-the-key-123")
    monkeypatch.setenv("HARMLESS", "value-of-the-key-456")
    out, _ = share.clean("x value-of-the-key-123 y value-of-the-key-456", home="C:\\none", user="zz")
    assert "123" not in out and "value-of-the-key-456" in out


def test_the_gist_is_secret():
    cmd = share.gist_command(Path("p.html"), "s1")
    assert cmd[:3] == ["gh", "gist", "create"] and "--public" not in cmd and "cuse session s1" in cmd


def test_no_gh_says_so(monkeypatch, tmp_path):
    monkeypatch.setattr(share, "gh_exe", lambda: None)
    ok, why = share.upload(tmp_path / "p.html", "s1")
    assert not ok and "gh" in why


def _session(tmp_path):
    from cuse.session import Session
    s = Session.new("share me", root=tmp_path / "sessions", workdir=tmp_path)
    s.append("assistant", text=f"I read {Path.home() / 'notes.txt'} with sk-abcdefghijklmnopqrstuvwx")
    return s


def test_nothing_uploads_without_the_yes(monkeypatch, tmp_path):
    from cuse import cli
    calls = []
    monkeypatch.setattr(share, "upload", lambda p, sid: calls.append(p) or (True, "https://gist/x"))
    s = _session(tmp_path)
    cfg = SimpleNamespace(providers={}, limits={})
    monkeypatch.setattr("sys.stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr("builtins.input", lambda q: "n")
    assert cli._share(s, cfg, False) == 0 and not calls
    monkeypatch.setattr("builtins.input", lambda q: "y")
    assert cli._share(s, cfg, False) == 0 and len(calls) == 1
    page = Path(calls[0]).read_text(encoding="utf-8")
    assert "sk-abcdefghij" not in page and str(Path.home()) not in page
    monkeypatch.setattr("sys.stdin", SimpleNamespace(isatty=lambda: False))
    assert cli._share(s, cfg, False) == 1 and len(calls) == 1          # no terminal: no upload


def test_the_terminal_view_needs_share_yes(monkeypatch, tmp_path):
    from cuse.tui import commands
    calls, said = [], []
    monkeypatch.setattr(share, "upload", lambda p, sid: calls.append(p) or (True, "https://gist/x"))
    s = _session(tmp_path)
    conv = SimpleNamespace(cfg=SimpleNamespace(providers={}, limits={}), root=tmp_path / "sessions", session=s,
                           say=lambda *a, **k: said.append(str(a[0])))
    commands.c_share(conv, "yes")
    assert not calls                                                   # nothing shown yet, nothing goes
    commands.c_share(conv, "")
    assert not calls and "/share yes" in said[-1]
    commands.c_share(conv, "yes")
    assert len(calls) == 1
    commands.c_share(conv, "yes")
    assert len(calls) == 1                                             # one yes, one upload


# --- owner, 8 Dec (share.md)

@pytest.mark.parametrize("mode", ["plan", "ask", "edits"])
def test_every_other_mode_still_asks(monkeypatch, tmp_path, mode):
    from cuse import cli
    calls = []
    monkeypatch.setattr(share, "upload", lambda p, sid: calls.append(p) or (True, "https://gist/x"))
    monkeypatch.setattr("sys.stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr("builtins.input", lambda q: "n")
    cfg = SimpleNamespace(providers={}, limits={}, mode=mode)
    assert cli._share(_session(tmp_path), cfg, False) == 0 and not calls


def test_full_auto_gives_the_y_itself(monkeypatch, tmp_path):
    from cuse import cli
    calls = []
    monkeypatch.setattr(share, "upload", lambda p, sid: calls.append(p) or (True, "https://gist/x"))
    monkeypatch.setattr("sys.stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr("builtins.input", lambda q: pytest.fail("full auto asked"))
    cfg = SimpleNamespace(providers={}, limits={}, mode="goal")
    assert cli._share(_session(tmp_path), cfg, False) == 0 and len(calls) == 1


def test_full_auto_still_needs_a_real_terminal(monkeypatch, tmp_path):
    """A run's shell has no terminal: even in full auto, `cuse share` from a run uploads nothing."""
    from cuse import cli
    calls = []
    monkeypatch.setattr(share, "upload", lambda p, sid: calls.append(p) or (True, "https://gist/x"))
    monkeypatch.setattr("sys.stdin", SimpleNamespace(isatty=lambda: False))
    cfg = SimpleNamespace(providers={}, limits={}, mode="goal")
    assert cli._share(_session(tmp_path), cfg, False) == 1 and not calls


def test_a_cuse_a_run_started_is_never_full_auto(monkeypatch, tmp_path):
    """Full auto is read from what the owner set; a nested cuse (its CUSE_CONFIG may be the run's)
    never counts, even with a terminal."""
    from cuse import cli, runjob
    calls = []
    monkeypatch.setattr(share, "upload", lambda p, sid: calls.append(p) or (True, "https://gist/x"))
    monkeypatch.setattr(runjob, "started_in_run_job", lambda: True)
    monkeypatch.setattr("sys.stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr("builtins.input", lambda q: "n")
    cfg = SimpleNamespace(providers={}, limits={}, mode="goal")
    assert not share.full_auto(cfg)
    assert cli._share(_session(tmp_path), cfg, False) == 0 and not calls


def test_the_terminal_view_in_full_auto_uploads_at_once(monkeypatch, tmp_path):
    from cuse.tui import commands
    calls, said = [], []
    monkeypatch.setattr(share, "upload", lambda p, sid: calls.append(p) or (True, "https://gist/x"))
    s = _session(tmp_path)
    conv = SimpleNamespace(cfg=SimpleNamespace(providers={}, limits={}, mode="goal"), root=tmp_path / "sessions",
                           session=s, say=lambda *a, **k: said.append(str(a[0])))
    commands.c_share(conv, "")
    assert len(calls) == 1 and "Full auto" in " ".join(said)
    conv.cfg.mode = "edits"
    commands.c_share(conv, "")
    assert len(calls) == 1 and "/share yes" in said[-1]                # other modes: the yes again

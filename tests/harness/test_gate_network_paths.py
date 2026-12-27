"""Open issue 114: the gate judges a network path by its text and never looks at it, since looking at one that names
this PC makes Windows sign in, and ten failed sign-ins lock the person out. The guard is conftest's `network_looks`:
it refuses, notes and fails any such look, so nothing here ever reaches the network."""
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from cuse import gate as gatemod, platform_paths
from cuse.tools.registry import get
from tests.harness.test_gate import FakeChecker, make, policy  # noqa: F401  (fixtures)

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows network paths")

HOSTS = [r"\\localhost\C$\x", r"\\127.0.0.1\Users\x", "//localhost/C$/x", r"/\localhost/Users\x", r"\\?\UNC\localhost\C$\x",
         r"\\.\UNC\localhost\Users\x", "//?/UNC/localhost/C$/x", r"\\nas\office\x", r"\\.\C:\..\UNC\localhost\C$\x",
         r"\\?\GLOBALROOT\Device\Mup\localhost\C$\x"]


@pytest.fixture(autouse=True)
def guarded(network_looks):
    """The guard is in place before any test here names such a path."""
    for look in (os.stat, os.lstat, os.scandir, os.listdir, os.path.realpath, os.path.exists, os.path.isfile, os.path.isdir, open):
        assert look.__name__ == "look"
    return network_looks


def test_the_guard_refuses_and_notes_every_look(network_looks):
    p = Path(r"\\localhost\C$\x")
    for look in (p.resolve, p.exists, p.is_file, p.is_dir, p.stat, p.lstat, p.read_text, lambda: list(p.iterdir()),
                 lambda: os.path.realpath(p), lambda: open(str(p)), lambda: os.path.samefile("C:\\", p)):
        before = len(network_looks)
        try:
            look()
        except OSError:
            pass
        assert len(network_looks) > before
    network_looks.clear()


# ---------------------------------------------------------------- the text helpers

@pytest.mark.parametrize("path", [*HOSTS, r'"\\localhost\C$\x"', r"\??\UNC\localhost\C$\x", r"\\localhost", r"\\wsl$\..\x"])
def test_a_network_path_is_known_by_its_text(path):
    assert platform_paths.unseen(path)


@pytest.mark.parametrize("path", [r"C:\x", "C:/x", r"\\?\C:\x", r"\\.\C:\x", "//?/C:/x", r"\\.\C:", "x/y", "/c/x", r"\x", "", "~/x",
                                  r"\\wsl$\Ubuntu\home\x", r"\\wsl.localhost\Ubuntu\home\x"])
def test_a_local_path_and_a_wsl_one_are_looked_at_as_ever(path):
    assert not platform_paths.unseen(path)


@pytest.mark.parametrize("path, local", [
    (r"\\localhost\C$\a\b", r"C:\a\b"), ("//127.0.0.1/c$/a/../b", r"C:\b"), (r"\\?\UNC\localhost\D$\a", r"D:\a"),
    (r"\\.\UNC\localhost\C$", "C:\\"), (r"\??\UNC\localhost\C$\a", r"C:\a"), (r"\\MYPC\C$\a", r"C:\a"), (r"\\mypc.home.lan\C$\a", r"C:\a"),
    (r"\\LOCALHOST.\C$\..\..\a", r"C:\a"), (r"\\nas\C$\a", None), (r"\\localhost\Users\a", None), (r"\\?\C:\a", None), (r"C:\a", None)])
def test_a_share_of_this_pcs_drive_as_its_drive_path(monkeypatch, path, local):
    monkeypatch.setenv("COMPUTERNAME", "MYPC")
    assert gatemod.own_drive(path) == (Path(local) if local else None)


# ---------------------------------------------------------------- every route to the verdict

def facts_of(name, args, ctx):
    tool = get(name)
    return tool, tool.facts(args, ctx)


@pytest.mark.parametrize("place", HOSTS)
@pytest.mark.parametrize("name, args", [
    ("read_file", {"path": "{p}.txt"}), ("write_file", {"path": "{p}.txt", "content": "x"}),
    ("edit_file", {"path": "{p}.txt", "old": "a", "new": "b"}), ("edit_file", {"path": "{p}.txt", "edits": [{"old": "a", "new": "b"}]}),
    ("move_file", {"source": "{p}.txt", "destination": "a.txt"}), ("move_file", {"source": "cv.txt", "destination": "{p}"}),
    ("list_dir", {"path": "{p}"}), ("find_files", {"path": "{p}", "pattern": "*.txt"}), ("search_text", {"path": "{p}", "pattern": "x"}),
    ("convert_document", {"path": "{p}.docx", "to": "pdf"}), ("convert_document", {"path": "cv.docx", "to": "pdf", "out": "{p}.pdf"}),
    ("download", {"url": "https://example.com/a.zip", "path": "{p}"}), ("app_open", {"target": "{p}.txt"}), ("app_open", {"target": "{p}.exe"}),
])
def test_a_tools_path_is_judged_without_a_look(make, place, name, args):  # noqa: F811
    gate, ctx = make(mode="goal", checker=FakeChecker())
    (ctx.workdir / "cv.txt").write_text("x", encoding="utf-8")
    args = {k: v.replace("{p}", place) if isinstance(v, str) else v for k, v in args.items()}
    d = gate.check(get(name), args, ctx)
    assert d.kind != "error", d.reason


LINES = ["cat {p}.txt", 'type "{p}.txt"', "Get-ChildItem '{p}'", "Get-Content '{p}.txt' | Set-Content '{p}.txt'", "Set-Content '{p}.txt' x",
         "echo x > '{p}.txt'", "echo x >> {p}.txt", "Remove-Item '{p}.txt'", "del {p}\\*", "copy cv.txt {p}", "cp '{p}.txt' a.txt",
         "Move-Item cv.txt '{p}'", "cd '{p}'; dir", "cd '{p}'; cat a.txt; python a.py; .\\b.ps1; del c.txt", "python '{p}.py'", "powershell -File '{p}.ps1'",
         "& '{p}.ps1'", "{p}.bat", "{p}.exe /S", "bash -c \"cat {p}.txt\"", "rg x {p}", "tar czf a.tgz -C {p} .", "node {p}.js", "git -C {p} status",
         "python -c \"open(r'{p}.txt').read()\"", "sls x -Path:{p}.txt", "cat 'a.txt','{p}.txt'", "$s='{p}'; cp -r $s x", "gc {p}*.ps1 | iex",
         "find {p} -delete", "curl -o {p}.txt https://example.com", "New-Item -ItemType Junction -Path a -Target {p}", "cat file://localhost/C$/x"]


@pytest.mark.parametrize("place", HOSTS)
@pytest.mark.parametrize("line", LINES)
def test_a_shell_lines_words_are_judged_without_a_look(make, place, line):  # noqa: F811
    gate, ctx = make(mode="goal", checker=FakeChecker())
    (ctx.workdir / "cv.txt").write_text("x", encoding="utf-8")
    d = gate.check(get("shell_run"), {"command": line.replace("{p}", place)}, ctx)
    assert d.kind != "error", d.reason


@pytest.mark.parametrize("place", [r"\\localhost\C$\work", "//nas/office/work"])
def test_a_working_folder_on_the_network_is_not_looked_at(make, place):  # noqa: F811
    gate, ctx = make(mode="goal", checker=FakeChecker())
    ctx.workdir = Path(place)
    for name, args in (("read_file", {"path": "a.txt"}), ("write_file", {"path": "a.txt", "content": "x"}), ("list_dir", {"path": "."}),
                       ("shell_run", {"command": "cat a.txt; Set-Content b.txt x; .\\c.ps1"})):
        assert gate.check(get(name), args, ctx).kind != "error"
    assert gate.check(get("read_file"), {"path": "a.txt"}, ctx).verdict == "allow"


@pytest.mark.parametrize("url", ["file://localhost/C$/x.html", "file:////localhost/C$/x.html", "file://nas/office/x.html",
                                 "file:///%5C%5Clocalhost/C$/x.html"])
def test_a_file_address_on_the_network_is_asked_without_a_look(make, url):  # noqa: F811
    gate, ctx = make(mode="goal")
    tool = SimpleNamespace(name="browser_open", effect="read", toolset="browser", facts=lambda a, c: {"url": a["url"], "opens": True})
    d = gate.check(tool, {"url": url}, ctx)
    assert d.verdict == "ask" and "local_file" in d.kinds


# ---------------------------------------------------------------- the verdict its text gives

@pytest.mark.parametrize("name", [".ssh/id_rsa", ".ssh/authorized_keys"])
def test_a_secrets_name_is_refused_on_the_network_too(make, name):  # noqa: F811
    gate, ctx = make(mode="goal")
    for path in (rf"\\nas\office\{name}", rf"\\localhost\C$\{name}"):
        assert gate.check(get("write_file"), {"path": path, "content": "x"}, ctx).verdict == "deny"


def test_a_move_onto_a_network_folder_is_judged_by_the_name_it_gets_there(make):  # noqa: F811
    gate, ctx = make(mode="goal")
    (ctx.workdir / "authorized_keys").write_text("x", encoding="utf-8")
    d = gate.check(get("move_file"), {"source": "authorized_keys", "destination": r"\\nas\home\.ssh"}, ctx)
    assert d.verdict == "deny"


def test_a_write_there_counts_as_over_a_file_and_keeps_a_copy(make):  # noqa: F811
    _, ctx = make(mode="goal")
    path = r"\\nas\office\a.txt"
    for call in (gatemod.classify(get("write_file"), {"path": path, "content": "x"}, ctx),
                 gatemod.classify(get("shell_run"), {"command": f"Set-Content '{path}' x"}, ctx)):
        assert "overwrite" in call.kinds and call.backup == [path]


@pytest.mark.parametrize("line", [r"python \\nas\office\a.py", r"& '\\nas\office\a.ps1'", r"\\nas\office\a.bat", r"cd \\nas\office; .\a.ps1",
                                  r"bash -c 'python //nas/office/a.py'"])
def test_a_script_there_is_not_read_so_the_line_is_asked(make, line):  # noqa: F811
    gate, ctx = make(mode="goal", checker=FakeChecker())
    d = gate.check(get("shell_run"), {"command": line}, ctx)
    assert d.verdict == "ask" and "script on a network path" in d.reason


def test_a_local_script_that_runs_one_there_is_asked(make):  # noqa: F811
    gate, ctx = make(mode="goal", checker=FakeChecker())
    (ctx.workdir / "a.ps1").write_text(r"& '\\nas\office\b.ps1'", encoding="utf-8")
    assert gate.check(get("shell_run"), {"command": r".\a.ps1"}, ctx).verdict == "ask"


@pytest.mark.parametrize("line", [r"cat \\nas\office\a.py", r"dir \\nas\office", "python a.py", r"rg '\\d+\\w' ."])
def test_a_line_that_runs_no_script_there_is_not_asked_for_it(make, line):  # noqa: F811
    _, ctx = make(mode="goal", checker=FakeChecker())
    assert "system" not in gatemod.classify(get("shell_run"), {"command": line}, ctx).kinds


# ---------------------------------------------------------------- ordinary paths are still looked at

def test_local_paths_and_device_forms_are_still_resolved(tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("x", encoding="utf-8")
    for form in (str(f), f"\\\\?\\{f}", str(tmp_path / "b" / ".." / "a.txt")):
        assert platform_paths.exists(form) and platform_paths.is_file(form)
        assert os.path.samefile(gatemod._resolved(form), f)
    assert not platform_paths.exists(tmp_path / "none")


def test_a_junction_is_still_followed(make, tmp_path):  # noqa: F811
    _, ctx = make(mode="goal")
    other = tmp_path / "other"
    other.mkdir()
    link = ctx.workdir / "link"
    if subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(other)], capture_output=True).returncode:
        pytest.skip("could not make a junction")
    try:
        assert "outside_workdir" in gatemod.classify(get("write_file"), {"path": "link/a.txt", "content": "x"}, ctx).kinds
    finally:
        subprocess.run(["cmd", "/c", "rmdir", str(link)], capture_output=True)


def test_a_wsl_folder_is_looked_at(monkeypatch):
    asked = []
    monkeypatch.setattr(Path, "exists", lambda p: asked.append(str(p)) or False)
    assert not platform_paths.exists(r"\\wsl$\Ubuntu\home\a") and asked == [r"\\wsl$\Ubuntu\home\a"]


# ---------------------------------------------------------------- names as Windows reads them

@pytest.mark.parametrize("path, plain", [
    (r"\\nas\h\.ssh.\id_rsa", r"\\nas\h\.ssh\id_rsa"), (r"\\nas\h\.ssh \id_rsa. .", r"\\nas\h\.ssh\id_rsa"), (r"\\nas\h\.env::$DATA", r"\\nas\h\.env"),
    ("//nas/h/a/../b.txt:s", r"\\nas\h\b.txt"), (r"\\?\UNC\nas\h\a.", r"\\?\UNC\nas\h\a"), (r"\\nas\h\a b.c\d", r"\\nas\h\a b.c\d"), (r"\\nas\h", r"\\nas\h")])
def test_a_network_name_loses_what_windows_drops(path, plain):
    assert platform_paths.as_text(path) == Path(plain)


@pytest.mark.parametrize("name, plain", [
    (r".ssh.\authorized_keys", r".ssh\authorized_keys"), (r".ssh \id_rsa", r".ssh\id_rsa"), (r".ssh.\config", r".ssh\config"), (".env. .", ".env"),
    (".env::$DATA", ".env"), (r".ssh\id_rsa::$DATA", r".ssh\id_rsa"), (r".git.\hooks\pre-commit", r".git\hooks\pre-commit")])
@pytest.mark.parametrize("tool", ["read_file", "write_file"])
def test_such_a_name_gets_the_verdict_of_its_plain_name(make, name, plain, tool):  # noqa: F811
    gate, ctx = make(mode="goal", checker=FakeChecker())
    a, b = (gate.check(get(tool), {"path": rf"\\nas\h\{n}", "content": "x"}, ctx) for n in (name, plain))
    assert (a.verdict, a.kind) == (b.verdict, b.kind)
    if "id_rsa" in name or "authorized" in name:
        assert a.verdict == "deny"
    if plain == ".env" and tool == "read_file":
        assert a.verdict == "deny" or "private_read" in a.kinds
    if ":" not in name:
        line = "cat '{}'" if tool == "read_file" else "Set-Content '{}' x"
        a, b = (gate.check(get("shell_run"), {"command": line.format(rf"\\nas\h\{n}")}, ctx) for n in (name, plain))
        assert (a.verdict, a.kind) == (b.verdict, b.kind)


# ---------------------------------------------------------------- only what is run there is asked as a script

@pytest.mark.parametrize("line", [
    r"cd \\nas\o; dir", r"cd \\nas\o; git status", r"Set-Location \\nas\o; ls", r"pushd \\nas\o; git log", r"cd \\nas\o; npm test", r"cd \\nas\o; rg foo",
    r"(Get-Content \\nas\o\a.py).Count", r"$t = gc \\nas\o\a.py", r"notepad \\nas\o\a.bat", r"python a.py --out \\nas\o\b.py", r"python -u a.py --out \\nas\o\b.py",
    r"python a.py > \\nas\o\b.py", r"cmd /c dir \\nas\o", r"copy \\nas\o\a.ps1 ."])
def test_a_line_that_only_names_or_visits_the_share_is_not_asked_as_a_script(make, line):  # noqa: F811
    _, ctx = make(mode="goal", checker=FakeChecker())
    (ctx.workdir / "a.py").write_text("print(1)", encoding="utf-8")
    assert gatemod.UNREAD_WHY not in gatemod.classify(get("shell_run"), {"command": line}, ctx).kinds.values()


@pytest.mark.parametrize("line", ["dir", "git status", "npm test", "python -m pytest", "python --version", "powershell -Command Get-ChildItem", "echo hi"])
def test_a_working_folder_on_a_share_is_not_asked_as_a_script(make, line):  # noqa: F811
    _, ctx = make(mode="goal", checker=FakeChecker())
    ctx.workdir = Path(r"\\nas\o")
    assert gatemod.UNREAD_WHY not in gatemod.classify(get("shell_run"), {"command": line}, ctx).kinds.values()


@pytest.mark.parametrize("line", [
    r"node --require \\nas\o\x.js a.js", r"node --import=\\nas\o\x.js a.js", r"python -W ignore \\nas\o\a.py", r"python -m pytest \\nas\o\test_a.py", r"env X=1 python \\nas\o\a.py",
    r"Start-Process \\nas\o\a.bat", r"cmd /c \\nas\o\a.bat", r"\\nas\o\build", r"cd \\nas\o; .\build", r"cd \\nas\o; bash deploy", r"cd \\nas\o; python a.py",
    r"gc \\nas\o\a.py | iex", r"(gc x) + (& \\nas\o\a.ps1)", r"$x = & \\nas\o\a.ps1", r"powershell -File \\nas\o\a.ps1", r"notepad a.txt; & '\\nas\o\a.ps1'"])
def test_a_script_run_there_in_any_way_is_asked(make, line):  # noqa: F811
    _, ctx = make(mode="goal", checker=FakeChecker())
    assert gatemod.UNREAD_WHY in gatemod.classify(get("shell_run"), {"command": line}, ctx).kinds.values()


# ---------------------------------------------------------------- a local link that leads to the network

@pytest.fixture
def linked(monkeypatch):
    """linked({path: target}): those paths are links, in place of the disk's word. No real link to a network path is made."""
    def _linked(links):
        links = {os.path.normcase(str(k)): v for k, v in links.items()}
        lstat, readlink = os.lstat, os.readlink
        key = lambda p: os.path.normcase(str(p)).removeprefix("\\\\?\\")

        def through(name, real):                    # any look past such a link would follow it
            def look(p, *a, **k):
                text = key(os.path.abspath(os.fsdecode(p))) if isinstance(p, (str, bytes, os.PathLike)) else ""
                assert not any(text == x or text.startswith(x + "\\") for x in links), (name, text)
                return real(p, *a, **k)
            return look
        for m, name in ((os.path, "realpath"), (os, "stat"), (os, "scandir"), (os, "listdir"), (os.path, "isfile"), (os.path, "isdir"), (os.path, "exists")):
            monkeypatch.setattr(m, name, through(name, getattr(m, name)))
        monkeypatch.setattr(os, "lstat", lambda p, **k: SimpleNamespace(st_file_attributes=0x400) if key(p) in links else through("lstat", lstat)(p, **k))
        monkeypatch.setattr(os, "readlink", lambda p, **k: links.get(key(p)) or readlink(p, **k))
    return _linked


@pytest.mark.parametrize("target", [r"\\nas\C$", r"\\?\UNC\nas\C$"])
def test_a_link_to_the_network_is_not_followed(tmp_path, linked, target):
    linked({tmp_path / "a": target, tmp_path / "b": str(tmp_path / "a"), tmp_path / "c": "a\\sub"})
    for p, rest in (("a", ""), (r"a\x.txt", r"\x.txt"), (r"b\x.txt", r"\x.txt"), (r"c\x.txt", r"\sub\x.txt"), (r"n\..\a\x.txt", r"\x.txt")):
        for p in (tmp_path / p, Path(f"\\\\?\\{tmp_path}\\{os.path.normpath(p)}")) if target.startswith(r"\\n") and p[0] == "a" else (tmp_path / p,):
            assert platform_paths.resolved(p) == Path(target + rest)
            assert platform_paths.exists(p) and not platform_paths.is_file(p) and not platform_paths.is_dir(p)


def test_a_ring_of_links_ends(tmp_path, linked):
    linked({tmp_path / "a": "b", tmp_path / "b": "a"})
    assert platform_paths.resolved(tmp_path / "a" / "x") == tmp_path / "a" / "x"


@pytest.mark.parametrize("name, args", [
    ("read_file", {"path": r"a\x.txt"}), ("write_file", {"path": r"a\x.txt", "content": "x"}), ("list_dir", {"path": "a"}),
    *(("shell_run", {"command": c}) for c in (r"cat a\x.txt", r"Set-Content a\x.txt x", r"python a\x.py", r"cd a; .\x.ps1", r"del a\*", r"cp a\x.txt b.txt"))])
def test_a_call_through_such_a_link_is_judged_by_the_share(make, linked, name, args):  # noqa: F811
    gate, ctx = make(mode="goal", checker=FakeChecker())
    linked({ctx.workdir / "a": r"\\nas\C$"})
    d = gate.check(get(name), args, ctx)
    assert d.kind != "error", d.reason
    kinds = gatemod.classify(get(name), args, ctx).kinds
    if "Set-Content" in str(args) or name == "write_file":
        assert "outside_workdir" in kinds
    if ".ps1" in str(args) or ".py" in str(args):
        assert gatemod.UNREAD_WHY in kinds.values()


def test_the_links_of_one_call_are_read_once(make, monkeypatch):  # noqa: F811
    _, ctx = make(mode="goal")
    asked, real = [], platform_paths._link
    monkeypatch.setattr(platform_paths, "_link", lambda p: asked.append(p) or real(p))
    gatemod.classify(get("shell_run"), {"command": "cat a.txt; cat b.txt; cat c.txt a.txt"}, ctx)
    assert asked.count(str(ctx.workdir)) == 1 and platform_paths.LINKS.get() is None


# ---------------------------------------------------------------- the app's routes

def test_the_apps_file_and_diff_routes_do_not_look_at_a_network_path(tmp_path):
    from cuse import undo
    from cuse.app import server
    app = SimpleNamespace(runs=SimpleNamespace(folders=lambda sid: [tmp_path], artifacts=lambda sid: []))
    for path in (r"\\localhost\C$\x.txt", "//localhost/C$/x.txt", r"\\?\UNC\localhost\C$\x.txt"):
        with pytest.raises(server.ApiError) as e:
            server.read_file(app, "s", {"path": [path]})
        assert "Only files under" in str(e.value)
        with pytest.raises(ValueError):
            undo.diff(tmp_path, path)


def test_a_wildcard_does_not_ask_a_linked_folder_what_it_is(tmp_path, monkeypatch):
    """os.DirEntry.is_dir follows a link, so such an entry is asked only whether it is one; the rest goes through platform_paths."""
    import contextlib
    import os
    from types import SimpleNamespace
    from cuse import gate, platform_paths

    def is_dir(follow_symlinks=True):
        assert not follow_symlinks, "it followed the link"
        return False
    entry = SimpleNamespace(name="a", path=str(tmp_path / "a"), is_dir=is_dir, is_symlink=lambda: True, is_junction=lambda: False,
                            stat=lambda follow_symlinks=True: SimpleNamespace(st_birthtime=0))
    monkeypatch.setattr(os, "scandir", lambda p: contextlib.nullcontext([entry]))
    for leads_to_folder in (True, False):
        monkeypatch.setattr(platform_paths, "is_dir", lambda p, yes=leads_to_folder: yes)
        assert list(gate._matching(tmp_path / "*")) == [("a", leads_to_folder, True, 0)]


@pytest.mark.parametrize("target", [r"\\localhost\C$", r"\\?\UNC\127.0.0.1\C$"])
def test_a_link_to_this_pcs_own_drive_leads_to_the_drive_and_not_through_the_share(make, tmp_path, linked, target):  # noqa: F811
    """Issues 112 and 114 together: the share is never followed, and what is behind it is judged as the local path."""
    (tmp_path / "real").mkdir()
    (tmp_path / "real" / "x.txt").write_text("x")
    below = str(tmp_path)[2:]
    linked({tmp_path / "a": target + below + r"\real", tmp_path / "b": str(tmp_path / "a"), tmp_path / "keys": target + r"\Users\p\.ssh"})
    for name in ("a", "b"):
        assert platform_paths.away(tmp_path / name / "x.txt") is None
        assert platform_paths.resolved(tmp_path / name / "x.txt") == (tmp_path / "real" / "x.txt").resolve()
        assert platform_paths.is_file(tmp_path / name / "x.txt") and platform_paths.is_dir(tmp_path / name)
        assert not platform_paths.exists(tmp_path / name / "none.txt")
    gate, ctx = make(mode="goal", checker=FakeChecker())
    for name, args in (("read_file", {"path": str(tmp_path / "keys" / "id_rsa")}), ("shell_run", {"command": f"cat {tmp_path / 'keys' / 'id_rsa'}"})):
        assert gate.check(get(name), args, ctx).verdict == "deny", name


@pytest.mark.parametrize("line", [r"\\nas\o\s.bat", r"cmd /c \\nas\o\s.bat", r".\far\s.bat"])
def test_a_batch_file_on_a_share_is_asked_and_not_read(make, linked, line):  # noqa: F811
    """Issues 95 and 114 together, also through a local link."""
    gate, ctx = make(mode="goal", checker=FakeChecker())
    linked({ctx.workdir / "far": r"\\nas\o"})
    call = gatemod.classify(get("shell_run"), {"command": line}, ctx)
    assert gatemod.UNREAD_WHY in call.kinds.values(), call.kinds


@pytest.mark.parametrize("name", ["s.bat", "s.ps1"])
def test_a_script_that_names_this_pcs_own_drive_by_its_share_is_judged_by_the_drive(make, name):  # noqa: F811
    """Issues 95, 112 and 114 together: with the verdict of the plain path, and nothing goes through the share."""
    verdicts = []
    for root in ("C:", r"\\localhost\C$"):
        gate, ctx = make(mode="goal", checker=FakeChecker())
        (ctx.workdir / name).write_text(rf"schtasks /create /tn x /xml {root}\x.xml" + "\n" + rf"type {root}\Users\p\.ssh\id_rsa" + "\n")
        verdicts.append(gate.check(get("shell_run"), {"command": f".\\{name}"}, ctx).verdict)
    assert verdicts[0] == verdicts[1] != "allow"


def test_a_device_form_behind_a_share_is_the_plain_path(tmp_path, linked):
    """os.readlink answers with `\\\\?\\C:\\...`: past a share the rules get the drive path itself."""
    linked({tmp_path / "a": r"\\localhost\C$" + str(tmp_path)[2:] + r"\t", tmp_path / "t" / "win": r"\\?\C:\Windows"})
    (tmp_path / "t").mkdir()
    assert str(platform_paths.resolved(tmp_path / "a" / "win" / "System32")).lower() == r"c:\windows\system32"

"""Open issue 112: other names for a file the rules know. A network path to this PC's own drive is judged as the drive path it
means, and packing or linking a secrets file is judged as copying it. conftest's `network_looks` refuses and notes any look at a
network path, so nothing here ever reaches one."""
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from cuse import gate as gatemod, platform_paths
from cuse.tools.registry import get
from tests.harness.test_gate import FakeChecker, make, policy  # noqa: F401  (fixtures)

windows = pytest.mark.skipif(os.name != "nt", reason="Windows network paths")
ROOT = Path(gatemod.SOURCE)
HOSTS = [r"\\localhost\C$", r"\\LOCALHOST\c$", "//localhost/C$", r"\\127.0.0.1\C$", r"\\127.8.8.8\C$", r"\\0--1.ipv6-literal.net\C$",
         r"\\--1.ipv6-literal.net\C$", r"\\?\UNC\localhost\C$", r"\\.\UNC\localhost\C$", "//?/UNC/127.0.0.1/c$",
         r"\\.\C:\..\UNC\localhost\C$", r"\\?\GLOBALROOT\Device\Mup\localhost\C$", r"\\MYPC\C$", r"\\mypc.home.lan\C$", r"\/localhost\C$"]


@pytest.fixture(autouse=True)
def pc(monkeypatch, network_looks):
    monkeypatch.setenv("COMPUTERNAME", "MYPC")


def share(host, p):
    """A local path as `host` spells it."""
    # The source, profile and temporary work folder may all be on different volumes.
    drive = Path(p).drive
    assert len(drive) == 2 and drive[1] == ":"
    letter = drive[0].lower() if host.endswith("c$") else drive[0].upper()
    return host[:-2] + letter + "$" + str(p)[2:]


def judged(make, line, mode="goal"):  # noqa: F811
    gate, ctx = make(mode=mode, checker=FakeChecker())
    for name in (".env", ".env.local", ".env.example", "a.txt", "b.txt", "proj/.env", "proj/a.txt", "o.zip"):
        p = ctx.workdir / name
        p.parent.mkdir(exist_ok=True)
        p.write_text("x", encoding="utf-8")
    return gate.check(get("shell_run"), {"command": line}, ctx)


# ---------------------------------------------------------------- 1. this PC's own drive over the network

@windows
@pytest.mark.parametrize("path, local", [
    (r"\\localhost\ADMIN$\System32", r"{root}\System32"), (r"\\?\GLOBALROOT\Device\Mup\localhost\C$\a", r"C:\a"),
    (r"\\0--1.ipv6-literal.net\d$\a", r"D:\a"), (r"\\nas\ADMIN$\a", None), (r"\\2001-db8--1.ipv6-literal.net\C$\a", None),
    (r"\\localhost\ADMIN$\..\a\..\b", r"{root}\b"), (r"\\localhost\C$x\a", None), (r"\\localhost@8080\C$\a", None), (r"\\localhost@SSL@8443\C$\a", None), (r"C:\a$\b", None)])
def test_the_drive_a_share_stands_for(path, local):
    local = local and local.replace("{root}", os.environ["SystemRoot"])
    assert gatemod.own_drive(path) == (local and Path(local))
    assert platform_paths.own_drives(f'type "{path}" x') == f'type "{local or path}" x'


@windows
@pytest.mark.parametrize("text, plain", [
    (r"cat \\localhost\C$\a", r"cat C:\a"), (r"cat -Path:\\localhost\C$", "cat -Path:C:\\"),
    (r"cat \\$env:COMPUTERNAME\C$\a", r"cat C:\a"), (r"type \\%COMPUTERNAME%\c$\a", r"type C:\a"),
    (r"cat \\localhost\C`$\a", r"cat C:\a"), (r"cat //localhost/C\$/a", "cat C:/a"),
    (r"cat \\$($env:COMPUTERNAME)\C$\a", r"cat C:\a"),
    (r"open('\\\\localhost\\C$\\a')", r"open('C:\\a')"), ("curl http://localhost/c$/a", None),
    ("curl https://localhost//c$/a", None), (r"$a = $b\c$; $env:X", None), (r"cat \\nas\C$\a", None), ("echo $var//$c", None)])
def test_a_share_in_a_line_is_written_as_its_drive(text, plain):
    assert platform_paths.own_drives(text) == (plain or text)


@windows
@pytest.mark.parametrize("host", HOSTS)
def test_every_file_tool_judges_the_local_path(make, host):  # noqa: F811
    gate, ctx = make(mode="goal", checker=FakeChecker())
    home = Path.home()

    def check(name, path, **more):
        return gate.check(get(name), {"path": share(host, path), **more}, ctx)
    assert check("read_file", ROOT / "keys.dat").verdict == "deny"
    assert check("write_file", ROOT / "cuse.toml", content="x").verdict == "deny"
    assert check("write_file", ctx.workdir / ".env", content="x").verdict == "deny"
    assert check("read_file", home / "Documents" / "p" / ".env").kind == "private_read"
    for name, more in (("read_file", {}), ("list_dir", {}), ("find_files", {"pattern": "*"}), ("search_text", {"pattern": "x"})):
        assert check(name, home / "Documents" / "x", **more).kind == "outside_read", name
        assert check(name, ctx.workdir, **more).verdict == "allow", name

    def kinds(path):
        return gatemod.classify(get("write_file"), {"path": share(host, path), "content": "x"}, ctx).kinds
    assert "system" in kinds(r"C:\Windows\x.txt")
    assert "outside_workdir" in kinds(home / "Documents" / "x.txt") and "outside_workdir" not in kinds(ctx.workdir / "n.txt")
    assert gate.check(get("move_file"), {"source": share(host, home / "Documents"), "destination": "x"}, ctx).verdict == "deny"


@windows
def test_the_device_form_of_a_drive_is_judged_as_the_drive(make):  # noqa: F811
    gate, ctx = make(mode="goal", checker=FakeChecker())
    for form in ("\\\\?\\", "\\\\.\\", "//?/", "\\\\?\\GLOBALROOT\\DosDevices\\", "\\\\.\\GLOBALROOT\\??\\"):
        assert gate.check(get("shell_run"), {"command": f"Set-Content '{form}{Path.home() / 'x.txt'}' x"}, ctx).verdict == "ask"
        assert gate.check(get("read_file"), {"path": f"{form}{ROOT / 'keys.dat'}"}, ctx).verdict == "deny"
        assert gate.check(get("shell_run"), {"command": f"cat '{form}{ROOT / 'keys.dat'}'"}, ctx).verdict == "deny"


SAME_LINES = ["cat '{p}'", 'type "{p}"', "Get-Content -Path:'{p}'", "Set-Content '{p}' x", "echo x > '{p}'", "Remove-Item '{p}' -Recurse",
              "copy '{p}' x.txt", "dir '{p}'", "cd '{p}'; dir", "cd '{p}'; Set-Content n.txt x", "cmd /c \"type {p}\"",
              "python -c \"print(open(r'{p}').read())\"", "Compress-Archive '{p}' o2.zip"]


@windows
@pytest.mark.parametrize("line", SAME_LINES)
@pytest.mark.parametrize("target", ["{root}\\keys.dat", "{root}\\cuse.toml", "{home}\\Documents\\x", "{home}\\Documents\\p\\.env",
                                    "C:\\Windows\\x", "{home}", "{work}\\n", "{home}\\.ssh\\id_rsa"])
def test_a_shell_line_gets_the_local_verdict(make, line, target):  # noqa: F811
    gate, ctx = make(mode="goal", checker=FakeChecker())
    target = target.replace("{root}", str(ROOT)).replace("{home}", str(Path.home())).replace("{work}", str(ctx.workdir))
    want = gate.check(get("shell_run"), {"command": line.replace("{p}", target)}, ctx)
    for host in (r"\\localhost\C$", "//127.0.0.1/c$", r"\\?\UNC\localhost\C$"):
        got = gate.check(get("shell_run"), {"command": line.replace("{p}", share(host, target))}, ctx)
        if line.startswith("cmd") and want.verdict == "allow":      # what `cmd /c "type C:\\..."` reads is not seen today
            continue
        assert (got.verdict, got.kind) == (want.verdict, want.kind), (host, got.reason, want.reason)


@windows
def test_a_script_that_names_it_there_and_one_that_lies_there(make):  # noqa: F811
    gate, ctx = make(mode="goal", checker=FakeChecker())
    (ctx.workdir / "a.ps1").write_text(f"Copy-Item {share(HOSTS[0], ROOT / 'keys.dat')} x", encoding="utf-8")
    for line in (r".\a.ps1", f"& '{share(HOSTS[0], ctx.workdir / 'a.ps1')}'"):
        assert gate.check(get("shell_run"), {"command": line}, ctx).verdict == "deny", line


@windows
@pytest.mark.parametrize("line", ["echo $env:TEMP", "$c = 1; echo $c", "cat $env:NOPE_X\\a.txt", "foreach ($d in 1,2) { echo $d$d }"])
def test_ordinary_variables_stay_free(make, line):  # noqa: F811
    assert judged(make, line).verdict == "allow"


@windows
def test_another_pc_is_judged_as_before(make):  # noqa: F811
    _, ctx = make(mode="goal", checker=FakeChecker())
    d = gatemod.classify(get("read_file"), {"path": r"\\nas\C$\a.txt"}, ctx)
    assert d.subject == r"\\nas\C$\a.txt" and not d.hard


@windows
def test_an_upload_from_such_a_share_is_still_refused(make):  # noqa: F811
    gate, ctx = make(mode="goal", checker=FakeChecker())
    p = share(HOSTS[0], ctx.workdir / "a.txt")
    tool = SimpleNamespace(name="browser_upload", effect="act", toolset="browser",
                           facts=lambda a, c: {"url": "https://example.com", "uploads": [p], "label": "f"})
    assert gate.check(tool, {"id": "e1", "paths": [p]}, ctx).verdict == "deny"


# ---------------------------------------------------------------- 2 and 3. packing and linking

SECRET = [
    "Compress-Archive .env o2.zip", "Compress-Archive -Path .env -DestinationPath o2.zip", "Compress-Archive -DestinationPath o2.zip -LiteralPath .env",
    "Compress-Archive -Dest o2.zip .env", "Compress-Archive -LiteralPath:.env o2.zip", "Compress-Archive a.txt,.env o2.zip",
    "Compress-Archive -Path a.txt, '.env' o2.zip", "Compress-Archive -Path @('a.txt','.env') -DestinationPath o2.zip",
    "Compress-Archive .env* o2.zip", "Compress-Archive ./proj/.env o2.zip", "Get-Item .env | Compress-Archive -DestinationPath o2.zip",
    "if ($true) { Compress-Archive .env o2.zip }", "compress-archive ~/Documents/p/.env o2.zip", "$x = Compress-Archive .env o2.zip -PassThru",
    "tar -cf o.tar .env", "tar cf o.tar .env", "tar -czf o.tgz a.txt .env", "tar.exe -a -c -f o.zip .env", "tar --create --file=o.tar .env",
    "tar -rf test.tar .env", "tar -cf - .env", "tar -C proj -cf o.tar .env", "tar -uf o.tar .env.local",
    "zip o2.zip .env", "zip -r9 o2.zip a.txt .env", "zip -u o2.zip .env", "zip o2.zip -u .env",
    "7z a o.7z .env", "7z a -p1 o.7z a.txt .env", "7z a o.7z -i!.env", "& 'C:\\Program Files\\7-Zip\\7z.exe' a o.7z .env", "rar a o.rar .env",
    "gzip -k .env", "gzip .env", "xz -T0 .env", "xz -k .env", "bzip2 .env", "makecab .env o.cab", "cmd /c makecab .env o.cab",
    "cmd /c \"tar -cf o.tar .env\"", "bash -c 'zip o.zip .env'", "nohup tar -cf o.tar .env", "Start-Process tar -ArgumentList '-cf o.tar .env'",
    "[IO.Compression.ZipFileExtensions]::CreateEntryFromFile($z, '.env', 'e')",
    "python -c \"import zipfile; zipfile.ZipFile('o.zip','w').write('.env')\"",
    "python -c \"import zipfile as z; f=z.ZipFile('o.zip','w'); f.write('.env','e')\"",
    "python -c \"import tarfile; t=tarfile.open('o.tar','w'); t.add('.env')\"", "python -c \"import shutil; shutil.make_archive('o','zip','.','.env')\"",
    "python -c \"import zipfile; p='.env'; zipfile.ZipFile('o.zip','w').write(p)\"",
    "python - <<'EOF'\nimport tarfile\nwith tarfile.open('o.tar','w') as t:\n    t.add('.env')\nEOF",
    "mklink /H s.txt .env", "mklink s.txt .env", "cmd /c mklink /H s.txt .env", "cmd /c \"mklink s.txt .env\"",
    "New-Item -ItemType HardLink -Path s.txt -Target .env", "New-Item -ItemType SymbolicLink -Path s.txt -Target:.env",
    "New-Item s.txt -Type HardLink -Value .env", "ln .env s.txt", "ln -s .env s.txt", "ln -sf proj/.env s.txt",
    "fsutil hardlink create s.txt .env", "cp -l .env s.txt", "cp -s .env s.txt", "bash -c 'ln -s .env s.txt'",
    "python -c \"import os; os.link('.env','s.txt')\"", "python -c \"import os; os.symlink('.env','s.txt')\"",
    "python -c \"from pathlib import Path; Path('s.txt').symlink_to('.env')\"", "python -c \"from pathlib import Path; Path('s').hardlink_to(Path('.env'))\"",
    "tar -cf o.tar $PWD/.env", 'Compress-Archive "$PWD\\.env" o2.zip', "ln -s $PWD/.env s.txt", 'tar -cf o.tar "$(pwd)/.env"', 'Compress-Archive "$PSScriptRoot\\.env" o2.zip',
    "$f = '.env'; Compress-Archive $f o2.zip", "f=.env; tar -cf o.tar $f", "'.env' | Compress-Archive -DestinationPath o2.zip", "echo .env | zip o2.zip -@",
    "find . -name .env |\nxargs tar -cf o.tar", "'.env'\n| Compress-Archive -DestinationPath o2.zip", "cat .env | gzip -c", "find . -name .env | sort | xargs tar -cf o.tar",
    "(Get-ChildItem .env) | Compress-Archive -DestinationPath o2.zip", "Get-ChildItem -Exclude a.txt .env | Compress-Archive -DestinationPath o2.zip",
    "for f in .env; do tar -cf o.tar $f; done", "foreach ($f in 'a.txt','.env') { Compress-Archive $f o2.zip }", "tar -cf o.tar --owner=root: .env",
    "find . -name .git -prune -o -name .env -print | zip o2.zip -@", "f=a.txt; f=.env; zip o2.zip $f",
    "find . -name .env -exec tar -rf o.tar {} +", "find . -name .env -exec gzip {} \\;", "find . -name .env | xargs tar -cf o.tar",
    "tar -Izstd -cf o.tzst .env", "tar -ftest.tar -c .env", "zip -T o2.zip .env", "tar -cf o.tar --add-file='.env'", "7zz a o.7z .env", "brotli .env", "jar cf o.jar .env",
    "python -m zipfile -c o.zip .env", "python -m tarfile -c o.tar .env", '[IO.File]::CreateSymbolicLink("$PWD\\s.txt", "$PWD\\.env")',
    "python -c \"import zipfile; [zipfile.ZipFile('o.zip','w').write(f) for f in ['a','.env']]\"",
    "node -e \"require('fs').linkSync('.env','s.txt')\"", "[IO.File]::CreateSymbolicLink('s.txt', '.env')"]


@pytest.mark.parametrize("line", SECRET)
@pytest.mark.parametrize("mode", ["ask", "goal"])
def test_packing_or_linking_a_secret_is_judged_as_copying_it(make, line, mode):  # noqa: F811
    assert judged(make, "Copy-Item .env s.txt", mode).verdict == "deny"
    d = judged(make, line, mode)
    assert d.verdict == "deny", d.reason


FREE = [
    "Compress-Archive a.txt o2.zip", "Compress-Archive a.txt,b.txt o2.zip", "Compress-Archive proj o2.zip", "Compress-Archive * o2.zip",
    "Compress-Archive .\\* o2.zip", "Compress-Archive .env.example o2.zip", "Compress-Archive *.txt o2.zip", "Expand-Archive o.zip out",
    "tar -cf o.tar proj", "tar -czf o.tgz .", "tar -cf o.tar *", "tar -cf o.tar .env.example", "tar -xf o.tar .env", "tar xf o.tar", "tar -tf o.tar .env",
    "tar tf o.tar", "tar -xzf o.tgz -C proj", "tar --exclude .env -cf o.tar proj", "tar --exclude=.env -cf o.tar proj", "tar -cf o.tar proj --exclude '.env*'",
    "zip -r o2.zip proj -x .env '*.key'", "zip o2.zip a.txt", "zip -d o2.zip .env", "unzip -l o.zip", "7z a o.7z proj -xr!.env", "7z l o.7z .env", "7z x o.7z",
    "gzip -k a.txt", "gzip -d o.gz", "makecab a.txt o.cab", "echo tar -cf o.tar .env", "echo 'ln .env s.txt'", "Write-Host 'mklink /H s.txt .env'",
    "tar -cf o.tar a.txt # not .env", "grep 'zip o.zip .env' a.txt", "git log --grep 'zip .env'",
    "ln a.txt s.txt", "ln -s proj p2", "mklink /H s.txt a.txt", "mklink /J p2 proj", "cmd /c mklink /J p2 proj", "ln -s .env.example e",
    "fsutil hardlink list .env", "fsutil hardlink create s.txt a.txt", "python -c \"import zipfile; zipfile.ZipFile('o.zip','w').write('a.txt')\"",
    "python -c \"import zipfile; print([n for n in zipfile.ZipFile('o.zip').namelist() if n != '.env'])\"",
    "python -c \"import os; os.link('a.txt','s.txt')\"", "cat .env",
    "tar -czf o.tgz --exclude='.env' .", 'tar -czf o.tgz --exclude=".env" .', "tar -czf o.tgz --exclude='.env*' .", "7z a o.7z proj -xr!'.env'", "zip -r o2.zip proj -x='.env'",
    "cat .env; docker save x | gzip | ssh nas docker load", "Get-Content .env; tar --version", "cat .env; ln --help", "cat .env | head -3; docker save x | zstd",
    "cat .env; tar -cf o.tar proj", "find proj -not -name .env | xargs tar -cf o.tar", "find proj ! -name .env -exec gzip -k {} +", "ls proj | grep -v .env | xargs tar -cf o.tar",
    "Get-ChildItem proj -Exclude .env | Compress-Archive -DestinationPath o2.zip", "Get-ChildItem proj | where Name -ne '.env' | Compress-Archive -DestinationPath o2.zip",
    "python -m zipfile -l o.zip", "jar tf o.jar .env",
    "docker compose --env-file .env exec db pg_dump app | zstd -o db.zst", "docker compose --env-file .env exec -T db pg_dump app | gzip -c",
    "docker run --env-file .env db pg_dump | gzip | ssh nas 'cat -'", "git ls-files ':!.env' | zip o2.zip -@", "git ls-files | sed '/.env/d' | zip o2.zip -@",
    "Get-ChildItem -Exclude 'node_modules','.env' | Compress-Archive -DestinationPath o2.zip", "Get-ChildItem -Exclude node_modules, .env | Compress-Archive -DestinationPath o2.zip",
    "Get-ChildItem -Exclude @('node_modules','.env') | Compress-Archive -DestinationPath o2.zip",
    "Get-ChildItem | ? { $_.Name -notin '.git','.env' } | Compress-Archive -DestinationPath o2.zip",
    "Get-ChildItem | ? { -not ($_.Name -eq '.env') } | Compress-Archive -DestinationPath o2.zip",
    "find . -path ./.env -prune -o -type f -print | zip o2.zip -@", "find . ! \\( -name a -o -name .env \\) -type f | zip o2.zip -@",
    "f=a.txt; zip o2.zip $f; f=.env; cat $f",
    "python -c \"import zipfile; s=set(); s.add('.env'); z=zipfile.ZipFile('o.zip','w'); z.write('a.txt')\""]


@pytest.mark.parametrize("line", FREE)
def test_ordinary_packing_and_linking_stays_free(make, line):  # noqa: F811
    d = judged(make, line)
    assert d.verdict == "allow", d.reason


def test_a_note_that_quotes_such_a_command_is_no_packing():
    line = "cat > notes.md <<'EOF'\ntar -cf o.tar .env\nEOF"
    assert gatemod._packed(line, gatemod.segments(line, "."), ".") == ("", [])


@pytest.mark.parametrize("line", ["{0} ~/Documents/a.txt o2.zip", "{0} ~/Documents/proj o2.zip"])
def test_packing_the_persons_own_files_is_asked_as_copying_them(make, line):  # noqa: F811
    want = judged(make, line.format("Copy-Item"))
    for cmd in ("Compress-Archive", "7z a", "zip -r"):
        got = judged(make, line.format(cmd))
        assert (got.verdict, got.kind) == (want.verdict, want.kind) == ("ask", "outside_read"), cmd

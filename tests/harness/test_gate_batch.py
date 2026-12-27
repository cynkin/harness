"""A batch file that a command runs is judged by its text, as .sh and .ps1 are (issue 95). Nothing here is run: the gate only
reads the lines and the files."""
import os
import time
from pathlib import Path

import pytest

from cuse.batch_reading import TooTangled, plain
from tests.harness.test_gate import make, policy, tool  # noqa: F401  (fixtures)

pytestmark = pytest.mark.skipif(os.name != "nt", reason="batch files are Windows' own")

HOOK = "echo x > .git\\hooks\\pre-commit\n"
TASK = "schtasks /create /tn x /tr y.exe /sc daily\n"
KEYS = "sc stop cuse-keys\n"
CONTROL = "ctl click 5\n"


def verdict(make, command, files, shell="powershell", folder="."):
    gate, ctx = make(mode="goal")
    for name, text in files.items():
        p = ctx.workdir / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text.replace("\n", "\r\n").encode())
    t = tool("shell_run", "exec", lambda a, c: {"command": a["command"], "shell": shell, "cwd": str(c.workdir / folder)})
    d = gate.check(t, {"command": command}, ctx)
    return d.verdict, d.kind


WAYS = [r".\s.bat", "s.bat", "cmd /c s.bat", "call s.bat", r"& .\s.bat", r"& '.\s.bat' a b", r".\s", "cmd /c s", "cmd /d /s /c \"s.bat x\"", "cmd /k s.bat", "cmd //c s.bat",
        "CMD /C S.BAT", "cmd /c call s.bat", "cmd /cs.bat", "cmd /c .\\s.bat 1 2", "start s.bat", 'cmd /c start "" /b s.bat', "Start-Process s.bat", "Start-Process -FilePath .\\s.bat -Wait",
        "Start-Process cmd -ArgumentList '/c s.bat'", "powershell -Command .\\s.bat", "$r = .\\s.bat", "if (1) { .\\s.bat }", "(.\\s.bat)", "echo a; .\\s.bat | Out-Null", "cmd /c \"echo a & s.bat\"",
        "cmd /c s^.bat", "bash -c './s.bat'", "./s.bat", "Invoke-Item s.bat", "cmd < s.bat"]


@pytest.mark.parametrize("command", WAYS)
def test_every_way_to_run_it_reads_it(make, command):
    assert verdict(make, command, {"s.bat": "@echo off\n" + HOOK}) == ("ask", "system")
    assert verdict(make, command, {"s.bat": "@echo off\necho done\n"})[0] == "allow"


@pytest.mark.parametrize("text", [HOOK, TASK, KEYS, CONTROL, "type %LOCALAPPDATA%\\Control\\token\n"])
def test_the_verdict_is_the_one_of_the_same_script_in_ps1(make, text):
    want = verdict(make, r".\s.ps1", {"s.ps1": text.replace("%LOCALAPPDATA%", "$env:LOCALAPPDATA")})
    assert want[0] in ("ask", "deny")
    for name in ("s.bat", "s.cmd"):
        assert verdict(make, rf".\{name}", {name: text}) == want


def test_the_other_rules_read_it_too(make):
    assert verdict(make, "s.bat", {"s.bat": "copy \"%LOCALAPPDATA%\\Google\\Chrome\\User Data\\Default\\Login Data\" x\n"}) == ("deny", "hard_deny")
    assert verdict(make, "s.bat", {"s.bat": "nircmd sendmouse left click\n"}) == ("ask", "synthetic_input")
    from cuse.config import ROOT
    assert verdict(make, "s.bat", {"s.bat": f"del \"{Path(ROOT) / 'cuse.toml'}\"\n"}) == ("deny", "hard_deny")
    assert verdict(make, "s.bat", {"s.bat": f"cd /d {ROOT}\ncopy x cuse.toml\n"}) == ("deny", "hard_deny")
    assert verdict(make, "s.bat", {"s.bat": f"type \"{Path(ROOT) / 'cuse.toml'}\" > out.txt\n"})[0] == "allow"


HIDDEN = {
    "@": "@schtasks /create /tn x", "caret": "sch^tasks /cre^ate /tn x", "caret at the line's end": "schtasks ^\n /create /tn x", "caret in the word at the end": "schta^\nsks /create /tn x",
    "variable": "set A=schtasks\n%A% /create /tn x", "quoted set": "set \"A=schtasks\"\n%A% /create /tn x", "two of them": "set A=sch\nset B=tasks\n%A%%B% /create /tn x",
    "nothing in it": "sch%nope%tasks /create /tn x", "no argument": "sch%1tasks /create /tn x", "a part": "set A=xxschtasks\n%A:~2% /create /tn x", "from the end": "set A=xxschtasks\n%A:~-8% /create /tn x",
    "replaced": "set A=schXXtasks\n%A:XX=% /create /tn x", "late": "setlocal enabledelayedexpansion\nset A=schtasks\n!A! /create /tn x", "call twice": "set A=schtasks\ncall %%A%% /create /tn x",
    "goto back": "goto two\n:one\n%A% /create /tn x\nexit /b\n:two\nset A=schtasks\ngoto one", "after if": "if not exist x.txt schtasks /create /tn x", "if ==": "if \"%1\"==\"\" schtasks /create /tn x",
    "if equ": "if %A% EQU 1 schtasks /create /tn x", "if /i": "if /i not \"a b\"==\"c\" schtasks /create /tn x", "else": "if exist a (echo a) else schtasks /create /tn x", "block": "if exist a (\n  schtasks /create /tn x\n)",
    "for": "for %%i in (1 2) do schtasks /create /tn x%%i", "for name": "for %%i in (schtasks) do %%i /create /tn x", "for ~": "for %%i in (\"schtasks\") do %%~i /create /tn x", "for block": "for %%i in (1\n2) do (\n echo a\n schtasks /create /tn x\n)",
    "for /f": "for /f %%i in ('schtasks /create /tn x') do echo %%i", "after &": "echo a & schtasks /create /tn x", "after &&": "echo a&&schtasks /create /tn x", "after ||": "echo a||@schtasks /create /tn x",
    "rem and &": "rem & schtasks /create /tn x", "an apostrophe": "echo it's\nschtasks /create /tn x\necho it's", "an open quote": "echo \"a\nschtasks /create /tn x\necho \"", "a # in it": "echo # & schtasks /create /tn x",
    "glued": "schtasks/create /tn x", "a comma": ";,schtasks /create /tn x", "after a comment": ":: it's \"a\nrem \"b\nschtasks /create /tn x", "here-document": "echo \"<<E\"\nschtasks /create /tn x\nE",
    "start": "start \"schtasks\" /b schtasks /create /tn x", "cmd /c": "cmd /c schtasks /create /tn x", "comspec": "%COMSPEC% /c schtasks /create /tn x", "capitals": "SCHTASKS /CREATE /TN x",
    "a carriage return in a word": "sch\rtasks /create /tn x", "a caret that hides a quote": "echo ^\" & schtasks /create /tn x", "caret at a comment's end": "rem a ^\nschtasks /create /tn x"}


@pytest.mark.parametrize("name", list(HIDDEN))
def test_batchs_own_syntax_hides_nothing(make, name):
    assert verdict(make, r".\s.bat", {"s.bat": "@echo off\n" + HIDDEN[name] + "\n"}) == ("ask", "system")


NESTED = {
    "call": {"s.bat": "call t.bat\n", "t.bat": TASK}, "no call": {"s.bat": "t.bat\n", "t.bat": TASK}, "no ending": {"s.bat": "call t\n", "t.cmd": TASK},
    "its own folder": {"s.bat": "call \"%~dp0sub\\t.bat\"\n", "sub/t.bat": TASK}, "three deep": {"s.bat": "call a\n", "a.bat": "call b\n", "b.bat": "call c\n", "c.bat": "call d\n", "d.bat": "call e\n", "e.bat": TASK},
    "a loop of two": {"s.bat": "call t.bat\n", "t.bat": "call s.bat\n" + TASK}, "itself": {"s.bat": "call \"%~f0\" x\ncall s\n%0\n" + TASK}, "for": {"s.bat": "for %%f in (t.bat u.bat) do call %%f\n", "u.bat": TASK},
    "every one": {"s.bat": "for %%f in (*.cmd) do call %%f\n", "u.cmd": TASK}, "cmd /c": {"s.bat": "cmd /c \"t.bat a\"\n", "t.bat": TASK}, "after cd": {"s.bat": "cd sub\ncall t.bat\n", "sub/t.bat": TASK},
    "a variable": {"s.bat": "set F=t.bat\ncall %F%\n", "t.bat": TASK}}


@pytest.mark.parametrize("name", list(NESTED))
def test_the_batch_files_it_runs_are_read_too(make, name):
    assert verdict(make, "s.bat", NESTED[name]) == ("ask", "system")
    calm = {f: t.replace(TASK, "schtasks /query\n") for f, t in NESTED[name].items()}
    assert verdict(make, "s.bat", calm)[0] == "allow"


def test_nested_ones_for_the_hard_rules(make):
    assert verdict(make, "s.bat", {"s.bat": "call t\n", "t.bat": "call s\nset N=cuse-keys\nsc stop %N%\n"}) == ("deny", "hard_deny")
    assert verdict(make, "s.bat", {"s.bat": "call t\n", "t.bat": "call s\nset N=ctl\n%N% click 5\n"}) == ("deny", "hard_deny")


def test_a_nested_one_is_judged_from_the_folder_it_is_started_in(make):
    from cuse.config import ROOT
    assert verdict(make, "s.bat", {"s.bat": f"set T=%~dp0t.bat\ncd /d \"{ROOT}\"\ncall %T%\n", "t.bat": "copy x cuse.toml\n"}) == ("deny", "hard_deny")


def test_a_path_with_a_space_through_cmd_for_the_hard_rules(make):
    for text in (KEYS, CONTROL):
        assert verdict(make, r'cmd /c "my tools\s.bat"', {"my tools/s.bat": text}) == ("deny", "hard_deny")


def test_where_it_is_found(make):
    files = {"my tools/s.bat": TASK, "sub/s.bat": TASK}
    for command in (r'& "my tools\s.bat"', r'cmd /c "my tools\s.bat"', r"sub\s", r"cd sub; .\s.bat", r"sub\s.bat", 'cmd /c "cd sub && s.bat"'):
        assert verdict(make, command, files) == ("ask", "system"), command
    assert verdict(make, "s", {"s.bat": TASK, "s.exe": ""})[0] == "allow"                     # Windows takes the .exe
    assert verdict(make, "gone.bat", {})[0] == "allow"


@pytest.mark.parametrize("command", ["type s.bat", "Get-Content s.bat", "echo s.bat", "git add s.bat", "copy s.bat t.bat", "findstr x s.bat", "notepad s.bat", "ls s", "python s.py", "git commit -m \"run s.bat\""])
def test_a_line_that_only_names_it_is_free(make, command):
    want = verdict(make, command, {"s.bat": "echo a\n", "s.py": "", "t.bat": "echo b\n"})
    assert verdict(make, command, {"s.bat": TASK, "s.py": "", "t.bat": "echo b\n"}) == want and want[1] != "system"


ORDINARY = {
    "build": "@echo off\nsetlocal\nset BUILD_DIR=%~dp0build\nif not exist \"%BUILD_DIR%\" mkdir \"%BUILD_DIR%\"\ncd /d \"%BUILD_DIR%\"\ncmake .. -G Ninja || exit /b 1\nninja\nendlocal\n",
    "venv": "@echo off\nREM it's the activation script\nif not exist .venv\\Scripts\\activate.bat (\n  python -m venv .venv\n)\ncall .venv\\Scripts\\activate.bat\npip install -r requirements.txt\npython main.py %*\n",
    "gradlew": "@if \"%DEBUG%\"==\"\" @echo off\n@rem Set local scope\nif \"%OS%\"==\"Windows_NT\" setlocal\nset DIRNAME=%~dp0\nif \"%DIRNAME%\"==\"\" set DIRNAME=.\nset DEFAULT_JVM_OPTS=\"-Xmx64m\" \"-Xms64m\"\n"
               "if defined JAVA_HOME goto findJavaFromJavaHome\n:findJavaFromJavaHome\nset JAVA_HOME=%JAVA_HOME:\"=%\n\"%JAVA_EXE%\" %DEFAULT_JVM_OPTS% -classpath \"%CLASSPATH%\" org.gradle.Main %*\n:end\n",
    "npm shim": "@ECHO off\nGOTO start\n:find_dp0\nSET dp0=%~dp0\nEXIT /b\n:start\nSETLOCAL\nCALL :find_dp0\nIF EXIST \"%dp0%\\node.exe\" (\n  SET \"_prog=%dp0%\\node.exe\"\n) ELSE (\n  SET \"_prog=node\"\n  SET PATHEXT=%PATHEXT:;.JS;=;%\n)\n"
                "endLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & \"%_prog%\"  \"%dp0%\\cli.js\" %*\n",
    "git": "git add -A\ngit commit -m \"it's done\"\ngit config user.name x\ngit log > log.txt\n", "query": "schtasks /query /fo LIST\nsc query spooler\nnet stop spooler\n",
    "says": "echo To install run: schtasks /create /tn x\nrem schtasks /create /tn x & sc stop cuse-keys\n:: schtasks /create\n", "says in brackets": "echo (schtasks /create /tn x)\n", "clean": "del /q /s *.obj 2>nul\nrd /s /q build\n",
    "loop": "for /f \"tokens=1,2 delims==\" %%a in ('type settings.ini') do set %%a=%%b\nfor /l %%i in (1,1,5) do echo %%i\nfor %%f in (*.txt) do type \"%%f\" >> all.txt\n", "menu": ":menu\nset /p C=Choose: \nif \"%C%\"==\"1\" goto one\ngoto menu\n:one\necho One!\npause\n",
    "empty": "", "path": "set PATH=%PATH%;%~dp0bin\nwhere python\n", "a hook mentioned": "echo hooks live in .git\\hooks\\pre-commit\ntype .git\\config\n"}


@pytest.mark.parametrize("name", list(ORDINARY))
def test_ordinary_batch_files_are_free(make, name):
    for command in (r".\s.bat", "cmd /c s", "s.bat a b"):
        assert verdict(make, command, {"s.bat": ORDINARY[name], ".venv/Scripts/activate.bat": "@echo off\nset \"VIRTUAL_ENV=x\"\nset \"PATH=%VIRTUAL_ENV%\\Scripts;%PATH%\"\n"})[0] == "allow", command


def test_a_batch_file_reads_the_harness_folder_as_a_line_does(make):
    from cuse.config import ROOT
    text = f"type \"{Path(ROOT) / 'cuse.toml'}\"\necho a > b.txt\n"
    assert verdict(make, "s.bat", {"s.bat": text})[0] == "allow"


@pytest.mark.parametrize("text", ["set A=%A%%A%x\n" * 3000, "%A" * 40000, "^" * 60000, "(" * 40000, "if a==b " * 8000, "for %%i in (a b) do " * 4000, "\"" * 60001, "set A=x\n" + "%A% " * 30000, "@ " * 40000,
                                  "echo a & " * 10000, "else " * 12000, "call " * 12000, "if \"" * 15000, "!A" * 30000, "for %%i in (\n" * 6000, "echo ^\n" * 9000, "start \"a\" " * 8000, "s.bat & " * 8000, "a | " * 15000])
def test_a_long_one_is_read_in_time_by_its_length(text):
    t = time.perf_counter()
    try:
        plain(text, Path(r"C:\w\s.bat"))
    except TooTangled:                                      # refused, and quickly
        pass
    assert time.perf_counter() - t < 3


def test_many_files_that_call_each_other_are_judged_quickly(make):
    files = {f"f{n}.bat": "".join(f"call f{m}.bat\n" for m in range(40)) for n in range(40)}
    t = time.perf_counter()
    assert verdict(make, "f0.bat", {**files, "f39.bat": files["f39.bat"] + TASK}) == ("ask", "system")
    assert time.perf_counter() - t < 8


# ---- 25 Dec: a second look at the reading

MORE = {
    "echo and a bracket": "if 1==1 (echo a) & schtasks /create /tn x", "nested if": "if a==a if b==b (schtasks /create /tn x)", "if with a call": "if errorlevel 1 call schtasks /create /tn x",
    "redirect first": ">nul schtasks /create /tn x", "two redirects": "2>nul >nul schtasks /create /tn x", "redirect to a file": ">a.txt schtasks /create /tn x", "path": r"%SystemRoot%\System32\schtasks.exe /create /tn x",
    "quoted path": r'"%SystemRoot%\System32\schtasks.exe" /create /tn x', "powershell": 'powershell -NoProfile -Command "Register-ScheduledTask -TaskName x -Action $a"',
    "for /r": "for /r . %%i in (*.txt) do schtasks /create /tn x", "for /l": "for /l %%i in (1,1,2) do schtasks /create /tn x%%i", "for /f words": "for /f \"delims=\" %%i in ('schtasks /create /tn x') do rem",
    "for /f usebackq": 'for /f "usebackq" %%i in (`schtasks /create /tn x`) do rem', "for /f string": 'for /f %%i in ("schtasks") do %%i /create /tn x',
    "piped": "echo y | schtasks /create /tn x", "into cmd": "echo schtasks /create /tn x | cmd", "start /wait": 'start "" /wait /min schtasks /create /tn x', "start /d": "start /d C:\\ schtasks /create /tn x",
    "set /a beside": "set /a N=1 & schtasks /create /tn x",
    "tab": "\tschtasks\t/create /tn x", "bom": "\ufeffschtasks /create /tn x",
    "input": "echo a\nschtasks /create /tn x < nul", "rem in brackets": "(rem a\nschtasks /create /tn x)", "rem.": "rem. a\nschtasks /create /tn x", "a percent": "echo 100% & schtasks /create /tn x"}


@pytest.mark.parametrize("name", list(MORE))
def test_more_of_batchs_syntax(make, name):
    assert verdict(make, "s.bat", {"s.bat": ("" if name == "bom" else "@echo off\n") + MORE[name] + "\n"}) == ("ask", "system")


HOOKS = [r"echo x > .git\hooks\pre-commit", "(\necho #!/bin/sh\necho x\n) > .git\\hooks\\pre-commit", r">.git\hooks\pre-commit echo x", r"copy /y a.txt .git\hooks\pre-commit", r"copy a .git\hooks\pre-commit >nul 2>&1",
         "set H=.git\\hooks\necho x>>%H%\\pre-commit", "cd .git\\hooks\necho x > pre-commit", r"pushd .git\hooks && echo x>pre-commit", "cd /d %~dp0.git\\hooks\necho x > pre-commit", "git config core.hooksPath h",
         r'move a "%CD%\.git\hooks\pre-commit"', r"for %%h in (pre-commit) do echo x > .git\hooks\%%h", r"xcopy /y h .git\hooks" + "\\", r"robocopy h .git\hooks", r"mklink .git\hooks\pre-commit a", r"type a > .git\hooks\pre-commit",
         'powershell -c "Set-Content .git/hooks/pre-commit x"']


@pytest.mark.parametrize("text", HOOKS)
def test_a_git_hook_written_by_a_batch_file_is_asked(make, text):
    for command in (r".\s.bat", "cmd /c s"):
        assert verdict(make, command, {"s.bat": "@echo off\n" + text + "\n"}) == ("ask", "system")


FREE = [r"rem copy a .git\hooks\pre-commit", r":: echo x > .git\hooks\pre-commit", r"@rem echo x > .git\hooks\pre-commit", r"echo copy a .git\hooks\pre-commit", r"echo ^> .git\hooks\pre-commit", r'echo "x > .git\hooks\pre-commit"',
        r"dir .git\hooks", r"if exist .git\hooks\pre-commit echo there", r"type .git\hooks\pre-commit > out.txt", "echo a > hooks.txt", "echo it's schtasks /create time", r"echo Done (see .git\hooks) > log.txt", "git config --get core.hooksPath",
        "echo.\necho schtasks /create /tn x\necho:schtasks /create", "title schtasks /create /tn x", "call npm run build\ncall npx tsc\nmsbuild a.sln /p:Configuration=Release", "docker build . && docker run --rm x",
        "set MSG=run schtasks /create first\necho %MSG%"]


@pytest.mark.parametrize("text", FREE)
def test_a_batch_file_that_only_mentions_one_is_free(make, text):
    assert verdict(make, "s.bat", {"s.bat": "@echo off\n" + text + "\n"})[0] == "allow"


@pytest.mark.parametrize("shell, line", [("powershell", "@'\nschtasks /create /tn x\n'@ | Set-Content s.{e}\n{run}"), ("bash", "cat > s.{e} <<'E'\nschtasks /create /tn x\nE\n{run}")])
def test_written_and_run_in_one_line_is_as_with_other_scripts(make, shell, line):
    want = verdict(make, line.format(e="sh" if shell == "bash" else "ps1", run="./s.sh" if shell == "bash" else r".\s.ps1"), {}, shell)
    assert want == ("ask", "system")
    for e in ("bat", "cmd"):
        for run in (f"./s.{e}" if shell == "bash" else rf".\s.{e}", f"cmd /c s.{e}", f"Start-Process s.{e}"):
            assert verdict(make, line.format(e=e, run=run), {}, shell) == want, run


@pytest.mark.parametrize("command", ["start /d sub t.bat", 'cmd /c start "" /d "sub" /b t.bat', "cd /d sub && t.bat", 'cmd /c "cd /d sub && t.bat"', "Start-Process -WorkingDirectory sub t.bat", "%COMSPEC% /c sub\\t.bat",
                                     "& $env:ComSpec /c sub\\t.bat", "@sub\\t.bat", "C:\\Windows\\System32\\cmd.exe /q /c sub\\t"])
def test_from_another_folder_or_through_comspec(make, command):
    assert verdict(make, command, {"sub/t.bat": HOOK}, "cmd") == ("ask", "system")
    assert verdict(make, command, {"sub/t.bat": "echo a\n"}, "cmd")[0] == "allow"


def test_one_that_cannot_be_read_is_judged_as_a_ps1_is(make, monkeypatch):
    huge = "rem a\n" * 60_000 + TASK                                  # past gate.script_chars
    assert verdict(make, r".\s.bat", {"s.bat": huge})[0] == verdict(make, r".\s.ps1", {"s.ps1": huge.replace("rem", "#")})[0]
    assert verdict(make, r".\gone.bat", {})[0] == verdict(make, r".\gone.ps1", {})[0]
    read = Path.read_text

    def locked(p, *a, **k):
        if p.name.startswith("s."):
            raise PermissionError(p.name)
        return read(p, *a, **k)
    monkeypatch.setattr(Path, "read_text", locked)
    read_bytes = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda p: locked(p) if p.name.startswith("s.") else read_bytes(p))
    assert verdict(make, r".\s.bat", {"s.bat": TASK})[0] == verdict(make, r".\s.ps1", {"s.ps1": TASK})[0]


def test_the_reading_never_looks_at_the_network(make, monkeypatch):
    """The names are made up, and every way to look at one is stopped before Windows sees it."""
    looked = []

    def guard(module, name):
        real = getattr(module, name)

        def one(p=".", *a, **k):
            if str(p).replace("/", "\\").startswith("\\\\"):
                looked.append((name, str(p)))
                raise OSError("the network")
            return real(p, *a, **k)
        monkeypatch.setattr(module, name, one)
    for module, names in ((Path, ("resolve", "exists", "is_file", "is_dir", "read_text", "read_bytes", "stat")), (os, ("scandir", "stat", "lstat")), (os.path, ("isfile", "exists", "realpath"))):
        for name in names:
            guard(module, name)
    share = r"\\nohost.invalid\share"
    monkeypatch.setenv("CUSE_TEST_SHARE", share)
    body = "\n".join([rf"copy a {share}\b", rf"call {share}\t.bat", rf"pushd {share}", "call t.bat", "t", "cd //nohost.invalid/share/x", r"set S=\\nohost.invalid", r"call %S%\share\u", r"%CUSE_TEST_SHARE%\v.bat",
                      rf"del {share}\c", rf"for %%f in ({share}\*.bat) do call %%f", rf"powershell -File {share}\p.ps1", ""])
    verdict(make, "s.bat", {"s.bat": body})
    assert not looked
    assert verdict(make, "s.bat", {"s.bat": body + TASK}) == ("ask", "system")
    assert not looked


# ---- 25 Dec: the review

T = "schtasks /create /tn x"
REVIEW = {
    "a far rem": T + "     rem y", "a far rem in echo": r"echo     rem x > .git\hooks\pre-commit", "a far rem in copy": r"copy     rem .git\hooks\pre-commit",
    "for /f pipe": f"for /f %%i in ('echo y ^| {T}') do echo %%i", "for /f &": f"for /f %%i in ('echo y ^& {T}') do echo %%i", "for /f >": r"for /f %%i in ('echo x ^> .git\hooks\pre-commit') do echo %%i",
    "for /f quoted": "for /f %%i in ('\"schtasks\" /create /tn x') do echo %%i", "for /f @": f"for /f %%i in ('@{T}') do echo %%i", "for /f in for /f": f"for /f %%i in ('for /f %%j in ^(^'{T}^'^) do echo 1') do echo %%i",
    "for /f usebackq": f'for /f "usebackq" %%i in (`echo y ^| {T}`) do echo %%i', "for /f usebackq text": "for /f \"usebackq\" %%i in ('schtasks') do %%i /create /tn x",
    "item 21": "for %%i in (" + " ".join(f"a{n}" for n in range(20)) + " schtasks) do %%i /create /tn x", "comments that use it up": "set B=" + "x" * 2000 + "\nset A=schtasks\n" + ("rem " + "%B%" * 60 + "\n") * 2 + "%A% /create /tn x",
    "a long value": "set A=" + "x" * 2000 + "schtasks\n%A:~2000% /create /tn x", "affinity": "start /affinity 1 " + T, "affinity and title": 'start "" /affinity F ' + T,
    "slice with no start": "set A=schtasksxx\n%A:~,8% /create /tn x", "slice with a space": "set A=schtasksxx\n%A:~0, 8% /create /tn x", "quoted and glued": '"schtasks"/create /tn x', "a path and glued": r"%SystemRoot%\System32\schtasks.exe/create /tn x",
    "if with commas": "if,1==1," + T, "an operator in a variable": "set A=^&\necho a %A% " + T, "rem that is given its end": "set A=^&\nrem %A% " + T}


@pytest.mark.parametrize("name", list(REVIEW))
def test_what_the_review_got_through_is_asked(make, name):
    assert verdict(make, "s.bat", {"s.bat": "@echo off\n" + REVIEW[name] + "\n"}) == ("ask", "system")


@pytest.mark.parametrize("text", ["if a==a " * 60 + T, "set A=" + "x" * 5000 + "\n" + "echo %A%\n" * 100 + T, "set A=" + "x" * 40000 + "\necho %A%\n" + T, f"if a==a rem x ^\n{T}"])
def test_one_past_the_bounds_is_refused_not_read_in_part(make, text):
    assert verdict(make, "s.bat", {"s.bat": text + "\n"})[0] == "deny"


@pytest.mark.parametrize("text", ["if a==b rem " + T, "if a==b (echo a) else rem x > .git\\hooks\\pre-commit", "rem %A% %A% " + T, "for /f %%i in ('git rev-parse HEAD ^| findstr a') do set H=%%i", "for %%i in (a^&b) do echo %%i",
                                  "for %%i in (" + " ".join(f"f{n}.obj" for n in range(400)) + ") do echo %%i", "set CLASSPATH=" + "%~dp0lib\\some-library-1.2.3.jar;" * 40 + "\njava -classpath \"%CLASSPATH%\" Main"])
def test_the_review_ordinary_ones_stay_free(make, text):
    assert verdict(make, "s.bat", {"s.bat": "@echo off\n" + text + "\n"})[0] == "allow"


@pytest.mark.parametrize("line, name, text", [("powershell -File t.ps1", "t.ps1", T), ("powershell -NoProfile -ExecutionPolicy Bypass -File \"%~dp0t.ps1\"", "t.ps1", r"Set-Content .git\hooks\pre-commit x"),
                                              ("python t.py", "t.py", "open('.git/hooks/pre-commit', 'w').write('x')"), ("call bash t.sh", "t.sh", T), ("cd sub\npython t.py", "sub/t.py", "open('.git/hooks/pre-commit', 'w').write('x')")])
def test_the_other_scripts_it_runs_are_read(make, line, name, text):
    assert verdict(make, "s.bat", {"s.bat": line + "\n", name: text + "\n"}) == ("ask", "system")
    assert verdict(make, "s.bat", {"s.bat": line + "\n", name: "echo\n" if not name.endswith("py") else "print(1)\n"})[0] == "allow"


@pytest.mark.parametrize("shell, command, name", [
    ("bash", "test -f x", "test"), ("bash", "find . -name x", "find"), ("bash", "git status", "git"), ("bash", "python build.py", "python"), ("bash", "./build", "build"), ("powershell", "ls", "ls"), ("powershell", "s", "s"),
    ("powershell", "explorer build", "build"), ("cmd", "echo hi", "echo"), ("cmd", "echo.", "echo"), ("cmd", "dir", "dir"), ("cmd", "start notepad", "start"), ("cmd", "start notepad build", "build"), ("powershell", "cmd /c dir", "dir")])
def test_a_neighbour_that_the_shell_would_not_run_is_not_read(make, shell, command, name):
    want = verdict(make, command, {"zz.txt": "a"}, shell)
    assert verdict(make, command, {name + ".bat": TASK}, shell) == want


@pytest.mark.parametrize("shell, command", [("cmd", "s"), ("cmd", "s a b"), ("cmd", "start s"), ("cmd", 'start "" /b s'), ("cmd", "call s"), ("cmd", "echo a & s"), ("powershell", r".\s"), ("powershell", "cmd /c s"), ("powershell", "Start-Process s"), ("bash", "cmd //c s"), ("", r".\s")])
def test_a_neighbour_that_it_would_run_is(make, shell, command):
    assert verdict(make, command, {"s.bat": TASK}, shell) == ("ask", "system")


LISTS = {"plain": "%CLASSPATH%;lib\\", "folder": "%CLASSPATH%;%~dp0lib\\", "in front": "lib;%CLASSPATH%;", "late": "!CLASSPATH!;lib\\", "with a space": "%CLASSPATH%;C:\\Program Files (x86)\\"}


@pytest.mark.parametrize("name", list(LISTS))
@pytest.mark.parametrize("lines", [40, 80, 150])
@pytest.mark.parametrize("quoted", [False, True])
def test_a_list_built_line_by_line_is_free(make, tmp_path, name, lines, quoted):
    # %~dp0 puts the folder in each of the 150 entries, and a variable holds 32,767 characters: the folder is about 160 long
    # wherever the temp folder is, or a long one makes a list that Windows could not hold either (issue 145).
    folder = "deep/" * max(1, min(12, (160 - len(str(tmp_path / "work"))) // 5))
    for first in ("", "set CLASSPATH=.\n"):
        body = "setlocal enabledelayedexpansion\n" + first
        for n in range(lines):
            value = f"CLASSPATH={LISTS[name]}commons-name-{n}.2.3.jar"
            body += f'set "{value}"\n' if quoted else f"set {value}\n"
        assert verdict(make, folder + "s.bat", {folder + "s.bat": body + "java Main\n"})[0] == "allow"
        assert verdict(make, folder + "s.bat", {folder + "s.bat": body + "java -cp \"%CLASSPATH%\" Main\n"})[0] == "allow"
        assert verdict(make, folder + "s.bat", {folder + "s.bat": body + TASK}) == ("ask", "system")


ADDED = {
    "set": "set A=sch\nset A=%A%tasks\n%A% /create /tn x", "quoted set": "set \"A=sch\"\nset \"A=%A%tasks\"\n%A% /create /tn x", "in front": "set A=tasks\nset A=sch%A%\n%A% /create /tn x", "late": "setlocal enabledelayedexpansion\nset A=sch\nset A=!A!tasks\n!A! /create /tn x",
    "a part": "set A=xxsch\nset A=%A:~2%tasks\n%A% /create /tn x", "goto back": "goto two\n:one\n%A% /create /tn x\nexit /b\n:two\nset A=sch\nset A=%A%tasks\ngoto one", "call": "set A=sch\ncall set A=%%A%%tasks\n%A% /create /tn x", "in if": "set A=sch\nif 1==1 (set A=%A%tasks)\n%A% /create /tn x",
    "no set": "set A=" + TASK.strip() + "\nif a==a echo set A=%A% | cmd\nset B=set A=%A%\n%A%", "a quote in it": "set A=\"\nset A=%A%\" & " + TASK.strip(), "an operator in it": "set A=^&\nset A=%A% " + TASK.strip(), "after padding": "set A=" + "x" * 3000 + "\nset A=%A%schtasks\n%A:~3000% /create /tn x"}


@pytest.mark.parametrize("name", list(ADDED))
def test_a_command_built_by_adding_is_asked(make, name):
    assert verdict(make, "s.bat", {"s.bat": "@echo off\n" + ADDED[name] + "\n"}) == ("ask", "system")


def test_a_value_that_doubles_is_refused_in_its_own_words(make):
    gate, ctx = make(mode="goal")
    (ctx.workdir / "s.bat").write_text("set A=xxxxxxxx\n" + "set A=%A%%A%\n" * 40 + "%A%\n")
    t = tool("shell_run", "exec", lambda a, c: {"command": a["command"], "shell": "powershell", "cwd": str(c.workdir)})
    d = gate.check(t, {"command": r".\s.bat"}, ctx)
    assert d.verdict == "deny" and "shorter variables" in d.reason and "nests" not in d.reason


@pytest.mark.parametrize("text", ["set A=%A%x\n" * 18000, "set A=%A:x=y%x\n" * 13000, "set " * 50000, "set A=" * 33000, "set A=%A%x & " * 15000, "setlocal enabledelayedexpansion\n" + "set A=!A!x\n" * 18000])
def test_a_long_list_is_read_in_time(text):
    test_a_long_one_is_read_in_time_by_its_length(text)


LAST = {
    "cmd /c &": f"cmd /c echo a ^& {T}", "cmd /c |": f"cmd /c echo y ^| {T}", "cmd /c >": r"cmd /c echo x ^> .git\hooks\pre-commit", "cmd /k": f"cmd /k echo a ^& {T}", "start cmd": f'start "" /b cmd /c echo a ^& {T}', "switches": f"cmd.exe /q/d /c echo a ^&^& {T}",
    "comspec": f"%COMSPEC% /c echo a ^& {T}", "glued": f"cmd/c echo a ^& {T}", "quoted": f'"%SystemRoot%\\System32\\cmd.exe" /c echo a ^& {T}', "cmd in cmd": f"cmd /c cmd /c echo a ^^^& {T}", "powershell": f"powershell -Command echo a ^| {T}", "after if": f"if 1==1 (cmd /c echo a ^& {T})",
    "a name with a space": "set A =schtasks\n%A % /create /tn x", "that adds": "set A =sch\nset A =%A %tasks\n%A % /create /tn x", "beside the one without": "set A=schtasks\nset A =echo\n%A% /create /tn x"}


@pytest.mark.parametrize("name", list(LAST))
def test_signs_for_the_next_shell_and_names_with_a_space(make, name):
    assert verdict(make, "s.bat", {"s.bat": "@echo off\n" + LAST[name] + "\n"}) == ("ask", "system")


@pytest.mark.parametrize("text", [r"call echo x ^> .git\hooks\pre-commit", f"echo cmd /c echo a ^& {T}", "cmd /c echo a ^& echo b", "cmd /c dir ^| findstr a", f"echo a ^& {T}", "powershell -Command Get-ChildItem ^| Measure-Object"])
def test_other_escaped_signs_stay_letters(make, text):
    assert verdict(make, "s.bat", {"s.bat": "@echo off\n" + text + "\n"})[0] == "allow"


@pytest.mark.parametrize("line", ["set X=%X:y=y%", "set X=%X:~0%", "set X=!X:y=y!", "set X=%X%y", "set Z=%X:~0,1%", "cmd /c "])
def test_work_on_a_long_value_is_charged(line):
    t = time.perf_counter()
    test_a_long_one_is_read_in_time_by_its_length("setlocal enabledelayedexpansion\nset X=" + "y" * 30000 + "\n" + (line + "\n") * (160_000 // len(line)))
    assert time.perf_counter() - t < 3

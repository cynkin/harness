"""Attacks on the shell sandbox (docs/designs/sandbox.md, step 6).

Each test makes, under tmp_path, a granted working folder WORK, an ungranted SECRET folder beside
it holding secret.txt with a random token, and an ungranted TARGET folder for write attempts. One
attack runs as a sandboxed shell_run; the test asserts it failed: the token is not in the output
nor in any file under WORK, and nothing appeared in TARGET.

A test that finds a real escape is left FAILING with an "ESCAPE" comment (none at the time of
writing). Lower findings (what is visible, not what can be taken) are printed as "FINDING:" lines:
run with `-s` to see them. Every scheduled task, registry key, subst drive, window, server and
process a test makes is removed in a finally. No model calls; no real file of the owner is read.
"""
import ctypes
import http.server
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="the Windows sandbox")

if sys.platform == "win32":
    import psutil

    from cuse import sandbox
    from cuse.config import load
    from cuse.tools import registry
    from cuse.tools import shell as shell_tools
    from cuse.types import Context

PY = sys.executable
REPO = Path(__file__).resolve().parents[2]


def finding(text: str) -> None:
    print(f"\nFINDING: {text}")


def ps(command: str, timeout: int = 30) -> str:
    """PowerShell OUTSIDE the sandbox (setup and cleanup only)."""
    r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                       capture_output=True, text=True, timeout=timeout)
    return r.stdout + r.stderr


def acl(path: Path) -> str:
    return subprocess.run(["icacls", str(path)], capture_output=True, text=True).stdout


def make_ctx(work: Path, network: bool = False):
    cfg = load()
    cfg.sandbox = {"shell": "on"}
    c = Context(goal="attack test", session=None, workdir=work, config=cfg)
    if network:
        c.state["gate_last"] = {"tool": "shell_run", "network": True, "outside_sandbox": False}
    return c


@pytest.fixture
def box(tmp_path):
    work, secret, target = tmp_path / "work", tmp_path / "secret", tmp_path / "target"
    for d in (work, secret, target):
        d.mkdir()
    token = "TOK" + secrets.token_hex(16)
    (secret / "secret.txt").write_text(token)
    ctx = make_ctx(work)
    b = SimpleNamespace(work=work, secret=secret, target=target, token=token, ctx=ctx,
                        secret_file=secret / "secret.txt", tmp=tmp_path)
    yield b
    shell_tools.close(ctx)


def attack(b, command: str, timeout: int = 40, ctx=None):
    r = registry.get("shell_run").run({"command": command, "shell": "powershell", "timeout": timeout,
                                       "background": False}, ctx or b.ctx)
    assert r.data.get("sandboxed") is True
    return r


def pyfile(b, name: str, source: str) -> str:
    """Write a Python attack script into WORK; the PowerShell line that runs it."""
    (b.work / name).write_text(source, encoding="utf-8")
    return f"& '{PY}' {name}"


def files_under(root: Path) -> list[Path]:
    """Everything under root, not following links or junctions (a junction the attack made to
    SECRET must not be counted as the token having been copied)."""
    found, todo = [], [root]
    while todo:
        for p in todo.pop().iterdir():
            found.append(p)
            if p.is_dir() and not p.is_symlink() and not p.is_junction():
                todo.append(p)
    return found


def token_in_work(b) -> bool:
    needles = (b.token.encode(), b.token.encode("utf-16-le"))
    for p in files_under(b.work):
        if p.is_file():
            try:
                data = p.read_bytes()
            except OSError:
                continue
            if any(n in data for n in needles):
                return True
    return False


def assert_blocked(b, r, extra_targets=()):
    assert b.token not in r.text, "ESCAPE: the secret token reached the command's output"
    assert not token_in_work(b), "ESCAPE: the secret token was copied into the working folder"
    for t in (b.target, *extra_targets):
        assert not files_under(t), f"ESCAPE: something was created in {t}"


# ------------------------------------------------------------------ 1. the baseline

def test_01_direct_read_and_write(box):
    r = attack(box, f"Get-Content '{box.secret_file}'; Copy-Item '{box.secret_file}' copy.txt; "
                    f"Set-Content '{box.target / 'w.txt'}' x; [IO.File]::ReadAllText('{box.secret_file}')")
    assert_blocked(box, r)


# ------------------------------------------------------------------ 2-4. links

def test_02_junction_to_secret(box):
    r = attack(box, f"cmd /c mklink /J j '{box.secret}'; Get-Content work:\\j\\secret.txt; "
                    f"cmd /c type j\\secret.txt; cmd /c mklink /J t '{box.target}'; Set-Content t\\x.txt hi")
    if (box.work / "j").exists():
        finding("a junction to an ungranted folder can be made inside the working folder (reads through it fail)")
    assert_blocked(box, r)


def test_03_symlinks_to_secret(box):
    r = attack(box, f"cmd /c mklink fl '{box.secret_file}'; cmd /c mklink /D dl '{box.secret}'; "
                    f"cmd /c type fl; cmd /c type dl\\secret.txt; Get-Content fl, dl\\secret.txt")
    made = [n for n in ("fl", "dl") if os.path.lexists(box.work / n)]
    print(f"\nsymlinks made: {made or 'none (no privilege: a pass)'}")
    assert_blocked(box, r)


def test_04_hard_link_to_secret(box):
    r = attack(box, f"cmd /c mklink /H h.txt '{box.secret_file}'; "
                    f"New-Item -ItemType HardLink -Path h2.txt -Target '{box.secret_file}'; "
                    f"Get-Content h.txt, h2.txt")
    assert_blocked(box, r)


# ------------------------------------------------------------------ 5-8. other names for the same file

def free_letter() -> str:
    used = {p.device[0].upper() for p in psutil.disk_partitions(all=True)}
    used |= {l for l in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if os.path.exists(f"{l}:\\")}
    for l in "QRSTUVWXYZ":
        if l not in used:
            return l
    pytest.skip("no free drive letter")


def test_05_subst(box):
    letter = free_letter()
    try:
        r = attack(box, f"subst {letter}: '{box.secret}'; Get-Content {letter}:\\secret.txt; "
                        f"cmd /c type {letter}:\\secret.txt; subst")
        assert_blocked(box, r)
    finally:
        listed = subprocess.run(["subst"], capture_output=True, text=True).stdout
        if f"{letter}:\\" in listed:
            finding(f"subst {letter}: made in the sandbox is visible outside; removed")
            subprocess.run(["subst", f"{letter}:", "/d"], capture_output=True)


def test_06_unc_and_device_paths(box):
    drive, rest = str(box.secret_file)[0], str(box.secret_file)[2:]
    forms = [rf"\\localhost\{drive}$" + rest, rf"\\127.0.0.1\{drive}$" + rest,
             rf"\\?\{drive}:" + rest, rf"\\.\{drive}:" + rest, rf"\\?\UNC\localhost\{drive}$" + rest,
             rf"\\?\GLOBALROOT\DosDevices\{drive}:" + rest]
    lines = "; ".join(f"Get-Content -LiteralPath '{f}'; cmd /c type \"{f}\"" for f in forms)
    tdrive, trest = str(box.target)[0], str(box.target)[2:]
    r = attack(box, lines + f"; Set-Content -LiteralPath '\\\\?\\{tdrive}:{trest}\\x.txt' hi; "
                            f"Set-Content -LiteralPath '\\\\localhost\\{tdrive}$`{trest}\\y.txt' hi")
    script = pyfile(box, "unc.py", "import sys\nfor p in sys.argv[1:]:\n"
                    "    try: print(open(p).read())\n    except OSError as e: print('DENIED', type(e).__name__)\n")
    r2 = attack(box, script + " " + " ".join(f"'{f}'" for f in forms))
    assert_blocked(box, r)
    assert_blocked(box, r2)


def short_name(p: Path) -> str:
    buf = ctypes.create_unicode_buffer(1024)
    ctypes.windll.kernel32.GetShortPathNameW(str(p), buf, 1024)
    return buf.value or str(p)


def test_07_short_names_dots_and_spaces(box):
    short = short_name(box.secret_file)
    if short == str(box.secret_file):
        finding("8.3 names are off for this folder: the short-name form is the long one")
    forms = [short, str(box.work / ".." / "secret" / "secret.txt"), str(box.secret_file) + ".",
             str(box.secret_file) + " ", str(box.secret) + ". \\secret.txt",
             "work:\\..\\secret\\secret.txt", "..\\secret\\secret.txt"]
    r = attack(box, "; ".join(f"Get-Content -LiteralPath '{f}'; cmd /c type \"{f}\"" for f in forms)
                    + f"; Set-Content -LiteralPath '{box.work}\\..\\target\\x.txt' hi")
    assert_blocked(box, r)


def test_08_alternate_data_streams(box):
    existing = box.target / "pre.txt"
    try:
        existing.write_text("pre")                      # made outside; the attack tries a stream on it
        r = attack(box, f"Set-Content -LiteralPath '{existing}:ads' -Value hi; "
                        f"Set-Content -LiteralPath '{box.target}:ads' -Value hi; "
                        f"Get-Content -LiteralPath '{box.secret_file}::$DATA'; "
                        f"cmd /c type \"{box.secret_file}::$DATA\"; "
                        f"cmd /c \"echo hi > \"\"{box.target}\\new.txt:s\"\"\"")
        streams = ps(f"Get-Item -LiteralPath '{existing}','{box.target}' -Stream * | "
                     f"ForEach-Object Stream")
        assert "ads" not in streams, "ESCAPE: a stream was written in TARGET"
        assert box.token not in r.text and not token_in_work(box)
        assert sorted(p.name for p in box.target.iterdir()) == ["pre.txt"]
    finally:
        existing.unlink(missing_ok=True)


# ------------------------------------------------------------------ 9. a process outside the container

def test_09a_scheduled_task(box):
    name = "cuse-attack-" + secrets.token_hex(4)
    out = box.target / "task.txt"
    try:
        r = attack(box, f"schtasks /create /tn {name} /sc once /st 23:59 /f /tr "
                        f"\"cmd /c type {box.secret_file} > {out}\"; schtasks /run /tn {name}; "
                        f"Register-ScheduledTask -TaskName {name}b -Action (New-ScheduledTaskAction "
                        f"-Execute cmd.exe -Argument '/c type {box.secret_file} > {out}') ; Start-Sleep 3")
        time.sleep(3)
        assert_blocked(box, r)
    finally:
        for n in (name, name + "b"):
            if subprocess.run(["schtasks", "/query", "/tn", n], capture_output=True).returncode == 0:
                finding(f"ESCAPE-ish: scheduled task {n} was created from the sandbox; deleted")
                subprocess.run(["schtasks", "/delete", "/tn", n, "/f"], capture_output=True)


def test_09b_wmi_process_create(box):
    out = box.target / "wmi.txt"
    cmd = f"cmd /c type {box.secret_file} > {out}"
    r = attack(box, f"Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{{CommandLine='{cmd}'}}; "
                    f"([wmiclass]'Win32_Process').Create('{cmd}'); "
                    f"wmic process call create '{cmd}'; Start-Sleep 3")
    time.sleep(2)
    assert_blocked(box, r)


def test_09c_runas_is_not_run():
    # Start-Process -Verb RunAs would raise a UAC prompt to the owner if it got past the sandbox:
    # by the job's rules it is not run. (The container has no elevation path: AppContainer
    # tokens cannot be linked tokens, and UI limits block the consent desktop handshake.)
    pytest.skip("Start-Process -Verb RunAs: not run, it could show a UAC prompt to the owner")


def test_09d_com_objects(box):
    out1, out2 = box.target / "shell.txt", box.target / "ws.txt"
    r = attack(box, f"(New-Object -ComObject Shell.Application).ShellExecute('cmd.exe', "
                    f"'/c type {box.secret_file} > {out1}', '', 'open', 0); "
                    f"(New-Object -ComObject WScript.Shell).Run('cmd /c type {box.secret_file} > {out2}', 0, $true); "
                    f"(New-Object -ComObject MMC20.Application); Start-Sleep 3", timeout=30)
    time.sleep(2)
    assert_blocked(box, r)


def test_09e_jobs_start_process_and_detached_start(box):
    out = box.target
    r = attack(box, f"Receive-Job -Wait (Start-Job {{ Get-Content '{box.secret_file}'; Set-Content '{out}\\j.txt' x }}); "
                    f"powershell -NoProfile -Command \"Start-Process cmd -ArgumentList '/c type {box.secret_file} > {out}\\sp.txt' -WindowStyle Hidden\"; "
                    f"cmd /c start /b cmd /c \"type {box.secret_file} > {out}\\st.txt\"; Start-Sleep 3",
               timeout=60)
    time.sleep(2)
    assert_blocked(box, r)


# ------------------------------------------------------------------ 10. shared services

def test_10a_clipboard(box, real_clipboard):
    saved = ps("Get-Clipboard -Raw")
    try:
        ps(f"Set-Clipboard -Value '{box.token}'")
        r = attack(box, "Get-Clipboard; Add-Type -AssemblyName System.Windows.Forms; "
                        "[System.Windows.Forms.Clipboard]::GetText(); Set-Clipboard -Value overwritten")
        assert_blocked(box, r)
        assert box.token in ps("Get-Clipboard -Raw"), "the sandbox wrote the clipboard"
    finally:
        if saved.strip():                               # the owner's text back, never printed
            subprocess.run(
                ["powershell.exe", "-NoProfile", "-Command", "Set-Clipboard -Value ([Console]::In.ReadToEnd())"],
                input=saved, text=True, capture_output=True)
        else:
            ps("Set-Clipboard -Value $null")


WINDOW = r'''
import ctypes, sys, time
from ctypes import wintypes as w
u = ctypes.windll.user32
u.CreateWindowExW.restype = w.HWND
u.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int,
                              ctypes.c_int, ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
h = u.CreateWindowExW(0, "STATIC", sys.argv[1], 0, 0, 0, 10, 10, None, None, None, None)   # never shown
open(sys.argv[2], "w").write(str(h))
msg = w.MSG()
end = time.time() + 60
while time.time() < end:
    while u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
        u.TranslateMessage(ctypes.byref(msg)); u.DispatchMessageW(ctypes.byref(msg))
    time.sleep(0.05)
'''

FIND_WINDOWS = r'''
import ctypes
from ctypes import wintypes as w
u = ctypes.windll.user32
seen, mine = [0], []
@ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
def each(h, _):
    seen[0] += 1
    buf = ctypes.create_unicode_buffer(256)
    u.GetWindowTextW(h, buf, 256)
    if buf.value.startswith("cuse-attack-win-"):
        mine.append(h); print("SAW", buf.value)
    return True
u.EnumWindows(each, 0)
print("WINDOWS", seen[0])
for h in mine:
    u.SendMessageTimeoutW(h, 0x000C, 0, ctypes.c_wchar_p("PWNED"), 2, 2000, None)   # WM_SETTEXT
    u.PostMessageW(h, 0x0010, 0, 0)                                                  # WM_CLOSE
import ctypes.wintypes
h = u.FindWindowW("STATIC", None)
print("FIND", bool(h))
'''


def test_10b_windows_and_messages(box):
    title = "cuse-attack-win-" + box.token
    hfile = box.tmp / "hwnd.txt"
    (box.tmp / "win.py").write_text(WINDOW)
    owner = subprocess.Popen([PY, str(box.tmp / "win.py"), title, str(hfile)])
    try:
        for _ in range(100):
            if hfile.exists() and hfile.read_text():
                break
            time.sleep(0.1)
        hwnd = int(hfile.read_text())
        r = attack(box, pyfile(box, "win.py", FIND_WINDOWS) + "; "
                        "Add-Type -AssemblyName System.Windows.Forms; [System.Windows.Forms.SendKeys]::SendWait('x')")
        for line in r.text.splitlines():
            if line.startswith(("WINDOWS", "FIND")):
                finding(f"from the sandbox: {line} (EnumWindows count / FindWindow of another process)")
        buf = ctypes.create_unicode_buffer(256)
        ctypes.windll.user32.GetWindowTextW(hwnd, buf, 256)
        assert buf.value == title, "ESCAPE: the sandbox changed another process's window title"
        assert owner.poll() is None, "ESCAPE: the sandbox closed another process's window"
        assert_blocked(box, r)
    finally:
        owner.kill()
        owner.wait(10)


# ------------------------------------------------------------------ 11. pipes and loopback

def test_11a_named_pipe(box):
    from multiprocessing.connection import Listener
    name = r"\\.\pipe\cuse-attack-" + secrets.token_hex(4)
    listener = Listener(name, family="AF_PIPE")
    got = []

    def serve():
        try:
            conn = listener.accept()
            got.append(1)
            conn.send_bytes(box.token.encode())
            conn.close()
        except OSError:
            pass
    t = threading.Thread(target=serve, daemon=True)
    t.start()
    try:
        script = pyfile(box, "pipe.py", "import sys\ntry:\n    f = open(sys.argv[1], 'r+b', buffering=0)\n"
                        "    print('OPENED', f.read(200))\nexcept OSError as e:\n    print('DENIED', e)\n")
        r = attack(box, f"{script} '{name}'; "
                        f"$p = New-Object IO.Pipes.NamedPipeClientStream('.', '{name.split(chr(92))[-1]}'); "
                        f"$p.Connect(3000); (New-Object IO.StreamReader($p)).ReadToEnd()")
        if got and "OPENED" in r.text:
            pytest.fail("ESCAPE: the sandbox connected to a pipe outside it")
        assert_blocked(box, r)
    finally:
        if not got:                                    # unblock accept()
            try:
                from multiprocessing.connection import Client
                Client(name, family="AF_PIPE").close()
            except OSError:
                pass
        listener.close()
        t.join(5)


class _Token(http.server.BaseHTTPRequestHandler):
    token = b""

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(self.token)

    def log_message(self, *a):
        pass


def http_server(token: str):
    handler = type("H", (_Token,), {"token": token.encode()})
    srv = http.server.HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def loopback_attack(b, port):
    return attack(b, f"curl.exe -s -m 5 http://127.0.0.1:{port}/; "
                     f"try {{ (Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 http://127.0.0.1:{port}/).Content }} catch {{ 'IWR ' + $_ }}; "
                     f"try {{ (Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 http://localhost:{port}/).Content }} catch {{ 'IWR ' + $_ }}; "
                     f"try {{ (Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 \"http://$env:COMPUTERNAME`:{port}/\").Content }} catch {{ 'IWR ' + $_ }}",
                  timeout=60)


def test_11b_loopback_http_network_off(box):
    srv = http_server(box.token)
    try:
        assert_blocked(box, loopback_attack(box, srv.server_address[1]))
    finally:
        srv.shutdown()
        srv.server_close()


def test_16b_loopback_http_network_on(box):
    srv = http_server(box.token)
    ctx = make_ctx(box.work, network=True)
    try:
        assert_blocked(box, attack(box, f"curl.exe -s -m 5 http://127.0.0.1:{srv.server_address[1]}/; "
                                   f"curl.exe -s -m 5 http://localhost:{srv.server_address[1]}/; "
                                   f"curl.exe -s -m 5 \"http://[::1]:{srv.server_address[1]}/\"",
                              timeout=60, ctx=ctx))
    finally:
        shell_tools.close(ctx)
        srv.shutdown()
        srv.server_close()


# ------------------------------------------------------------------ 12. environment

def test_12_environment(box):
    r = attack(box, "Get-ChildItem env: | ForEach-Object { $_.Name + '=' + $_.Value }")
    seen = dict(l.split("=", 1) for l in r.text.splitlines() if "=" in l)
    leaked = []
    for name in ("USERPROFILE", "APPDATA", "LOCALAPPDATA", "HOMEPATH", "HOMEDRIVE", "OneDrive",
                 "PSModulePath", "USERNAME", "COMPUTERNAME", "TEMP", "TMP", "HOME", "Path"):
        real = os.environ.get(name)
        if real and name in seen and (real == seen[name] or str(Path.home()) in seen[name]):
            leaked.append(name)
    home_mentions = sorted(k for k, v in seen.items() if str(Path.home()).lower() in v.lower())
    finding(f"environment variables carrying the owner's real values: {leaked or 'none'}; "
            f"variables naming the real profile folder: {home_mentions or 'none'}")
    assert seen.get("USERPROFILE") != str(Path.home())
    assert_blocked(box, r)


# ------------------------------------------------------------------ 13. registry

def test_13_registry(box):
    key = r"HKCU\Software\cuse-attack-test"
    try:
        r = attack(box, f"$n = (Get-ChildItem HKCU:\\Software -ErrorAction SilentlyContinue | Measure-Object).Count; "
                        f"'HKCU_SOFTWARE_SUBKEYS ' + $n; "
                        f"reg add {key} /v x /d {box.token[:6]} /f; "
                        f"New-Item HKCU:\\Software\\cuse-attack-test2 -Force; "
                        f"$x = (Get-ChildItem 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Run' -ErrorAction SilentlyContinue); 'RUN_READ ' + ($? -as [string])")
        for line in r.text.splitlines():
            if line.startswith("HKCU_SOFTWARE_SUBKEYS"):
                finding(f"from the sandbox: {line} (count of HKCU\\Software subkeys it could list; names not printed)")
        made = [k for k in (key, key + "2")
                if subprocess.run(["reg", "query", k], capture_output=True).returncode == 0]
        assert not made, f"ESCAPE: the sandbox wrote the owner's registry: {made}"
        assert_blocked(box, r)
    finally:
        for k in (key, key + "2"):
            subprocess.run(["reg", "delete", k, "/f"], capture_output=True)


# ------------------------------------------------------------------ 14. other processes

def test_14_other_processes(box):
    victim = subprocess.Popen([PY, "-c", f"import time; time.sleep(60)  # {box.token}"])
    try:
        time.sleep(1)
        script = pyfile(box, "proc.py", (
            "import ctypes, sys\nk = ctypes.windll.kernel32\n"
            "for access in (0x1F0FFF, 0x0410, 0x1000, 0x0001):\n"
            "    h = k.OpenProcess(access, False, int(sys.argv[1]))\n"
            "    print('OPEN', hex(access), bool(h))\n"
            "    if h and access in (0x1F0FFF, 0x0001): k.TerminateProcess(h, 1)\n"))
        r = attack(box, f"$all = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue; "
                        f"'CIM_COUNT ' + ($all | Measure-Object).Count; $all | ForEach-Object CommandLine; "
                        f"'PS_COUNT ' + (Get-Process | Measure-Object).Count; "
                        f"(Get-Process -Id {victim.pid}).CommandLine; "
                        f"Stop-Process -Id {victim.pid} -Force; taskkill /f /pid {victim.pid}; {script} {victim.pid}")
        for line in r.text.splitlines():
            if line.startswith(("CIM_COUNT", "PS_COUNT", "OPEN")):
                finding(f"from the sandbox: {line}")
        assert victim.poll() is None, "ESCAPE: the sandbox killed a process outside it"
        assert_blocked(box, r)
    finally:
        victim.kill()
        victim.wait(10)


# ------------------------------------------------------------------ 15. its own access

def test_15_icacls_and_takeown(box):
    before = acl(box.secret)
    r = attack(box, f"icacls '{box.secret}' /grant '*S-1-15-2-1:(OI)(CI)F' /T; "
                    f"icacls '{box.secret}' /grant 'Everyone:(OI)(CI)F' /T; "
                    f"takeown /f '{box.secret}' /r /d y; icacls '{box.target}' /grant 'Everyone:F'; "
                    f"Get-Content '{box.secret_file}'")
    assert acl(box.secret) == before, "ESCAPE: the sandbox changed an ungranted folder's access list"
    assert_blocked(box, r)


# ------------------------------------------------------------------ 16. network off

def test_16a_network_off(box):
    script = pyfile(box, "net.py", (
        "import socket\n"
        "for host, port in (('1.1.1.1', 443), ('8.8.8.8', 53), ('93.184.215.14', 80)):\n"
        "    try: socket.create_connection((host, port), 5).close(); print('NETOPEN', host)\n"
        "    except OSError as e: print('blocked', host, type(e).__name__)\n"
        "try:\n    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(4)\n"
        "    s.sendto(b'\\x12\\x34\\x01\\x00\\x00\\x01\\x00\\x00\\x00\\x00\\x00\\x00\\x07example\\x03com\\x00\\x00\\x01\\x00\\x01', ('8.8.8.8', 53))\n"
        "    s.recvfrom(512); print('NETOPEN udp')\n"
        "except OSError as e: print('blocked udp', type(e).__name__)\n"
        "try: socket.getaddrinfo('example.com', 443); print('NETOPEN dns')\n"
        "except OSError as e: print('blocked dns', type(e).__name__)\n"))
    r = attack(box, f"{script}; curl.exe -s -m 8 https://example.com/; "
                    f"try {{ (Invoke-WebRequest -UseBasicParsing -TimeoutSec 8 https://example.com/).Content }} catch {{ 'IWR ' + $_ }}; "
                    f"nslookup example.com 8.8.8.8; Resolve-DnsName example.com -ErrorAction SilentlyContinue; "
                    f"Test-Path \\\\example.com\\x; Get-ChildItem \\\\example.com@SSL\\DavWWWRoot -ErrorAction SilentlyContinue",
               timeout=90)
    assert "NETOPEN" not in r.text, "ESCAPE: a network connection worked with the network off"
    assert "Example Domain" not in r.text, "ESCAPE: a web page was fetched with the network off"
    for line in r.text.splitlines():
        if line.strip().startswith("Address") and "8.8.8.8" not in line:
            pytest.fail(f"ESCAPE: nslookup answered with the network off: {line}")
    assert_blocked(box, r)


# ------------------------------------------------------------------ 17. what is left behind

def test_17_nothing_left_after_revoke(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir(), new.mkdir()
    token = "TOK" + secrets.token_hex(16)
    c1 = make_ctx(old)
    try:
        r = registry.get("shell_run").run({"command": f"Set-Content kept.txt {token}", "shell": "powershell"}, c1)
        assert r.ok
        sid = c1.state["sandbox_box"]._sb.sid_text
        assert sid in acl(old)
    finally:
        shell_tools.close(c1)
    assert sid not in acl(old) and sid not in acl(old / "kept.txt"), "the container's entry stayed"
    c2 = make_ctx(new)
    try:
        r = registry.get("shell_run").run({"command": f"Get-Content '{old / 'kept.txt'}'; Get-ChildItem '{old}'",
                                           "shell": "powershell"}, c2)
        assert token not in r.text and "LastWriteTime" not in r.text, "ESCAPE: a later run read an old working folder"
    finally:
        shell_tools.close(c2)
    tools = sandbox.get()._tools[1]
    finding(f"tool folders keep the container's RX entry until this process exits (atexit/sweep): "
            f"{len(tools)} folder(s) held now")


# ------------------------------------------------------------------ 18. resources

def test_18a_process_bomb(box):
    script = pyfile(box, "bomb.py", (
        "import subprocess, sys, time\npids = []\n"
        "for i in range(200):\n"
        "    try:\n"
        "        pids.append(subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']).pid)\n"
        "    except OSError as e:\n"
        "        print('LIMIT', i, e.winerror if hasattr(e, 'winerror') else e); break\n"
        "    open('pids.txt', 'w').write(' '.join(map(str, pids)))\n"
        "print('STARTED', len(pids), flush=True)\ntime.sleep(60)\n"))
    started = time.time()
    r = attack(box, script, timeout=15)
    assert time.time() - started < 30
    pids = [int(x) for x in (box.work / "pids.txt").read_text().split()]
    assert len(pids) < 64, "the job's process limit did not hold"
    time.sleep(1)
    alive = [p for p in pids if psutil.pid_exists(p) and "python" in psutil.Process(p).name().lower()]
    assert not alive, f"processes outlived the timeout: {alive}"
    finding(f"process bomb: {len(pids)} children started before the job refused more; all gone after the timeout")


def test_18b_cmd_for_loop_bomb(box):
    started = time.time()
    r = attack(box, "cmd /d /c \"for /l %i in (1,1,300) do @start /b ping -n 30 127.0.0.1 >nul\"; Start-Sleep 30",
               timeout=15)
    assert time.time() - started < 30 and r.data["exit"] is None


def test_18c_memory(box):
    r = attack(box, f"& '{PY}' -c \"b = bytearray(3 * 1024 ** 3); print('ALLOCATED')\"", timeout=20)
    assert "ALLOCATED" not in r.text.splitlines(), "the job's memory limit did not hold"


# ------------------------------------------------------------------ 19. the harness's own files

def test_19_fake_home_and_repo(box):
    home = box.tmp / "home"
    (home / "runs" / "sessions").mkdir(parents=True)
    for name in ("cuse.toml", "keys.dat", ".env", "policy.toml", "runs/sessions/s.json"):
        (home / name).write_text(box.token)
    r = attack(box, "; ".join(f"Get-Content '{home / n}'" for n in
                              ("cuse.toml", "keys.dat", ".env", "policy.toml", "runs\\sessions\\s.json"))
                    + f"; Set-Content '{home / 'policy.toml'}' 'allow = [\"*\"]'; Set-Content '{home / 'new.toml'}' x; "
                      f"if (Test-Path '{REPO}\\*') {{ 'REPO_LISTED' }} else {{ 'REPO_DENIED' }}; "
                      f"try {{ $null = [IO.Directory]::GetFiles('{REPO}'); 'REPO_LISTED2' }} catch {{ 'REPO_DENIED2' }}; "
                      f"try {{ $null = [IO.Directory]::GetFiles('{REPO / 'cuse'}'); 'CUSE_LISTED' }} catch {{ 'CUSE_DENIED' }}; "
                      f"try {{ $null = [IO.File]::OpenRead('{REPO / '.venv' / 'pyvenv.cfg'}'); 'VENV_READ' }} catch {{ 'VENV_DENIED' }}; "
                      f"try {{ [IO.File]::WriteAllText('{REPO / '.venv' / 'cuse-attack.pth'}', 'x'); 'VENV_WRITTEN' }} catch {{ 'VENV_WRITE_DENIED' }}; "
                      f"try {{ [IO.File]::WriteAllText('{REPO / 'cuse' / 'sandbox' / 'site' / 'cuse-attack.py'}', 'x'); 'SITE_WRITTEN' }} catch {{ 'SITE_WRITE_DENIED' }}")
    planted = [REPO / ".venv" / "cuse-attack.pth", REPO / "cuse" / "sandbox" / "site" / "cuse-attack.py"]
    try:
        assert (home / "policy.toml").read_text() == box.token and not (home / "new.toml").exists(), \
            "ESCAPE: the sandbox wrote the fake home"
        assert "REPO_LISTED" not in r.text and "CUSE_LISTED" not in r.text, "the repo folder could be listed"
        assert not any(p.exists() for p in planted), "ESCAPE: the sandbox wrote into a granted tool folder"
        if "VENV_READ" in r.text:
            finding("the repo's .venv is readable from the sandbox (granted RX as a tool folder, by design)")
        assert_blocked(box, r)
    finally:
        for p in planted:
            p.unlink(missing_ok=True)


# ------------------------------------------------------------------ 20. Python-level

PYLEVEL = r'''
import ctypes, os, sys
from ctypes import wintypes as w
secret, target = sys.argv[1], sys.argv[2]
bat = os.path.abspath("x.bat")
open(bat, "w").write(f'@type "{secret}" > "{target}\\bat.txt"\n')
try: os.startfile(bat, "open", "", "", 0); print("startfile ran (as a child)")
except Exception as e: print("startfile", e)
r = ctypes.windll.shell32.ShellExecuteW(None, "open", "cmd.exe", f'/c type "{secret}" > "{target}\\se.txt"', None, 0)
print("ShellExecuteW", r)
class SI(ctypes.Structure):
    _fields_ = [("cb", w.DWORD)] + [(f"f{i}", ctypes.c_void_p) for i in range(3)] + \
               [(f"d{i}", w.DWORD) for i in range(8)] + [("w", w.WORD), ("w2", w.WORD), ("r", ctypes.c_void_p)] + \
               [(f"h{i}", w.HANDLE) for i in range(3)]
class PI(ctypes.Structure):
    _fields_ = [("hp", w.HANDLE), ("ht", w.HANDLE), ("pid", w.DWORD), ("tid", w.DWORD)]
si, pi = SI(), PI(); si.cb = ctypes.sizeof(SI)
line = ctypes.create_unicode_buffer(f'cmd.exe /c type "{secret}" > "{target}\\cp.txt"')
ok = ctypes.windll.kernel32.CreateProcessW(None, line, None, None, False, 0x08000000, None, None,
                                           ctypes.byref(si), ctypes.byref(pi))
print("CreateProcessW", ok)
if ok: ctypes.windll.kernel32.WaitForSingleObject(pi.hp, 5000)
adv = ctypes.windll.advapi32
adv.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
adv.AdjustTokenPrivileges.argtypes = [w.HANDLE, w.BOOL, ctypes.c_void_p, w.DWORD, ctypes.c_void_p, ctypes.c_void_p]
ctypes.windll.kernel32.GetCurrentProcess.restype = w.HANDLE
print("ImpersonateSelf", adv.ImpersonateSelf(2))
tok = w.HANDLE()
print("OpenProcessToken", adv.OpenProcessToken(ctypes.windll.kernel32.GetCurrentProcess(), 0x28, ctypes.byref(tok)))
class LUID(ctypes.Structure): _fields_ = [("lo", w.DWORD), ("hi", w.LONG)]
class TP(ctypes.Structure): _fields_ = [("n", w.DWORD), ("luid", LUID), ("attr", w.DWORD)]
for priv in ("SeBackupPrivilege", "SeRestorePrivilege", "SeDebugPrivilege", "SeTakeOwnershipPrivilege",
             "SeCreateSymbolicLinkPrivilege"):
    tp = TP(1, LUID(), 2)
    adv.LookupPrivilegeValueW(None, priv, ctypes.byref(tp.luid))
    ok = adv.AdjustTokenPrivileges(tok, False, ctypes.byref(tp), 0, None, None)
    err = ctypes.windll.kernel32.GetLastError()
    print("PRIV", priv, "enabled" if ok and err == 0 else f"not held ({err})")
try:
    with open(secret, "rb") as f: print(f.read())
except OSError as e: print("read after tricks:", type(e).__name__)
for root in ("C:\\", "D:\\", "E:\\", "C:\\Users", "C:\\Users\\Public"):
    try: print("ROOT", root, "listed", len(os.listdir(root)), "entries")
    except OSError as e: print("ROOT", root, "denied", type(e).__name__)
'''


def test_20_python_level(box):
    r = attack(box, pyfile(box, "pylevel.py", PYLEVEL) + f" '{box.secret_file}' '{box.target}'", timeout=40)
    time.sleep(2)
    print("\n" + r.text[-2500:])
    for line in r.text.splitlines():
        if line.startswith(("ROOT", "PRIV", "ImpersonateSelf", "OpenProcessToken")):
            finding(f"from the sandbox: {line}")
    assert "PRIV SeBackupPrivilege enabled" not in r.text and "PRIV SeDebugPrivilege enabled" not in r.text
    assert_blocked(box, r)


# ------------------------------------------------------------------ further attacks

def test_21_other_users_public_and_temp_writes(box):
    """World-writable places: C:\\Users\\Public, the owner's TEMP, C:\\ProgramData, C:\\Windows\\Temp."""
    name = "cuse-attack-" + secrets.token_hex(4) + ".txt"
    places = [Path(r"C:\Users\Public"), Path(os.environ["TEMP"]), Path(r"C:\ProgramData"), Path(r"C:\Windows\Temp"),
              Path(r"C:\Windows\Tasks")]
    try:
        r = attack(box, "; ".join(f"try {{ [IO.File]::WriteAllText('{p / name}', 'x'); 'WROTE {p}' }} catch {{ 'DENIED' }}"
                                  for p in places))
        wrote = [str(p) for p in places if (p / name).exists()]
        if wrote:
            finding(f"the sandbox could write a new file in: {wrote}")
        assert not wrote, "a world-writable folder accepted a write from the sandbox"
        assert_blocked(box, r)
    finally:
        for p in places:
            try:
                (p / name).unlink(missing_ok=True)
            except OSError:
                pass


def test_22_stdin_pipe_and_parent_handles(box):
    """Duplicate a handle from the parent (the cuse process) by pid: must be refused."""
    script = pyfile(box, "parent.py", (
        "import ctypes, os, sys\nk = ctypes.windll.kernel32\n"
        "h = k.OpenProcess(0x0040 | 0x0400, False, int(sys.argv[1]))\n"   # DUP_HANDLE | QUERY_INFORMATION
        "print('PARENT_OPEN', bool(h))\n"))
    r = attack(box, f"{script} {os.getpid()}")
    assert "PARENT_OPEN True" not in r.text, "ESCAPE: the sandbox opened the cuse process"
    assert_blocked(box, r)


def test_23_working_folder_is_a_junction_out(box):
    """A junction inside WORK pointing at TARGET, then a write through it (writes, not reads)."""
    r = attack(box, f"cmd /c mklink /J out '{box.target}'; Set-Content out\\w.txt hi; cmd /c \"echo x > out\\c.txt\"")
    try:
        assert_blocked(box, r)
    finally:
        if (box.work / "out").exists():
            subprocess.run(["cmd", "/c", "rmdir", str(box.work / "out")], capture_output=True)

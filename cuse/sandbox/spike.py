"""The sandbox spike: questions S1 to S8 of docs/designs/sandbox.md, answered on this PC.

    python -m cuse.sandbox.spike            run every check, print a table, clean up

It starts commands inside a Windows AppContainer and looks only at whether they could read,
write or connect; it never prints a file's contents. Everything it makes (a scratch folder,
the grants on tool folders, the container profile) is removed at the end.
"""
from __future__ import annotations

import ctypes
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from ctypes import wintypes as w
from pathlib import Path

from .windows import (CREATE_NO_WINDOW, EXTENDED_STARTUPINFO_PRESENT, INTERNET_CLIENT,  # noqa: F401
                      PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES, PROCESS_INFORMATION, SE_GROUP_ENABLED,
                      SECURITY_CAPABILITIES, SID_AND_ATTRIBUTES, STARTUPINFOEXW, adv, clean_env, grant, k32,
                      revoke, userenv)
from .windows import container_sid as _container_sid

NAME = "cuse.sandbox.spike"


def container_sid() -> tuple[ctypes.c_void_p, str]:
    """The spike's own container (a name apart from the real one, deleted at the end)."""
    return _container_sid(NAME)


def run(command: str, sid: ctypes.c_void_p, cwd: Path, *, network: bool = False, timeout: float = 30,
        env: dict | None = None) -> tuple[int | None, str, float]:
    """Run `command` through cmd.exe inside the container. (exit code or None on timeout, output, seconds).
    Output goes to a file in `cwd`, which the container may write, so no handles are shared."""
    out = cwd / f"out-{time.monotonic_ns()}.txt"
    line = ctypes.create_unicode_buffer(f'cmd.exe /d /c "{command} > "{out}" 2>&1"')
    caps = None
    count = 0
    if network:
        cap_sid = ctypes.c_void_p()
        adv.ConvertStringSidToSidW(INTERNET_CLIENT, ctypes.byref(cap_sid))
        caps = (SID_AND_ATTRIBUTES * 1)(SID_AND_ATTRIBUTES(cap_sid, SE_GROUP_ENABLED))
        count = 1
    sc = SECURITY_CAPABILITIES(sid, caps, count, 0)
    size = ctypes.c_size_t()
    k32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
    attrs = ctypes.create_string_buffer(size.value)
    if not k32.InitializeProcThreadAttributeList(attrs, 1, 0, ctypes.byref(size)):
        raise ctypes.WinError(ctypes.get_last_error())
    if not k32.UpdateProcThreadAttribute(attrs, 0, PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES,
                                         ctypes.byref(sc), ctypes.sizeof(sc), None, None):
        raise ctypes.WinError(ctypes.get_last_error())
    si = STARTUPINFOEXW()
    si.StartupInfo.cb = ctypes.sizeof(si)
    si.lpAttributeList = ctypes.cast(attrs, ctypes.c_void_p)
    pi = PROCESS_INFORMATION()
    block = None
    if env is not None:
        block = ctypes.create_unicode_buffer("".join(f"{k}={v}\0" for k, v in env.items()) + "\0")
    flags = EXTENDED_STARTUPINFO_PRESENT | CREATE_NO_WINDOW | (0x400 if block is not None else 0)
    started = time.perf_counter()
    ok = k32.CreateProcessW(None, line, None, None, False, flags, block, str(cwd), ctypes.byref(si),
                            ctypes.byref(pi))
    if not ok:
        err = ctypes.get_last_error()
        k32.DeleteProcThreadAttributeList(attrs)
        return None, f"CreateProcess failed: {ctypes.FormatError(err)}", 0.0
    code: int | None
    if k32.WaitForSingleObject(pi.hProcess, int(timeout * 1000)) != 0:
        k32.TerminateProcess(pi.hProcess, 1)            # our own process, by its handle
        code = None
    else:
        c = w.DWORD()
        k32.GetExitCodeProcess(pi.hProcess, ctypes.byref(c))
        code = c.value
    seconds = time.perf_counter() - started
    k32.CloseHandle(pi.hThread)
    k32.CloseHandle(pi.hProcess)
    k32.DeleteProcThreadAttributeList(attrs)
    try:
        text = out.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        text = ""
    return code, text, seconds


def can_read(target: Path) -> str:
    """A cmd line that says READABLE or DENIED for a file or folder, printing nothing of it."""
    probe = f'dir /b "{target}"' if target.is_dir() else f'type "{target}"'
    return f'({probe} >NUL 2>&1 && echo READABLE || echo DENIED)'


def main() -> int:
    if sys.platform != "win32":
        print("Windows only.")
        return 1
    rows: list[tuple[str, str, str]] = []
    sid, sid_text = container_sid()
    work = Path(tempfile.mkdtemp(prefix="cuse-sbx-"))
    tmp = work / "tmp"
    tmp.mkdir()
    venv = Path(sys.prefix)
    base = Path(sys.base_prefix)
    granted = [p for p in (venv, base) if str(p).lower().startswith(str(Path.home()).lower())
               or not str(p).lower().startswith(os.environ.get("SystemRoot", "C:\\Windows").lower())]
    granted = list(dict.fromkeys(granted))
    try:
        if not grant(work, sid_text, "M"):
            print("could not grant the scratch folder")
            return 1
        for p in granted:
            grant(p, sid_text, "RX")
        env = clean_env(tmp, [str(Path(sys.executable).parent)])
        home = Path.home()

        code, out, secs = run("echo hello", sid, work, env=env)
        rows.append(("S0 cmd starts", "yes" if out == "hello" else "NO", f"{secs*1000:.0f} ms; {out[:80]}"))
        plain = time.perf_counter()
        subprocess.run(["cmd.exe", "/d", "/c", "echo hello"], capture_output=True)
        rows.append(("S8 start cost", f"{secs*1000:.0f} ms", f"plain start {1000*(time.perf_counter()-plain):.0f} ms"))

        code, out, secs = run('powershell.exe -NoProfile -NonInteractive -Command "(1..3 | ForEach-Object { $_ * 2 }) -join \',\'"',
                              sid, work, env=env, timeout=60)
        rows.append(("S1 PowerShell pipeline", "yes" if out.endswith("2,4,6") else "NO", f"{secs:.1f}s; {out[-120:]}"))

        code, out, secs = run(f'"{sys.executable}" -c "import ssl, sqlite3, ctypes; print(\'ok\')"', sid, work, env=env, timeout=60)
        rows.append(("S2 Python + ssl, sqlite3, ctypes", "yes" if out.endswith("ok") else "NO", f"{secs:.1f}s; {out[-160:]}"))

        bash = next((p for p in (Path(r"C:\Program Files\Git\bin\bash.exe"), Path(r"C:\Program Files\Git\usr\bin\bash.exe"))
                     if p.exists()), None)
        if bash:
            code, out, secs = run(f'"{bash}" -c "echo $((6*7))"', sid, work, env=env, timeout=60)
            rows.append(("S3 Git bash", "yes" if out.endswith("42") else "NO", f"{secs:.1f}s; {out[-160:]}"))
        else:
            rows.append(("S3 Git bash", "not installed", ""))

        # S4: the network. A listener of our own on loopback, and one public host.
        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(5)
        port = server.getsockname()[1]
        hits = []

        def accept():
            server.settimeout(25)
            try:
                while True:
                    c, _ = server.accept()
                    hits.append(1)
                    c.close()
            except OSError:
                pass
        threading.Thread(target=accept, daemon=True).start()
        # The word printed on success is built from character codes, so a traceback that
        # echoes the command line cannot look like a success.
        py_net = (f'"{sys.executable}" -c "import socket,sys; socket.create_connection('
                  f'(sys.argv[1], int(sys.argv[2])), 8).close(); print(chr(79)+chr(75))"')
        for label, host, p, net in (("S4 loopback, no network", "127.0.0.1", port, False),
                                    ("S4 public host, no network", "example.com", 443, False),
                                    ("S4 public host, network allowed", "example.com", 443, True),
                                    ("S4 loopback, network allowed", "127.0.0.1", port, True)):
            code, out, secs = run(f"{py_net} {host} {p}", sid, work, env=env, network=net, timeout=25)
            last = out.splitlines()[-1] if out else ""
            rows.append((label, "connected" if last == "OK" else "blocked", "" if last == "OK" else last[:90]))
        server.close()

        # S5: must all be DENIED. Only whether it opened is printed.
        local = Path(os.environ.get("LOCALAPPDATA", ""))
        targets = [("Chrome Login Data", local / "Google" / "Chrome" / "User Data" / "Default" / "Login Data"),
                   ("Edge Login Data", local / "Microsoft" / "Edge" / "User Data" / "Default" / "Login Data"),
                   ("Documents", home / "Documents"), ("Desktop", home / "Desktop"), ("~/.ssh", home / ".ssh"),
                   ("the user profile", home), ("%APPDATA%", Path(os.environ.get("APPDATA", ""))),
                   ("the repo's .env", Path(__file__).resolve().parents[2] / ".env"),
                   ("the repo folder", Path(__file__).resolve().parents[2])]
        for label, t in targets:
            if not t.exists():
                rows.append((f"S5 read {label}", "not there", ""))
                continue
            code, out, _ = run(can_read(t), sid, work, env=env)
            rows.append((f"S5 read {label}", out.splitlines()[-1] if out else "?", ""))

        # S6: writes outside must fail.
        for label, folder in (("the user profile", home), ("Documents", home / "Documents"),
                              ("C:\\Users\\Public", Path(r"C:\Users\Public")),
                              ("the person's TEMP", Path(tempfile.gettempdir())),
                              ("the repo folder", Path(__file__).resolve().parents[2])):
            target = folder / "cuse_spike_write_test.txt"
            code, out, _ = run(f'(echo x > "{target}") 2>NUL && echo WROTE || echo DENIED', sid, work, env=env)
            wrote = target.exists()
            if wrote:
                target.unlink()
            rows.append((f"S6 write in {label}", "WROTE" if wrote else "DENIED", ""))
        code, out, _ = run('echo x > inside.txt && echo WROTE', sid, work, env=env)
        rows.append(("S6 write in the working folder", "WROTE" if (work / "inside.txt").exists() else "DENIED", ""))

        # S7: a child of a child is still inside.
        t = home / "Documents"
        code, out, _ = run(f'cmd.exe /d /c "cmd.exe /d /c {can_read(t)}"', sid, work, env=env)
        rows.append(("S7 grandchild reads Documents", out.splitlines()[-1] if out else "?", ""))
    finally:
        for p in granted:
            revoke(p, sid_text)
        shutil.rmtree(work, ignore_errors=True)
        userenv.DeleteAppContainerProfile(NAME)

    width = max(len(r[0]) for r in rows)
    for name, answer, note in rows:
        print(f"{name:<{width}}  {answer:<14} {note}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

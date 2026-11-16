"""Shell commands on this PC: run one, find the person's folders, find Git's bash.

The device layer under the harness's shell and files tools (cuse/tools/shell.py,
cuse/tools/files.py). execute() runs one command in PowerShell 5.1 or Git's
bash, a fresh process each time, killed with what it started after a timeout.

The old engine's command-line agent that was built on these (shell.run: a
local model choosing one command at a time) moved to
legacy/agent_engine/shell_agent.py when that engine was retired.
"""
import base64
import os
import re
import shutil
import signal
import subprocess
import sys
from pathlib import Path

TIMEOUT = 60                # seconds a command may run; a loop that never ends is killed
OUTPUT_CHARS = 2000         # of a command's output, to the model
WINDOWS = sys.platform == "win32"
SHELLS = ("powershell", "bash") if WINDOWS else ("bash",)


def detached():
    """Popen arguments that give a command its own process group, so it can be stopped by PID tree."""
    if WINDOWS:
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
    return {"start_new_session": True}


def kill_tree(pid):
    """The process and what it started, by PID: never a program by name."""
    if WINDOWS:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True)
        return
    try:
        os.killpg(pid, signal.SIGKILL)    # its own session: the group id is its PID
    except OSError:
        pass


# ------------------------------------------------------------------ the PC

KNOWN = {"Desktop": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}", "Documents": "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}",
         "Downloads": "{374DE290-123F-4565-9164-39C4925E467B}", "Pictures": "{33E28130-4E1E-4676-835A-98395C3BC3BB}",
         "Music": "{4BD8D571-6D19-48D3-BE97-422220080E43}", "Videos": "{18989B1D-99B5-455B-841C-AB7C74E4DDFC}"}


def known_folders(home=None):
    """{"Downloads": Path, ...}: in a sandbox its own, else where Windows keeps
    the person's (OneDrive moves Desktop and Documents)."""
    if home is not None:
        return {name: Path(home) / name for name in KNOWN}
    if not WINDOWS:
        return {name: Path.home() / name for name in KNOWN}
    import ctypes
    from ctypes import wintypes
    out = {}
    for name, guid in KNOWN.items():
        g = (ctypes.c_byte * 16)()
        ctypes.oledll.ole32.CLSIDFromString(guid, ctypes.byref(g))
        p = ctypes.c_wchar_p()
        try:
            ctypes.oledll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(p))
            out[name] = Path(p.value)
        except OSError:
            out[name] = Path.home() / name
        finally:
            ctypes.windll.ole32.CoTaskMemFree(p)
    return out


def msys(path):
    """E:\\x\\y as Git's bash writes it: /e/x/y."""
    p = str(path).replace("\\", "/")
    return f"/{p[0].lower()}{p[2:]}" if re.match(r"[A-Za-z]:", p) else p


def bash_exe():
    """Git's bash (never WSL's C:\\Windows\\System32\\bash.exe), or None. Off Windows: the
    system's bash."""
    if not WINDOWS:
        return shutil.which("bash") or ("/bin/bash" if Path("/bin/bash").exists() else None)
    git = shutil.which("git")
    for candidate in ([Path(git).resolve().parent.parent / "bin" / "bash.exe"] if git else []) + \
                     [Path(r"C:\Program Files\Git\bin\bash.exe")]:
        if candidate.exists():
            return str(candidate)
    return None


def ssh_hosts():
    """The PCs ~/.ssh/config names, which a command may reach with ssh <name>."""
    try:
        text = (Path.home() / ".ssh" / "config").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return [h for line in text.splitlines() if (m := re.match(r"\s*Host\s+(.+)", line, re.I))
            for h in m.group(1).split() if "*" not in h and "?" not in h]


def execute(shell, command, cwd, env=None, timeout=TIMEOUT):
    """Run `command` in `shell`, in `cwd`. Returns (exit code, output); the
    output is stdout and stderr as they came. A command still running after
    `timeout` seconds is killed with the processes it started: exit None."""
    if shell == "powershell":
        wrapped = ("[Console]::OutputEncoding = [Text.Encoding]::UTF8; $ProgressPreference = 'SilentlyContinue'\n"
                   + command)
        args = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                "-EncodedCommand", base64.b64encode(wrapped.encode("utf-16-le")).decode()]
        stdin = None
    else:
        exe = bash_exe()
        if exe is None:
            return 127, "bash is not installed (Git for Windows)" if WINDOWS else "bash is not installed"
        args, stdin = [exe, "-s"], command.encode("utf-8")
    proc = subprocess.Popen(args, cwd=cwd, env=env, stdin=subprocess.PIPE if stdin else subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **detached())
    try:
        out, _ = proc.communicate(stdin, timeout=timeout)
        code = proc.returncode
    except subprocess.TimeoutExpired:
        # Its own process and what it started, by PID: never a program by name.
        kill_tree(proc.pid)
        out, _ = proc.communicate()
        code = None
    return code, _clean(out.decode("utf-8", errors="replace"))


def _clean(text):
    # PowerShell's error records, as CLIXML when stderr is a pipe: the messages only.
    # The marker and the block can be apart, with stdout printed between them.
    text = re.sub(r"#< CLIXML\r?\n?", "", text)
    text = re.sub(r"<Objs .*?</Objs>", lambda m: "".join(
        re.findall(r'<S S="Error">(.*?)</S>', m.group(0))).replace("_x000D__x000A_", "\n"), text, flags=re.S)
    return re.sub(r"\r*\n", "\n", text).strip()


def cut(text, n=OUTPUT_CHARS):
    """`text` cut to about `n` characters: its start and its end, what is between said."""
    if len(text) <= n:
        return text
    head, tail = text[:n * 2 // 3], text[-n // 3:]
    return f"{head}\n[... {len(text) - len(head) - len(tail)} characters cut ...]\n{tail}"

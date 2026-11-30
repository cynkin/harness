"""cuse: starts the compiled program that ships in this wheel (bin/cuse-cli.exe) in its
terminal mode. This file is all the Python there is; the harness itself is native code."""
import os
import signal
import subprocess
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))


def exe_path():
    return os.path.join(_HERE, "bin", "cuse-cli.exe")


def run(exe, args):
    """Run `exe cli <args>` with this console's stdin, stdout and stderr; return its exit code.
    Ctrl+C goes to the whole console, so the child sees it; this parent ignores it and waits."""
    old = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        return subprocess.call([exe, "cli", *args])
    finally:
        signal.signal(signal.SIGINT, old)


def main():
    exe = exe_path()
    if not os.path.isfile(exe):
        sys.stderr.write("cuse: the program is missing (%s). Reinstall: uv tool install --force cuse-cli\n" % exe)
        return 1
    return run(exe, sys.argv[1:])

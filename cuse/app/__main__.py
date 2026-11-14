"""python -m cuse.app: the server, and in development a pywebview window over it.

    python -m cuse.app                         the server and the development window
    python -m cuse.app --no-window             the server only: one JSON line {"port", "token"} on
                                               stdout when ready; everything else goes to stderr
    python -m cuse.app --no-window --parent-pid N   exits (stopping its runs) when process N is gone
    --dev    no caching of the interface's files, requests logged to stderr
    --port   a fixed port (default: a free one)
"""
from __future__ import annotations

import argparse
import ctypes
import json
import sys
import threading

from . import store
from .runs import Hub, Runs
from .server import App, serve, shutdown

PARENT_POLL = 2.0


def parent_gone(pid: int, gone: threading.Event, every: float = PARENT_POLL) -> None:
    """Set `gone` when process `pid` has exited (or cannot be found). Polls every `every` s."""
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.restype = ctypes.c_void_p
    handle = kernel32.OpenProcess(0x00100000, False, pid)          # SYNCHRONIZE
    if not handle:
        gone.set()
        return
    try:
        while not gone.is_set():
            if kernel32.WaitForSingleObject(ctypes.c_void_p(handle), int(every * 1000)) != 0x102:  # not TIMEOUT
                gone.set()
    finally:
        kernel32.CloseHandle(ctypes.c_void_p(handle))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="cuse.app", description="The cuse desktop app.")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-window", action="store_true", help="run the server only")
    parser.add_argument("--dev", action="store_true", help="no caching; log requests to stderr")
    parser.add_argument("--parent-pid", type=int, help="exit when this process is gone")
    args = parser.parse_args(argv)

    out = sys.stdout
    sys.stdout = sys.stderr                     # stdout carries only the ready line
    home = store.ensure_home()
    hub = Hub()
    app = App(Runs(hub), hub, dev=args.dev)
    server = serve(app, args.port)
    url = f"http://127.0.0.1:{app.port}/?token={app.token}"
    stop = threading.Event()
    if args.parent_pid:
        threading.Thread(target=parent_gone, args=(args.parent_pid, stop), daemon=True).start()
    try:
        if args.no_window:
            out.write(json.dumps({"port": app.port, "token": app.token}) + "\n")
            out.flush()
            sys.stderr.write(f"cuse app serving {home} at http://127.0.0.1:{app.port}/\n")
            while not stop.wait(0.5):
                pass
        else:
            from .window import open_window
            open_window(url, on_close=lambda: app.runs.stop_all(), storage=home / "runs" / "webview")
    except KeyboardInterrupt:
        pass
    finally:
        shutdown(app, server)
    return 0


if __name__ == "__main__":
    sys.exit(main())

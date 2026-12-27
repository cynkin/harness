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
import socket
import os
import sys
import threading
from pathlib import Path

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


def _port_free(port: int) -> bool:
    """True when nothing listens on 127.0.0.1:port. An exclusive bind: on Windows the HTTP
    server's SO_REUSEADDR would otherwise share a port another program is listening on."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        s.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


PORT_FILE = "app-port"         # <home>/app-port: the port the app last listened on


ASK_FILE = "app-ask"           # <home>/app-ask: {port, token} for unattended runs' asks, while the app runs


def write_ask_file(app, home: Path) -> None:
    """unattended-asks.md 1: an ask-only token, new each start; removed when the app stops."""
    import secrets
    app.ask_token = secrets.token_urlsafe(32)
    app.ask_file = home / ASK_FILE
    try:
        app.ask_file.write_text(json.dumps({"port": app.port, "token": app.ask_token}), encoding="utf-8")
    except OSError:
        app.ask_file = None


def serve_sticky(app, port: int, home: Path):
    """Listen on `port`, or when it is 0 on the port used last time if it is free, else a free
    one; remember it. The window's saved layout and theme live in its browser storage, which is
    kept per address, so the same port keeps them across restarts."""
    if port:
        return serve(app, port)
    f = home / PORT_FILE
    try:
        last = int(f.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        last = 0
    server = None
    if 1024 < last < 65536 and _port_free(last):
        try:
            server = serve(app, last)
        except OSError:
            server = None
    if server is None:
        server = serve(app, 0)
    try:
        f.write_text(str(app.port), encoding="utf-8")
    except OSError:
        pass
    return server


def guard_answers(app, shell_pid: int | None) -> None:
    """The agent never answers its own approval (docs/designs/app-v4.md, Safety). This process
    (the server, the development window) and the desktop shell that started it (the main window,
    the floating approval) are cuse's own: the agent's input tools refuse their windows. And an
    answer from a window counts only after the person's own press on one (answer_guard)."""
    if sys.platform != "win32":
        return
    from agent.native import own
    from .answer_guard import for_app
    own.claim(os.getpid(), shell_pid or 0)
    app.answer_guard = for_app()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="cuse.app", description="The cuse desktop app.")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-window", action="store_true", help="run the server only")
    parser.add_argument("--dev", action="store_true", help="no caching; log requests to stderr")
    parser.add_argument("--parent-pid", type=int, help="exit when this process is gone")
    parser.add_argument("--header-token-only", action="store_true",
                        help="refuse the token in a URL (the desktop shell hands it in a script)")
    parser.add_argument("--token-stdin", action="store_true",
                        help="use the token on stdin (the desktop shell starts a stopped server again for its open pages)")
    args = parser.parse_args(argv)
    token = sys.stdin.readline().strip() if args.token_stdin and sys.stdin else ""
    if args.token_stdin and len(token) < 32:
        parser.error("--token-stdin needs the token as one line on stdin")
    from .. import runjob
    runjob.enter()          # what the app's runs start is tagged as a run's (run-job.md)

    # Started by double-click, the windowed build has no stdout or stderr: write nowhere then.
    if sys.stderr is None: sys.stderr = open(os.devnull, "w")
    out = sys.stdout or open(os.devnull, "w")
    sys.stdout = sys.stderr                     # stdout carries only the ready line
    home = store.ensure_home()
    hub = Hub()
    app = App(Runs(hub), hub, dev=args.dev, token=token or None)
    app.url_token = not args.header_token_only
    guard_answers(app, args.parent_pid)
    server = serve_sticky(app, args.port, Path(home))
    if sys.platform == "win32":
        from .attention import Attention
        app.runs.attention = Attention()        # a notification when a run waits and cuse is not in front
    from .remote import start_if_on
    start_if_on(app)                            # the phone's listener, only when turned on in Settings
    from . import channels
    channels.start_if_on(app)                   # the channels (Telegram, push), only when turned on in Settings
    from .. import automations
    app.automations_start = lambda: automations.start_in_app(home, app.config())   # Settings starts it later too
    app.automations_stop = app.automations_start()      # runs when files change, if one is on
    from .control_watch import ControlWatch
    app.control_watch = ControlWatch(app)       # tells the windows when control is closed, or stopped and started again
    app.control_watch.start()
    write_ask_file(app, Path(home))             # unattended-asks.md: where scheduled runs ask the owner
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
            try:
                from .window import open_window
            except ImportError:       # the frozen server has no window of its own: the desktop shell is the window
                sys.stderr.write("This server has no window of its own; start cuse from its shortcut.\n")
                return 1
            open_window(url, on_close=lambda: app.runs.stop_all(0),     # signal only: shutdown() waits, once the window is gone
                        storage=home / "runs" / "webview")
    except KeyboardInterrupt:
        pass
    finally:
        shutdown(app, server)
    return 0


if __name__ == "__main__":
    sys.exit(main())

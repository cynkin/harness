"""cuse's side of the island (docs/designs/island.md, section 3).

The island is a program of its own (island/, C#): one for the person's session, at the top of the
screen while a task runs. It owns the
interrupt key ([desktop] handover_key, Alt+X). This module tells it of this process's tasks and does
what its messages say, over a named pipe on threads of its own. A task never waits for any of it,
and no trouble with it ever reaches a task: with no island, a task runs as it always did.

Whose words a change is (Safety): the pipe's other end must be the island program of this cuse
(`_checked`), and cuse's own hooks must have seen the person press Enter, or click, in that program's window
just before (agent.primitives.island_entered). An empty hand-back needs that press too. Anything else is
dropped, and the island says so.
"""
from __future__ import annotations

import collections
import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

KEY = "alt+x"                   # the interrupt key until it is told another
CONNECT_WAIT = 10.0             # seconds a started island gets to open its pipe
MESSAGE_MAX = 1 << 20           # bytes of one message
TITLE_CHARS, NOW_CHARS = 200, 160
ENDS = {"done": "done", "plan": "done", "stopped": "stopped"}   # a run's status -> the island's last word; else "failed"
WHY = {"doubted": "The answer could not be confirmed", "out_of_budget": "It reached its limit"}     # else the run's own words


def wanted(config) -> bool:
    """[island] use, on by default. Windows only, and never from a test, nor in a cuse that a test starts."""
    use = (getattr(config, "island", None) or {}).get("use", "on")
    return sys.platform == "win32" and "pytest" not in sys.modules and "PYTEST_CURRENT_TEST" not in os.environ and use == "on"


def _line(text, most: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= most else text[:most - 1] + "…"


# ---- the tasks of this process, and what the island's messages do to them

class Tasks:
    """`send(message)` gives a message to the island; `pressed()` is whether the person really pressed
    Enter, or clicked, in its window just now; `sees()` whether a press can be seen at all.

    What is said of a task: `state` (working, reading: the person's change is on its way to the model,
    needs_you; at its end done, stopped or failed, with `why` and the seconds it `ran`), `held` (the
    interrupt is taken: nothing more is sent), `now`, the newest `command` still running ({"text", "since"},
    or None), and what never changes: `from` (app, cli or schedule), `headless` and the title."""

    def __init__(self, send, pressed, sees=lambda: True):
        self.send, self.pressed, self.sees = send, pressed, sees
        self.lock = threading.RLock()
        self.tasks: dict[str, dict] = {}
        self.key = KEY                  # [desktop] handover_key: what the island registers
        self.down = False               # the island is gone: nothing may hold a task that nobody could hand back
        self._out: collections.deque = collections.deque()      # said, and not sent yet, in order
        self._sending = threading.Lock()

    def _flush(self) -> None:
        """Send what was said, in the order it was said, with `lock` free: a slow pipe holds nobody up. Whoever
        finds another thread sending leaves theirs to it."""
        while self._out and self._sending.acquire(blocking=False):
            try:
                while self._out:
                    try:
                        self.send(self._out.popleft())
                    except Exception:   # the pipe is gone: its reader says so (lost)
                        pass
            finally:
                self._sending.release()

    def join(self, id: str, title: str, interrupt, inbox, stop=None, source: str = "cli", headless: bool = False) -> None:
        with self.lock:
            said = {"t": "task", "id": id, "title": _line(title, TITLE_CHARS), "state": "working", "now": "",
                    "held": bool(interrupt.held), "command": None, "from": source, "headless": headless}
            self.tasks[id] = {"interrupt": interrupt, "inbox": inbox, "stop": stop, "said": said}
            self._out.append(said)
        self._flush()

    def say(self, id: str, state: str = "", now: str | None = None, **more) -> None:
        """What is new of a task; what is not named stays as it was said. Sent only when it changes something."""
        with self.lock:
            self._say(id, state, now, **more)
        self._flush()

    def _say(self, id: str, state: str = "", now: str | None = None, **more) -> None:
        task = self.tasks.get(id)
        if task is None:
            return
        said = {**task["said"], **more}
        if state:
            said["state"] = state
        if now is not None:
            said["now"] = _line(now, NOW_CHARS)
        if said != task["said"]:
            task["said"] = said
            self._out.append(said)

    def leave(self, id: str, state: str = "", **more) -> None:
        with self.lock:
            if state:
                self._say(id, state, **more)
            if self.tasks.pop(id, None) is not None:
                self._out.append({"t": "gone", "id": id})
        self._flush()

    def again(self) -> None:
        """An island is there: everything it should know."""
        with self.lock:
            self.down = False
            self._out.append(self._key_said())      # first: it registers the key as soon as it knows of a task
            self._out.extend(task["said"] for task in self.tasks.values())
        self._flush()

    def use_key(self, key: str) -> None:
        """The interrupt key from now on. One that is none (a hand-written file) changes nothing."""
        from agent import presence
        try:
            presence.parse_key(key)
        except ValueError:
            return
        with self.lock:
            if presence.same(key, self.key):
                return
            self.key = key
            self._out.append(self._key_said())
        self._flush()

    def _key_said(self) -> dict:
        from agent import presence
        mods, vk = presence.parse_key(self.key)
        return {"t": "key", "mods": mods, "vk": vk, "name": presence.words(self.key)}

    def take(self, message) -> None:
        """One message from the island. A bad one does nothing."""
        kind = message.get("t") if isinstance(message, dict) else None
        if kind == "interrupt":
            self.pressed()              # a press before it was for something else: it vouches for nothing after it
            self.hold()
        elif kind == "resume":
            if self.pressed() or not self.sees():       # unseen for want of hooks: else nobody could ever hand it back
                self.hand_back()
            else:
                self._refuse("", "unseen")
        elif kind in ("change", "stop_command") and isinstance(message.get("id"), str):
            with self.lock:
                task = self.tasks.get(message["id"])
            if kind == "stop_command":
                if task and task["stop"]:
                    task["stop"]()
            elif isinstance(message.get("text"), str):
                self._change(message["id"], task, message["text"].strip())

    def hold(self) -> bool:
        """The person has the PC. False with no island to hand it back in."""
        with self.lock:
            if self.down:
                return False
            for task in self.tasks.values():
                task["interrupt"].hit()
            for id in self.tasks:
                self._say(id, held=True)
        self._flush()
        return True

    def hands(self) -> None:
        """They pressed something while cuse was using the real mouse or keyboard: every cuse is to hold."""
        if self.hold():
            self._out.append({"t": "hands"})
            self._flush()

    def _change(self, id: str, task: dict | None, text: str) -> None:
        pressed = self.pressed()        # used up either way
        if task is None or not pressed:
            self._refuse(id, "ended" if task is None else "unseen")     # unseen: no real press seen for it
            return
        if text:
            task["inbox"].put({"text": text, "now": True})      # before the resume: the next call reads it first
        self.hand_back(id if text else "")

    def _refuse(self, id: str, why: str) -> None:
        """Nothing was taken and nothing goes on. The island had drawn it as done: first, how things are."""
        with self.lock:
            self._out.extend(task["said"] for task in self.tasks.values())
            self._out.append({"t": "refused", "id": id, "why": why})
        self._flush()

    def hand_back(self, reading: str = "") -> None:
        """The PC is the agent's again; the task `reading` has a change to read."""
        with self.lock:
            self._free()
            for id, task in self.tasks.items():
                waits = task["said"]["state"] == "needs_you"        # still: it reads the change once it is answered
                self._say(id, "needs_you" if waits else "reading" if id == reading else "working", now="")
        self._flush()
        self._free_hands()

    def lost(self, down: bool = False) -> None:
        """Every held task goes on: the island is gone (`down`: and nothing holds until there is one again) and
        nobody else could hand it back."""
        with self.lock:
            self.down = self.down or down
            self._free()
        self._flush()
        self._free_hands()

    def _free(self) -> None:
        for id, task in self.tasks.items():
            task["interrupt"].resume()
            self._say(id, held=False)

    def _free_hands(self) -> None:
        presence = sys.modules.get("agent.presence")
        if presence is not None and presence._shared is not None:   # [desktop] handover, held by the person's hands
            presence._shared.resume()


# ---- the island program

def programs() -> list[Path]:
    """Where this cuse's island is: in a built cuse's folder (packaging/build_island.ps1), or built in the repository."""
    places = [Path(sys.executable).parent / "island" / "cuse-island.exe",
              Path(__file__).resolve().parents[1] / "island" / "bin" / "app" / "cuse-island.exe"]
    return [p.resolve() for p in places if p.is_file()]


def pipe_name(probe: str = "") -> str:
    """One island for the person's session. `probe`: the one of scripts/measure_island.py, apart from it."""
    import ctypes
    session = ctypes.c_uint32()
    ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(session))
    return rf"\\.\pipe\cuse-island-{session.value}{probe}"


def _checked(handle: int, known: list[Path]) -> int:
    """The process id at the pipe's other end when its program is one of `known`, by full path; else 0."""
    import ctypes
    from ctypes import wintypes as w
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetNamedPipeServerProcessId.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
    k32.OpenProcess.argtypes, k32.OpenProcess.restype = [w.DWORD, w.BOOL, w.DWORD], w.HANDLE
    k32.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
    k32.CloseHandle.argtypes = [w.HANDLE]
    pid = w.DWORD()
    if not k32.GetNamedPipeServerProcessId(handle, ctypes.byref(pid)):
        return 0
    process = k32.OpenProcess(0x1000, False, pid.value)        # PROCESS_QUERY_LIMITED_INFORMATION
    if not process:
        return 0
    try:
        size = w.DWORD(32768)
        path = ctypes.create_unicode_buffer(size.value)
        read = k32.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(size))
    finally:
        k32.CloseHandle(process)
    same = read and os.path.normcase(path.value) in [os.path.normcase(p) for p in known]
    return pid.value if same else 0


def connect(name: str, known: list[Path]):
    """(connection, process id) of the island at pipe `name`, or None: no such pipe now, or another
    program behind it."""
    import _winapi
    from multiprocessing.connection import PipeConnection
    try:
        # Overlapped, so a read that waits holds up no write. SECURITY_IDENTIFICATION: whoever made
        # the pipe cannot act as this process.
        handle = _winapi.CreateFile(name, _winapi.GENERIC_READ | _winapi.GENERIC_WRITE, 0, _winapi.NULL,
                                    _winapi.OPEN_EXISTING, _winapi.FILE_FLAG_OVERLAPPED | 0x00110000, _winapi.NULL)
    except OSError:
        return None
    connection = PipeConnection(handle)
    try:
        _winapi.SetNamedPipeHandleState(handle, _winapi.PIPE_READMODE_MESSAGE, None, None)
        pid = _checked(handle, known)
    except OSError:
        pid = 0
    if pid:
        return connection, pid
    connection.close()
    return None


def launch(program: Path, *args: str) -> subprocess.Popen:
    """The island program started, with nothing in its environment that loads code into it: what it says is
    taken for the person's."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("DOTNET_", "CORECLR_", "COR_", "COMPLUS_"))}
    return subprocess.Popen([str(program), *args], cwd=program.parent, env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _start():
    """(connection, process id) of the running island, started if there is none; None without one."""
    if "pytest" in sys.modules or sys.platform != "win32":
        return None
    known = programs()
    if not known:
        return None
    name = pipe_name()
    if got := connect(name, known):
        return got
    launch(known[0])
    end = time.monotonic() + CONNECT_WAIT
    while time.monotonic() < end:
        if got := connect(name, known):
            return got
        time.sleep(0.05)
    return None


# ---- the pipe

class Link:
    """The pipe, kept on threads of its own: one that connects and writes, one that reads, one that
    waits for the person's hands."""

    def __init__(self):
        self.lock = threading.Lock()
        self.out: queue.SimpleQueue = queue.SimpleQueue()
        self.up = False                 # an island is there, or is being started
        self.tries = 0                  # starts since the last task joined

    def send(self, message: dict) -> None:
        if self.up:
            self.out.put(message)

    def begin(self) -> None:
        with self.lock:
            self.tries = 0
            if not self.up:
                self.up = True
                threading.Thread(target=self._run, daemon=True, name="cuse-island").start()

    def _run(self) -> None:
        while True:
            self.tries += 1
            try:
                there = self._serve()
            except Exception:
                there = False
            with self.lock:             # once more when it went while tasks run: it was just closing, or it broke
                if not there or self.tries > 1 or not tasks.tasks:
                    self.up = False
                    break
        _own_key(ours=True)

    def _serve(self) -> bool:
        """Talk to one island until it is gone. False when there is none."""
        got = _start()
        if got is None:
            return False
        connection, pid = got
        out = self.out = queue.SimpleQueue()    # what was said before is said by `again`
        _own_key(ours=False)
        tasks.again()                           # before the reader: from here on the island may hold a task
        reader = threading.Thread(target=self._read, args=(connection, out), daemon=True, name="cuse-island-read")
        reader.start()
        threading.Thread(target=_watch_person, args=(pid,), daemon=True, name="cuse-island-hands").start()
        try:
            while (message := out.get()) is not None:
                connection.send_bytes(json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n")
        except (OSError, EOFError):
            pass
        tasks.down = True                       # what the reader or the person's hands still say holds nothing
        reader.join(2)
        connection.close()
        _watch_person(0)
        tasks.lost(down=True)
        return True

    def _read(self, connection, out) -> None:
        try:
            while True:
                raw = connection.recv_bytes(MESSAGE_MAX)
                try:
                    tasks.take(json.loads(raw))
                except Exception:       # a bad message does nothing, and never ends the reading
                    pass
        except (OSError, EOFError):
            out.put(None)


_hands = threading.Event()


def _watch_person(pid: int) -> None:
    """cuse's own hooks, told whose window is the island's (0: nobody's): the person's Enter and clicks
    there, and their presses while cuse's input is being sent."""
    try:
        from agent import primitives
        from agent.native import own
        own.refresh()
        primitives.ISLAND.update(pid=pid, enter=None)
        primitives.ON_PRESS = _hands.set if pid else None
        if not pid:
            _hands.set()                # ends the thread that waits below
            return
        primitives.person_input_at()    # starts the hooks
        while True:
            _hands.wait()
            _hands.clear()
            if primitives.ISLAND["pid"] != pid:
                return
            tasks.hands()
    except Exception:                   # no hooks here: no change is ever taken for the person's
        pass


def _sees() -> bool:
    primitives = sys.modules.get("agent.primitives")
    return primitives is not None and primitives._watch.get("hooked") is True


def _pressed() -> bool:
    return _sees() and sys.modules["agent.primitives"].island_entered()


def _own_key(ours: bool) -> None:
    """The interrupt key has one owner: the island while there is one, else [desktop] handover where it is on."""
    presence = sys.modules.get("agent.presence")
    shared = presence._shared if presence is not None else None
    if shared is not None and _is_key(shared.key):
        shared.start() if ours else shared.stop()


def _is_key(key: str) -> bool:
    from agent import presence
    return presence.same(key, tasks.key)


# ---- what the loop calls

_link = Link()
tasks = Tasks(send=_link.send, pressed=_pressed, sees=_sees)


def use_key(key: str) -> None:
    """The person picked another interrupt key in Settings."""
    tasks.use_key(key)


def join(id: str, title: str, interrupt, inbox, stop=None, key: str = "", **more) -> None:
    """A task starts: show it. Returns at once. `key`: [desktop] handover_key."""
    if key:
        tasks.use_key(key)
    tasks.join(id, title, interrupt, inbox, stop, **more)
    _link.begin()


def say(id: str, state: str = "", now: str | None = None, **more) -> None:
    tasks.say(id, state, now, **more)


def leave(id: str, status: str, why: str = "", ran: float = 0) -> None:
    """The run ended as `status`; `why` in a few words, when that was not what was asked for."""
    state = ENDS.get(status, "failed")
    why = _line(WHY.get(status) or why, NOW_CHARS) if state == "failed" else ""
    tasks.leave(id, state, why=why, ran=int(ran))


def owns(key: str) -> bool:
    """Has the island `key`, or will it once it has started?"""
    return _link.up and _is_key(key)

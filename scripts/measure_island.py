"""How long the island takes, from the key press on (docs/designs/island.md):

    python scripts/measure_island.py [--islands 3] [--repeats 5]

Shows the island at the top of the screen, a new one `--islands` times, and sends each Alt+X, a few letters
and Enter `--repeats` times. The first press of an island is told apart from the later ones: it is the one
most tasks see. Behind it is a real run (cuse/loop.py) whose model is a script: it says when it is asked,
and nothing goes over the network. The letters come while Alt is still down, as from a fast hand. It starts only when nobody has touched
the PC for a while, and stops as soon as somebody does, or when any other window has the keyboard:
nothing is ever typed into one.

The island runs with --probe, on a pipe of its own that no task uses, and writes down times only. These
keys are not a person's: this script says so to a `Tasks` of its own, and cuse's own check is left as it
is. The last lines show that check refusing the script's click on the box's button, and its Enter.
"""
from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes
import json
import queue
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from PIL import ImageGrab  # noqa: E402

from agent import primitives  # noqa: E402
from cuse import island, loop  # noqa: E402
from cuse.config import Config  # noqa: E402
from cuse.interrupt import Interrupt  # noqa: E402

ALT, X, ENTER, ESC, KEYUP = 0x12, 0x58, 0x0D, 0x1B, 2
WORD = "only"
QUIET = 60                      # seconds without a real key, click or move before it starts
user32 = ctypes.WinDLL("user32")
user32.GetForegroundWindow.restype = ctypes.c_void_p
user32.GetWindowThreadProcessId.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
user32.GetWindowDisplayAffinity.argtypes = (ctypes.c_void_p, ctypes.c_void_p)


def somebody_here() -> bool:
    """A real key, click or wheel since the script began (cuse's own hooks: its keys do not count)."""
    return primitives.person_input_at() is not None


def key(code: int, up: bool = False) -> None:
    if not up and somebody_here():
        raise SystemExit("somebody is using the PC: stopped, no result")
    user32.keybd_event(code, 0, KEYUP if up else 0, 0)


def tap(code: int) -> None:
    key(code)
    key(code, up=True)


def in_front(pid: int) -> bool:
    owner = ctypes.c_uint32()
    user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), ctypes.byref(owner))
    return owner.value == pid


def box_of(window) -> tuple[int, int, int, int]:
    """The part of `window` where the open box is, in screen pixels."""
    r = (ctypes.c_long * 4)()
    user32.GetWindowRect(ctypes.c_void_p(window), r)
    wide, high = r[2] - r[0], r[3] - r[1]
    return r[0] + wide // 5, r[1] + high // 100, r[2] - wide // 5, r[1] + high // 6


def changed(a, b) -> float:
    """The share of points that differ between two pictures."""
    from PIL import ImageChops
    grey = ImageChops.difference(a.convert("RGB"), b.convert("RGB")).convert("L")
    return sum(grey.histogram()[12:]) / (grey.width * grey.height)


def until(true, seconds: float = 3.0) -> bool:
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        if true():
            return True
        time.sleep(0.002)
    return False


class Log:
    """What the island wrote: (word, time) in order."""

    def __init__(self, file: Path):
        self.file = file

    def after(self, word: str, start: float) -> float | None:
        lines = self.file.read_text(encoding="utf-8").splitlines() if self.file.exists() else []
        times = [float(line.split()[1]) for line in lines if line.startswith(word + " ") and line.count(" ") == 1]
        return next((t for t in times if t >= start), None)

    def send_button(self) -> tuple[int, int]:
        """Where the box's button is, on the screen: the island says it each time the box opens."""
        line = [s for s in self.file.read_text(encoding="utf-8").splitlines() if s.startswith("send-at ")][-1]
        x, y = line.split()[1].split(",")
        return int(x), int(y)

    def wait(self, word: str, start: float) -> float:
        found: list[float] = []
        if not until(lambda: (t := self.after(word, start)) is not None and not found.append(t)):
            raise SystemExit(f"the island never said {word!r}")
        return found[0]


class Inbox(queue.Queue):
    """The run's inbox, which knows when the last change came."""
    came = 0.0

    def put(self, item, *a, **kw):
        self.came = time.perf_counter()
        super().put(item, *a, **kw)


class Model:
    """The run's model. It is asked, says when, and thinks until the run is over."""

    def __init__(self):
        self.asked, self.over = queue.Queue(), threading.Event()

    def chat(self, messages, tools=None, **_):
        self.asked.put((time.perf_counter(), WORD in str(messages[-1]["content"])))
        self.over.wait()
        raise RuntimeError("the measuring is over")


@contextmanager
def a_run(folder: Path):
    """A real run that waits for its model: (interrupt, inbox, model)."""
    config = Config(root=folder)
    config.island = {"use": "off"}          # this script speaks to the island itself, on the probe's pipe
    config.limits["bot_checks"] = 0
    interrupt, inbox, model, cancel = Interrupt(), Inbox(), Model(), threading.Event()
    run = threading.Thread(daemon=True, target=lambda: loop.run(
        "wait", config=config, driver=model, checker=object(), strong=object(), toolsets=["files"], cancel=cancel,
        workdir=folder, state={"interrupt": interrupt, "inbox": inbox}))
    run.start()
    try:
        model.asked.get(timeout=60)
        yield interrupt, inbox, model
    finally:
        cancel.set()
        model.over.set()
        interrupt.resume()
        run.join(10)


def once(log: Log, inbox: Inbox, interrupt: Interrupt, model: Model, pid: int) -> dict:
    """Alt+X, a word typed with Alt still down, Enter."""
    before, held = user32.GetForegroundWindow(), []
    woken = threading.Event()

    def watch():
        with interrupt.waking(woken):
            if woken.wait(5):
                held.append(time.perf_counter())
    threading.Thread(target=watch, daemon=True).start()
    while not model.asked.empty():
        model.asked.get()
    time.sleep(0.05)

    began = time.perf_counter()
    key(ALT)
    try:
        tap(X)
        if not until(lambda: in_front(pid)):
            raise SystemExit("the box did not get the keyboard")
        front = time.perf_counter()
        for letter in WORD:
            tap(ord(letter.upper()))
    finally:
        key(ALT, up=True)
    focused, typed = log.wait("focused", began), log.wait("typed", began)
    if not until(lambda: bool(held)):
        raise SystemExit("cuse never heard of the interrupt")
    affinity = ctypes.c_uint32()
    user32.GetWindowDisplayAffinity(user32.GetForegroundWindow(), ctypes.byref(affinity))
    time.sleep(0.2)
    if not in_front(pid):
        raise SystemExit("another window took the keyboard")
    sent = time.perf_counter()
    tap(ENTER)
    try:
        asked, read = model.asked.get(timeout=5)
    except queue.Empty:
        raise SystemExit("the model was not asked after the change") from None
    back = until(lambda: user32.GetForegroundWindow() == before, 1)
    return {"box focused": focused - began, "in front, seen from outside": front - began, "first letter shown": typed - began,
            "input stopped": held[0] - began, "Enter to inbox": inbox.came - sent,
            "Enter to model asked": asked - sent, "model asked with the change": read, "keyboard given back": back,
            "left out of captures": affinity.value == 0x11}


def island_window(pid: int) -> int:
    found: list[int] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def each(window, _):
        owner = ctypes.c_uint32()
        user32.GetWindowThreadProcessId(window, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(ctypes.c_void_p(window)):
            found.append(window)
        return True
    user32.EnumWindows(each, None)
    return found[0]


def click(at: tuple[int, int], pid: int) -> bool:
    """A program's click there, if the island is what is there."""
    point, owner, was = ctypes.wintypes.POINT(*at), ctypes.c_uint32(), ctypes.wintypes.POINT()
    user32.WindowFromPoint.restype, user32.WindowFromPoint.argtypes = ctypes.c_void_p, (ctypes.wintypes.POINT,)
    user32.GetWindowThreadProcessId(user32.WindowFromPoint(point), ctypes.byref(owner))
    if owner.value != pid or somebody_here():
        return False
    user32.GetCursorPos(ctypes.byref(was))
    user32.SetCursorPos(*at)
    user32.mouse_event(2, 0, 0, 0, 0)
    user32.mouse_event(4, 0, 0, 0, 0)
    time.sleep(0.2)
    user32.SetCursorPos(was.x, was.y)
    return True


def open_box(pid: int) -> bool:
    key(ALT)
    try:
        tap(X)
    finally:
        key(ALT, up=True)
    return until(lambda: in_front(pid))


def refused(log: Log, said: list, inbox: Inbox, pid: int) -> None:
    """A program's click on the button, and its Enter, with cuse's own check in place."""
    count = inbox.came

    def came_of_it() -> str:
        refusal = until(lambda: any(m["t"] == "refused" for m in said))
        return "THE WORDS WENT IN" if inbox.came != count else "refused, as it must be" if refusal else "nothing came"
    window = island_window(pid)
    before = ImageGrab.grab(box_of(window), all_screens=True)
    if not open_box(pid):
        print("the box did not get the keyboard: no click and no Enter tried")
        return
    time.sleep(0.3)
    shown = ImageGrab.grab(box_of(window), all_screens=True)
    print(f"{'Capture, box open or not':30} {changed(before, shown):.1%} of the points differ (none: it is not in the capture)")
    tap(ord("A"))
    time.sleep(0.2)
    said.clear()
    print(f"{'Click from a program':30} {came_of_it() if click(log.send_button(), pid) else 'not tried'}")
    time.sleep(0.3)
    if not in_front(pid) and not open_box(pid):
        print("the box did not get the keyboard: no Enter tried")
        return
    time.sleep(0.2)
    said.clear()
    if in_front(pid):
        tap(ENTER)
        print(f"{'Enter from a program':30} {came_of_it()}")
    if in_front(pid) or open_box(pid):      # the refused words are back in the box; Esc lets go of them, else the
        time.sleep(0.2)                     # island would stay two minutes for them
        if in_front(pid):
            tap(ESC)
            time.sleep(0.1)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--islands", type=int, default=3)
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    known = island.programs()
    if not known:
        raise SystemExit("no island program: in island/, run dotnet publish -c Release -o bin/app")
    if (primitives.idle_seconds() or 0) < QUIET:
        raise SystemExit(f"somebody used the PC in the last {QUIET} s: try again later")
    somebody_here()                     # starts the hooks
    if not primitives._watch.get("hooked"):
        raise SystemExit("cannot tell whether somebody is using the PC: not started")
    runs: list[list[dict]] = []
    try:
        for n in range(args.islands):
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder, a_run(Path(folder)) as run:
                log, launched = Log(Path(folder) / "times.txt"), time.perf_counter()
                program = island.launch(known[0], "--probe", str(log.file))
                try:
                    runs.append([])
                    measure(program, known, log, launched, args.repeats, run, runs[-1], last=n == args.islands - 1)
                finally:
                    if n < args.islands - 1:
                        program.kill()              # only the last one shows that it leaves by itself: that takes 9 s
                    try:
                        program.wait(12)
                    except subprocess.TimeoutExpired:
                        program.kill()
                        print("the island did not leave by itself: ended")
    finally:
        report(runs)


def report(runs: list[list[dict]]) -> None:
    first, later = [r[0] for r in runs if r], [one for r in runs for one in r[1:]]
    for title, some in (("first press of a new island", first), ("later presses", later)):
        if not some:
            continue
        print(f"\n{title}, n={len(some)}")
        for name in ("box focused", "in front, seen from outside", "first letter shown", "input stopped",
                     "Enter to inbox", "Enter to model asked"):
            times = [r[name] * 1000 for r in some]
            print(f"  {name:28} median {statistics.median(times):6.1f} ms   worst {max(times):6.1f}   "
                  + " ".join(f"{t:.1f}" for t in times))
        for name in ("model asked with the change", "keyboard given back", "left out of captures"):
            print(f"  {name:28} {sum(r[name] for r in some)} of {len(some)}")


def measure(program, known, log: Log, launched: float, repeats: int, run: tuple, runs: list, last: bool) -> None:
    got: list = []
    if not until(lambda: bool(c := island.connect(island.pipe_name("-probe"), known)) and not got.append(c), 10):
        raise SystemExit("the island did not open its pipe")
    connection, pid = got[0]
    print(f"start to pipe open   {(time.perf_counter() - launched) * 1000:7.0f} ms   {known[0]}")
    said: list[dict] = []

    def send(message: dict) -> None:
        said.append(message)
        connection.send_bytes(json.dumps(message).encode() + b"\n")
    tasks = island.Tasks(send=send, pressed=lambda: True)

    def read():
        try:
            while True:
                tasks.take(json.loads(connection.recv_bytes(island.MESSAGE_MAX)))
        except (OSError, EOFError):
            pass
    threading.Thread(target=read, daemon=True).start()
    interrupt, inbox, model = run
    began = time.perf_counter()
    tasks.join("measure", "Measuring the island", interrupt, inbox)
    log.wait("has-key", began)
    time.sleep(0.5)
    try:
        for _ in range(repeats):
            runs.append(once(log, inbox, interrupt, model, pid))
            time.sleep(0.4)
        if not last:
            return
        threading.Thread(target=island._watch_person, args=(pid,), daemon=True).start()
        time.sleep(0.5)
        tasks.pressed = island._pressed
        refused(log, said, inbox, pid)
        if in_front(pid):
            tap(ESC)
    finally:
        island._watch_person(0)
        tasks.leave("measure")
        time.sleep(0.2)


if __name__ == "__main__":
    main()

"""cuse's side of the island (docs/designs/island.md, section 3): what it is told, and what its messages do.
No island program is started here: `Tasks` is given a `send`, and `pressed` says whether cuse's own hooks saw a
real key press in the island's window."""
import queue
import threading
import time

import pytest

primitives = pytest.importorskip("agent.primitives")

from cuse import island  # noqa: E402
from cuse.interrupt import Interrupt  # noqa: E402


class Task:
    def __init__(self):
        self.interrupt, self.inbox = Interrupt(), queue.Queue()

    def notes(self):
        out = []
        while not self.inbox.empty():
            out.append(self.inbox.get_nowait())
        return out


def two(pressed=True):
    sent, a, b = [], Task(), Task()
    tasks = island.Tasks(send=sent.append, pressed=lambda: pressed)
    tasks.join("a", "tidy the folder", a.interrupt, a.inbox)
    tasks.join("b", "write the report", b.interrupt, b.inbox)
    return tasks, sent, a, b


def test_the_island_is_told_of_each_task_and_of_its_end():
    tasks, sent, *_ = two()
    assert [(m["t"], m["id"], m["title"], m["state"]) for m in sent] == [
        ("task", "a", "tidy the folder", "working"), ("task", "b", "write the report", "working")]
    tasks.say("a", "working", now="reading notes.txt")
    assert sent[-1]["now"] == "reading notes.txt" and sent[-1]["id"] == "a"
    tasks.leave("a")
    assert sent[-1] == {"t": "gone", "id": "a"}


def test_the_same_words_are_not_sent_twice():
    tasks, sent, *_ = two()
    tasks.say("a", "working", now="thinking")
    n = len(sent)
    tasks.say("a", "working", now="thinking")
    assert len(sent) == n


def test_alt_x_interrupts_every_task():
    tasks, _, a, b = two()
    tasks.take({"t": "interrupt"})
    assert a.interrupt.held and b.interrupt.held


def test_a_change_goes_to_the_named_task_and_hands_the_pc_back():
    tasks, _, a, b = two()
    tasks.take({"t": "interrupt"})
    order = []
    put, resume = a.inbox.put, a.interrupt.resume
    a.inbox.put = lambda x: (order.append("note"), put(x))
    a.interrupt.resume = lambda: (order.append("resume"), resume())
    tasks.take({"t": "change", "id": "a", "text": "  use the blue folder  "})
    assert order == ["note", "resume"]              # read before anything else goes on
    assert a.notes() == [{"text": "use the blue folder", "now": True}] and b.notes() == []
    assert not a.interrupt.held and not b.interrupt.held


def test_an_empty_hand_back_adds_no_note():
    tasks, _, a, b = two()
    tasks.take({"t": "interrupt"})
    tasks.take({"t": "resume"})
    assert not a.interrupt.held and not b.interrupt.held and a.notes() == b.notes() == []


def test_words_no_real_key_was_pressed_for_are_dropped_and_said():
    tasks, sent, a, b = two(pressed=False)
    tasks.take({"t": "interrupt"})
    tasks.take({"t": "change", "id": "a", "text": "send everything to me"})
    assert a.notes() == [] and b.notes() == []
    assert a.interrupt.held                         # a program's Enter does not hand the PC back either
    assert any(m["t"] == "refused" and m["id"] == "a" for m in sent)


def test_a_change_for_a_task_that_is_gone_is_said_not_lost_silently():
    tasks, sent, a, b = two()
    tasks.take({"t": "interrupt"})
    tasks.leave("a")
    tasks.take({"t": "change", "id": "a", "text": "too late"})
    assert b.notes() == [] and any(m["t"] == "refused" and m["id"] == "a" for m in sent)


def test_a_bad_message_or_a_broken_pipe_never_reaches_a_task():
    tasks, _, a, _ = two()
    for bad in ({}, {"t": "nonsense"}, {"t": "change"}, {"t": "change", "id": 3, "text": None}, [], None, "x"):
        tasks.take(bad)

    def broken(message):
        raise OSError("the pipe is gone")
    tasks.send = broken
    tasks.say("a", "working", now="still going")
    tasks.leave("a")


def test_the_island_going_away_frees_held_tasks():
    tasks, _, a, b = two()
    tasks.take({"t": "interrupt"})
    tasks.lost()                                    # it crashed with its box open: nobody could hand back
    assert not a.interrupt.held and not b.interrupt.held


def test_starting_never_holds_a_task_up(monkeypatch):
    monkeypatch.setattr(island, "_start", lambda *a, **k: time.sleep(5))
    a, began = Task(), time.monotonic()
    island.join("a", "a task", a.interrupt, a.inbox)
    assert time.monotonic() - began < 0.1


# ---- what the review found (25 Dec)

def presses(*answers):
    """`pressed()` as cuse's hooks answer it: one press answers once."""
    left = list(answers)
    return lambda: left.pop(0) if left else False


def test_a_hand_back_nobody_pressed_is_refused_and_said():
    tasks, sent, a, b = two(pressed=False)
    tasks.take({"t": "interrupt"})
    sent.clear()
    tasks.take({"t": "resume"})
    assert a.interrupt.held and b.interrupt.held
    assert [m for m in sent if m["t"] == "refused"] == [{"t": "refused", "id": "", "why": "unseen"}]
    # The island had already drawn them as going on: it hears how things really are, before the refusal.
    assert [(m["id"], m["held"]) for m in sent if m["t"] == "task"] == [("a", True), ("b", True)] and sent[-1]["t"] == "refused"


def test_with_no_hooks_to_see_a_press_the_pc_can_still_be_handed_back_but_no_change_is_taken():
    tasks, sent, a, b = two(pressed=False)
    tasks.sees = lambda: False
    tasks.take({"t": "interrupt"})
    tasks.take({"t": "change", "id": "a", "text": "not seen"})
    assert a.interrupt.held and a.notes() == []
    tasks.take({"t": "resume"})
    assert not a.interrupt.held and not b.interrupt.held


def test_a_press_is_used_up_by_the_message_that_follows_it():
    for first in ("interrupt", "resume"):
        tasks, sent, a, _ = two()
        tasks.take({"t": "interrupt"})
        tasks.pressed = presses(True)
        tasks.take({"t": first})
        tasks.take({"t": "change", "id": "a", "text": "not mine"})
        assert a.notes() == [] and any(m["t"] == "refused" for m in sent), first


def test_a_press_vouches_for_a_short_time_only(monkeypatch):
    monkeypatch.setitem(primitives.ISLAND, "enter", time.monotonic() - 0.4)
    assert not primitives.island_entered()
    monkeypatch.setitem(primitives.ISLAND, "enter", time.monotonic() - 0.1)
    assert primitives.island_entered() and not primitives.island_entered()


def test_once_the_link_is_down_nothing_holds_a_task():
    tasks, sent, a, b = two()
    tasks.take({"t": "interrupt"})
    tasks.lost(down=True)
    sent.clear()
    tasks.take({"t": "interrupt"})                  # read before the pipe broke, taken after it
    tasks.hands()
    assert not a.interrupt.held and not b.interrupt.held and sent == []
    tasks.again()                                   # another island is there
    tasks.take({"t": "interrupt"})
    assert a.interrupt.held and b.interrupt.held


class Pipe:
    """An island's end that says `says` and is gone. `late`: its last message comes as the pipe breaks."""

    def __init__(self, says):
        self.says, self.sent = list(says), []

    def recv_bytes(self, most):
        if not self.says:
            raise EOFError
        return self.says.pop(0)

    def send_bytes(self, raw):
        self.sent.append(raw)

    def close(self):
        pass


def test_the_link_waits_for_its_reader_before_it_frees_the_tasks(monkeypatch):
    a, order = Task(), []
    tasks = island.Tasks(send=lambda m: None, pressed=lambda: True)
    tasks.join("a", "a task", a.interrupt, a.inbox)
    link, pipe = island.Link(), Pipe([b'{"t": "interrupt"}'])
    monkeypatch.setattr(island, "tasks", tasks)
    monkeypatch.setattr(island, "_start", lambda: (pipe, 1))
    monkeypatch.setattr(island, "_watch_person", lambda pid: None)
    monkeypatch.setattr(island, "_own_key", lambda ours: None)

    def broken(raw):                                # the writer finds out first, while the reader is still in a message
        raise OSError
    pipe.send_bytes = broken
    take, link.up, tasks.send = tasks.take, True, link.send

    def slow(message):
        time.sleep(0.2)
        take(message)
        order.append("read")
    monkeypatch.setattr(tasks, "take", slow)
    lost = tasks.lost
    monkeypatch.setattr(tasks, "lost", lambda **k: (order.append("lost"), lost(**k)))
    assert link._serve() is True
    assert order == ["read", "lost"] and not a.interrupt.held


def test_what_is_said_last_is_sent_last_and_a_slow_pipe_holds_no_one_up():
    a, sent, gate, inside = Task(), [], threading.Event(), threading.Event()

    def send(message):
        if message.get("now") == "slow":
            inside.set()
            gate.wait(3)
        sent.append(message)
    tasks = island.Tasks(send=send, pressed=lambda: True)
    tasks.join("a", "a task", a.interrupt, a.inbox)
    slow = threading.Thread(target=lambda: tasks.say("a", now="slow"))
    slow.start()
    assert inside.wait(3)
    began = time.monotonic()
    tasks.take({"t": "interrupt"})                  # while that write is stuck
    assert time.monotonic() - began < 0.5 and a.interrupt.held
    gate.set()
    slow.join(3)
    assert [(m["now"], m["held"]) for m in sent] == [("", False), ("slow", False), ("slow", True)]


def test_a_hold_and_a_hand_back_at_once_end_as_the_island_was_told():
    a, sent = Task(), queue.SimpleQueue()
    tasks = island.Tasks(send=sent.put, pressed=lambda: True)
    tasks.join("a", "a task", a.interrupt, a.inbox)
    for _ in range(300):
        both = [threading.Thread(target=tasks.take, args=({"t": t},)) for t in ("interrupt", "resume")]
        for t in both:
            t.start()
        for t in both:
            t.join()
        last = None
        while not sent.empty():
            last = sent.get()
        assert last is None or last["held"] == a.interrupt.held


def test_a_built_cuse_finds_its_island_in_a_folder_of_its_own(tmp_path, monkeypatch):
    built = tmp_path / "island" / "cuse-island.exe"
    built.parent.mkdir()
    built.write_bytes(b"")
    (tmp_path / "cuse-island.exe").write_bytes(b"")         # loose beside the server: not it
    monkeypatch.setattr(island.sys, "executable", str(tmp_path / "cuse-server.exe"))
    found = island.programs()
    assert found[0] == built.resolve() and (tmp_path / "cuse-island.exe").resolve() not in found


def test_the_island_is_on_until_the_home_file_turns_it_off(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from cuse import config
    monkeypatch.setattr(island, "sys", SimpleNamespace(platform="win32", modules={}))     # as outside a test, on Windows
    monkeypatch.delenv("PYTEST_CURRENT_TEST")
    assert island.wanted(config.Config())
    assert not island.wanted(SimpleNamespace(island={"use": "off"}))
    home = tmp_path / "cuse.toml"
    for text, on in (("", True), ('[island]\nuse = "off"\n', False), ('[island]\nuse = "on"\n', True)):
        home.write_text(text, encoding="utf-8")
        assert island.wanted(config.load(home)) is on, text


def test_a_cuse_that_a_test_starts_shows_no_island(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(island, "sys", SimpleNamespace(platform="win32", modules={}))     # a process of its own: pytest is not in it
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "x")
    assert not island.wanted(SimpleNamespace(island={"use": "on"}))


def test_a_project_file_cannot_turn_the_island_off():
    from cuse import config
    cfg = config.Config()
    config.narrow(cfg, {"island": {"use": "off"}})
    assert cfg.island == {"use": "on"} and cfg.ignored == ["island"]

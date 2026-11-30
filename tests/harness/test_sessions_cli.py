"""W5 (parity F7): `cuse -c` continues the newest session of the working folder, `cuse --fork id`
continues a copy, `/fork` in the terminal."""
import pytest

from cuse import cli
from cuse import config as config_module
from cuse.config import Config
from cuse.loop import Outcome
from cuse.session import Session
from cuse.tui import commands


def made(root, goal, workdir, end="done"):
    s = Session.new(goal, root=root, workdir=workdir)
    s.append("user", content=goal)
    if end:
        s.append("end", status=end, answer="ok", steps=1, seconds=1, usage={}, verified="")
    return s


def test_newest_session_of_a_working_folder(tmp_path):
    root, a, b = tmp_path / "sessions", tmp_path / "a", tmp_path / "b"
    first = made(root, "one", a)
    made(root, "two", b)
    third = made(root, "three", a)
    assert Session.newest(root, a) == third.id != first.id
    assert Session.newest(root, tmp_path / "c") is None
    assert Session.load(third.id, root=root).events()[0]["workdir"] == str(a.resolve())


def test_fork_last_copies_the_whole_log_and_leaves_the_source(tmp_path):
    src = made(tmp_path, "g", tmp_path)
    before = src.events()
    fork = src.fork_last()
    assert fork.id != src.id and Session.load(src.id, root=tmp_path).events() == before
    events = fork.events()
    assert events[-1]["type"] == "fork" and events[-1]["source"] == src.id
    assert [e["type"] for e in events[:-1]] == [e["type"] for e in before]


def test_ended(tmp_path):
    assert made(tmp_path, "g", tmp_path).ended()
    assert not made(tmp_path, "g", tmp_path, end="stopped").ended()
    assert not made(tmp_path, "g", tmp_path, end=None).ended()


@pytest.fixture
def running(monkeypatch, tmp_path):
    seen = {}

    def fake_run(goal, *, config, approver, session, state, workdir, follow_up=None, **kw):
        seen.update(goal=goal, session=session, follow_up=follow_up, workdir=workdir)
        session.append("end", status="done", answer="ok", steps=1, seconds=1, usage={}, verified="")
        return Outcome("done", "ok", 1, 1.0, {}, session.id)

    monkeypatch.setattr(cli.loop, "run", fake_run)
    monkeypatch.setattr(config_module, "load", lambda *a, **k: Config(root=tmp_path))
    return seen


def test_continue_carries_on_the_newest_session_of_this_folder(running, tmp_path, monkeypatch, capsys):
    root, work = tmp_path / "runs" / "sessions", tmp_path / "w"
    work.mkdir()
    old = made(root, "first", work)
    made(root, "elsewhere", tmp_path / "other")
    assert cli.main(["--plain", "-c", "--workdir", str(work), "and", "then"]) == 0
    assert running["session"].id == old.id and running["follow_up"] == "and then"


def test_continue_without_a_request_resumes_a_stopped_run(running, tmp_path):
    root, work = tmp_path / "runs" / "sessions", tmp_path / "w"
    old = made(root, "first", work, end="stopped")
    assert cli.main(["--plain", "--continue", "--workdir", str(work)]) == 0
    assert running["session"].id == old.id and running["follow_up"] is None


def test_continue_with_no_session_here_is_an_error(running, tmp_path):
    with pytest.raises(SystemExit):
        cli.main(["--plain", "-c", "--workdir", str(tmp_path / "empty"), "x"])


def test_fork_continues_a_copy(running, tmp_path):
    root = tmp_path / "runs" / "sessions"
    src = made(root, "first", tmp_path)
    before = src.events()
    assert cli.main(["--plain", "--fork", src.id, "try", "it", "differently"]) == 0
    fork = running["session"]
    assert fork.id != src.id and running["follow_up"] == "try it differently"
    assert Session.load(src.id, root=root).events() == before


def test_slash_fork_moves_the_conversation_to_a_copy(tmp_path):
    class Conv:
        def __init__(self):
            self.root, self.picked, self.said = tmp_path, [], []
            self.session = made(tmp_path, "g", tmp_path)

        def say(self, text, style="muted"):
            self.said.append(str(text))
    conv = Conv()
    src = conv.session.id
    commands.c_fork(conv, "")
    assert conv.session.id != src and conv.session.events()[-1]["source"] == src
    assert "fork" in commands.COMMANDS and "allow" in commands.COMMANDS


def test_a_new_plain_run_records_its_working_folder(running, tmp_path):
    work = tmp_path / "w"
    work.mkdir()
    assert cli.main(["--plain", "--workdir", str(work), "a", "goal"]) == 0
    assert running["session"].events()[0]["workdir"] == str(work.resolve())
    assert Session.newest(tmp_path / "runs" / "sessions", work) == running["session"].id


@pytest.fixture(autouse=True)
def _a_key_is_set(monkeypatch):
    """These tests are about runs, not first run (test_cli_firstrun.py): a key counts as set."""
    from cuse.tui import firstrun
    monkeypatch.setattr(firstrun, "needs_key", lambda cfg: False)

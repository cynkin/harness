"""cuse/cli.py: --plain, --json and output that is not a terminal print exactly what the old CLI
printed (session_overwrite.plain.txt was written by the old show() before the terminal interface
existed), and the subcommands are words of their own."""
import json
import types
from pathlib import Path

import pytest

from cuse import cli
from cuse import config as config_module
from cuse.config import Config
from cuse.loop import Outcome

HERE = Path(__file__).parent / "fixtures"
EVENTS = [json.loads(line) for line in (HERE / "session_overwrite.jsonl").read_text(encoding="utf-8").splitlines()]
PLAIN = (HERE / "session_overwrite.plain.txt").read_text(encoding="utf-8")


@pytest.fixture
def replaying(monkeypatch, tmp_path):
    """loop.run replays the recorded log into the session, as a real run would write it."""
    seen = {}

    def fake_run(goal, *, config, approver, session, state, workdir, **kw):
        seen.update(goal=goal, approver=approver, state=state, kw=kw)
        for e in EVENTS[1:]:
            fields = {k: v for k, v in e.items() if k not in ("seq", "t", "type")}
            session.append(e["type"], **fields)
        end = EVENTS[-1]
        return Outcome(end["status"], end["answer"], end["steps"], end["seconds"], end["usage"],
                       session.id, end["verified"])

    monkeypatch.setattr(cli.loop, "run", fake_run)
    monkeypatch.setattr(config_module, "load", lambda *a, **k: Config(root=tmp_path))
    return seen


def test_plain_is_the_old_output(replaying, capsys):
    rc = cli.main(["--plain", "Replace", "the", "notes"])
    out = capsys.readouterr().out
    assert rc == 0
    lines = out.split("\n")
    assert lines[0].startswith("session ") and lines[1] == "goal: Replace the notes"
    body = "\n".join(lines[2:])
    end = EVENTS[-1]
    u = end["usage"]
    tail = (f"\n{end['status'].upper()} (check: {end['verified']})  {end['steps']} steps, {end['seconds']:.0f}s, "
            f"{u['prompt'] + u['completion']:,} tokens, {u['cache_hit']:.0%} cached, ${u['cost']:.4f}\n"
            f"{end['answer']}\n")
    assert body == PLAIN + tail
    assert type(replaying["approver"]).__name__ == "TerminalApprover"


def test_json_is_one_line_at_the_end(replaying, capsys):
    cli.main(["--json", "--yes", "goal"])
    last = capsys.readouterr().out.strip().splitlines()[-1]
    data = json.loads(last)
    assert data["status"] == "done" and data["steps"] == 6 and data["verified"] == "yes"
    assert type(replaying["approver"]).__name__ == "AutoApprover"


def test_not_a_terminal_is_plain(replaying, capsys):
    cli.main(["goal"])                          # pytest's stdin is not a terminal
    assert capsys.readouterr().out.split("\n")[1] == "goal: goal"


def test_drawn_only_in_a_real_terminal(monkeypatch):
    args = types.SimpleNamespace(plain=False, json=False, quiet=False)
    tty = types.SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(cli.sys, "stdin", tty)
    monkeypatch.setattr(cli.sys, "stdout", tty)
    monkeypatch.delenv("NO_COLOR", raising=False)
    assert cli.drawn(args)
    for flag in ("plain", "json", "quiet"):
        assert not cli.drawn(types.SimpleNamespace(**{**vars(args), flag: True}))
    monkeypatch.setenv("NO_COLOR", "1")
    assert not cli.drawn(args)
    monkeypatch.delenv("NO_COLOR")
    monkeypatch.setattr(cli.sys, "stdout", types.SimpleNamespace(isatty=lambda: False))
    assert not cli.drawn(args)


def test_no_goal_without_a_terminal_is_the_old_error(replaying, capsys):
    with pytest.raises(SystemExit):
        cli.main([])
    assert "give a goal" in capsys.readouterr().err


def test_subcommands_are_words_of_their_own(replaying, monkeypatch, capsys):
    called = []
    monkeypatch.setattr(cli, "subcommand", lambda name, rest: called.append((name, rest)) or 0)
    cli.main(["sessions"])
    cli.main(["search", "cheap", "books"])
    cli.main(["--plain", "search the web for cheap books"])   # one quoted goal: a run, not a search
    assert called == [("sessions", []), ("search", ["cheap", "books"])]
    assert replaying["goal"] == "search the web for cheap books"


def test_sessions_subcommand_lists(monkeypatch, tmp_path, capsys):
    from cuse.session import Session
    monkeypatch.setattr(config_module, "load", lambda *a, **k: Config(root=tmp_path))
    s = Session.new("tidy the folder", root=tmp_path / "runs" / "sessions")
    s.append("end", status="done", answer="", steps=1, seconds=1, usage={}, verified="yes")
    assert cli.main(["sessions"]) == 0
    out = capsys.readouterr().out
    assert s.id in out and "done" in out and "tidy the folder" in out


@pytest.fixture(autouse=True)
def _a_key_is_set(monkeypatch):
    """These tests are about runs, not first run (test_cli_firstrun.py): a key counts as set."""
    from cuse.tui import firstrun
    monkeypatch.setattr(firstrun, "needs_key", lambda cfg: False)

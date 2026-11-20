"""Custom slash commands (parity F2)."""
from types import SimpleNamespace as NS

from cuse import commands


def write(folder, name, text):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.md").write_text(text, encoding="utf-8")


def test_a_command_expands_its_arguments_and_the_persons_own_win(tmp_path):
    work = tmp_path / "work"
    write(tmp_path / "commands", "review", "---\ndescription: Review a folder\nargument-hint: <folder>\n---\nReview $ARGUMENTS now.")
    write(work / ".cuse" / "commands", "review", "Project review of $1.")
    write(work / ".cuse" / "commands", "tidy", "Tidy the folder.")
    text, c = commands.resolve("/review src/app", tmp_path, work)
    assert text == "Review src/app now." and c.level == "home" and c.description == "Review a folder"
    text, c = commands.resolve("/tidy keep the logs", tmp_path, work)
    assert text == "Tidy the folder.\n\nkeep the logs" and c.level == "project"
    assert commands.resolve("/nothing here", tmp_path, work) == ("/nothing here", None)
    assert commands.resolve("plain goal", tmp_path, work) == ("plain goal", None)
    assert {r["name"] for r in commands.listing(tmp_path, work)} == {"review", "tidy"}


def test_numbered_arguments(tmp_path):
    write(tmp_path / "commands", "move", "Move $1 to $2.")
    assert commands.resolve("/move a.txt b/", tmp_path)[0] == "Move a.txt to b/."


def test_the_terminal_runs_a_custom_command(tmp_path):
    from cuse.tui import commands as tui
    write(tmp_path / "commands", "hello", "Say hello to $ARGUMENTS.")
    ran = []
    conv = NS(cfg=NS(root=tmp_path), workdir=tmp_path, running=False, say=lambda *a, **k: None,
              run=lambda text: ran.append(text))
    tui.dispatch(conv, "/hello Sam")
    assert ran == ["Say hello to Sam."]

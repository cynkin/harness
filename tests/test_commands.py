"""The owner's rules for what a terminal command may do unasked."""
import pytest

from agent import commands

GOAL = "open terminal, ssh into wdesktop, cd e:, echo 'hello'"


@pytest.mark.parametrize("command", ["ssh wdesktop", "cd e:", "echo 'hello'", "ls -la", "git status",
                                     "tail -f log.txt", "python --version", "cmd 2>&1 | more"])
def test_ordinary_commands_run_unasked(command):
    assert commands.needs_yes(command, GOAL) is None


@pytest.mark.parametrize("command", ["rm notes.txt", "del notes.txt", "Remove-Item C:\\x -Recurse",
                                     "rmdir old", "echo hi > notes.txt", "Set-Content a.txt hi",
                                     "git reset --hard HEAD~1", "git clean -fd", "cd x && rm -rf y",
                                     "ssh wdesktop rm a.txt", "cp -f a b", "Copy-Item a b -Force"])
def test_what_cannot_be_undone_is_always_asked(command):
    # Even spelled out word for word in the goal.
    assert commands.needs_yes(command, f"run {command}")


@pytest.mark.parametrize("command", ["sudo apt update", "runas /user:admin cmd",
                                     "Start-Process pwsh -Verb RunAs", "reg add HKCU\\x", "chmod 777 a"])
def test_admin_is_always_asked(command):
    assert "administrator" in commands.needs_yes(command, f"run {command}") \
        or "system" in commands.needs_yes(command, f"run {command}")


@pytest.mark.parametrize("command", ["mv a.txt old/", "move a.txt d:\\", "cp a.txt b/",
                                     "mkdir e:\\new", "echo hi >> log.txt", "Out-File -Append x.txt"])
def test_moves_and_saves_are_asked_unless_the_goal_says_them(command):
    assert commands.needs_yes(command, "tidy up my files")
    assert commands.needs_yes(command, f"then run {command} please") is None


def test_a_password_prompt_is_the_persons():
    assert "password" in commands.asks_for_secret("PS C:\\> ssh wdesktop\nowner@wdesktop's password: ")
    assert "trust" in commands.asks_for_secret(
        "Are you sure you want to continue connecting (yes/no/[fingerprint])? ")
    # Logged in by key: nothing to ask, the run goes on.
    assert commands.asks_for_secret("PS C:\\> ssh wdesktop\nMicrosoft Windows\nowner@WDESKTOP C:\\> ") is None
    assert commands.asks_for_secret("the password: was changed yesterday\nPS C:\\>") is None


@pytest.mark.parametrize("shown, ready", [
    ("PS C:\\Users\\Owner V> ", True), ("owner@WDESKTOP E:\\>", True), ("me@box:~$ ", True),
    ("C:\\Windows>", True),
    # A program's own prompt: ollama's chat, Python's; or one still printing.
    ("success\n>>> Send a message (/? for help)", False), (">>> ", False), ("pulling manifest", False),
    ("", False)])
def test_a_command_is_typed_only_at_a_shells_prompt(shown, ready):
    assert commands.at_prompt(shown) is ready


def test_the_goals_commands_are_written_once(monkeypatch):
    calls = []
    monkeypatch.setattr(commands.advisor, "write",
                        lambda prompt, schema=None: calls.append(prompt) or
                        '{"commands": ["ssh wdesktop", "cd e:", "echo \'hello\'"]}')
    commands._written.clear()
    assert commands.from_goal(GOAL) == ["ssh wdesktop", "cd e:", "echo 'hello'"]
    assert commands.from_goal(GOAL) and len(calls) == 1
    # In the goal's order: cd e: after ssh, on the other machine.
    commands.start(GOAL)
    assert commands.next_of(GOAL) == ["ssh wdesktop"]
    commands.ran(GOAL, "cd e:")                 # out of order: does not skip ssh
    assert commands.next_of(GOAL) == ["ssh wdesktop"]
    commands.ran(GOAL, "ssh wdesktop")
    assert commands.next_of(GOAL) == ["cd e:"]
    commands.ran(GOAL, "cd e:")
    commands.ran(GOAL, "echo 'hello'")
    assert commands.next_of(GOAL) == []
    monkeypatch.setattr(commands.advisor, "write", lambda prompt, schema=None: None)
    commands._written.clear()
    assert commands.from_goal(GOAL) == []

"""The goal's terminal commands, in order (legacy/agent_engine/goal_commands.py;
split out of tests/test_commands.py when the engine was retired)."""
from legacy.agent_engine import goal_commands as commands

GOAL = "open terminal, ssh into wdesktop, cd e:, echo 'hello'"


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

"""The replay tool: a recorded prompt put back to the model. Offline, with the model stubbed."""
import importlib.util
import json
import pathlib

from agent import loop

ROOT = pathlib.Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("replay", ROOT / "scripts" / "replay.py")
replay = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(replay)


def _run(path):
    lines = [
        {"type": "decision", "n": 7, "step": "s", "prompt": "PLAN PROMPT", "verb": "click",
         "arg": "the Save order button", "excluded": ["done"], "outcome": "dead end"},
        {"type": "reflection", "n": 8, "step": "s", "prompt": "REFLECT PROMPT",
         "problem": "p", "next": "Click Save order again."},
        {"type": "end", "goal": "g"},
    ]
    path.write_text("\n".join(json.dumps(line) for line in lines), encoding="utf-8")
    return path


def test_the_listing_numbers_decisions_and_reflections(tmp_path, capsys):
    replay.main([str(_run(tmp_path / "run.jsonl"))])
    out = capsys.readouterr().out
    assert "#1   [7] click: the Save order button   (dead end)" in out
    assert "#2   [8] REFLECTION -> Click Save order again." in out


def test_a_decision_is_asked_again_with_its_own_prompt_and_barred_verbs(tmp_path, monkeypatch, capsys):
    seen = []

    def generate(model, **kw):
        seen.append((kw["prompt"], kw["schema"]["properties"]["verb"]["enum"]))
        return json.dumps({"verb": "click", "arg": "the Yes, save order button"})

    monkeypatch.setattr(loop.ollama, "generate", generate)
    replay.main([str(_run(tmp_path / "run.jsonl")), "--at", "1", "--reps", "3"])
    out = capsys.readouterr().out
    assert "recorded: click: the Save order button" in out
    assert "3/3  click: the Yes, save order button" in out
    assert seen[0][0] == "PLAN PROMPT" and "done" not in seen[0][1]


def test_an_edited_prompt_replaces_the_recorded_one(tmp_path, monkeypatch, capsys):
    prompts = []

    def generate(model, **kw):
        prompts.append(kw["prompt"])
        return json.dumps({"problem": "A dialog asks to confirm.", "next": "Click Yes, save order."})

    monkeypatch.setattr(loop.ollama, "generate", generate)
    edited = tmp_path / "prompt.txt"
    edited.write_text("EDITED", encoding="utf-8")
    replay.main([str(_run(tmp_path / "run.jsonl")), "--at", "2", "--reps", "2",
                 "--prompt-file", str(edited)])
    out = capsys.readouterr().out
    assert prompts == ["EDITED", "EDITED"] and "edited prompt" in out
    assert "2/2  Click Yes, save order." in out


def test_show_prints_the_prompt(tmp_path, capsys):
    replay.main([str(_run(tmp_path / "run.jsonl")), "--at", "2", "--show"])
    assert capsys.readouterr().out.strip() == "REFLECT PROMPT"

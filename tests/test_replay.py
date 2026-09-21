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


_sizes_spec = importlib.util.spec_from_file_location("prompt_sizes",
                                                     ROOT / "scripts" / "prompt_sizes.py")
prompt_sizes = importlib.util.module_from_spec(_sizes_spec)
_sizes_spec.loader.exec_module(prompt_sizes)


def test_prompt_sizes_script_reads_a_trajectory(tmp_path, monkeypatch, capsys):
    """Every decision's prompt is counted by the planner's own tokenizer, as Ollama reports it."""
    run = tmp_path / "wizard-graph-0-1.jsonl"
    lines = [{"type": "decision", "n": n, "prompt": "p" * size, "verb": "click", "arg": "x"}
             for n, size in enumerate([100, 300, 200])]
    lines.append({"type": "reflection", "n": 9, "prompt": "r" * 5000})
    run.write_text("\n".join(json.dumps(line) for line in lines), encoding="utf-8")
    monkeypatch.setattr(prompt_sizes, "tokens", lambda prompt: len(prompt))
    prompt_sizes.main([str(run)])
    out = capsys.readouterr().out
    assert "3 planner prompts" in out, "reflections are not planner decisions"
    assert "smallest 100" in out and "median 200" in out and "largest 300" in out
    assert "wizard-graph-0-1.jsonl [1]" in out, "where the largest was"
    assert f"budget {prompt_sizes.config.PLANNER_PROMPT_BUDGET}" in out


_refusals_spec = importlib.util.spec_from_file_location(
    "replay_refusals", ROOT / "scripts" / "replay_refusals.py")
replay_refusals = importlib.util.module_from_spec(_refusals_spec)
_refusals_spec.loader.exec_module(replay_refusals)


def test_replay_refusals_script_reads_a_trajectory(tmp_path, capsys):
    """Each "already tried" refusal, judged again by whether the screen had moved since."""
    tried = ("That action was already tried and changed nothing. Take a different kind "
             "of action.")

    def prompt(screen, *history):
        return (f"GOAL: g\n\nCURRENT SCREEN:\n{screen}\n\nALREADY DONE (do not repeat):\n"
                + "\n".join(f"- {h}" for h in history or ["(none)"]) + "\n\nNext action:")

    empty, named = "A Save As dialog; File name is empty.", "A Save As dialog; File name: notes.txt."
    decisions = [
        (empty, (), "click", "the Save button"),
        (empty, ("click: the Save button",), "click", "the Save button"),
        (empty, ("click: the Save button", tried), "fill", "the File name field = notes.txt"),
        (named, (tried, "fill: the File name field = notes.txt"), "click", "the Save button"),
        (named, ("fill: the File name field = notes.txt", tried), "done", "saved"),
    ]
    lines = [{"type": "decision", "n": n, "prompt": prompt(screen, *history), "verb": verb,
              "arg": arg} for n, (screen, history, verb, arg) in enumerate(decisions)]
    lines += [{"type": "end"}, {"type": "verdict", "verdict": "fail", "task": "desktop-save"}]
    run = tmp_path / "desktop-save-graph-1-1.jsonl"
    run.write_text("\n".join(json.dumps(line) for line in lines), encoding="utf-8")
    (tmp_path / "unjudged.jsonl").write_text(json.dumps(lines[0]), encoding="utf-8")
    replay_refusals.main([str(tmp_path / "unjudged.jsonl"), str(run)])
    out = capsys.readouterr().out
    assert "desktop-save-graph-1-1.jsonl  fail  [1] click: the Save button  refused -> refused" in out
    assert ("desktop-save-graph-1-1.jsonl  fail  [3] click: the Save button  refused -> allowed"
            " (the screen differs from [0])") in out
    assert "2 refusals as already tried in 1 judged run(s): 1 would now be allowed" in out
    assert "unjudged" not in out, "only runs with a bench verdict"


_gspec = importlib.util.spec_from_file_location("replay_grounding",
                                                ROOT / "scripts" / "replay_grounding.py")
replay_grounding = importlib.util.module_from_spec(_gspec)
_gspec.loader.exec_module(replay_grounding)


def test_replay_grounding_script_reads_the_bench_logs(tmp_path, capsys):
    """desktop-save's miss and a named Save, over two logs (grounding-by-name.md)."""
    (tmp_path / "desktop-save-graph-fail.log").write_text("\n".join([
        "[3] click: the Save as… button   [step 2/4]   (1.2s)",
        "  -> found the 'Notes' EditControl",
        "  (the screen did not change)",
        "verdict: fail"]), encoding="utf-8")
    (tmp_path / "form-graph-pass.log").write_text("\n".join([
        "[1] fill: the Name field = Ana   [step 1/2]   (0.9s)",
        "  -> found the 'Name' EditControl (by its name)",
        "[2] click: the Save changes button   [step 2/2]   (0.4s)",
        "  -> found the 'Save changes' ButtonControl",
        "verdict: pass"]), encoding="utf-8")
    replay_grounding.main(sorted(str(p) for p in tmp_path.glob("*.log")))
    out = capsys.readouterr().out
    assert "groundings on a named control: 3; the words carried the name: 2; they did not: 1" in out
    assert "found by its name, no vision call: 1" in out
    assert "desktop-save-graph-fail.log [fail] click: 'the Save as… button' -> 'Notes' EditControl" in out

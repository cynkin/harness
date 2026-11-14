"""Recording what a run decided, and turning it into training data. Offline."""
import importlib.util
import json
import pathlib

from legacy.agent_engine import trace

ROOT = pathlib.Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("make_dataset", ROOT / "legacy" / "scripts" / "make_dataset.py")
make_dataset = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(make_dataset)


def _state(current=0, stuck=0, unmet=()):
    return {"subgoals": ["a", "b", "c"], "current": current, "stuck": stuck,
            "unmet": list(unmet), "steps": 0}


def test_each_decision_is_labelled_by_what_came_of_it(tmp_path):
    t = trace.Trace(tmp_path / "run.jsonl", "goal")
    t.decide(_state(0, 0), "p1", "fill", "the Name field = Ana")
    t.decide(_state(1, 0), "p2", "click", "the Subscribe button")   # the fill ticked a step
    t.decide(_state(1, 1), "p3", "look", "is it there?")            # the click was refused
    t.decide(_state(1, 1), "p4", "click", "the Save button")        # the look changed nothing
    t.decide(_state(2, 0, unmet=["b"]), "p5", "done", "ok")         # then a step was given up
    path = t.finish(_state(2, 0, unmet=["b"]), None)

    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    decisions = [line for line in lines if line["type"] == "decision"]
    assert [d["outcome"] for d in decisions] == \
        ["progress", "dead end", "neutral", "dead end", "neutral"]
    assert decisions[0]["prompt"] == "p1" and decisions[0]["step"] == "a"
    assert not any(k.startswith("_") for d in decisions for k in d), "internals stay internal"
    assert lines[-1]["type"] == "end"


def test_a_reflection_is_recorded_in_order_without_disturbing_the_labels(tmp_path):
    t = trace.Trace(tmp_path / "run.jsonl", "goal")
    t.decide(_state(0, 0), "p1", "fill", "the Name field = Ana")
    t.reflect(_state(0, 2), "r1", "A pop-up covers the form.", "Click No thanks.")
    t.decide(_state(0, 2), "p2", "click", "the No thanks button")
    t.reflect(_state(0, 2), "r2")                                   # nothing usable came back
    path = t.finish({**_state(1, 0), "lessons": ["Click No thanks."]}, "ok")

    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert [line["type"] for line in lines] == \
        ["decision", "reflection", "decision", "reflection", "end"]
    assert lines[0]["outcome"] == "dead end" and lines[2]["outcome"] == "progress"
    assert lines[1] == {"type": "reflection", "n": 0, "step": "a", "prompt": "r1",
                        "problem": "A pop-up covers the form.", "next": "Click No thanks."}
    assert lines[3]["next"] is None and lines[-1]["lessons"] == ["Click No thanks."]


def test_reflections_never_become_training_examples(tmp_path):
    t = trace.Trace(tmp_path / "a.jsonl", "goal")
    t.decide(_state(0, 0), "p1", "fill", "the Name field = Ana")
    t.reflect(_state(0, 0), "r1", "problem", "advice")
    path = t.finish(_state(1, 0), "ok")
    trace.add_verdict(path, "pass", task="form")
    data = make_dataset.build(tmp_path, hold_out=[])
    assert [e["messages"][0]["content"] for e in data["train"]] == ["p1"]


def _recorded(path, verdict, outcomes, task="form"):
    lines = [{"type": "decision", "n": i, "step": "s", "prompt": f"p{i}", "verb": "click",
              "arg": f"a{i}", "excluded": [], "outcome": outcome}
             for i, outcome in enumerate(outcomes)]
    lines.append({"type": "end", "goal": "g"})
    if verdict:
        lines.append({"type": "verdict", "verdict": verdict, "task": task})
    path.write_text("\n".join(json.dumps(line) for line in lines), encoding="utf-8")


def test_only_good_decisions_from_passing_runs_become_examples(tmp_path):
    _recorded(tmp_path / "a.jsonl", "pass", ["progress", "dead end", "neutral"])
    _recorded(tmp_path / "b.jsonl", "fail", ["progress"])
    _recorded(tmp_path / "c.jsonl", None, ["progress"])                 # never judged
    _recorded(tmp_path / "d.jsonl", "pass", ["progress"], task="wizard")
    data = make_dataset.build(tmp_path, hold_out=["wizard"])

    assert [json.loads(e["messages"][1]["content"])["arg"] for e in data["train"]] == ["a0", "a2"]
    assert data["train"][0]["messages"][0] == {"role": "user", "content": "p0"}
    assert len(data["test"]) == 1, "the held-out task is kept for testing"
    assert data["counts"]["runs that did not pass"] == 1
    assert data["counts"]["runs not judged"] == 1


def test_the_bench_verdict_is_added_to_a_recorded_run(tmp_path):
    path = trace.Trace(tmp_path / "run.jsonl", "goal").finish(_state(), "ok")
    trace.add_verdict(path, "pass", task="form")
    last = json.loads(path.read_text(encoding="utf-8").splitlines()[-1])
    assert last == {"type": "verdict", "verdict": "pass", "task": "form"}


def test_the_end_line_records_what_is_still_unmet(tmp_path):
    """A step confirmed only at the end stays in state["unmet"]; the record says what is left."""
    t = trace.Trace(tmp_path / "run.jsonl", "goal")
    t.decide(_state(0, 0), "p1", "fill", "the Name field = Ana")
    path = t.finish(_state(2, 0, unmet=["a", "b"]), "done", unmet=["b"])
    end = json.loads(path.read_text(encoding="utf-8").splitlines()[-1])
    assert end["type"] == "end" and end["unmet"] == ["b"]

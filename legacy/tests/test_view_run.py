"""The run viewer: a recorded run rendered as a page. Offline."""
import importlib.util
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("view_run", ROOT / "legacy" / "scripts" / "view_run.py")
view_run = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(view_run)


def _run(path, verdict="pass"):
    lines = [
        {"type": "decision", "n": 0, "step": "The name field contains exactly 'Ana'",
         "prompt": "GOAL: fill <b>", "verb": "fill", "arg": "the Name field = <Ana>",
         "excluded": [], "outcome": "dead end"},
        {"type": "reflection", "n": 1, "step": "The name field contains exactly 'Ana'",
         "prompt": "An agent is stuck", "problem": "A pop-up covers the form.",
         "next": "Click No thanks."},
        {"type": "decision", "n": 1, "step": "The name field contains exactly 'Ana'",
         "prompt": "p2", "verb": "click", "arg": "the No thanks button",
         "excluded": ["click"], "outcome": "progress"},
        {"type": "end", "goal": "fill the name as 'Ana'", "subgoals": ["a", "b"],
         "result": None, "stopped": None, "unmet": ["b"], "lessons": ["Click No thanks."]},
    ]
    if verdict:
        lines.append({"type": "verdict", "verdict": verdict, "task": "popup"})
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\nnot json\n",
                    encoding="utf-8")
    return path


def test_a_run_page_shows_decisions_reflections_and_the_summary(tmp_path):
    page = view_run.render(_run(tmp_path / "popup-graph-0-1.jsonl"))
    assert "fill: the Name field = &lt;Ana&gt;" in page, "page text is escaped"
    assert "GOAL: fill &lt;b&gt;" in page and "<b>Problem:</b> A pop-up covers the form." in page
    assert page.index("class='card dead'") < page.index("class='card reflection'") \
        < page.index("No thanks button"), "in the order they happened"
    assert "2 decisions: 1 progress, 1 dead end, 0 neutral; 1 reflections" in page
    assert "<li>b</li>" in page and "Click No thanks." in page
    assert "class='badge pass'" in page and "not allowed: click" in page


def test_an_unjudged_run_and_an_index_render(tmp_path):
    path = _run(tmp_path / "demo.jsonl", verdict=None)
    assert "not judged" in view_run.render(path)
    index = view_run.render_index([path])
    assert "href='demo.html'" in index and "not judged" in index


def test_the_script_writes_pages_and_an_index(tmp_path, monkeypatch):
    monkeypatch.setattr(view_run, "VIEWS", tmp_path / "views")
    a, b = _run(tmp_path / "a.jsonl"), _run(tmp_path / "b.jsonl", verdict="fail")
    view_run.main([str(a), str(b)])
    assert {p.name for p in (tmp_path / "views").iterdir()} == {"a.html", "b.html", "index.html"}

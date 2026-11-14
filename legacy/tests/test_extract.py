"""What a goal asks for as rows (advisor.extract), into a run's data and a .csv or .json file."""
import json

from legacy.agent_engine import advisor, engine

PAGE = """Plans
Basic  $8.25 a month
Plus  $12.00 a month
Team  $30.50 a month"""


def _replying(rows, asked=None):
    def ask(who, prompt, schema, label, num_predict=300, local=False):
        if asked is not None:
            asked.append({"prompt": prompt, "schema": schema, "local": local})
        return json.dumps({"rows": rows})
    return ask


def test_rows_are_kept_only_when_every_value_is_on_the_pages(monkeypatch, capsys):
    monkeypatch.setattr(advisor, "name", lambda: "ollama:qwen3:8b")
    monkeypatch.setattr(advisor, "_ask", _replying([
        {"plan": "Basic", "price": "$8.25"}, {"plan": "Plus", "price": "$12.00"},
        {"plan": "Enterprise", "price": "$99.00"}]))                  # not on the page
    rows = advisor.extract("list the plans with their name and price", [PAGE], rows=True)
    assert rows == [{"plan": "Basic", "price": "$8.25"}, {"plan": "Plus", "price": "$12.00"}]
    assert "1 row(s) had a value the pages do not show" in capsys.readouterr().out


def test_a_goal_that_asks_for_no_list_is_not_extracted(monkeypatch):
    monkeypatch.setattr(advisor, "name", lambda: "ollama:qwen3:8b")
    monkeypatch.setattr(advisor, "_ask", lambda *a, **k: pytest_fail())
    assert advisor.extract("open the Plus plan", [PAGE], rows=False) is None


def pytest_fail():
    raise AssertionError("the advisor was asked")


def test_the_callers_shape_names_the_columns(monkeypatch):
    # browser-use's output_model_schema.
    monkeypatch.setattr(advisor, "name", lambda: "ollama:qwen3:8b")
    asked = []
    monkeypatch.setattr(advisor, "_ask", _replying([{"name": "Team", "monthly": "$30.50"}], asked))
    shape = {"type": "object", "properties": {"name": {"type": "string"}, "monthly": {"type": "string"}},
             "required": ["name", "monthly"]}
    assert advisor.extract("the dearest plan", [PAGE], shape=shape) == [{"name": "Team", "monthly": "$30.50"}]
    assert "with the keys name, monthly" in asked[0]["prompt"]
    assert asked[0]["schema"]["properties"]["rows"]["items"] == shape


def test_a_csv_the_goal_names_is_written_from_the_rows(monkeypatch, tmp_path):
    monkeypatch.setattr(engine.config, "WRITE_DIR", tmp_path)
    monkeypatch.setattr(advisor, "name", lambda: "ollama:qwen3:8b")
    asked = []
    monkeypatch.setattr(advisor, "_ask", _replying(
        [{"plan": "Basic", "price": "$8.25"}, {"plan": "Team", "price": "$30.50"}], asked))
    monkeypatch.setattr(advisor, "write", lambda *a: pytest_fail())  # no free text for a table
    goal = "save each plan with its name and price as plans.csv"
    run = engine.Run(None, goal)
    run.log = lambda *a: None
    view = engine.View({"url": "", "title": "Plans", "text": PAGE, "controls": [], "more_below": False,
                        "more_above": False, "fingerprint": "f"}, goal, run.refused, run.stale, run.history)
    assert run.write_file(view, {"text": PAGE, "controls": []})
    assert (tmp_path / "plans.csv").read_text() == "plan,price\nBasic,$8.25\nTeam,$30.50\n"
    assert run.data == [{"plan": "Basic", "price": "$8.25"}, {"plan": "Team", "price": "$30.50"}]
    assert asked[0]["local"] is False


def test_a_file_of_the_persons_is_extracted_locally_only(monkeypatch, tmp_path):
    monkeypatch.setattr(engine.config, "WRITE_DIR", tmp_path)
    monkeypatch.setattr(advisor, "name", lambda: "ollama:qwen3:8b")
    asked = []
    monkeypatch.setattr(advisor, "_ask", _replying([{"plan": "Basic", "price": "$8.25"}], asked))
    run = engine.Run(None, "save each plan with its price as plans.json")
    run.log = lambda *a: None
    run.from_files = [PAGE]                                          # read from the person's file
    view = engine.View({"url": "", "title": "Plans", "text": "", "controls": [], "more_below": False,
                        "more_above": False, "fingerprint": "f"}, run.goal, run.refused, run.stale, run.history)
    assert run.write_file(view, {"text": "", "controls": []})
    assert json.loads((tmp_path / "plans.json").read_text()) == [{"plan": "Basic", "price": "$8.25"}]
    assert asked[0]["local"] is True

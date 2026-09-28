"""agent/ledger.py: every run kept, and the text models' hand-offs counted."""
import json

from agent import ledger, usage


def test_a_run_its_models_and_where_it_stuck_are_kept(monkeypatch, tmp_path):
    monkeypatch.setenv("CUSE_LEDGER", "1")
    monkeypatch.setattr(ledger, "LEDGER", tmp_path / "ledger.jsonl")
    monkeypatch.setattr(ledger, "STATS", tmp_path / "model_stats.json")
    monkeypatch.setattr(ledger, "ROOT", tmp_path)
    usage.reset()
    ledger.start("will it rain tomorrow?", "plan", max_steps=20)
    usage.add("jev-ultrafast", {"input_tokens": 900, "output_tokens": 4})
    ledger.qwen_failed("planner calls", "plan fails its checks: no read step")
    ledger.text_task("planner calls", "deepseek:deepseek-flash")
    ledger.text_task("goal sorting", "ollama:qwen3:4b")
    ledger.move("CLICK", "Search", "clicked")
    ledger.move("CLICK", "Accept", "not done: covered by 'Privacy Promise'")
    ledger.finish(True, "done", "No rain tomorrow.")
    row = json.loads((tmp_path / "ledger.jsonl").read_text(encoding="utf-8"))
    assert row["goal"] == "will it rain tomorrow?" and row["done"] and row["moves"] == 2
    assert row["decisions"] == 1 and row["tokens"]["hosted"] == 904
    assert row["tasks"] == {"planner calls": {"deepseek:deepseek-flash": 1}, "goal sorting": {"ollama:qwen3:4b": 1}}
    assert row["stuck"][0]["on"] == "Accept" and row["deepseek_rescued"] == 1
    stats = json.loads((tmp_path / "model_stats.json").read_text(encoding="utf-8"))
    assert stats["qwen_failed"] == 1 and stats["deepseek_rescued"] == 1 and stats["qwen_ok"] == 1


def test_a_run_that_raised_says_where(monkeypatch, tmp_path):
    monkeypatch.setenv("CUSE_LEDGER", "1")
    monkeypatch.setattr(ledger, "LEDGER", tmp_path / "ledger.jsonl")
    monkeypatch.setattr(ledger, "STATS", tmp_path / "model_stats.json")
    ledger.start("g", "screen")
    try:
        try:
            raise TimeoutError("Jev did not answer")
        finally:
            ledger.finish(False, "stopped")
    except TimeoutError:
        pass
    row = json.loads((tmp_path / "ledger.jsonl").read_text(encoding="utf-8"))
    assert row["error"] == "TimeoutError: Jev did not answer" and "test_ledger.py" in row["error_at"]

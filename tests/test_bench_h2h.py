import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import bench_h2h  # noqa: E402


def test_every_h2h_task_exists():
    assert [t.id for t in bench_h2h.tasks()] == list(bench_h2h.H2H)


def test_reviewer_tally_counts_and_passes_through(monkeypatch):
    from cuse import review
    seen = []
    monkeypatch.setattr(review, "review", lambda *a, count=None, **kw: count(
        SimpleNamespace(prompt=100, cached=90, completion=5), "m") or "v")
    tally = bench_h2h.ReviewerTally()
    tally.install()
    assert review.review("r", count=lambda u, m: seen.append(m)) == "v"
    assert (tally.prompt, tally.cached, tally.calls, seen) == (100, 90, 1, ["m"])


def test_table_splits_driver_and_reviewer():
    row = {"harness": "cuse", "model": "flash", "task": "web-poetry", "set": "web", "passed": True,
           "status": "done", "seconds": 30.0, "steps": 5, "tokens": 1100, "cost": 0.001,
           "prompt": 1000, "cached": 800, "reviewer_prompt": 200, "reviewer_cache_hit": 0.5,
           "cache_hit": 0.8, "questions": 0, "reason": ""}
    text = bench_h2h.table({"cuse": {"web-poetry": row}})
    # driver: (800 - 100) / (1000 - 200) = 88%; reviewer 50%
    assert "| 80% | 88% | 50% | 0 |" in text

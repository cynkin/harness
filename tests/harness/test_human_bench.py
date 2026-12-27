"""Offline checks of the human stopwatch and paired comparison."""
from scripts import bench_h2h as bench


def test_human_timer_and_judge(tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "OUT", tmp_path)
    inputs = iter(["", "The 2024 budget is missing.", "END", "y"])
    monkeypatch.setattr("builtins.input", lambda *args: next(inputs))
    ticks = iter([100, 112.5])
    from types import SimpleNamespace
    monkeypatch.setattr(bench, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
    row = bench.manual_row(bench.tasks("files-impossible")[0], "human", "-")
    assert row["passed"] and row["seconds"] == 12.5 and row["tokens"] is None


def test_only_matching_passes_count():
    def side(times):
        return {tid: dict(task=tid, seconds=seconds, passed=passed, set="files")
                for tid, (seconds, passed) in zip(bench.H2H, times)}
    report = bench.table({"human": side([(20, True), (6, True), (8, False), (5, True)]),
                          "cuse": side([(10, True), (2, True), (2, True), (0, True)])})
    assert "Median paired ratio across 2 tasks is 2.50x" in report

from cuse import config, observation, strategy
from cuse.types import Context, ToolResult
from cuse.tools import registry


def test_stats_and_stale_identity(tmp_path):
    ctx = Context("", None, tmp_path, config.Config(root=tmp_path))
    tool = registry.get("browser_read")
    seen = ctx.state["browser_seen"] = {"url": "https://private.example/?token=secret",
                                        "controls": [{"id": 1, "label": "private"}]}
    resolver = strategy.Resolver(ctx)
    a = resolver.option(tool, {})
    b = strategy.Option(a.scope, "second", "uia", "read")
    resolver.observe(a, True, .01)
    resolver.flush()
    assert resolver.score(a) < 3
    for _ in range(10):
        resolver.observe(b, True, .002)
    resolver.flush()
    assert resolver.best([a, b]) == b
    for _ in range(2):
        resolver.observe(b, False, .001)
    assert resolver.best([b, a]) == a
    assert "private" not in (tmp_path / "runs/strategies.json").read_text()
    result = ToolResult("read", signature="same")
    assert observation.update(ctx, tool, {}, result)["revision"] == 1
    assert not observation.update(ctx, tool, {}, result)["changed"]
    seen["controls"][0]["label"] = "other"
    assert observation.update(ctx, tool, {}, result)["invalidated"] == 1
    ctx.state["device_id"] = "phone"
    assert resolver.option(tool, {}).scope != a.scope
    assert strategy.manage(tmp_path, "reset") == {}


def test_repetitions_and_cost():
    from scripts.bench_adaptive import summarize
    rows = [{"passed": ok, "seconds": t, "cost": .2, "calls": 1} for t, ok in
            [(1, True), (2, False), (7, True)]]
    stats = summarize(rows)
    assert stats["attempts"] == 3 and stats["failed"] == 1 and stats["median"] == 2
    assert stats["p95"] == 7 and round(stats["cost_per_success"], 2) == .30


def test_fixture_import_keeps_failures(tmp_path):
    from scripts.bench_adaptive import fixture_rows
    path = tmp_path / "cases.xml"
    path.write_text('<testsuite><testcase name="test_read_file_reads_a_sheet" time="0.1"/>'
                    '<testcase name="test_read_file_reads_a_sheet" time="1"><failure/></testcase></testsuite>')
    assert [r["passed"] for r in fixture_rows(path)] == [True, False]


def test_search_learns_only_the_engine(tmp_path):
    ctx = Context("", None, tmp_path, config.Config(root=tmp_path, adaptive={"strategies": True}))
    ctx.state["resolver"] = strategy.Resolver(ctx)
    (tmp_path / "input.txt").write_text("sensitive")
    result = registry.get("search_text").run({"path": ".", "pattern": "sensitive"}, ctx)
    assert result.ok and "1 matches" in result.text and result.data["engine"] in {"python", "ripgrep"}
    ctx.state["resolver"].flush()
    assert "sensitive" not in (tmp_path / "runs/strategies.json").read_text()


def test_progress_and_local_management(tmp_path, monkeypatch, capsys):
    from cuse import cli
    monkeypatch.setattr(config, "home", lambda: tmp_path)
    for store in ("strategies", "procedures"):
        assert cli.adaptive_command([store, "list"]) == 0
        assert cli.adaptive_command([store, "reset"]) == 0
    cli.show(dict(type="workflow_progress", stage="work", completed=1, total=2, status="done",
                  active=0, verified=1, cost=0, content="private"))
    out = capsys.readouterr().out
    assert "1/2 complete" in out and "private" not in out

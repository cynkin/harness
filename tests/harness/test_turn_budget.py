"""One budget for a reply's results (docs/designs/spill-budget.md)."""
from cuse.types import ToolResult

from .test_loop import PLAN, add, done, go, reply, results

BIG = "A" * 20_000 + "B" * 20_000          # 40,000: exactly result_chars


def five(tmp_path, **limits):
    add("dump", run=lambda a, c: ToolResult(BIG))
    calls = [("dump", {"text": str(n)}) for n in range(5)]
    _, _, s = go(tmp_path, reply(PLAN), reply(*calls), reply(done()), limits=limits)
    return results(s)[1:6]


def test_five_big_results_share_one_budget(tmp_path):
    r = five(tmp_path)
    kept = [len(x["content"]) for x in r]
    # The budget, then the floor for each result past it (plus wrapping and cut lines).
    assert sum(kept) <= 120_000 + 2 * 4_000 + 5 * 400
    assert all(k >= 3_500 for k in kept)                 # a cut keeps 11/12 of its cap, never less
    assert [bool(x.get("saved")) for x in r][3:] == [True, True]    # later ones filed
    for x in r:
        if x.get("saved"):
            assert open(x["saved"], encoding="utf-8").read() == BIG
            assert x["saved"] in x["content"]


def test_three_big_results_are_unchanged(tmp_path):
    add("dump", run=lambda a, c: ToolResult(BIG))
    calls = [("dump", {"text": str(n)}) for n in range(3)]
    _, _, s = go(tmp_path, reply(PLAN), reply(*calls), reply(done()))
    assert not any(x.get("saved") for x in results(s)[1:4])


def test_budget_off(tmp_path):
    r = five(tmp_path, **{"context.turn_chars": 0})
    assert not any(x.get("saved") for x in r)


def test_budget_is_per_reply(tmp_path):
    add("dump", run=lambda a, c: ToolResult(BIG))
    replies = [reply(("dump", {"text": str(n)}), ("dump", {"text": f"{n}b"}), ("dump", {"text": f"{n}c"}))
               for n in range(2)]
    _, _, s = go(tmp_path, reply(PLAN), *replies, reply(done()), limits={})
    assert not any(x.get("saved") for x in results(s)[1:7])

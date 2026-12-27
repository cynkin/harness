"""Which calls of one reply run together (internal notes section 4)."""
import threading
import time

from cuse import loop
from cuse.tools import registry
from cuse.tools.registry import params
from cuse.types import Tool, ToolResult

from .test_loop import PLAN, Gate, done, go, reply, results, only_core_and_test_tools  # noqa: F401


def put(name, run=None, effect="read", toolset="test", parallel=None):
    registry.register(Tool(name=name, description=f"the {name} tool",
                           parameters=params({"path": {"type": "string"}}),
                           run=run or (lambda a, c: ToolResult(f"{name} {a.get('path', '')}")),
                           toolset=toolset, effect=effect, parallel_safe=parallel))


def t(name, effect="read", toolset="test", parallel=None):
    return Tool(name=name, description="", parameters={}, run=lambda a, c: ToolResult(""),
                toolset=toolset, effect=effect, parallel_safe=parallel)


def test_the_rule():
    assert loop.may_run_together(t("web_fetch", toolset="web"), {})
    assert loop.may_run_together(t("anything"), {})                       # a read
    assert loop.may_run_together(t("delegate", effect="act", toolset="agents"), {})
    assert loop.may_run_together(t("file_write", effect="write", toolset="files"), {})
    for name, ts in [("browser_click", "browser"), ("app_click", "app"), ("screen_click", "screen"),
                     ("look", "screen"), ("clipboard_read", "system"), ("ask_user", "core"),
                     ("finish", "core"), ("update_plan", "core"), ("note", "core"),
                     ("shell_run", "shell"), ("bash_run", "shell")]:
        assert not loop.may_run_together(t(name, toolset=ts), {}), name
    assert not loop.may_run_together(t("web_fetch", toolset="web", parallel=False), {})   # explicit False wins
    assert not loop.may_run_together(t("poke", effect="act"), {})
    assert loop.may_run_together(t("poke", effect="act", parallel=True), {})


def test_reads_run_together_and_results_keep_call_order(tmp_path):
    barrier = threading.Barrier(2, timeout=5)

    def slow(a, c):
        barrier.wait()
        time.sleep(0.2)
        return ToolResult("slow done")

    def fast(a, c):
        barrier.wait()
        return ToolResult("fast done")

    put("slow", slow)
    put("fast", fast)
    _, _, s = go(tmp_path, reply(PLAN), reply(("slow", {"path": ""}), ("fast", {"path": ""})), reply(done()))
    r = results(s)
    assert [x["name"] for x in r[1:3]] == ["slow", "fast"] and all(x["ok"] for x in r[1:3])


def test_a_refused_call_leaves_the_others_run(tmp_path):
    ran = []
    put("one", lambda a, c: ran.append("one") or ToolResult("one"))
    put("two", lambda a, c: ran.append("two") or ToolResult("two"))
    put("three", lambda a, c: ran.append("three") or ToolResult("three"))
    _, _, s = go(tmp_path, reply(PLAN), reply(("one", {"path": "a"}), ("two", {"path": "b"}), ("three", {"path": "c"})),
                 reply(done()), gate=Gate({"two": "deny"}))
    r = results(s)
    assert [x["ok"] for x in r[1:4]] == [True, False, True]
    assert sorted(ran) == ["one", "three"]


def test_writes_on_one_path_stay_serial(tmp_path):
    active, overlap = [0], []

    def work(a, c):
        active[0] += 1
        overlap.append(active[0])
        time.sleep(0.1)
        active[0] -= 1
        return ToolResult("ok")

    put("w", work, effect="write")
    # different paths run together; the same path twice does not
    go(tmp_path, reply(PLAN), reply(("w", {"path": "a"}), ("w", {"path": "b"})), reply(done()))
    assert max(overlap) == 2
    overlap.clear()
    go(tmp_path, reply(PLAN), reply(("w", {"path": "a"}), ("w", {"path": "a"})), reply(done()))
    assert max(overlap) == 1


def test_parallel_zero_is_the_old_grouping(tmp_path):
    active, overlap = [0], []

    def work(a, c):
        active[0] += 1
        overlap.append(active[0])
        time.sleep(0.1)
        active[0] -= 1
        return ToolResult("ok")

    put("plain", work)                       # a read the new rule groups, the old one does not
    put("safe", work, parallel=True)
    go(tmp_path, reply(PLAN), reply(("plain", {"path": "a"}), ("plain", {"path": "b"})), reply(done()),
       limits={"parallel": 0})
    assert max(overlap) == 1
    overlap.clear()
    go(tmp_path, reply(PLAN), reply(("safe", {"path": "a"}), ("safe", {"path": "b"})), reply(done()),
       limits={"parallel": 0})
    assert max(overlap) == 2


def test_configured_worker_limit_splits_large_replies(tmp_path):
    lock = threading.Lock()
    active = peak = 0

    def work(a, c):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.04)
        with lock:
            active -= 1
        return ToolResult(a["path"])

    put("work", work)
    calls = [("work", {"path": str(i)}) for i in range(7)]
    _, _, s = go(tmp_path, reply(PLAN), reply(*calls), reply(done()), limits={"run.parallel_workers": 2})
    assert peak == 2
    assert [e["args"]["path"] for e in results(s) if e["name"] == "work"] == list("0123456")

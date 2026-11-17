"""bridge.md section 3, measure first: the split a call logs and `cuse stats`."""
import threading

from agent import timing
from cuse import stats


def test_split_is_per_thread_and_bucketed():
    seen = {}

    def work(name, kind):
        timing.split_begin()
        timing.add(kind, 0.5)
        seen[name] = timing.split_take()

    threads = [threading.Thread(target=work, args=("a", "settle")),
               threading.Thread(target=work, args=("b", "observe"))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert seen == {"a": {"wait": 0.5}, "b": {"observe": 0.5}}
    assert timing.split_take() == {}        # nothing open here: nothing taken


def test_summarize_splits_time():
    events = [
        {"type": "assistant", "t": 100.0, "seconds": 3.0},
        {"type": "tool", "t": 101.0, "name": "browser_click", "call_id": "1", "seconds": 2.0,
         "gate": 0.1, "split": {"wait": 0.5, "observe": 0.5}},
        {"type": "assistant", "t": 104.0, "seconds": 2.0},
        {"type": "substep", "t": 105.0, "name": "browser_fill", "within": "2", "seconds": 1.0,
         "gate": 0.1, "split": {"wait": 0.2}},
        {"type": "substep", "t": 106.0, "name": "browser_click", "within": "2", "seconds": 1.0},
        {"type": "tool", "t": 110.0, "name": "do_steps", "call_id": "2", "seconds": 2.0},
    ]
    s = stats.summarize(events)
    assert s["browser_actions"] == 3 and s["replies"] == 2 and s["model"] == 5.0
    assert s["wait"] == 0.7 and s["observe"] == 0.5 and s["tool"] == 2.8   # do_steps itself counted once
    assert s["gate"] == 0.2 and s["wall"] == 10.0
    assert s["per_browser_action"] == round(10 / 3, 2)
    assert "per browser action" in stats.report("x", events)


def test_cli_stats(tmp_path, capsys):
    from cuse import cli
    from cuse.session import Session
    s = Session.new("a goal", root=tmp_path)
    s.append("assistant", message={"role": "assistant", "content": "hi"}, seconds=1.0)
    assert cli.stats_command([s.id], root=tmp_path) == 0
    assert "model calls" in capsys.readouterr().out
    assert cli.stats_command([], root=tmp_path) == 2

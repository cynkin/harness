"""A reminder when a run has only been reading for many replies in a row, with no plan
(docs/designs/bridge.md, section 2). Through the loop, with a scripted model."""
import dataclasses
import itertools
import queue
from types import SimpleNamespace

import pytest

from cuse import limits, prompts, read_streak
from cuse.tools import registry, tasks
from cuse.types import ToolResult
from tests.harness import test_run_code as programs
from tests.harness.test_loop import PLAN, Checker, Gate, add, done, go, reply
from tests.harness.test_loop import only_core_and_test_tools  # noqa: F401  (autouse: core and test tools only)

real = pytest.mark.skipif(not programs.OK, reason=f"the run_code sandbox is unavailable: {programs.WHY}")
ALL = {t.name: t for t in registry.all_tools()}         # before the fixture leaves only core and test tools
_n = itertools.count()


def read():
    return "echo", {"text": f"r{next(_n)}"}


def reads(n):
    return [reply(read()) for _ in range(n)]


def note():
    return "note", {"text": f"n{next(_n)}"}


def steps(*calls):
    return "do_steps", {"steps": [{"tool": t, "args": a, "expect": ""} for t, a in calls]}


def fired(session):
    """After which replies the reminder came."""
    out, n = [], 0
    for e in session.events():
        n += e["type"] == "assistant"
        if e["type"] == "reminder" and "read_streak" in e["kinds"]:
            out.append(n)
    return out


def ran(tmp_path, *script, every=3, **kw):
    lim = {"run.read_streak": every, **kw.pop("limits", {})}
    out, driver, s = go(tmp_path, *script, reply(done()), limits=lim, **kw)
    assert out.status == "done"
    return fired(s), driver, s


@pytest.fixture(autouse=True)
def acting_tools(only_core_and_test_tools):  # noqa: F811
    add("act", effect="act")
    add("send", effect="external")


# ---- when it comes ------------------------------------------------------------------------------

def test_twelve_reading_replies_get_one_reminder_and_twenty_four_a_second(tmp_path):
    assert limits.get_default("run.read_streak") == 12
    out, driver, s = go(tmp_path, *reads(26), reply(done()), checker=Checker(True, True))     # one answer is the drift check's
    assert fired(s) == [12, 24]
    assert out.status == "done" and out.answer == "42" and out.steps == 27      # the run went on, and could finish
    said = driver.seen[12]["messages"][-1]
    assert said["role"] == "user" and said["content"] == prompts.READ_STREAK.format(n=12)
    assert driver.seen[12]["messages"][0] == driver.seen[0]["messages"][0]      # the prefix is untouched
    assert driver.seen[12]["tools"] == driver.seen[0]["tools"]


def test_eleven_get_none(tmp_path):
    _, _, s = go(tmp_path, *reads(11), reply(done()))
    assert fired(s) == []


def test_zero_turns_it_off(tmp_path):
    assert ran(tmp_path, *reads(8), every=0)[0] == []


def test_not_with_a_plan(tmp_path):
    assert ran(tmp_path, reply(PLAN), *reads(8))[0] == []


def test_a_plan_made_on_the_way_ends_it(tmp_path):
    assert ran(tmp_path, *reads(2), reply(PLAN, read()), *reads(6))[0] == []


def test_not_in_plan_mode_where_reading_is_all_a_run_may_do(tmp_path):
    planned = ("finish", {"status": "plan", "answer": "1. do it", "evidence": ""})
    out, _, s = go(tmp_path, *reads(7), reply(planned), limits={"run.read_streak": 3}, plan=True)
    assert out.status == "plan" and fired(s) == []


def test_in_a_sub_agent_too(tmp_path):
    assert ran(tmp_path, *reads(4), depth=1)[0] == [3]


def test_a_plan_of_an_earlier_request_does_not_count_as_one(tmp_path):
    _, _, s = go(tmp_path, reply(PLAN), reply(done()))
    _, _, s = go(tmp_path, *reads(4), reply(done()), session=s, follow_up="and now?", limits={"run.read_streak": 3})
    assert fired(s) == [5]                      # two replies of the first request, three of this one


# ---- what ends a streak -------------------------------------------------------------------------

@pytest.mark.parametrize("tool", ["act", "send"])
def test_an_act_starts_the_count_again(tmp_path, tool):
    act = (tool, {"text": "x"})
    assert ran(tmp_path, *reads(2), reply(act), *reads(3))[0] == [6]


def test_an_act_beside_reads_in_one_reply_counts_as_acting(tmp_path):
    assert ran(tmp_path, *reads(2), reply(read(), ("act", {"text": "x"}), read()), *reads(2))[0] == []


def test_a_refused_act_ends_it_and_a_refused_read_does_not(tmp_path):
    act = ("act", {"text": "x"})
    assert ran(tmp_path, *reads(2), reply(act), *reads(2), gate=Gate({"act": "deny"}))[0] == []
    assert ran(tmp_path, *reads(4), gate=Gate({"echo": "deny"}))[0] == [3]


def test_an_act_inside_a_list_ends_it_and_a_list_of_reads_counts(tmp_path):
    assert ran(tmp_path, *reads(2), reply(steps(read(), ("act", {"text": "x"}))), *reads(2))[0] == []
    assert ran(tmp_path, *reads(2), reply(steps(read(), read())), *reads(1))[0] == [3]


def test_a_persons_note_ends_it_and_takes_back_a_reminder_not_yet_sent(tmp_path):
    box = queue.Queue()
    add("noted", run=lambda a, c: box.put("look at the blue one too") or ToolResult("ok"))
    noted = ("noted", {"text": ""})
    # The note comes with the third reading reply: it is read before the reminder would go out.
    assert ran(tmp_path, *reads(2), reply(noted), *reads(2), state={"inbox": box})[0] == []
    assert ran(tmp_path, *reads(1), reply(noted), *reads(3), state={"inbox": box})[0] == [5]


def test_an_answer_of_the_persons_ends_it(tmp_path):
    ask = ("ask_user", {"question": "which?", "options": [], "multi": False})
    assert ran(tmp_path, *reads(2), reply(ask), *reads(2), state={"ask_user": lambda q, **k: "blue"})[0] == []
    assert ran(tmp_path, *reads(2), reply(ask), *reads(2))[0] == [4]             # nobody there: no answer


def test_a_refused_finish_ends_it_as_the_check_named_what_is_missing(tmp_path):
    out, _, s = go(tmp_path, *reads(2), reply(done("41")), *reads(2), reply(done()),
                   checker=Checker(False, True), limits={"run.read_streak": 3})
    assert out.status == "done" and fired(s) == []


def test_so_does_a_refused_answer_sent_as_text(tmp_path):
    out, _, s = go(tmp_path, *reads(2), reply(content="41"), *reads(2), reply(done()),
                   checker=Checker(False, True), limits={"run.read_streak": 3})
    assert out.status == "done" and fired(s) == []


def test_another_agents_message_ends_it_and_a_note_of_the_browser_pane_does_not(tmp_path):
    box = queue.Queue()
    add("told", run=lambda a, c: box.put(("task 1", "I am done")) or ToolResult("ok"))
    add("seen", run=lambda a, c: box.put({"pane": "the person opened a page"}) or ToolResult("ok"))
    assert ran(tmp_path, reply(read()), reply(("told", {"text": ""})), *reads(2), state={"inbox": box})[0] == []
    assert ran(tmp_path, reply(read()), reply(("seen", {"text": ""})), *reads(2), state={"inbox": box})[0] == [3]


def test_a_message_between_a_task_and_its_starter_ends_it_both_ways(tmp_path):
    down, up = queue.Queue(), queue.Queue()
    task = {"id": 1, "state": "running", "_inbox": down}

    def send(a, c):
        ctx = SimpleNamespace(state={"board": SimpleNamespace(tasks={1: task}), "report_to": (up, "task 1")})
        return tasks.task_send({"id": 1, "text": "hi"}, ctx) if a["text"] == "down" else tasks.report({"text": "hi"}, ctx)
    add("tell", run=send)
    for way, box in (("down", down), ("up", up)):
        assert ran(tmp_path, reply(read()), reply(("tell", {"text": way})), *reads(2), state={"inbox": box})[0] == []
        assert box.empty()


# ---- what neither counts nor hides ---------------------------------------------------------------

def test_bookkeeping_does_not_hide_a_streak_nor_count(tmp_path):
    assert ran(tmp_path, reply(read()), reply(note()), reply(read(), note()), reply(note()), reply(read()),
               reply(note()), reply(note()))[0] == [5]


def test_waiting_is_not_reading_and_nor_is_the_look_after_it(tmp_path):
    registry.register(dataclasses.replace(registry.get("wait"), run=lambda a, c: ToolResult("waited")))

    def poll():
        return reply(("wait", {"seconds": 1}))
    assert ran(tmp_path, *[r for _ in range(5) for r in (poll(), reply(read()))])[0] == []
    assert ran(tmp_path, *[reply(("wait", {"seconds": 1}), read()) for _ in range(5)])[0] == []
    assert ran(tmp_path, *reads(2), poll(), *reads(2))[0] == [5]                # and it does not hide one


def test_the_real_tools_are_sorted_as_meant():
    assert read_streak.WAITS | read_streak.ASIDE <= set(ALL)                    # no name went stale
    sort = {k: {n for n, t in ALL.items() if read_streak.kind(t) == k} for k in ("acts", "waits", "reads")}
    assert {"read_file", "web_fetch", "browser_read", "app_read", "look", "session_search"} <= sort["reads"]
    assert {"write_file", "shell_run", "app_click", "download", "remember", "delegate", "task_start"} <= sort["acts"]


def test_a_call_with_calls_inside_it_is_one_reply_whatever_the_log_holds(tmp_path):
    def plan(tool, rows=3):
        return "run_plan", {"plan": {"rows": [{"t": f"p{next(_n)}"} for _ in range(rows)],
                                     "steps": [{"call": tool, "args": {"text": "{row.t}"}}]}}
    fires, _, s = ran(tmp_path, reply(plan("echo")), reply(steps(read(), read())), reply(plan("echo")), *reads(2))
    assert fires == [3]                         # eight inner calls and three outer ones, three replies
    assert sum(e["type"] == "substep" for e in s.events()) == 8
    assert ran(tmp_path, *reads(2), reply(plan("act")), *reads(2))[0] == []     # the outer call, a "read", does not undo the act


# ---- programs, in the real sandbox ---------------------------------------------------------------

def run_program(tmp_path, *codes):
    tmp_path.mkdir(exist_ok=True)
    programs_ = [programs.reply(("run_code", {"code": c})) for c in codes]
    _, _, s = programs.go(tmp_path, *programs_, programs.reply(programs.done()), limits={"run.read_streak": 3})
    return fired(s)


@real
def test_a_program_counts_by_the_calls_made_inside_it(tmp_path):
    reading, idle = "print(tools.echo(text='a').ok)", "print(1)"
    writing = reading + "\nprint(tools.act(text='x').ok)"
    assert run_program(tmp_path / "a", reading, idle, reading) == [3]
    assert run_program(tmp_path / "b", reading, writing, reading, reading) == []

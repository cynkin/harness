"""The stall reminder of a run that keeps getting stuck without getting further
(docs/designs/bridge.md, section 2, "Blocked"). Through the loop, with a scripted model."""
import itertools
import queue

import pytest

from cuse import limits, prompts
from cuse.types import ToolResult
from tests.harness.test_loop import Checker, Strong, add, done, go, reminders, reply
from tests.harness.test_loop import only_core_and_test_tools  # noqa: F401  (autouse: core and test tools only)

_n = itertools.count()
CANNOT = ("finish", {"status": "cannot", "answer": "It is filled in; the last part needs you.", "evidence": ""})


@pytest.fixture(autouse=True)
def tools(only_core_and_test_tools):  # noqa: F811
    add("press", run=lambda a, c: ToolResult("nothing happened", changed=False, signature="page"), effect="act")
    add("turn", run=lambda a, c: ToolResult("a new page", changed=True, signature=f"p{a['text']}"), effect="act")
    add("save", run=lambda a, c: ToolResult("written", changed=True), effect="write")
    add("shellish", run=lambda a, c: ToolResult("ran" if a["text"].startswith("ok") else "exit 1",
                                                ok=a["text"].startswith("ok")), effect="exec")
    add("view", run=lambda a, c: ToolResult("the page", signature="page"))


def press():
    return "press", {"text": f"b{next(_n)}"}


def turn():
    return "turn", {"text": f"t{next(_n)}"}


def stuck():
    """One stall: three actions that change nothing."""
    return [reply(press()) for _ in range(3)]


def moved(n):
    return [reply(turn()) for _ in range(n)]


def plan(first="in_progress", second="pending", name="look"):
    return reply(("update_plan", {"steps": [{"text": name, "status": first}, {"text": "answer", "status": second}]}))


def said(session):
    """For each stall, was the run told that it is blocked?"""
    return ["blocked" in r["kinds"] for r in reminders(session) if "stall" in r["kinds"]]


def ran(tmp_path, *script, **kw):
    out, driver, s = go(tmp_path, *script, reply(done()), **kw)
    assert out.status == "done"             # a reminder only: the run went on and could finish
    return said(s), driver, s


# ---- when it comes ------------------------------------------------------------------------------

def test_the_second_stall_with_nothing_new_between_says_finish_as_cannot(tmp_path):
    out, driver, s = go(tmp_path, *stuck(), *stuck(), reply(CANNOT))
    assert out.status == "gave_up" and said(s) == [False, True]
    first, second = [r["content"] for r in reminders(s) if "stall" in r["kinds"]]
    assert "another route" in first and '"cannot"' not in first
    assert driver.seen[6]["messages"][-1]["content"] == second
    assert 'status "cannot"' in second and "stuck 2 times" in second
    assert "press changed nothing (6 times)" in second              # what was tried
    assert "another route" not in second                            # not both ways at once
    assert driver.seen[6]["messages"][0] == driver.seen[0]["messages"][0]       # the prefix is untouched
    assert driver.seen[6]["tools"] == driver.seen[0]["tools"]


def test_it_comes_again_while_nothing_moves(tmp_path):
    assert ran(tmp_path, *stuck(), *stuck(), *stuck())[0] == [False, True, True]


def test_doing_again_what_worked_before_is_not_progress(tmp_path):
    both = [reply(("turn", {"text": t})) for t in "ab"]
    assert ran(tmp_path, *both, *stuck(), *both, *stuck())[0] == [False, True]


def test_the_same_click_that_leads_somewhere_new_is_progress(tmp_path):
    views = itertools.count()               # "control 3" is another control on every page
    add("click", run=lambda a, c: ToolResult("a page", changed=True, signature=f"v{next(views)}"), effect="act")
    click = reply(("click", {"text": "3"})), reply(("click", {"text": "3"}))
    assert ran(tmp_path, *moved(1), *stuck(), *click, *stuck())[0] == [False, False]


def test_one_thing_that_worked_is_not_yet_progress(tmp_path):
    assert ran(tmp_path, *stuck(), *moved(1), *stuck())[0] == [False, True]


def test_helper_files_and_other_commands_do_not_unblock_a_page(tmp_path):
    asides = [reply((t, {"text": f"ok{n}"})) for n in range(3) for t in ("save", "shellish")]
    assert ran(tmp_path, *stuck(), *asides, *stuck())[0] == [False, True]


# ---- when it does not ---------------------------------------------------------------------------

def test_a_run_that_gets_further_between_stalls_is_only_told_to_change_its_approach(tmp_path):
    assert ran(tmp_path, *stuck(), *moved(2), *stuck(), *moved(2), *stuck())[0] == [False] * 3


def test_calls_inside_a_list_count_as_calls_sent_alone(tmp_path):
    steps = [{"tool": t, "args": a, "expect": ""} for t, a in (turn(), turn())]
    assert ran(tmp_path, *stuck(), reply(("do_steps", {"steps": steps})), *stuck())[0] == [False, False]


def test_after_progress_the_count_and_the_list_start_again(tmp_path):
    fires, _, s = ran(tmp_path, *stuck(), *stuck(), *moved(2), *stuck(), *stuck())
    assert fires == [False, True, False, True]
    last = [r["content"] for r in reminders(s) if "blocked" in r["kinds"]][-1]
    assert "stuck 2 times" in last and "(6 times)" in last


def test_commands_that_work_are_progress_for_a_run_stuck_on_a_command(tmp_path):
    fail = [reply(("shellish", {"text": "build"})) for _ in range(3)]
    works = [reply(("shellish", {"text": f"ok{n}"})) for n in range(3)]
    assert ran(tmp_path / "a", *fail, *works, *fail)[0] == [False, False]
    assert ran(tmp_path / "b", *fail, *fail)[0] == [False, True]


def test_looking_again_and_again_with_nothing_tried_is_not_blocked(tmp_path):
    look = [reply(("view", {"text": t})) for t in "abcdefgh"]
    assert ran(tmp_path, *look)[0] == [False, False]


def test_a_plan_step_closed_on_the_way_is_progress(tmp_path):
    def closed(name="look"):
        return plan("done", "in_progress", name)
    assert ran(tmp_path / "a", plan(), *stuck(), closed(), *stuck())[0] == [False, False]
    # The same step only worded anew, or a first plan that lists what was done before it: no.
    assert ran(tmp_path / "b", plan(), *stuck(), closed("looked"), *stuck())[0] == [False, True]
    assert ran(tmp_path / "c", *stuck(), closed(), *stuck())[0] == [False, True]


def test_skipped_calls_are_not_listed_as_tried(tmp_path):
    fires, _, s = ran(tmp_path, *[reply(press(), turn()) for _ in range(6)])
    assert fires == [False, True]
    assert "press changed nothing (6 times)." in reminders(s)[-1]["content"]


def test_zero_turns_it_off_and_the_numbers_can_be_changed(tmp_path):
    assert (limits.get_default("run.blocked_stalls"), limits.get_default("run.blocked_moves")) == (2, 2)
    fires, _, s = ran(tmp_path / "a", *stuck(), *stuck(), *stuck(), limits={"run.blocked_stalls": 0})
    assert fires == [False] * 3
    assert all("another route" in r["content"] for r in reminders(s) if "stall" in r["kinds"])
    assert ran(tmp_path / "b", *stuck(), *stuck(), *stuck(), limits={"run.blocked_stalls": 3})[0] == [False, False, True]
    assert ran(tmp_path / "c", *stuck(), *moved(1), *stuck(), limits={"run.blocked_moves": 1})[0] == [False, False]


def test_not_in_plan_mode_where_a_run_ends_with_a_plan(tmp_path):
    add("peek", run=lambda a, c: ToolResult("no such file", ok=False))
    tries = [reply(("peek", {"text": "x"})) for _ in range(6)]
    planned = ("finish", {"status": "plan", "answer": "1. do it", "evidence": ""})
    out, _, s = go(tmp_path, *tries, reply(planned), plan=True)
    assert out.status == "plan" and said(s) == [False, False]


# ---- the person's words -------------------------------------------------------------------------

def test_a_persons_note_starts_it_again_and_takes_back_one_not_yet_sent(tmp_path):
    box = queue.Queue()
    add("noted", run=lambda a, c: box.put("try the blue one") or ToolResult("ok"))
    noted = ("noted", {"text": ""})
    assert ran(tmp_path / "a", *stuck(), reply(noted), *stuck(), state={"inbox": box})[0] == [False, False]
    # The note is read before the reminder of the same reply would go out.
    late = [reply(press()), reply(press()), reply(noted, press())]
    assert ran(tmp_path / "b", *stuck(), *late, state={"inbox": box},
               limits={"run.steer": 0})[0] == [False, False]


def test_an_answer_of_the_persons_starts_it_again(tmp_path):
    ask = reply(("ask_user", {"question": "which?", "options": [], "multi": False}))
    assert ran(tmp_path / "a", *stuck(), ask, *stuck(), state={"ask_user": lambda q, **k: "blue"})[0] == [False, False]
    assert ran(tmp_path / "b", *stuck(), ask, *stuck())[0] == [False, True]          # nobody there


# ---- together with the other reminders ----------------------------------------------------------

def test_the_pc_itself_is_no_way_round(tmp_path):
    _, _, s = ran(tmp_path, *stuck(), *stuck())
    assert [r["content"].count(prompts.NOT_THE_PC) for r in reminders(s)] == [1, 1]
    assert "unless the goal is about them" in prompts.NOT_THE_PC


def test_no_other_reminder_sends_a_blocked_run_on(tmp_path):
    _, _, s = ran(tmp_path, plan(), *stuck(), *stuck(), reply(press()),
                  checker=Checker(False, True), limits={"run.drift_every": 8})
    stalls = [r["content"] for r in reminders(s) if "stall" in r["kinds"]]
    assert "Milestone 1 is stuck" in stalls[0] and "Try the same thing once more" in stalls[0]
    assert "Milestone 1 is stuck" not in stalls[1]
    drift = next(r["content"] for r in reminders(s) if "drift" in r["kinds"])
    assert '"cannot"' in drift and "then go on" not in drift


def test_a_spent_milestone_does_not_send_a_blocked_run_another_way(tmp_path):
    lim = {"limit_by": "steps", "steps": 14}            # seven steps for each part of the plan
    _, _, s = ran(tmp_path, plan(), *stuck(), *stuck(), *[reply(press()) for _ in range(6)], limits=lim)
    first = next(i for i, r in enumerate(reminders(s)) if "blocked" in r["kinds"])
    after = [r["content"] for r in reminders(s)[first:]]
    assert any("steps are used up" in t for t in after)
    assert not any(w in t for t in after for w in ("another way", "once more", "Ask for advice", "Make a new plan"))


def test_a_drift_with_no_blocker_still_asks_for_a_new_plan(tmp_path):
    _, _, s = ran(tmp_path, *moved(2), checker=Checker(False, True), limits={"run.drift_every": 2})
    assert "then go on" in next(r["content"] for r in reminders(s) if "drift" in r["kinds"])


def test_the_stronger_model_may_say_that_no_tool_can_do_it(tmp_path):
    strong = Strong("None of its tools can do this. Finish.")
    ran(tmp_path, *stuck(), *stuck(), strong=strong)
    system, facts = (m["content"] for m in strong.asked[0])
    assert '"cannot"' in system and "press" in facts.split("Tools:")[1].split("\n")[0]


# ---- only once the blocked part is reached (issue 113) -------------------------------------------

def looked(sign):
    """A stall made of looking only: the same page read again."""
    return [reply(("view_of", {"text": sign})) for _ in range(3)]


@pytest.fixture
def places():
    """Pages of their own, each with a control that does nothing or a call that is refused."""
    add("view_of", run=lambda a, c: ToolResult("the page", signature=a["text"]))
    add("poke", run=lambda a, c: ToolResult(f"nothing on {a['text']} changed", changed=False,
                                                signature=a["text"]), effect="act")
    add("lookup", run=lambda a, c: ToolResult(f"{a['text']} was not found", ok=False))


def poke(sign):
    return reply(("poke", {"text": sign}))


def test_failures_in_different_places_are_no_blocker_yet(tmp_path, places):
    script = [*looked("a"), poke("a"), poke("a"), reply(("view_of", {"text": "a"})),
              *looked("b"), poke("b"), poke("b"), reply(("view_of", {"text": "b"}))]
    fires = ran(tmp_path, *script)[0]
    assert len(fires) >= 2 and not any(fires)


def test_a_page_that_keeps_failing_is_a_blocker_also_after_a_look_elsewhere(tmp_path, places):
    fail = [poke("a")] * 3
    assert ran(tmp_path, *fail, *looked("b"), *fail)[0][-1] is True


def test_reads_that_find_nothing_are_exploring(tmp_path, places):
    def explore(*names):
        return [reply(("lookup", {"text": n})) for n in names] + looked(names[0])
    fires = ran(tmp_path, *explore("a", "b", "c"), *explore("d", "e", "f"))[0]
    assert len(fires) >= 2 and not any(fires)


def test_a_few_harmless_tries_on_the_first_page_are_too_few(tmp_path, places):
    # As recorded: at 26 s, one click and two gestures that changed nothing, long before the real part.
    look = reply(("view_of", {"text": "a"}))
    fires = ran(tmp_path, poke("a"), look, look, look, poke("a"), poke("a"), look, look, look)[0]
    assert len(fires) >= 2 and not any(fires)


def test_many_failures_at_one_place_within_the_second_stretch_are_enough(tmp_path, places):
    look = [reply(("view_of", {"text": "b"}))] * 3
    first = [poke("a"), *look]                  # stuck elsewhere before
    assert ran(tmp_path, *first, *[poke("b")] * 5)[0][-1] is True


def test_a_failure_followed_by_something_new_that_worked_is_over(tmp_path):
    # The last try got through; that the run then looks twice at the same thing is no blocker.
    look = [reply(("view", {"text": "x"}))] * 2
    fires = ran(tmp_path, *stuck(), reply(press()), *moved(1), *look, *look)[0]
    assert len(fires) >= 2 and not any(fires)


# ---- what it says ---------------------------------------------------------------------------------

def blocked(session):
    return [r["content"] for r in reminders(session) if "blocked" in r["kinds"]]


def test_it_names_the_dead_ends_and_the_right_next_step(tmp_path):
    refuse = itertools.count()
    add("sent", run=lambda a, c: ToolResult(f"Not run: refused {next(refuse)}", ok=False), effect="exec")
    text = blocked(ran(tmp_path, *stuck(), reply(("sent", {"text": "x"})), *stuck())[2])[0]
    assert "press changed nothing (6 times)" in text and "sent was refused" in text
    for part in ("helper page", "another window or browser", "script", "same dead end", "new fact",
                 "parts of the goal that can still be done", "ask_user", 'status "cannot"'):
        assert part in text, part
    assert max(len(prompts.BLOCKED), len(prompts.BLOCKED_AGAIN)) < 1200


def test_a_later_one_says_what_was_done_since_not_the_same_words(tmp_path):
    hunt = [reply(("save", {"text": "helper"})), reply(("shellish", {"text": "no"}))]
    first, second, third = blocked(ran(tmp_path, *stuck(), *stuck(), *hunt, *stuck(), *stuck())[2])
    assert "Since the last reminder" not in first
    since = second.split("Since the last reminder")[1]
    assert "save ran" in since and "shellish failed" in since and "press changed nothing (3 times)" in since
    assert "save" not in third and "press changed nothing (3 times)" in third
    assert 'status "cannot"' in second and "ask_user" in second and "same dead end" in second
    assert "Tried in vain" not in second and "stuck 3 times" in second and "stuck 4 times" in third


def test_after_real_progress_it_starts_with_the_first_words_again(tmp_path):
    texts = blocked(ran(tmp_path, *stuck(), *stuck(), *moved(2), *stuck(), *stuck())[2])
    assert len(texts) == 2 and all("Tried in vain" in t for t in texts)


def test_it_never_quotes_what_was_typed_or_what_a_page_said(tmp_path):
    texts = blocked(ran(tmp_path, *[reply(("press", {"text": f"hunter{n}"})) for n in range(9)])[2])
    assert texts and not any("hunter" in t or "nothing happened" in t for t in texts)

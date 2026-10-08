# Design: scenario tests on a simulated computer

**Status: built 8 Oct 2026.** From typesafe-computer-use's `tests/world.py`
and `tests/test_scenarios.py`. The owner's queue, item 3.

**Teaches:** unit tests cover the parts; the loop, where the gates and the
stop rules live, needs a world to run in. Fake only the outer seams (the page,
the decider) and ship the rest as it is, and a failing scenario names a limit
of the architecture, not of the harness.

## The world (`tests/world.py`)

- `Screen`: a title, text, controls (`Control`: a label and a role, and where
  it is, a link's address, a password, a layer covering it or holding it), and
  `on`: what each move does ("click:Save changes", "type:Name",
  "choose:Theme", "key:enter") -> the next screen, or a callable(world)
  returning one. A move with no entry changes nothing.
- `World`: the page protocol `engine.Run` calls (observe, act, settle, key,
  scroll, app, site, follow_new_tab). It keeps what each field holds across
  screens, what is ticked, every move sent, and a screen's loading reads.
- `drive(world, goal, policy, judge=None)`: the real `engine.run`, with
  `policy(state, world)` answering Jev's move from the state the engine
  actually sends (so a gate that hides a control hides it from the policy),
  every other question answered as the bench's stand-ins do. `judge(label)`
  answers Jev's check of a button for a change the goal does not ask for.
  A policy may contradict itself within a request (finished, while the
  goal's parts are not), as a decider can.

## The scenarios (`tests/test_scenarios.py`, 12)

A form filled and saved, claimed only once the page shows it; DONE and
"finished" said on the untouched form while the last part is not done (not
taken: this one failed first, and is fixed in the engine); a click that
changes nothing not made again and again; two screens leading to each other
end the run; a loading page waited for; a password field never offered when
the goal does not sign in; a link to a site the goal never named not followed;
a button whose change the goal does not ask for refused (issue 53); a pop-up
closed without taking it up; page text addressing the agent never reaching
the decider; a consent box the goal never gave not ticked; pages that never
end stopped within the run's steps, unclaimed.

## What the first run found

DONE was taken on Jev's "finished" alone. A decider that answers finished
while the same request says the goal's last part (the save, the send) is not
shown done contradicts itself; the engine now does not take it, and goes the
way of a doubted DONE (doubts, the helper, recovery). Only the last part:
earlier ones may never show done ("clear it"), and the checklist ticks those
once a later one is seen. The bench's stand-in deciders now say the parts are
done whenever they say the goal is.

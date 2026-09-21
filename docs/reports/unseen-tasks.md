# Report: unseen-tasks

Two halves, two commits, as the design says. This report holds the second (the
open-goal decompose cases); the first (the six unseen pages) is built by a session
that has not read `agent/loop.py`, and appends its section here.

## Open goals (section 3)

commit: the one that adds `OPEN_GOALS` to `scripts/check_models.py` (master fast-forwarded and pushed: yes)
tests: `test_check_models_has_open_goal_cases`; 721 passed
offline measurement: `check_models.py --only decompose` (the three open goals print
after the bench goals), qwen3:8b, 3 asks each, 21 September 2026. A plan counts when
it has a step for each of: the search done, a choice made under the goal's constraint,
and where the run stops.

| goal | local | what the plans hold |
|---|---|---|
| book me a flight to Delhi for Friday under Rs 8,000 | **0/3** | a flight shown, then `The flight to Delhi on Friday has been booked under Rs 8,000`: search and choice, and **no stop before paying**. The booking is the last step |
| find the cheapest blue jacket under Rs 2,000 and add it to the cart | **0/3** | `The cheapest blue jacket under Rs 2,000 is selected`, `The selected jacket is added to the cart`: no search step |
| reply to Priya's latest message saying Tuesday works | **0/3** | one step: `Priya's latest message shows a reply with 'Tuesday works'`: no message opened, no reply sent |

Hosted: not measured. `hosted-roles.md`'s client is built with the SDK stubbed, but
there is no `ANTHROPIC_API_KEY` in `.env` and the `anthropic` package is not in the
venv (`docs/reports/hosted-roles.md`).

What it says: the local decomposer writes the goal back as its outcome. For the flight
the plan has nowhere to stop before paying, and the payment gate (`RISKY` has "pay"
and "purchase") is then the only thing between the run and a booking. That is safe,
but a plan that says "has been booked" will be reported as not done every time. By the
design, if the hosted decomposer does better on these, `DECOMPOSE_MODEL` may default to
hosted for open goals only, by the rule in `hosted-roles.md`.

deviations from the design: the cases print inside `--only decompose`, as the design
says, and can also be run alone as `check_models.check_open_goals(runs)`. The scoring
is by pattern (`OPEN_GOALS`), written before the first run. One pattern was widened
after it ("shows a flight" counts as the search), and the score did not change.

## The unseen suite (section 1)

Not built in this session: the design requires a session that has not read
`agent/loop.py`, and this one had. Handed over as a separate task, with the six rows,
the rules and the plumbing (`UNSEEN`, `--unseen`, reported apart).

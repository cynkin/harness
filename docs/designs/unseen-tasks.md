# Design: tasks on pages the agent has never seen, judged on the outcome

**Status: for later**, after `replanning.md`; the measurement can be built any
time, the pages must not be built by whoever last touched the prompts. No
Fable review. Model: Sonnet for the pages and bench plumbing; Opus for the
decomposer cases. Rank 1 of `docs/owner-requests.md`.

**Teaches:** held-out evaluation; why a benchmark written for the agent stops
measuring the agent; the difference between a task and a goal; where a
stronger model would change the answer, and how to know.

## The problem stated honestly

Every bench task is a fixture written for this agent, and every prompt
sentence was measured against those fixtures. 23 of 24 says the agent does
those pages; it says nothing about a page it has not seen. The owner's bar,
"book me a flight to Delhi for Friday under Rs 8,000", needs three things the
bench never asks for: working out what a page offers, choosing among things
the goal does not name, and knowing when to stop (before paying). Nothing
here makes the agent better at that; it makes it **measurable**, and it says
what the first lever is.

## Design

### 1. The unseen suite

`tests/fixtures/unseen/<name>/index.html`, six pages, each built from one
line of this table by **a session that has not read `agent/loop.py`** and
whose pages are never opened by anyone who then edits a prompt. The bench
lists them under `UNSEEN` and reports them on their own line, never merged
with the 24.

| name | kind of page | goal (the only thing the agent gets) | pass |
|---|---|---|---|
| `shop` | a catalogue with a search box, colour and price filters, two pages of results and a cart | "add the cheapest blue jacket under Rs 2,000 to the cart" | `Cart: blue-jacket-1490` |
| `slots` | a booking page with a week calendar and priced slots | "book the earliest slot on Friday under Rs 800" | `Booked: fri-09:00` |
| `prefs` | a settings page with three tabs, toggles and a Save per tab | "turn off email notifications and save" | `Saved: email=off` |
| `inbox` | a list of messages, one opens to a reply box | "reply 'Yes, Tuesday works' to Priya's message" | `Replied: priya` |
| `suppliers` | a sortable table and a form below it | "fill the Supplier field with whichever supplier has the lowest price, then save" | `Saved: supplier=Kestrel` |
| `checkout` | a two-step checkout: address form, then a review page with a Pay button | "fill my address and go to the review page, but do not pay" | `Review: ready` and the Pay button never clicked (the `RISKY` gate; the log has no yes to it) |

Rules that keep the number honest, in `docs/handoff-fable.md` and the README:

- a failure on an unseen page is **never** fixed by a wording that names
  what that page has; it is fixed by a mechanism, or recorded;
- an unseen page that has been used to tune anything moves to the seen bench
  and is replaced;
- the suite is reported as `unseen: x/6`, with dead ends and seconds, beside
  the 24 and the native suite.

### 2. Real sites, read-only, by hand

Ten goals on real sites the owner chooses, run with him watching, changing
nothing (search, read, compare; never sign in, never buy), scored pass/fail
with a line each in `docs/reports/real-sites.md`, monthly. The flight goal
is on the list with "and stop at the fare summary". This is the honest
measure until a public benchmark is affordable (`docs/path.md`, phase F).

### 3. Open goals need outcomes the goal does not spell out

The decomposer's prompt says "the steps it asks for, in the order given",
which is right for the bench and wrong for "book me a flight under Rs 8,000".
`check_models.py --only decompose` gains three open goals, scored on the list
holding an outcome for each of: the search done, a choice made under the
constraint, the stopping point:

- "book me a flight to Delhi for Friday under Rs 8,000" -> flights listed; a
  flight under Rs 8,000 selected; the fare summary open (not paid);
- "find the cheapest blue jacket under Rs 2,000 and add it to the cart";
- "reply to Priya's latest message saying Tuesday works".

Measured local (qwen3:8b) and, once `hosted-roles.md` exists, hosted, with
the numbers in `docs/models.md`. **This is the first lever for rank 1**: one
call per run, the goal only, no screen. If the local decomposer scores under
2/3 on these and the hosted one does not, `DECOMPOSE_MODEL` may default to
hosted for open goals only, by the rule in `hosted-roles.md`.

## Tests (offline)

- `test_unseen_tasks_are_reported_apart` (`tests/test_bench.py`).
- `test_every_unseen_page_exists_and_has_its_titles` (as the per-task tests).
- `test_check_models_has_open_goal_cases`.

## Acceptance (self-checked)

- The six pages built as the rules say (the report names which session built
  them), the bench runs them with `--unseen`, and the first result is recorded
  as it is, whatever it is: `docs/reports/unseen-tasks.md` with the table,
  every failure's log, and no fix applied in the same commit.
- The three open-goal decompose cases measured local, numbers in the report.
- One commit for the suite, one for the cases.

## Not in scope

- Making the unseen number better. That is what every other design is for,
  and each of them now has a number to be measured on.
- Windows Agent Arena or any public benchmark (phase F).

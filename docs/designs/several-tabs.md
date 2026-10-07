# Design: several tabs open at once

**Status: built 8 Oct 2026.** From browser-use's "several tabs worked at
once" (`docs/reference-repos.md`).

**Teaches:** state an agent leaves behind (an open tab, its search, its
scroll) is worth more than redoing the work; a reference in plain words ("the
amazon.in tab", "the cheaper one") is resolved by the facts that set the
candidates apart, and a model reads it only when those facts cannot.

## What was wrong

Every site a plan opened got its own tab already (`surface.open_app`), but no
later step could go back to one. DeepSeek, asked "check the price of airpods
pro 2 on amazon.in and flipkart, then add the cheaper one to my cart", planned
step 5 as "Open Edge at amazon.in and search for 'airpods pro 2' ... and add it
to the cart": the same search again, and Amazon whichever price was lower.

## Design

1. **The run keeps its tabs.** `planner.carry_out` keeps every browser page
   (`Page` over CDP, `Tab` through the extension: anything with `open_tabs`)
   that its steps worked in. Each lists only the tabs the run worked in, never
   the person's others.
2. **A step goes back to one.** `open_first` takes those pages; a "Go back to /
   Switch to ... tab" step is matched by `go_back`, which brings the tab in
   front with `switch_tab`: no reload, no search again. What is left of the
   step goes to the engine on that page.
3. **Which tab, in code first.** A site address in the step ("amazon.in")
   keeps that site's tabs only. Then the step's words are scored against
   each tab's title and address, counting only words that set the tabs apart
   (two shops' tabs both titled "airpods pro 2" are told apart by "amazon",
   never by "airpods"; two amazon.in tabs by "usb c hub" against "hdmi
   cable"). One tab scoring highest is the tab.
4. **The model reads it when the words cannot.** A tie, no words matching, or
   two tabs' sites named in the step ("the tab with the lower price, amazon.in
   at ₹24,900 or flipkart.com at ₹23,999"): DeepSeek is given the step and the
   numbered tabs and answers which, and what is left to do there
   (`TAB_PROMPT`).
5. **No such tab** (closed, never opened, or the model says none): the step
   fails with `NO_TAB`, and the plan is written again (it opens the site).
   "Switch to Notepad" with tabs open is not a tab step: no model is asked, and
   it goes to the app as before.
6. **The planner is told**, in one rule, that a site opened earlier is still
   open in its tab and how to say going back, with the values when the choice
   depends on them. A plan check catches a step that opens a site and searches
   it for the same words an earlier step did.

Nothing names a site, a browser or a shop in code; nothing is kept between
runs.

## Measured (8 Oct)

- Offline: `tests/test_tabs_at_once.py`, 10 tests; full suite green.
- Plans from DeepSeek for five everyday goals: the AirPods goal now ends
  "Go back to the tab with the lower price, amazon.in at {amazon} or
  flipkart.com at {flipkart}, ..." (2/2); "go back to the hub results" picks
  the hub's amazon.in tab among two; Jio against Airtel the same way (2/2).
- `bench_planner.py`: 22/25. The three failures (valorant, gpu-driver,
  cpu-driver) fail without this change too (driver cases 0/6 with it set
  aside): issue 52.

## Not in scope

- Reading a tab not in front without going to it (a read step reads the page
  in front, and the pages earlier steps read).
- Tabs inside one engine step across pages it did not open (the engine's own
  `SWITCH_TAB` covers the tabs of its page).

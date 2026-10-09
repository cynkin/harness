# Design: no hard-coded judgement, and a cheaper step

**Status.** First written and built 30 Sept 2026 (the engine's gesture and
goal-word gates, see "Built on 30 Sept"). **Surveyed again 1 Oct 2026**, after
the merge of the owner's working tree (4c70655) and 2829bae, with the four
reference repos not cloned before (typesafe-computer-use, Agent-S,
jev-ultrafast) now in `E:\ref` and read at the lines cited. Nothing in this
round is built yet: section 4 is the order to build it in. None of the 30 Sept
work has had a live run or a Jev bench run (issue 47).

**The owner's rules (30 Sept).** Jev decides every move. qwen3:4b is the light
text model, DeepSeek the heavy one when qwen fails. No hard-coded procedure or
word list decides behaviour: when something needs judging (what a goal is, how
a thing is done, which gesture a step needs), a model judges it, as the
reference repos do. Safety gates (consent, passwords, risky actions) stay
deterministic.

**Three kinds**, used in every table below:

- **safety**: keeps the agent from doing something the person did not agree
  to. Kept in code, deterministic, whatever a model says.
- **judgement**: what the goal means, or how a thing is done. A model's.
- **extraction / validation / fact**: code that finds strings in the goal for
  Jev to choose among, checks a model's output, or states a fact about Windows
  or a page. It decides nothing about the goal; kept.

## 1. What is hard-coded today (1 Oct)

"Status" says whether it was replaced on 30 Sept, is kept, or is still open.

### The engine (`agent/engine.py`)

| Item | What it decides | Kind | Status |
|---|---|---|---|
| `ASKS_DOUBLE`, `ASKS_HOVER`, `ASKS_DRAG`, `ASKS_RIGHT`, `ASKS_TRIPLE`, `ASKS_CTRL`, `ASKS_SHIFT` | whether each gesture was offered to Jev, from the goal's words | judgement | **replaced**: every gesture offered where `can_gesture` (`View.gestures`, :737); target asked in a second request only when chosen (`View.later`, :842) |
| `KEYBOARD_ONLY`, `SAVING`, `TYPING`, `COPYING`, `advisor.TABULAR` | keys only; SAVE_FILE/WRITE_FILE offered; TYPE_ON_PAGE offered; copied text goes to a file; rows extracted | judgement | **replaced**: `GOAL_QUESTIONS` (:147), six Noul questions to Jev once per goal |
| `SHOW_LESS` (booking.com's "Show fewer") | never offered unless the goal says so | judgement, site-specific | **removed** |
| `DISMISS_ORDER` | which declining button closes a pop-up | judgement | **replaced**: Jev's `dismiss_<n>` (:996) |
| `DISMISS` (:193) | the only buttons the engine clicks on its own in a layer the goal does not ask about: "No thanks", "Close", "Reject all", "×" | **safety** | kept: code never accepts anything by itself |
| `RUNS_SOMETHING` (:244), used in `gesture_rows` | a double-click on an .exe/.bat/... only when the goal names it | **safety** | kept |
| `SIGNING_IN` (:251), `passwords.allowed` | a password is typed only when the goal says to sign in | **safety** (owner, 26 Sept) | kept |
| `FILE_PATH`, `goal_files` (:451) | only files the goal names by path are uploaded or read | **safety** (browser-use's `available_file_paths`) | kept |
| `OPERATIONS` (:42), `RULES` (:95), `TARGET_RULES` (:133) | the action space and how to choose in it | prompt | kept; `RULES` is 2,400 characters on every request (section 3) |
| `PARTS`, `goal_parts` (:456, :468) | the goal split at commas and "then" into the checklist Jev ticks (`part_<n>`), and into what `recover()` says is left | judgement | **open** (issue 46): the planner already splits goals with a model |
| `saving_ends` (:407) | a save is the goal's last part when at most two words follow the file name | judgement | **open**: fold into the checklist's steps |
| `ANY_VALUE`, `EXAMPLES` (:573) | "a valid email", none given: `cuse.test@example.com` | judgement | **open**: the value writer (`VALUE_PROMPT`, already there) writes it; `loop.value_source` still checks where it came from |
| `MODIFIERS` (:597) | profile keys matched to a field's label ("my mobile number" -> phone) | extraction | kept |
| `QUOTED`, `NAME`, `MONTH`, `iso_dates`, `slider_values`, `commands.next_of` in `value_candidates` | which strings of the goal are offered as a field's values | extraction | kept: Jev chooses among them, `NONE` always offered |
| `fits` (:486) | an email field's value needs an @, a phone's five digits | validation | kept |
| `FILE_NAME`, `QUOTED_FILE`, `goal_file_name` (:308) | the file name the goal gives | extraction | kept |
| `_without_current_app` (:1269) | the app in front is not offered to OPEN_APP again (its name's words in the title) | fact | kept |
| stall rules: `stale`, "covered twice" -> Escape, `REFLECT` after eight moves among three controls, the same move three times | when to stop repeating and hand to the advisor | generic mechanism (typesafe's `tried`, Agent-S's reflection) | kept: no goal words; see the Bing case in section 5 |

### The loop's gates (`agent/loop.py`)

| Item | What it decides | Kind | Status |
|---|---|---|---|
| `RISKY` = `policy.words("ask")`, `RISKY_TICK`, `GOAL_CAN_ALLOW` (policy.toml) | buy, pay, delete, submit... need a yes; which of them the goal's own words can allow | **safety** | kept |
| `BLOCKED` (:17) | bot checks and captchas: handed to the person, never solved | **safety** | kept |
| `CONSENT` (:43), `_VAGUE`, `_GENERAL_CONSENT` (:204), `_TICKABLE` | a consent box is ticked only when the goal names it specifically | **safety** | kept |
| `SIGN_IN` (:105) after leaving a site | a sign-in button on a site the goal did not name | **safety** | kept |
| `LEAVES_WINDOW` (:130), `keys.SYSTEM` | Win, Alt+Tab, Ctrl+Esc never pressed | **safety** | kept |
| `SITE_IN_GOAL`, `leaves_site` (:141) | a link off the site only to one the goal names | **safety** | kept |
| `PRIVATE_FIELD` (:377) | profile values never typed into fields the goal does not ask about | **safety** | kept |
| `MENTIONS_AGENTS`, `ADDRESSED` (:469, :481) | page text addressed to AI agents removed | **safety** (injection) | kept |
| `_LAUNCH_VAGUE` (:86) | a launch the goal names only vaguely ("open an app") needs a yes | **safety** | kept |
| `PLAIN_FACTS`, `WRITTEN_FOR_A_SITE` (:317) | whether a profile value might differ for this site: skips a DeepSeek call for a name or an email | judgement (a shortcut) | **open**, low value: the privacy side (`PRIVATE_FIELD`) does not depend on it |
| `_dates_in`, `_spelled_out`, `_laid_out`, `value_source` | where a typed value came from (goal, profile, page, nowhere) | validation | kept |

### The planner (`agent/planner.py`)

| Item | What it decides | Kind | Status |
|---|---|---|---|
| `PROMPT` (:75) with four examples (bing.com, gmail, outlook, chatgpt) | the plan's shape | prompt | kept: the examples teach the format; bing is a stated default |
| `SORT_PROMPT` (:190), `sort_goal` | what a goal is (asks, rows, web, files), by qwen once per goal | judgement, by a model | kept: this is the pattern |
| `problems()`: `FILE_JOB`, `ON_THE_WEB`, `LOOKS_UP`, `BY_HAND`, `ALREADY_OPEN`, `SEARCHES`, `CHANGES`, `TYPES`, `WANTS_ANSWERS`, `POINTED`, `COPIED`, `COPIES`, `SAVES` (:515-567), and `advisor.ASKS` for a goal never sorted (:469) | whether qwen's plan goes back for another try, and what it is told was wrong | judgement (checks a model's work by the goal's words) | **open** (issue 46). Move the goal-side half into `SORT_PROMPT` (a few more yes/no fields: `by_hand`, `already_open`, `changes_something`, `names_files`) and keep only structural checks here; needs `bench_planner.py` (qwen + DeepSeek) to hold 22/22 |
| `WRITES` (:61), `TEXT_FILE` | a save step's file must be one the goal asks for | judgement | open, with `problems()` |
| `OPEN_STEP`, `GO_TO`, `SWITCH_STEP`, `SEARCH_STEP`, `CALCULATE`, `READING` (:1044-1055) | the planner's own step text carried out in code, no Jev | procedure (fast path) | kept: they parse the model's words, not the goal's |
| `SEARCH_URL` (:1057): bing, google, github, youtube, wikipedia, chatgpt | a search step goes straight to the site's results URL | site-specific procedure | kept as a fact table (a site's search address); the choice of site is the planner's |
| `SEARCH_ENGINES` (:54), "AI Overview" cut (:995) | google.com and chatgpt.com read by the planner's `read` tool; Google's AI Overview taken as the answer | site-specific | open, low: move the AI Overview cut to `advisor.answer` over the whole text |
| `ITEM`, `LIST_ROW`, `FIELD` | numbered questions and list rows | extraction | kept |

### The advisor, reader, keys and surface

| Item | What it decides | Kind | Status |
|---|---|---|---|
| `advisor.ASKS` (:227) | a goal asks to be told something | judgement | **open**: the reader no longer uses it (9 Oct); planner:469 still does for a goal never sorted |
| `advisor.MOVE` (:192) | the advisor's reply is a move only if it starts with a verb | validation | kept |
| `reader.reads_only`: `ASKS`, `DOES`, `THEIRS`, `FILE` | a goal is one page read with no browser | judgement | **replaced 9 Oct**: `sort_goal`'s `only_reads` (a model) with `asks` and `answer_from`; the URL extraction stays (`scripts/bench_reader.py`: 14/14) |
| `reader.github` (GitHub's API for github.com) | a better source for one site | site-specific tool | kept: a tool, like a search engine |
| `keys.COMBO`, `PRESS`, `named` | the keys the goal names | extraction | kept |
| `keys.AFTER_FILL`, `keys.IN_APP` (:42, :54) | which extra keys are offered, by place | judgement (fixed lists) | **open**: offer one fixed key set everywhere (Enter, Escape, Tab, Shift+Tab, arrows, Page Up/Down, Home/End) as typesafe and UI-TARS do; the key head is small |
| `keys.KEYBOARD` | the keys offered when `keyboard_only` | fact | kept |
| `surface.apps_named` (:192): "open/launch/start/run X" | which installed apps are offered to OPEN_APP without a yes | **safety** (the launch gate) + judgement | split: finding app names in the goal is extraction and stays; *whether* the goal means to open one is judgement: a Jev Noul per named app ("does the goal say to open X, or is X a menu item?") |
| `surface._INTO`, `_THING`, `_PART` (:234), `apps_mentioned` | an app the goal mentions as where the work goes on ("into a new Notepad file") | judgement | **open**, with the above: the same Noul, answered "goes on in it" |
| `surface.browsers_named` | which browser the goal names | extraction | kept |
| `surface.OPENING`, `PATH_IN_GOAL`, `NEVER_OPENED` (:476-478) | a path the goal names is opened, never run | **safety** | kept (`OPENING` itself is judgement but only narrows) |
| `surface.BROWSER_PROCESSES`, `NOT_WORK` | which processes are browsers or shells | fact | kept |
| `observe.js`: `STILL_WRITING`, `CLICK_ROLES`, `POINTED`, `ROW`, `CONTAINERS` | a reply still being written; what counts as a control, a row, a block | fact (page structure) | kept |
| `observe.js`: `password`, `cc-`, `one-time-code` | card and one-time-code fields are never typed | **safety** | kept |

**Site names in code.** Every other mention of booking.com, bing.com, monkeytype
and gemini.com in `agent/` is a comment recording the live run a generic rule
came from; none is a branch on the site. The site-specific code left is
`planner.SEARCH_URL`, `SEARCH_ENGINES` with the AI Overview cut, and
`reader.github`.

**Summary.** The engine no longer gates any move by the goal's words. What is
left is in the planner's plan checker, the checklist split, the one-page
reader, the app-name heuristics, the extra-key lists and the example email:
nine items, listed as "open" above, all judgement, none a safety gate.

## 2. How the reference repos do it

Read 1 Oct 2026 from shallow clones in `E:\ref`.

### Offering actions without gating by goal words

None of them looks at the goal's words to decide which actions exist.

- **typesafe-computer-use** (`typesafe_computer_use/decide.py:27-65, :206-250`).
  One `kind` Choice over a fixed list (`click_item`, `type_text`,
  `press_enter`, `press_escape`, `go_back`, `scroll_*`, `wait`, `done`,
  `none`, `use_browser`) and one `item` Choice every kind shares. What varies
  is the *setup*, not the goal: `type_email` only when an email is configured,
  `press_offscreen` only when the screen has off-screen controls. Its `site`
  Choice (a catalogue of sites, plus `other` and `none`) is how it picks a
  site without code reading the goal.
- **jev-ultrafast** (`jev_ultrafast/model.py:82-107`). The operations are the
  ones the *page* has candidates for (`if key in targets`) plus page controls
  and DONE/BLOCKED. One `<op>_target` head per operation, each with only its
  compatible elements. The page decides what is offered; the goal never does.
- **browser-use** (`tools/registry/service.py:519-545`). Every registered tool
  is offered every step; the only filter is the *page's URL* (`domains=`), for
  tools written for one site. Files: `available_file_paths`, a safety list.
- **Agent-S3** (`gui_agents/s3/agents/grounding.py:347-665`). A fixed
  `@agent_action` set the model writes code against: `click(num_clicks,
  button_type, hold_keys)`, `drag_and_drop`, `hotkey`, `hold_and_press`,
  `scroll`, `switch_applications`, `open`, `call_code_agent`, `done`, `fail`.
  Double, right and modifier clicks are arguments of one action, always there.
- **UI-TARS-desktop** (`apps/ui-tars/src/main/agent/prompts.ts:40-49`). The
  prompt lists `click`, `left_double`, `right_single`, `drag`, `hotkey`,
  `type`, `scroll`, `wait`, `finished`, `call_user`, every step.
- **cua** (`libs/python/agent/cua_agent/computers/base.py`, `loops/*`). The
  computer tool with every button, double-click, drag, keypress, scroll and
  type, per model family.

**What cuse takes.** It already does jev-ultrafast's shape (30 Sept): the
operations are what the surface can do, gestures included. Two things to add:

1. **A property of the goal is a question, not a regex.** typesafe's `site`
   Choice and cuse's own `GOAL_QUESTIONS` are the pattern. The open items in
   section 1 (checklist, one-page reader, which app the goal opens, the plan
   checks) become fields of one goal request, asked once.
2. **A fixed key set.** typesafe, UI-TARS and Agent-S offer Escape, Enter and
   `hotkey` always; cuse offers a key only when the goal names it or the place
   calls for it (`AFTER_FILL`, `IN_APP`).

### Keeping per-step cost down

- **Jev bills every input token and caches none** (typesafe's own note,
  `tests/test_request_size.py:3-4`). Prompt caching, which browser-use relies
  on, does not help cuse's main decider: only a smaller request does. The
  cache does help DeepSeek, which caches a repeated prefix on its own.
- **jev-ultrafast**: state is `page.text`, compact `elements` and the last 10
  actions (`model.py:108-115`); a target row is `"[12] label"`, the current
  value and role (`:97-102`). `NEXT_ACTION` (13 lines) goes to the operation
  and every target head, `TARGET` (4 lines) to the targets. 90,558 input
  tokens over 26 requests on Google Flights, about 3,500 a request
  (`docs/performance.md:32`).
- **typesafe**: one line per item as the item criterion,
  `button 'Buy' (top right; in the row of 'Coldplay', ...)`, with at most
  three row mates (`ROW_MATES = 3`, `decide.py:68-106`); state has the same
  items as short records (`base_state`, `:127-162`); 8 previous actions. A test
  holds the request size down (`test_request_size.py`: a captured step must
  send an eighth less and lose no word). About 4,800 input tokens (README).
- **browser-use**: the system prompt and tool list are stable and sent with
  `cache_control` (`llm/anthropic/serializer.py:64-128`); the element list is
  cut at `max_clickable_elements_length = 40000` (`agent/prompts.py:254`);
  history can be capped (`max_history_items`); new elements starred.
- **Agent-S3**: keeps all text but only the last `max_trajectory_length = 8`
  screenshots (`agents/worker.py:30, :90-120`).
- **cua**: `only_n_most_recent_images` (`agent.py:268`), an
  `ImageRetentionCallback`.
- **UI-TARS**: one screenshot and a trimmed history.

## 3. What cuse sends now

`python scripts/measure_requests.py` (1 Oct, 49 of the bench's 50 browser tasks,
their first request; no model asked), and a per-question breakdown of four of
them (tokens are characters / 4):

| | fixtures, median | fixtures, max | the live-sized page (200 controls) |
|---|---|---|---|
| state (characters) | 739 | 1,755 | 26,821 |
| questions (characters) | 6,703 | 11,601 | 28,892 |
| questions per request | 7 | 15 | 9 |
| tokens a request | 2,264 | 3,686 | 14,430 |

Where the questions go:

| Part | form-controls | autocomplete | live-sized page |
|---|---|---|---|
| operation: `RULES` | 2,358 | 2,385 | 2,423 |
| operation: its criteria | 1,166 | 1,162 | 1,273 |
| `click_target` | 1,062 | 889 | **21,204** |
| `type_text_target` | — | 847 | 1,028 |
| checklist `part_<n>` (each) | ~350 x 4 | ~390 x 3 | ~440 x 3 |
| `finished` | 423 | 450 | 488 |
| state `controls` | 464 | 125 | 22,367 |

So:

1. **On a real page, `click_target` is the control list again.** 21,204 of
   the 28,892 are the ~200 target rows, next to the 22,367 of the same
   controls in the state (issue 48). typesafe sends both too, but as one short
   line each with at most three row mates; cuse's `in_row_of` carries the
   whole row of every repeated "See availability".
2. **On the fixtures, fixed text is two thirds of every request.** `RULES`
   (2,400) plus the checklist's heads (1,000 to 1,500) plus `finished`: none
   of it changes between steps, and Jev bills it every time.
3. **The goal is in every head.** Each question's instructions repeat
   `"goal": goal`, which the state already holds: ten heads, ten copies.

## 4. The design (to build, in this order)

Each step keeps Jev as the only decider, keeps every safety gate, and is
measured with `measure_requests.py` before and after, then `bench_engines.py
--arm jev` (no yes needed) before any live run.

**4.1 Smaller requests (issue 48).**

- A target row is one string, typesafe's shape: `button 'See availability'
  (row: Hotel 12 Los Angeles..., $92)`, row mates at most three and each cut to
  40 characters; the state row keeps its full fields. Expected: the live-sized
  `click_target` from 21k to about 6k characters.
- `goal` out of every head's instructions except `operation`: the state has it.
- The checklist heads carry the part only; the shared question and yes/no
  criteria go once, in `finished`'s instructions (one line each part instead
  of ~400 characters).
- `RULES` trimmed to what the fixtures fail without: each rule taken out on
  the bench, one at a time, and kept only if a task fails (jev-ultrafast's 13
  lines against cuse's 18). A test like typesafe's `test_request_size.py`
  holds the size.

**4.2 One goal request instead of word lists.** `GOAL_QUESTIONS` grows by the
fields section 1 leaves open, still one request once per goal:

- `parts`: not a Noul. The checklist takes its parts from the planner's steps
  when there is a plan, and from the goal sorter's split when there is not;
  `PARTS` and `saving_ends` go.
- `only_reads` (built 9 Oct: replaces `reader.reads_only`'s words and its use of `advisor.ASKS`).
- per app the goal names (`apps_named` + `apps_mentioned` as candidates, found
  by name as today): `opens_<app>` / `works_in_<app>`. The launch gate stays: an
  app the goal never names is never offered.
- `ANY_VALUE`: no question; the value writer already answers a field the goal
  gives no value for, and `value_source` still refuses a value from nowhere
  for a private field.

**4.3 The plan checker (issue 46).** `planner.problems()` keeps its structural
checks (a save step names a file, a `{name}` is defined before it is used) and
takes the goal-side ones from `sort_goal`'s answers. Needs
`bench_planner.py` at 22/22 (qwen, DeepSeek).

**4.4 A fixed key set.** Offer the same keys everywhere (Enter, Escape, Tab,
Shift+Tab, arrows, Page Up/Down, Home, End) plus the ones the goal names;
`AFTER_FILL` and `IN_APP` go. `keys.SYSTEM` and `LEAVES_WINDOW` stay.

Not in this design: `PLAIN_FACTS` (it saves a DeepSeek call and decides
nothing about privacy), the planner's fast paths (they read the model's text),
`SEARCH_URL` (a table of facts).

## 5. The Bing preview problem (Iron Man run, 30 Sept)

`runs/trajectories/run-1790756939.jsonl` and `run-1790761516.jsonl`: "find any
image of Iron Man from Avengers and download it". RIGHT_CLICK was chosen with
no goal word (the 30 Sept change working), but on Bing Images the large
preview opens as a layer ("Quick Search") over the grid. Every right-click on
the image was refused as "covered by 'Quick Search'"; after two, the engine
pressed Escape ("it covered what the run needed twice"), which closed the
preview, Jev opened it again, and the run went round (150 lines, then
`REFLECT`). The image Jev wanted is *inside* the layer, not under it: the
covering test takes the preview's own image for the grid's. This is not
hard-coding; it is `covered_by` in `observe.js` and the "covered twice" rule.
To be fixed separately, on a saved copy of the Bing page first.

## Built on 30 Sept

- `engine.goal_traits` and `GOAL_QUESTIONS`: six Noul questions to Jev,
  state `{"goal": ...}`, once per goal.
- `View`: every gesture offered where `can_gesture`; `point` controls whenever
  `can_gesture`; COPY whenever there are blocks; `decliners` and
  `dismiss_<n>`; `later(op)`; `gesture_rows`; `_target_row`.
- `Run.next_move`: the goal's traits before the view; the second request when
  the chosen operation needs one.
- `TARGET_RULES`; `RULES` in the operation question only; `where` left out
  of a row when it is "in view".
- `advisor.answer(asks=)`, `advisor.extract(rows=)`; `planner.sort_goal` says
  `rows`.
- Removed: `ASKS_*`, `KEYBOARD_ONLY`, `SAVING`, `TYPING`, `COPYING`,
  `SHOW_LESS`, `DISMISS_ORDER`, `advisor.TABULAR`.
- `scripts/measure_requests.py`.

Measured then (30 bench tasks): tokens a request, median 2,606 -> 2,252; a
goal naming a hover and a right-click on the live-sized page 30,491 -> 14,433.
Jev's own token count (the ledger) before and after is still unseen live.

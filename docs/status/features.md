# What cuse does today

Last updated 9 Oct 2026.

cuse carries out a goal typed in plain words on the person's own Windows PC:
in their everyday browser and in desktop apps. qwen3:4b on the Ollama host
picks each move from a numbered list of what the screen offers (DeepSeek flash
when it cannot: a state over about 27,000 characters does not fit its 8k context,
which is every decision on a big page like bing.com's; Jev, TypeSafe's decision model, with CUSE_DECIDER=jev).

## Added 8 Oct 2026

- Fewer waits and questions on a shop: a dialog already on a page cuse arrives at is that page's own, not one its click opened (amazon.in's cart panel no longer blocks DONE); a dropdown already set off its first option, or a click on a link to another page, asks nothing; a new tab is recorded with its title, so "open the first result" can be seen done; a step on a browser tab goes on behind a locked screen; `--no-panel` really keeps a run off an open panel, and a panel's Stop no longer outlives its run. Live: search, sort and open the first non-sponsored hub in 17 s (step 3 from 100+ s to 7 s).
- A page still loading only because a slow request has not finished is waited for 6 s once (`config.LOAD_WAIT`), not the run's whole 90 s; a reply still being written keeps the long wait (live: amazon.in's step 3 went from a 90 s wait to deciding at 1.5 s). Sponsored results and adverts are skipped: each control in a result card carries the card's short marks ("Sponsored", "Best seller") and Jev's rules and the reader say a sponsored listing is not a result; no word list in code.
- Checked live 8 Oct (morning): the desktop bench 6/6 with the DONE rule; several tabs end to end (AirPods 4, Rs.16,990 against Rs.12,009, went back to Flipkart's tab and opened the listing); Add to cart and Buy Now refused on amazon.in; the cursor overlay drawn on screen at the control with its caption. Stress tests for each: `docs/stress-tests.md`.
- Scenario tests on a simulated computer (`docs/designs/scenario-tests.md`, typesafe's world.py): the real engine loop run end to end on a graph of screens with a policy standing in for Jev; 12 scenarios (forms, false DONE, dead clicks, going round, loading, passwords, other sites, unasked changes, pop-ups, injected text, consent, endless pages). The first run found DONE taken on "finished" alone while the same answers said the last part was not done: no longer taken.
- A cursor overlay showing the next move (`docs/designs/cursor-overlay.md`, agent-desktop's): a drawn pointer glides to the control 0.35 s before the input, with the move in words ("click 'Save changes'"; a password never shown); click-through, out of captures, the real pointer never moved; only with the panel open. Display setting "What cuse does next".
- Reading a shop's price right (live, 8 Oct, amazon.in and flipkart): a value of a named thing is that thing's, never a look-alike's or an accessory's (Flipkart's first 'airpods pro 2' results were "Airpox" at Rs.348); text a person sees is read though it is hidden from screen readers (Amazon's price, drawn aria-hidden beside an opacity-0 copy, was dropped from its list rows); a read on a site the goal names is never answered by a web search for anywhere; the engine's words saying a value is not shown are not kept as the value. Going back to a tab: equal values take the first tab; a replan may open a site again.
- A control off the screen pressed where it is (`docs/designs/off-screen-press.md`, typesafe's press_offscreen): offered as `where: off screen` (flagged by UI Automation, or outside its window), at most 20 a read and 10 a region, never a menu item or one inside something closed; pressed by its own pattern with no scrolling and no pointer, or scrolled into view and clicked. Bench task desktop-offscreen passes; the six desktop tasks 6/6. On the way: a click posted to an OCR-read item that did not land is now caught by its pixels and made real (desktop-list), and a WinForms menu is opened with Expand, never a blocking Invoke.

- A click that makes a change the goal does not ask for is not made (issue 53): before a button is clicked, Jev judges it against the goal (a cart, a list, an order, a subscription, a follow, a message, a booking, a sign-up), once a button a run; no word list. 18/18 on a probe of real buttons and goals.
- Several tabs open at once (`docs/designs/several-tabs.md`): each site a plan opens stays in its tab, and a later step goes back to one as it was left ("Go back to the amazon.in tab and ..."), no reload and no search again. The tab is told by the words of its title and address that set it apart; DeepSeek reads the step only when they cannot ("the tab with the lower price, amazon.in at ... or flipkart.com at ..."). A tab that is gone has the plan written again. No site names in code.

- Background input for every desktop app (`docs/designs/background-input.md`): the quietest way the control takes (its own message, its pattern), climbing a rung only when the app showed no change; the person's window put back whenever the app comes forward (not while a menu it opened is open, never after the person's own input); real input only borrowed (after a pause in theirs, pointer and window put back); shortcuts pressed as the control whose AcceleratorKey they are; covered apps read from their own drawing (PrintWindow) for OCR and the vision model. No app or framework names; nothing kept between runs. Measured: a WinForms form, Calculator, Paint, all behind the person's window, pointer never moved.

- A locked screen: no real key or click is ever sent while it is locked (every pyautogui input and cuse's own typing check first: on Windows 11 keys sent behind the lock go into its password box, and the owner's account was locked out after a run, 8 Oct); the run waits for the person to unlock and carries on by itself, up to 10 min, never signing in; the display is kept on while a run works (SetThreadExecutionState, released after).

## Added 7 Oct 2026

- Replanning when a plan's step fails (`planner.replan`, `docs/designs/replanning.md`): the steps still to do written again from where the run is, with what was done, what failed and why, and what is on screen; at most twice a run; never past a stop, a budget, a rule or the person's no. Bench: 14/15 on DeepSeek, 1.4 s a replan.
- Replanning checked live (7 Oct, `runs/replan_live/`): a made-up weather site, replanned to Bing, answered. Fixes from the live runs: a step still to do may not be dropped by a new plan; a file type the request names (PDF, Word, Excel) is made by a shell step given the value read; DeepSeek gets the caller's reply length (it was 600 tokens always, and plans were cut off); the shell's "stuck" loop is replanned, not final; reading a saved script no longer gates it as run; typing into a search box is no change. "Check the price of the AirPods Pro 2 on flipkart and save it in a PDF on my desktop" passed live.
- MAI-UI alone on wdesktop at 32,768 context (flash attention, q8_0 KV cache, one model loaded); `LOCAL_TEXT=0` sends every text task to DeepSeek.

## Added 9 Oct 2026

- **The hidden reader** (moli's invisible reader, `agent/reader.py`, `agent/web/hidden.py`): a question about one named public page is answered without opening anything, before any plan. Whether a goal only reads is the goal sorter's judgement (`planner.sort_goal`'s `only_reads`, a model), not the word lists it had (issue 46). Sources in `policy.toml` [reader] order: a site's own channel (YouTube captions, GitHub's API), the page as sent, a hidden browser (the first of [reader] browsers that starts: moli when installed, else headless Edge or Chrome read over CDP with observe.js), Jina Reader. Measured (`scripts/bench_reader.py`): 14/14 goals taken or left rightly; the hidden browser alone 7/7 right, the reader as it runs 7/7, 1.3-4.6 s, about $0.0001 a question. moli (v1.1.15, `[reader] moli` names its moli.exe under runs/moli) is the first hidden browser since 9 Oct: alone 7/7 right in 0.2-2.6 s, once its markdown links are cut to their words (before that its Wikipedia pages were menus and addresses, 4/7). The shell's `fetch` uses the same hidden browser (headless Edge's --dump-dom had stopped printing anything).
- **Cost per run** (browser-use's `calculate_cost`, `agent/prices.py`): every hosted call priced as it is counted, from LiteLLM's price table (fetched daily into runs/prices.json; it prices DeepSeek flash and TypeSafe's Jev), with the input read from cache and DeepSeek's off-peak hours; prices set by hand in `policy.toml` [prices.models] win; an unpriced hosted model is said to have no price, never 0; local models cost nothing. Shown at the end of every run and plan, in the cuse panel's token card, in `runs/ledger.jsonl` (`cost`, `unpriced`) and `scripts/ledger.py`. `[limits] dollars` stops a run when spent. A live screen run on example.com: $0.0073 (Jev $0.0032 for 18 calls, DeepSeek $0.0041 for 7).
- observe.js: an icon with a label (an `<svg>`) inside a card no longer stops the page being read (GitHub's page threw, 9 Oct).

## Added 1 Oct 2026

- A question whose default is safe (the planner's guess, keep what is chosen, leave it empty, don't tick) takes it after 10 s unanswered (`config.SAFE_DEFAULT_SECONDS`); others still wait.
- An administrator window in front, or a UAC prompt, is handed to the person; a plan's app step that meets one too, and its next step reads that window.
- A page's own alert, confirm and prompt (over CDP): shown to Jev as OK/Cancel (and the prompt's box), answered with `Page.handleJavaScriptDialog`.
- Bing Images' preview: an image inside a same-origin frame is no longer "covered" by its own layer (issue 49); DRAG picks up items only, sliders are typed into.
- Smaller Jev requests: the goal only in the operation question, short target rows (median 2,264 -> 2,138 tokens; live-sized page 14.4k -> 12.5k).

## Where it works

| Route | How it reads | How it acts |
|---|---|---|
| The person's own Chrome or Edge over CDP (first) | the DOM (`observe.js`) | CDP events: no mouse, the person keeps working |
| The same browser through cuse's extension (second) | the DOM | real mouse and keys |
| Desktop apps over UI Automation (third) | the UIA tree, OCR over the window, MAI-UI for gaps | patterns, posted messages in the background, a real click as the last rung |
| Windows Terminal | its last 40 lines | a command typed and entered; a busy terminal gets a new tab |

- Chrome's "Allow remote debugging?" answered by cuse while its own connection waits (`CUSE_ALLOW_DEBUGGING=0` turns it off); the chrome://inspect box stays the person's.
- A big app (over 200 controls) read as an outline, a region opened when needed. Outline first (8 Oct): a region outlined once is not walked again until it is opened, and its row names its first and last controls ("Section 6 group (40 controls, 'S6 Button 1' to 'S6 Button 40')"). Excel with 413 cells: 1.4 s a read down to 0.8 s, the same controls offered; desktop-crowded went from failing (Jev waited, 0.45) to passing at 0.90.
- A read-only bug investigator (8 Oct, `scripts/investigate.py`, docs/designs/investigator.md): evidence from the whole PC (screen, windows, terminals, event log, processes, network, files, a browser's console) for Agent Y (DeepSeek), which asks for more by tool name until it diagnoses. No commands at all; it writes only to its own folder; secrets are cut before anything is sent. The exporter fixture: diagnosed in 3 rounds, 16 s. The live channel: the same tools as an MCP server (`agent/investigate/server.py`), so Claude (`--agent claude`, or added to Claude Code with `--mcp-config`) is Agent Y and sees screenshots as pictures; exporter fixture diagnosed in 32 s.
- Snapshot-stamped controls on the desktop (8 Oct): each read is numbered and each control carries its read's number, so a retried click (the escalation ladder reads the window between rungs) lands on the control that was read, or is refused if it changed; never on whatever holds its number now.
- Cross-origin frames over CDP; shadow DOM and same-origin frames on every route.
- Chromium apps (Slack, VS Code, Obsidian) started with a debugging port and read as pages, with a yes each time.

## Moves

- CLICK, TYPE_TEXT (several fields from one decision), SELECT, PRESS_ENTER, PRESS_KEY (keys the goal names, Tab, arrows).
- DOUBLE_CLICK, RIGHT_CLICK, TRIPLE_CLICK, CTRL_CLICK, SHIFT_CLICK, HOVER, DRAG (control onto control): offered wherever the page or window can make them, and Jev chooses (30 Sept; until then only when the goal's words named them). Their target is asked in a second, small request only when one is chosen.
- What the goal is (keys only, saves a file, a typing test, asks to be told something, a list of rows, moves copied text) is six yes/no questions to Jev, once per goal (`engine.goal_traits`), instead of word lists. Which declining button closes a pop-up is Jev's choice too; the engine still only ever clicks a declining one on its own. `docs/designs/no-hardcoding.md`.
- SCROLL_DOWN/UP, SCROLL_IN (a panel), FIND_TEXT (scroll to words the goal names), WAIT (for words the goal names).
- GO_BACK, NAVIGATE (an address the advisor writes, checked), SWITCH_TAB/CLOSE_TAB, OPEN_APP, SWITCH_WINDOW/CLOSE_WINDOW (only what the run opened).
- COPY and PASTE between apps; UPLOAD_FILE (paths the goal names); downloads noticed; WRITE_FILE.
- Terminal commands, in the goal's order (`agent/commands.py`).
- Sliders (`<input type=range>`) set to a number the goal gives; elements a script made clickable (an onclick, their own pointer: autocomplete suggestions, sortable headers) offered as clicks.
- "a username", "a valid email" with no value given: a harmless example (`cusetest`, `cuse.test@example.com`) when the profile has none.

- A click that only recolours (an outline, a background) counts as a change: each control's look and the keyboard focus are in the page's fingerprint.
- Plain boxes drawn to be pointed at ("TEST BOX", "HOVER ME", "DROP HERE") offered to hover, drag, double- and right-click wherever something can point.
- "Without clicking" / "with the keyboard" (Jev's `keyboard_only`): no clicks offered, only Tab, Shift+Tab, Enter and Space; Jev sees which control has the focus.
- A click moves the pointer there first, as a person's does.

## Planning

- A goal in plain words made into a plan (`agent/planner.py`, `docs/designs/planning.md`): steps that each use one tool, `app` (the engine works one app or site), `read` (a value off the screen, kept only if the page shows it word for word), `copy` or `save` (a text file on the Desktop or in Documents). Values pass between steps as `{name}`; the answer is shown in the terminal.
- qwen3:4b plans; its plan is checked in code (values used before they are read, the goal's numbers, sites and files kept, a copy or save the goal asks for, a real site address, an unnamed thing asked about). If a check fails, qwen gets its problems back once, then DeepSeek. `runs/plan.md` ticks the steps.
- An unclear goal ("send the file to him") is asked about before anything is done: options with the best guess first, or a typed answer, then planned again. Nobody there: the best guess, logged; no guess: stopped.
- "Open Edge at bing.com" offers Edge to open; a browser the goal names is started by its program even when the Start menu list misses it. A desktop icon is opened (Invoke, else a double-click), not just selected.
- An `app` step that starts "Open <app> [at <site>]" is opened in code, and "search for 'x'" on bing, google, github, youtube or wikipedia goes straight to the results page: no Jev decisions for it.
- "calculate 50000 / {rate}" in Calculator is typed as keys in code; a value read for a sum is kept as its number ("95.81" from "1 US Dollar = 95.81 Indian Rupee"); a value read is kept as the page writes it (the shortest line holding it).
- A plan must read what the goal says to copy ("copy the installation command").
- The planner is told which apps are open; "Switch to Notepad" goes to one (opens it if it is not); a goal about what is already open must switch to it first, and change nothing it does not ask to. A `search` step looks each item of a list up on the web, one at a time: Google first, its AI Overview read before the results (waited for), then chatgpt.com (its reply waited for), then a result the engine opens from Google's page. Each question comes back with its answer below it; a `write` step pastes that into the editor the plan switched to (Ctrl+A, Ctrl+V, only when the goal says to paste or write there); answers never come from the models on this PC (the owner, 27 Sept).
- A question is not asked again once answered; qwen asking about a goal code finds clear goes to DeepSeek. A value read and never used, or a website the goal does not name, fails the checks. DeepSeek gets one retry with its problems too.
- A read goes page by page (the screen, then the pages the run read), gives the page's address too, takes a list's lines, and is looked at again by DeepSeek ("is this the installation command?": 16/16 against qwen3:4b's 12/16); the engine's own answer is the last source.
- `scripts/demo.py` plans goals with several parts or a question (`--plan`, `--no-plan`; `--dry` shows the plan only).

## Command line (28 Sept)

- A goal done with shell commands, no window (`agent/shell.py`, `docs/designs/cli-agent.md`): one command a turn, its output read before the next. PowerShell 5.1 or Git's bash (grep, sed, awk, find, sha256sum, pdftotext); scripts (.ps1, .sh) written, tested once and explained; other PCs over ssh (wdesktop).
- Finds, lists, moves, renames, copies, creates; searches file names and contents, PDFs included; reads what files hold.
- The gate (`commands.gate`) reads each command's words: reading runs; a move, rename, copy, new folder or started program runs when the person's words ask for that kind; a delete, overwrite, closed program, scheduled task or anything as administrator is asked, always; a delete in a goal that says "without deleting" is refused. A script's content is gated when it runs. In a plan the gate hears the person's words, never the step's.
- Checks on the model: the same command thrice, "done" before looking at a change, numbers no command printed; each check on "done" said once.
- qwen3:14b on the host, with MAI-UI and qwen3:4b unloaded first; DeepSeek flash for the rest of a run after the first failed command (or two unusable replies, or half the turns gone). A pipeline moving several items into a folder that is not there is refused.
- A sandbox (`agent/sandbox.py`): a made-up home under runs/sandbox/ with a person's kind of files; commands start there with HOME in it; paths outside it refused; ssh still reaches wdesktop with the person's keys.
- Models loaded when needed (`ollama.ensure`, 28 Sept): a local model not in memory is loaded before its first call, qwen3:14b alone (MAI-UI and qwen3:4b let go first, and let go of it when they are next needed), so a screen step after a shell step does not run MAI-UI half on the CPU. Checked only when the model changes.
- In a plan: a `shell` tool; a plan of shell steps alone is one step in the person's words; File Explorer or a terminal for a file job fails the plan's checks.
- `scripts/demo.py --shell [--sandbox] "goal"`: terminal only, no countdown. `--sandbox` keeps runs/sandbox/home as it is (files the person adds stay); `--fresh-sandbox` rebuilds it.
- Measured (`scripts/bench_shell.py`, 12 sandboxed goals, 28 Sept, last full run then the 3 fixed cases again): 12/12, 5-48 s a goal (median about 12 s), DeepSeek taking over in about half after qwen3:14b's first failed command. `--budget` (20 min) stops a bench from holding the GPU longer. deepseek-r1:8b not measured: too slow (it thinks every step); qwen3:14b stays.
- Browser and files in one plan (the reason this was built): browser steps find a value, a shell step gets it as {name} and does the files ("save the install command on cua's GitHub to install.txt in a new cua folder"). Shell steps side by side are one job; web work in a shell step, a lookup a later step never uses, or a search engine other than the one named fail the plan's checks. Planner bench 20/20 (28 Sept). Live on screen (28 Sept, 4 goals): Bengaluru weather, Python's version from Wikipedia and ollama's from GitHub each read in Edge and saved into a new Downloads\Mixed Tests folder; the fourth (search Bing for the largest file's name) failed, its plan by qwen3:4b keeping all three names. An `app` step that says "go to" a page opens it (its address, or a Bing search for the page named) instead of a blank tab; a shell step whose value later steps use answers with the value alone.
- Colour at the terminal (`agent/style.py`): goal, models, commands, output, refusals and the answer each their own; off for a file or NO_COLOR.
- The web from the shell (`agent/webtools.py`): `web` searches (DuckDuckGo), `fetch` reads a page's links (files first) and text, through headless Edge with its own profile when a site turns plain requests away (intel.com) or fills its page in with JavaScript (nvidia.com); `download` saves the file itself to a new name in Downloads, refusing a page dressed as a file. An installer is taken only from a site the request names or this PC's details name, or from a link on a page the run read; never from an aggregator (Softpedia...), never a made-up address.
- The person's own folders are append-only (the owner, 28 Sept): read, new files and folders, downloads; a delete, overwrite, move, rename, closed program or admin command is refused outright, even with a yes. A download to a name that is taken is refused (`curl -O`, `-OutFile` count).
- A bulk copy or move needs its source folder listed first, with nothing changed; the same refused step three times ends the run.
- Live on the real folders (28 Sept): the owner's two driver tasks passed (Intel Arc 101.9030 and NPU drivers for the Core Ultra 7 155H it found; NVIDIA 617.14 notebook driver, 2 of 4 runs: NVIDIA's lookup is a maze), and 14 of 16 other tasks (disk space, largest files, Python/Git versions, PC model and BIOS, RAM and top programs, reading a note, 7-Zip, Notepad++, VLC and Zoom installers, a list saved to the Desktop; delete and rename refused). Misses: a copy of 'the NVIDIA and Intel installers' copied all 40 installers (fixed by the listing rule); none was lost.

## Deciding and checking

- One Jev request a step; DONE only when Jev sees the page show it.
- Every input reports its effect (changed / unverifiable / did nothing) and what to try next; a real click when a lower rung did nothing.
- Typed values read back, and put back when the field kept something else.
- Stale or ambiguous desktop targets refused; the pointer read back before a real click.
- The advisor when stuck: qwen3:4b on wdesktop first (free), DeepSeek only for the hard cases (qwen failed, had no move, or its advice did not help); the same for every text (values, answers, rows, commands). Plus a web search for how an app does it; MAI-UI looks at the screen when the tree has nothing.
- The models' roles (the owner, 28 Sept): Jev makes every move and nothing stands in for it (a Jev failure ends the run and says so; the DeepSeek stand-in, `agent/deepseek.py`, and the short-lived qwen decider are gone). qwen3:4b is the lightweight text model (plan, goal sorting, reading a value, advice), DeepSeek flash the heavyweight one when qwen fails. MAI-UI is the vision model. The planner in config is qwen3:4b.
- A checklist of the goal's parts, ticked from the same Jev request (`runs/todo.md`).
- Answers read off pages; rows extracted into a shape, `.csv` or `.json`.
- A reader for read-only goals (no screen taken); YouTube, RSS, GitHub readers.
- A judge for demo runs; dry runs; `python -m agent.doctor`.
- How-to notes per app or site (`howto/`), and lessons a run learned.

## The cuse panel (28 Sept)

A window always on screen in place of the terminal and the beep (`agent/panel/`, `docs/designs/panel.md`):
a 360x64 capsule in the bottom-right corner (state, the action now, a steps ring, the clock) that opens
into a console: the goal, the step of the plan and the action now, three budgets (steps, time without the
time spent waiting on the person, tokens with the hosted share), then tabs: Activity (the terminal's own
lines, filtered: actions, safety, models), Plan (steps ticked as they finish), Approvals.

- Every question is answered there: yes/no for a consequential action (tinted by risk, with "don't ask
  again for ..."), a choice, a typed answer, a password (hidden, never logged), a handover; a browser's
  auto-yes shows its countdown. `Y`/`N`/`1`-`9`/`Enter`. The terminal is still used when there is no panel
  (`--no-panel`, no pywebview, a bench, the window closed).
- A Stop button: the run ends at its next input (the same check as the corner stop), a plan before its next step, the shell before its next turn.
- It stays out of the agent's way: left out of every screen capture (WDA_EXCLUDEFROMCAPTURE), skipped by
  `surface.front()` and the open-apps list, not in Alt+Tab, moved to the other side before a real click
  under it, and it gives the keyboard back to the person's window after an answer.
- Its own process (`python -m agent.panel`), started by `scripts/demo.py` and kept between runs; a token
  guards its local server, so a web page cannot answer for the person. `scripts/panel_demo.py` plays a
  made-up run into it.
- Tokens counted per model for every call (`agent/usage.py`: Ollama, DeepSeek, Jev, Laya); `[limits] tokens` stops a run when spent (0: counted only). Checked against each server's own report (28 Sept): qwen3:4b's prompt_eval_count/eval_count, DeepSeek's prompt_tokens/completion_tokens, Jev's input_tokens/output_tokens; steady when Ollama reuses its cache.
- The screen's edges glow while cuse works and pulse while it waits for the person (`agent/panel/edge.py`): click-through, left out of captures. Every monitor at its own scaling, read again each second (a monitor plugged in, a resolution or scaling changed); a light runs round each screen ("A light runs round" / "Even glow" in Display), about 1% of one core: the band is drawn once and each frame only shifts where the bitmap is shown from.
- Display settings: text size, console width and height, fixed in a corner or draggable, the edges and their colours.
- The agent cannot see or use the panel: out of captures and window lists, moved before a real click, and a second token that only the panel's page holds answers questions (the shell agent can read runs/panel.json, and its token cannot say yes).
- Whether a goal asks to be told something, and whether its answer is found anywhere, is the person's own, or changes by the day, is judged by qwen3:4b (DeepSeek if it fails), not by word lists (`planner.sort_goal`): "will it rain tomorrow?" is planned like any question.
- A tab opened in the person's own browser is brought to the front, window and all (the terminal stayed over it).
- A value a plan's read step does not find on the screen is looked up without a window first (a web search, then its first 3 pages, kept only word for word; Japan's population in 3.6 s), unless sort_goal says the answer is the person's own or changes by the day: those go to the browser.
- A plan's read step takes the page run's own answer first (already checked against the pages it read), whole when no part of it reads as the value, and then says it as the answer instead of the plan's sentence written before anything was read (live, 28 Sept: "will it rain tomorrow?" was not done, the engine having found a 32% chance of rain; after, "Bengaluru will have a 24% chance of rain tomorrow." in 2.7 s).
- Model hosts, chosen by the person (29 Sept): `HOSTS=wdesktop,localhost` in .env is tried in order, the first Ollama that answers is used; `HOSTS=none` uses none. With no host, every qwen3:4b text task goes straight to the text API (a 2 s probe, cached a minute, not a timeout per call); `TEXT_API_KEY`, `TEXT_API_URL`, `TEXT_API_MODEL` name any OpenAI-compatible API (DeepSeek's names still work). No host also means no MAI-UI: nothing is read by vision. `doctor` warns instead of failing when the text API can do the text work.
- The page's main list (an inbox, search results) is read as rows, top first, each row's fields lettered (`observe.js`, `engine.page_text`); each row is said once, not again in the page's text. A read from it names rows and a field and code takes the words (`planner.from_list`), as many as the reader says were asked for: "the subject of the top 3 mails" 3/3 on the mail fixture, where qwen3:4b copying had given whole rows, senders, or Gmail's category previews (live, 28 Sept).
- A list row opened by a script (a mail) is offered to Jev, its label cut to 120 characters: it had been left out for being over 80, so a mail found by search could not be opened. On the mail fixture Jev now searches by subject, by sender, or by what the mail is about, and opens it (3/3).
- "Which one does the goal mean?" is no longer asked when Jev is unsure (`config.ASK_BELOW = 0`): the owner found them mostly unrelated.
- The planner opens a named web app at its own address ("my gmail" -> gmail.com), finds one item in a site with the site's own search, asks chat assistants with an app step and a read step each, and a read step waits while a chat is still writing its reply. `scripts/bench_planner.py` gmail-top3, mail-subject, two-chats: 9/9.
- The person's browser not running: started first, and once its debugging port is up the site is opened as a tab read over CDP (live, 29 Sept: gmail.com was started as a UI Automation window, and its list was never read).
- A goal that takes more than one app or site is planned (the goal sorter's "steps"): two chat sites and Notepad went unplanned (live, 29 Sept).
- Whether a read asks for one thing or several is the model's to say (a count), not a word list.
- Every run is kept in `runs/ledger.jsonl` (`agent/ledger.py`): the goal, done or not and why, seconds and the time spent waiting for the person, moves, tokens and calls per model, which model did each text task, the moves that did not work, and an exception with where it was raised. `runs/model_stats.json` keeps running totals: qwen3:4b's tasks done and failed, and how many of those DeepSeek then did. `python scripts/ledger.py [--stuck]` prints both.
- Where cuse acts (29 Sept): four corner brackets close in on the control about to be clicked or typed in, hold a second and fade (browser-use's interaction highlight), drawn by the panel as small click-through windows left out of captures, sized to the screen's scaling; on web pages over CDP, where no pointer moves, and in desktop apps. "Where cuse acts: Show / Hide" in Display.
- Take over (29 Sept): the capsule's hand button (or `H`). The run makes no input and reads nothing until the person presses Hand back; then it reads the screen afresh and decides again, the moves that had failed tried anew. The edges pulse as for a question; the time is not counted as the run's. For a sign-in, a captcha, or a choice the person would rather make.
- Steering (29 Sept): a box under the Activity log (`T` to reach it) takes a note while the run works ("use the Downloads folder instead"). The text model (qwen3:4b, DeepSeek if it fails) writes the goal again to follow it, at the top of the next move, or the plan's steps still to do before the next step (`agent/steer.py`, browser-use's add_new_task); Jev decides on from the new goal. The note shows in the log in violet.
- TYPE_ON_PAGE (29 Sept, open issue 45): on a web page with no text box, when the goal says to type, the text the page shows to be typed (a typing test) is read off it by the text model a batch at a time and typed onto the page as key presses, until it shows no more. Letters drawn one element each are read as words ("hello", not "h e l l o"). The typing fixture: 36/36 words right.
- With no model host, the "qwen3:4b gave nothing" line is said once, not before every text task.
- Input to the cuse panel (a note, Take over, an answer) no longer counts as the person using the machine (live, 29 Sept: a note typed there held a run 24 s and it missed its step).
- A panel started before its code changed is closed and started again by the next run (live, 29 Sept: Take over and steering reached an old panel and did nothing).
- A goal done on the web that names no site ("find any image of Iron Man and download it") opens google.com in Edge when no browser is in front; the goal sorter (qwen, DeepSeek if it fails) says whether it is a web goal. Live, 29 Sept, it began on the desktop.
- The procedure is the models' to find (the owner, 30 Sept: "it has to figure the plan out by itself"). A web goal naming no site is planned; the planner is told to write an app step as a person would do it on screen, naming the gesture, menu item or dialog when a plain click is not the way. For "find any image of Iron Man from Avengers and download it" DeepSeek wrote, 3 times in 3: search Bing, then "right-click the first Iron Man image and choose 'Save image as...', then save it to Downloads". The gesture gates (right-click, hover, drag, double-click) read the step's words and the advisor's suggested move, not only the goal's.
- The browser's own menus and dialogs (a right-click's menu, the Save As it opens) are found as windows the browser owns and worked in over UI Automation; the run goes back to the page when they close (`tab.browser_popup`, `Run.follow_popup`, `Run.back_from_popup`).
- Merge 4c70655 checked locally (30 Sept): 977 unit tests pass; the Jev bench 45/45 after one fix (a drag's drop target, asked at once with its source over the same rows, came back as the dragged item: Jev's next choice is taken), 0 false claims, median 2.8 s.
- A layer of the page's that covers what the run needs twice is closed with Escape (live, 30 Sept: Bing's "Quick Search", opened by the run's own right-click, covered the image 12 tries running; its page changes as it is read, so the run forgot each time).
- The cuse panel over the point of a real click (the extension's route) is moved aside, not reported as covering it. The corners and edges are click-through and left out of captures; the page's own covered check (`elementFromPoint`) cannot see any of cuse's windows.
- A link that is only a picture is named by the picture's alt text (image search results were three links called "link").
- Jev's connection dropping is tried again twice; still down, the run ends "Jev could not be reached" instead of a traceback.
- A goal that names a website opens it in Edge when no browser is in front (live, 28 Sept: "open bing.com and search for weather in Bengaluru" was worked in the Claude app for 20 steps; after the fix, done in 8.3 s).

## Safety

- `policy.toml`: allowed/blocked sites, apps asked before opening, local-only apps, run limits, operation allow/deny, per-control rules.
- `[approval]` (28 Sept): per kind of consequential action (purchase, message, delete, account, risky_apps, apps, system, files) one of allow, goal (the goal's words are the yes), ask, block. The words needing a yes are made from it; a blocked kind is never offered; shell deletes follow `delete`, admin commands `system`, moves and new files `files`. Edited in the panel's Approvals tab too. Defaults are what cuse did before, plus "checkout" and "place order" as purchases.
- Apps open unasked, browsers included; only the risky list in `policy.toml` needs a yes (`risky_apps = "allow"` turns that off): WhatsApp, File Explorer, coding IDEs, Settings, and admin tools (Registry Editor, Task Manager, Services, Device Manager...).
- Enter in a search box submits with its suggestions open (they are not closed first); a DONE refused twice over a layer the agent opened closes it with Escape instead of looping.
- A cross-origin frame that does not answer in 3 s is left out of the page (bing.com's adverts crashed a live run).
- Terminal: deleting, overwriting and admin commands always asked; moves, copies and saves to a path asked unless the goal spells the command out; a password or a new host key handed to the person.
- Passwords typed only when the goal says to sign in, log in or enter a password (the owner's rule, 26 Sept): from the goal (taken out before any model reads it) or typed hidden at the terminal; every model, log and record sees `<your password>`. Otherwise the sign-in is handed over. Card numbers and one-time codes are never typed; bot checks are handed over.
- Injection guard (Jev judges page lines) before the advisor reads them; page text is data.
- The person's profile values masked for hosted models; their files read only by the model on their own host.
- Emergency stop: the pointer in a screen corner, checked before every read and input.
- Pauses while the person uses the mouse or keyboard; refuses to act behind the lock screen.

## Measured

What one Jev request sends (`scripts/measure_requests.py`, 30 Sept, characters / 4):
bench fixtures median 2,606 -> 2,252 tokens; a live-sized page 16,446 -> 14,422, and
with a goal naming gestures 30,491 -> 14,433. The rules go once (target questions get
six short ones), target rows are compact, and gesture targets and COPY's blocks are
asked only when chosen. Not yet checked against Jev's own count live (issue 48).

Bench: 43/43, 0 false claims, median 2.2 s (26 Sept, with the 8 mouse tasks;
those 8 also pass 8/8 through the extension, median 3.0 s). With Jev unreachable
and DeepSeek standing in: 35/35, median 5.1 s. 779 unit tests, and 26 for the planner.
Planner bench (`scripts/bench_planner.py`, 27 Sept): 22/22 plans right, all by
qwen3:4b, median 1.3 s.
- **Replanning that does not drift** (issue 56, 9 Oct): each new plan is told every step that failed in the run's earlier plans, and told that a search does not make a missing link or page exist; when the planner sees there is no other way, its reason ("example.com has no Pricing link") ends the run instead of a wander. Live: the Pricing goal stops after one replan for $0.0003 (was a Bing-news wander); replans that can work still do.
- **The scraper** (`agent/scraper.py`, `agent/web/scrape.js`, plan tool `scrape`, 9 Oct): every item of a list or table on a page, as rows. The page's repeated blocks are found in the page (structure only), a model picks the block and names each field with a CSS selector (Crawl4AI's schema extraction, ScrapeGraph), and code pulls every item: no list cut to what fits. Checked in code: a field empty in most rows, or one that is the whole item, is asked about again (DeepSeek); a "none fits" is asked once more; nothing fits: a model reads the rows off the text (advisor.extract). A public page the request names is scraped in the hidden browser (nothing opens); otherwise the page in front, the person's own tab included. Rows kept as CSV (a save step writes .csv), shown as numbered lines. A read-only list question about a named page is answered by the reader with it. Live 9 Oct: books.toscrape.com 20/20 with no window; Hacker News 30 stories with points (the row after each story) saved to hn.csv, $0.0006; amazon.in results 16 rows in the owner's Edge; Wikipedia's population table 197 rows; quotes.toscrape.com/js 10 quotes with every tag.
- **The crawler** (`agent/crawler.py`, 15 Oct): more than one page of a site. (1) A list over its pages: the scraper's model says whether the request wants more than the page shown; a model picks the list's next link from the links after it; code follows it page after page with the same selectors, finding it again by its place and words (a numbered link: the next number). (2) A question answered elsewhere on the site: a reader source, `crawl`, last in [reader] sources; each page's whole text is asked, and a model picks the few links most likely to answer (best first, two levels deep). Bounded by policy.toml [crawler] (20 pages, depth 2, 1 s between pages, robots.txt); another site is never followed or offered. A "not stated" answer is no answer (planner.is_it), so the next source or page is tried. Live: quotes.toscrape.com/js 100 quotes over 10 pages saved to quotes.csv ($0.0003); books.toscrape.com capped at 20 pages (400 rows), "first page" stays at 20; Soumission's UPC found 2 pages in (3/3); print()'s sep default found 5 pages into docs.python.org; reader bench 16/16 judged, 8/9 answered (GitHub's API was out of requests, and a "not stated" answer was kept; that is fixed and the question rechecked right).
- **A run leaves nothing running** (15 Oct, the owner's laptop ran out of memory and shut down; commit charge 35.4 of 37.4 GB). Two leaks, both measured live: (1) the hidden browser: Edge hands itself to a second process and exits, cuse took that for "would not start" and killed only the first, so a headless Edge with its renderers stayed running for every run that tried it, and its profile folder in Temp (53 found). Now every process with the run's own `--user-data-dir=...cuse-hidden-` profile is stopped (`web/hidden.py` `_ours`, never by name, never a process that only mentions it), leftovers older than 15 minutes are swept at the next start, and Edge works hidden after all (2.8 s). (2) Tabs: every "Open Edge at ..." opened a tab in the person's Edge and none was closed; three runs left 22 processes and +477 MB in Edge's GPU process. Now `planner.close_tabs` closes the tabs a run opened when it ends; a run that does something leaves the one it ends on (the goal sorter judges which). Live after: 7 new processes over three runs, all Windows' own, and RAM down.

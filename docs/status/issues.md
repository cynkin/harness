# Open issues

Last updated 9 Oct 2026. The full notes, runs and ideas for each are in
`docs/open-issues.md`; closed and retired ones are listed there too.

| # | Issue | Since |
|---|---|---|
| 56 | Replanning drifts: after a step fails, the new plan searched Bing for the link's name and clicked unrelated news results ("Gold price today") until out of steps (9 Oct: "click Learn more" on example.com; that link goes to iana.org and was refused, which is fixed: a link the goal names by its words may leave the site. The drift itself is still open) | 9 Oct |
| 55 | **Fixed 8 Oct**: "open the cheapest one" never sorted: Amazon's sort dropdown was read as covered by its own drawn button and cut by the 200-control cap (kept in source order). Now a control's own aria-hidden drawing is the control, the cap keeps fields and dropdowns and then the nearest, the planner and Jev's rules sort before picking by a value, and an advisor's hint is said in the offered control's words and waits for the page it names. Live: sorted Price: Low to High, opened the first result | 8 Oct |
| 54 | A WinForms dropdown's options take 11.6 s to read the first time after its dialog opens (0.4 s an item, `Window._list_items`); 0.2 s after (desktop-menu, 8 Oct) | 8 Oct |
| 53 | **Fixed 8 Oct, rerun live pending**: "open the cheapest one" clicked Add to cart twice on the owner's Amazon; Jev now judges a button against the goal before it is clicked | 8 Oct |
| 52 | Planner bench: gpu-driver and cpu-driver get no plan 0/6 on DeepSeek flash ("the request says to save, and no step does": the download step says "download", not "save"); valorant too | 8 Oct |
| 2 | A dropdown and a radio read as "something is in front" after a click: passes, with wasted steps | 22 Sept |
| 35 | Hotel demo: booking.com's own AI search box used instead of searching by hand; NAVIGATE now reaches the results, but the page is too big for Jev and the brand filter is never ticked. **Deferred to the end of the project** | 23 Sept |
| 36 | Desktop input without taking the mouse, and apps where real clicks fail (Win32/WinForms fixed; XAML and others still front the app) | 24 Sept |
| 38 | Services: a list only OCR can read cannot be scrolled | 25 Sept |
| 39 | Items that are plain `<li>` with a click handler are not offered (also the W3C mouse viewer's divs). **Likely fixed 26 Sept**: observe.js offers elements with an onclick or their own pointer; awaiting a live run on the W3C page | 25 Sept |
| 51 | A list read off an administrator window by OCR keeps only its first item (Registry Editor's five top-level keys, 1 Oct) | 1 Oct |
| 50 | **Fixed 1 Oct, not yet live**: a value the advisor named was declined by the 10 s default; the 33 s "Save image as" was a wait on Edge's half-written download |  1 Oct |
| 48 | The cost of a step: `click_target` still repeats the control list (21k of 29k characters on a live-sized page); `RULES` and the checklist heads are two thirds of a small request; Jev bills every input token and caches none (docs/designs/no-hardcoding.md, section 3) | 30 Sept |
| 47 | Every gesture offered and the goal judged by Jev (keys only, save, typing test, asks, rows, copies): passes the fixtures with stand-ins, not yet run with Jev (bench_engines, live) | 30 Sept |
| 46 | Hard-coded judgement still left: the checklist split by commas, "a valid email" examples, the planner's plan checks by words, which app the goal opens (`surface.apps_named`/`apps_mentioned`), fixed extra keys (surveyed again 1 Oct: docs/designs/no-hardcoding.md, section 4) | 30 Sept |
| 45 | A page that takes keystrokes with no text box (monkeytype's typing test): nothing is offered to type into, and nothing reads what to type | 28 Sept |
| 44 | Jev clicks "View" before the "sort" the goal asks for first, and the checklist ticks the sort anyway (bench sort-table-action) | 26 Sept |
| 43 | DONE accepted while the page's status line still says "Waiting" (a click that changed something taken for the one that finished the goal). **Narrowed 8 Oct**: DONE is no longer taken when Jev's own answer says the goal's last part is not shown done (a scenario test); a wrong "done" for the last part too is still open | 26 Sept |
| 42 | A window with over 255 controls (Character Map) is refused by Jev ("too many choices"); DeepSeek stands in | 26 Sept |
| 41 | Excel: a cell is named by its address, and a selection does not show | 26 Sept |

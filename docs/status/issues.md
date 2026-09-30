# Open issues

Last updated 30 Sept 2026. The full notes, runs and ideas for each are in
`docs/open-issues.md`; closed and retired ones are listed there too.

| # | Issue | Since |
|---|---|---|
| 2 | A dropdown and a radio read as "something is in front" after a click: passes, with wasted steps | 22 Sept |
| 35 | Hotel demo: booking.com's own AI search box used instead of searching by hand; NAVIGATE now reaches the results, but the page is too big for Jev and the brand filter is never ticked. **Deferred to the end of the project** | 23 Sept |
| 36 | Desktop input without taking the mouse, and apps where real clicks fail (Win32/WinForms fixed; XAML and others still front the app) | 24 Sept |
| 37 | Two apps, one goal: the second text for Notepad is the first one again | 25 Sept |
| 38 | Services: a list only OCR can read cannot be scrolled | 25 Sept |
| 39 | Items that are plain `<li>` with a click handler are not offered (also the W3C mouse viewer's divs). **Likely fixed 26 Sept**: observe.js offers elements with an onclick or their own pointer; awaiting a live run on the W3C page | 25 Sept |
| 48 | The cost of a step: `click_target` still repeats the control list; page text and labels overlap; Jev's own token count before and after not yet seen live | 30 Sept |
| 47 | Every gesture offered and the goal judged by Jev (keys only, save, typing test, asks, rows, copies): passes the fixtures with stand-ins, not yet run with Jev (bench_engines, live) | 30 Sept |
| 46 | Hard-coded judgement still left: the checklist split by commas, "a valid email" examples, the planner's plan checks by words, its search-URL fast path, the one-page reader's words, fixed extra keys | 30 Sept |
| 45 | A page that takes keystrokes with no text box (monkeytype's typing test): nothing is offered to type into, and nothing reads what to type | 28 Sept |
| 44 | Jev clicks "View" before the "sort" the goal asks for first, and the checklist ticks the sort anyway (bench sort-table-action) | 26 Sept |
| 43 | DONE accepted while the page's status line still says "Waiting" (a click that changed something taken for the one that finished the goal) | 26 Sept |
| 42 | A window with over 255 controls (Character Map) is refused by Jev ("too many choices"); DeepSeek stands in | 26 Sept |
| 41 | Excel: a cell is named by its address, and a selection does not show | 26 Sept |

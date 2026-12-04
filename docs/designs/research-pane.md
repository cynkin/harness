# The research pane (3 Dec 2026)

The owner asked for "a dedicated browser pane like in Claude Code where the model can search and
exercise its crawling capabilities - it must look as if the harness was designed for search,
crawling, scraping", and then: "the user can interact with that browser pane too". Today a run's
searches, page reads and scraping are lines of tool text, and the browser pane of
`browser-pane.md` is a floating picture of the hidden tab. This design makes one docked
**Research** pane beside the conversation: the live browser with tabs and an address bar, and
Search, Crawl, Data and Sources views built from what the run (and the person) actually did. It
also gives the model the two web abilities it lacks: a polite multi-page crawl and structured
extraction.

## The rule that shapes everything

**The pane shows the session's record; it never invents one.** Every view is derived from the
session's `tool` events (what the run did, with structured `data`) plus the session's own
`research.jsonl` (what the person did in the pane). So a finished run, a reloaded app and a run
going now look the same, the views are testable as a pure function, and nothing the person does
reaches the model except through one written, checked note (section 6).

## Where things stand

- Web tools: `cuse/tools/web.py` (`web_search` gives titles, URLs and snippets as text and only
  `data={"urls"}`; `web_fetch` reads one page, `data={"url", "chars"}`; `download`). The reader is
  `agent/webtools.py` (`search` on DuckDuckGo's plain page, `read`, `rendered` through
  `agent/web/hidden.py`). There is **no multi-page crawl and no structured extraction**: a model
  that wants 30 pages calls `web_fetch` 30 times and copies tables out of flattened text.
- Every tool call is logged as `{"type": "tool", name, args, content, ok, seconds, data}`
  (`loop.Run.record`) and published on the hub as `{"type": "event"}` (`runs._launch`).
- Toolset `web` is in `loop.OUTSIDE_SETS` (results are wrapped with `prompts.wrap`) and in
  `gate.REACHES_SETS`; a tool with `facts={"url"}` is judged like `web_fetch`.
- The browser pane (`cuse/app/pane.py`, `views/pane.js`): a JPEG screencast of the run's hidden
  or isolated tab (`state["pane_box"]["page"]`), take over and hand back, forwarded input.
  It knows no URL or tabs, and nothing of a take-over reaches the model.
- The task view's docked panes (`views/task.js` `PANES`, `ui/panes.js`).
- Limits: `cuse/limits.py` (`web.*`, `pane.*`).

## 1. Two new tools: `web_crawl` and `web_extract`

New module `cuse/tools/crawl.py` (toolset `web`, effect `read`, `facts={"url"}`), engine in
`agent/web/scrape.py` (standard library only: `html.parser`, `urllib.robotparser`, `requests`).

**web_crawl(url, max_pages?, depth?, same_site? = true, follow?)** reads pages breadth first from
`url`:
- Polite by construction: `robots.txt` of each host is fetched once and obeyed for every page,
  the start page included (a 401/403 robots file disallows all, other 4xx allow all, as
  `urllib.robotparser`); one request at a time with `web.crawl_delay` seconds between requests,
  raised to the site's `Crawl-delay` (capped at 10 s); `web.crawl_pages` pages at most (the
  model may ask for fewer, never more than the ceiling); `web.crawl_depth` link levels;
  `web.crawl_seconds` in all. Same site by default (the host, `www.` ignored); `follow` is a
  substring or regular expression a link must match to be queued.
- Only HTML and text pages are read; files are listed, not fetched whole (`stream=True`, closed
  at the headers). No page is rendered in a browser (no JavaScript): such pages are reported as
  "no readable text".
- The model gets a numbered list (status, depth, title, URL, characters, a short excerpt of
  `web.crawl_excerpt` characters) and the path of one file in the session's `out/` with every
  page's full text, for `read_file`/`search_text`. All of it is wrapped as data by the loop.
- `data`: `{crawl: {id, start, scope, max_pages, depth, delay, pages: [{url, depth, from, status,
  code, title, chars, ms}], robots: [{url, allowed}], queued: [...], stopped, seconds, saved}}`.
- Live: after each page the tool calls `ctx.state["on_research"]` (when present) with
  `{kind: "crawl", ...progress}`; the app publishes it on the hub as `{"type": "research"}`
  (display only, never in `events.jsonl`). The person can pause or stop it from the pane
  (`ctx.state["research_box"]["crawls"][id]`, a pause and a stop event checked between pages);
  a stopped crawl returns what it read and says the person stopped it.

**web_extract(url | urls, selector?, fields?, table?, what? = "auto", name?)** turns pages into
rows:
- `selector` + `fields`: one record per element matching a CSS selector (tag, `.class`, `#id`,
  `[attr]`, `[attr=v]`, `^= $= *=`, descendant and `>` child, `,` groups); each field is a
  sub-selector, `sel@attr` for an attribute (`a@href`, resolved against the page), `@attr` for
  the element's own, `""` for its text.
- Without a selector, `what`: `tables` (header from `thead`/`th`, `colspan` expanded; the largest
  table unless `table` picks one; the others are listed by header), `jsonld` (schema.org
  JSON-LD items, `@graph` flattened, nested values joined), `meta` (title, description, Open
  Graph), `links`. `auto` = selector if given, else the largest table, else JSON-LD, else links.
- Up to `web.extract_pages` URLs per call (the same fields from many crawled pages). Every row
  carries `_source`, the URL it came from (provenance). Cell text goes through
  `browser_render.clean` and is capped at 500 characters.
- The model sees the columns, the row count and the first `web.extract_shown` rows; the whole
  dataset is written as JSON and CSV in the session's `out/` (paths in the result).
- `data`: `{dataset: {id, name, columns, rows (first web.extract_rows), count, sources, json, csv,
  url}}`.

**Fails safe:** a network error on one page is a row with its error, never the end of a crawl;
robots unreachable (network error) counts as allowed only for that host's pages the model named
itself (the start URL) and as disallowed for links found on pages; a crawl past its time stops
and returns what it has.

## 2. Richer `data` on the existing web tools

`web_search` adds `data.results = [{title, url, snippet}]` and `data.query`; `web_fetch` adds
`title` and `links` (count). The text the model reads is unchanged. (`final`, the address after
redirects, was planned and not built: the reader does not report it.)

## 3. The digest (server)

`cuse/app/research.py`: `digest(events, person_rows) -> dict`, pure:
- `searches`: `{seq, t, by, query, ok, results: [{n, title, url, host, snippet, opened}]}`;
  a result is `opened` once any later read (`web_fetch`, a crawled page, `web_extract`,
  `browser_open`, the person's navigation) has the same URL (fragment and trailing `/` ignored).
- `pages`: every page read: `{seq, t, by, url, host, title, tool, ok, chars, seconds, error}`.
- `crawls`, `datasets`: from the tools' `data` (a running crawl's newest progress is merged by
  the route from the live box).
- `visits`: browser tool and pane navigation (URL, title, by).
- `sources`: each distinct URL read, numbered in first-use order, with host, title, how it was
  used, and `cited` when the final answer (`end.answer`) contains the URL.
- `counts` for the tab badges.

Routes (token-checked, under `/api/sessions/<sid>/`):
- `GET research` the digest; `GET research/export?dataset=<id>&format=csv|json` →
  `{filename, kind, content}` (as `export`), from the saved file when it is inside the session
  folder, else the rows in the event.
- `POST research/search {query}`, `POST research/crawl {url, max_pages, depth, same_site,
  follow}`, `POST research/crawl/<id>/{pause,resume,stop}`, `POST pane/open {url}`,
  `POST pane/close` (section 5). `GET research` also carries `offer` (the "Continue from" chip)
  and `person` (whether the person may search and crawl now).

## 4. The pane in the app

`views/research.js`, a docked pane `research` in `task.js` `PANES` (icon `research`, Alt+9,
opened from the strip; not added to the default layout, so a stored layout is unchanged). Its
head is a segmented row: **Browser, Search, Crawl, Data, Sources**, each with a count. It reads
`GET research` when opened and again (debounced 300 ms) on each `tool` event of a web or browser
tool and each `research` hub message.

- **Browser**: tab strip (title, the run's tab marked), back, forward, reload, an address bar
  with the live URL, Take over / Hand back, and the live frames (`pane.js`'s stream and input,
  shared as functions). With no hidden browser: the browser visits as a list, and an **Open a
  browser here** button when no run is going (section 5). Typing words, not an address, runs a
  search and switches to Search.
- **Search**: each query (newest first) with who ran it, its results as rows: rank, title, host
  and path, two lines of snippet, and Read / Cited marks; per result Open (in the pane's
  browser), Crawl from here, Copy address; per query Search again.
- **Crawl**: per crawl a header (start, scope, depth, page cap, delay, robots count), a progress
  bar (pages / cap) with Pause, Resume, Stop while it runs, and a page table: #, status, depth,
  title and URL, characters, ms; robots refusals in their own rows. A form starts a crawl.
- **Data**: each dataset as a table with a sticky header, row numbers and a Source column
  (host/path, full URL on hover), with CSV and JSON export.
- **Sources**: numbered, grouped by host, how each was used, Cited marks, and Copy as a list.

Visual language (`app-visual.md`): ink on sheet; teal only for live work and links; amber only
for what waits on the person (a take-over, a robots refusal is ink-3, not amber); numbers in
Bahnschrift tabular; URLs in Cascadia Mono; no shadows on cards; both themes; 375 px works (the
dock is then a sheet, as the other panes).

## 5. The person uses the pane

The pane is the person's browser too, not only a window on the run.

- **While a run is going** the existing rule holds: input reaches the browser only after Take
  over (the run pauses between steps). Then the person can click, scroll, type, use the address
  bar, back, forward, reload, open a tab, switch tabs and close a tab (never the last), run
  searches and crawls. The pane follows the tab the person shows (`box["view"]`); on Hand back
  the run's own tab moves there at its next browser call (`box["switch_to"]`, applied by
  `cuse/tools/browser.py` `_page` on the run's own thread, never from the request thread).
- **With no run going** the person can open a browser in the pane: `POST pane/open {url}` starts
  the isolated browser through `agent.web.hidden.isolated` (a profile seeded by
  `seed_profile`, refused with nothing started when none can be seeded; one isolated browser at
  a time on the PC, a `Busy` is shown as such). Input needs no take-over then. It is closed by
  `pane/close`, by `pane.idle_seconds` with no window watching and no input, when a run starts
  in that session, and when the app shuts down. Its profile is deleted on close.
- The person's searches and crawls run the same engine as the tools (robots, delay and caps the
  same), are recorded in `<session>/research.jsonl` with `by: "person"`, and show in the views
  marked "You". They are allowed while no run is going or while taken over; otherwise refused
  (409, "Take over first").
- The person's keystrokes, typed text and field values are never stored, published, logged or
  passed on; `research.jsonl` holds only navigations (URL and title), searches, crawls.

## 6. Telling the model

- **On Hand back** (`Panes.give`), when the person did anything during the take-over, one note
  goes in the run's inbox as `{"pane": text}`; `loop.read_inbox` appends it as a `reminder`
  event with `kinds: ["pane"]`, not a user event (so the gate never takes its addresses as the
  person's words):
  "[harness] While the run was paused, the person used the browser pane." then: the tab shown
  now (URL, title), tabs opened and closed, searches run (query, result count), crawls started.
  Page titles are wrapped as data. URLs lose their fragment and the values of query parameters
  whose names look secret (pass, pwd, token, key, secret, auth, code, otp, session, sig).
- **For a later run**: when the person used the pane's own browser or ran searches since the
  session's last run, the composer offers a "Continue from <host>" chip (on by default, the person
  can untick it). With it, `follow_up {pane: true}` closes the pane's browser first (one browser
  at a time) and puts the same note in the new run's inbox, ending "Continue from there if it
  helps; you are not bound to it." The run reopens the page itself if it wants it.

## Safety

- No gate change. The new tools are toolset `web`, effect `read`, `facts={"url"}`: the gate
  treats them as `web_fetch` (credentials in the URL, private-text taint on any request); the
  loop wraps their text as data (`OUTSIDE_SETS`).
- The person's own actions in the pane are not the agent's and do not pass the gate, exactly as
  the existing take-over input; they need the app token, and the phone router classes every new
  route `LAPTOP_ONLY` (the phone cannot reach them).
- One isolated browser at a time; only `hidden.isolated` starts it (seeded or refused); stopped
  by process id through the existing `hidden.browser` exit; never a by-name kill.
- Crawls obey robots, delay, caps and time; no login walls, no CAPTCHA solving here.
- Page text never reaches a tool argument unmarked; extracted rows carry their source.
- No rule, selector or branch names a site (`no-hardcoding.md`); selectors are the model's.

## Not doing

- Rendering pages in a browser during a crawl, or crawling with the person's sign-ins.
- Handing the pane's live browser (cookies, sign-ins) to a later run: it gets the URL only.
- Person-run extraction from the pane (the Data view exports what runs extracted).
- Showing the everyday or the person's own browser in the pane (unchanged from browser-pane.md).
- Phone access to the research routes.
- XPath, `:nth-child` and other pseudo-classes in `web_extract` selectors.

## Build order

1. Engine and tools: `agent/web/scrape.py`, `cuse/tools/crawl.py`, `web.py` data, limits,
   registry, `summary.py` (Opus; tests `tests/harness/test_crawl_tools.py`).
2. Digest, routes, workbench: `cuse/app/research.py`, `server.py` block, `runs.py`
   (`on_research`, `research_box`), `loop.read_inbox` pane note (tests `test_research_pane.py`).
3. Pane: `pane.py` tabs, view, commands, standalone browser, give note; `browser.py` `_page`
   switch (tests in `test_research_pane.py`, fake wire, no browser).
4. UI: `views/research.js`, `pane.js` shared stream and input, `task.js`, `icons.js`, `app.js`
   (`research` message), `app.css`, `summary.js`; mock data in `dev/mock_server.py`.

## Done when

- `web_crawl` against a local `http.server`: obeys a `Disallow`, stays on the site, stops at the
  page cap and the depth, waits the delay between requests (measured), reports a 404 row, saves
  the full text, and a stop from the box ends it early with the pages so far.
- `web_extract` against local pages: a table with `thead` and `colspan`, JSON-LD with `@graph`,
  a selector with fields and `a@href` resolved, and several URLs: every row has `_source`.
- The digest of a scripted session gives searches with `opened` marks, pages, crawls, datasets
  and numbered sources with `cited`; the export gives CSV and JSON.
- Pane routes with a fake wire: tabs and the URL come from target events; navigate, back,
  forward, reload, new tab, switch and close tab are refused before take-over during a run and
  sent after; closing the last tab is refused; Hand back puts one note in the inbox with the URL
  and title (title wrapped) and never a typed key; a secret query value is masked.
- With no run going, `pane/open` starts the browser through an injected starter (no real
  browser in tests), input needs no take-over, and `follow_up {pane: true}` closes it and puts
  the continue note in the new run's inbox. A person search during a run without take-over is
  refused.
- `tests/harness/test_crawl_tools.py`, `test_research_pane.py` pass; `test_browser_pane.py`,
  `test_web_tools.py` and the browser tests still pass.
- The mock UI shows all five views with realistic data, light and dark, 1280 px and 375 px;
  screenshots in `docs/screens/research-pane/`.
- `docs/status/harness.md` says what was run live and what was not.

## As built (3 Dec 2026)

Built as designed, with these differences and details:
- `web_fetch` gained `title` and `links`, not `final` (section 2).
- The pane note is a `reminder` event with `kinds: ["pane"]` (section 6), seen by the next model
  call as a harness line, never as the person's words.
- **Phone router** (`cuse/app/phone_router.py`, a tier-1 file): the seven new routes
  (`pane/open`, `pane/close`, `research`, `research/export`, `research/search`, `research/crawl`,
  `research/crawl/<id>/<act>`) are classed `LAPTOP_ONLY`, because
  `test_every_route_is_classified` requires every route to have a class. This only refuses; it
  opens nothing to the phone.
- **Existing tests changed**: two exact `info == {...}` assertions in
  `tests/harness/test_browser_pane.py` became subset checks on `enabled`, `available` and
  `taken`, because `GET pane` now also gives `running`, `mode`, `input`, `url`, `title`, `tabs`.
  The floating browser pane (`views/pane.js`) is unchanged; it now exports `openFrames`,
  `paintTo` and `bindInput` for the docked pane to share. *(4 Dec, app v4 6a: the floating pane
  became the Screen module; Research's Browser view now watches the same shared stream,
  `watchFrames`, and Research moved from Ctrl+5 to Ctrl+6.)* `tests/harness/test_tool_loading.py`
  expects the new tool-set line "web — search, fetch, crawl and scrape."
- `agent/web/scrape.py`: a table whose every row is a `<th>` label followed by `<td>` values
  (a product information table) gets the columns `field, value`.
- `cuse/app/research.py`: a source is `cited` only when the answer names its own address, not as
  the tail of a longer host or the head of a deeper path (`_cites`).
- UI: the search field and the crawl form are built once and stay in the page across the redraws
  a live crawl causes (one per page), so typing is never lost; a redraw keeps the scroll. The
  pane is a size container: under 440 px the pages table drops its Depth and Size columns.
- Mock: `cuse/app/ui/dev/mock_research.py` (hooked into `mock_server.py`) gives a finished
  research run (searches, a 26-page crawl with a 404 and a robots refusal, two datasets, browser
  visits, cited sources), a running one whose crawl advances live and whose browser streams
  Pillow-drawn pictures, and every pane and research route. Screenshots of every view in light
  and dark, 1440 px and 375 px: `docs/screens/research-pane/`.
- Not run live: no real browser was started for this work, and the model has not yet called
  `web_crawl` or `web_extract` on the open web. `test_browser_tools.py`, `test_browser_pointer.py`
  and `test_browser_everyday.py` start a real Chrome and were not run.

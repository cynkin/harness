# Browser devtools for the model (7 Dec 2026)

From `internal notes` §5, gap 5 (opencode `packages/plugin-browser`: console, network,
traces, heap, Lighthouse through Code Mode). Read as a reference only.

## Why

cuse's browser tools act and read what a person sees. They cannot say why a page broke (a
script error, a failed request), nor read the data a page fetched (an XHR's JSON is often the
answer, cleaner than the rendered text). Both are on the CDP connection cuse already holds.

## What the model gets

One tool, `browser_devtools` (toolset `browser`, effect `read`, so outside data as every
browser read is), with `action`:

- `console`: the page's console messages and uncaught errors since capture began: level, text
  (each cut to 500 characters), source and line. `filter` keeps those containing a word.
- `network`: the requests since capture began: a short id, method, URL (cut to 200), status,
  type, size, and the failure reason if it failed. `filter` as above. No headers: request
  headers carry the person's cookies and tokens, so none is ever shown.
- `response`: the body of one request by its id from `network` (text only, cut to
  `[limits] devtools.body_chars`, 20,000; binary bodies are named, not shown).
- `performance`: the page's load timings (navigation timing: DNS, connect, first byte, DOM
  ready, load), Chrome's own metrics (`Performance.getMetrics`: nodes, listeners, JS heap,
  layout and script time), and the ten largest resources.

**Capture** starts on the first `console`, `network` or `response` call for a tab
(`Runtime.enable`, `Log.enable`, `Network.enable`), which then says so and that only what
happens from now on is seen ("act or reload, then call again"). It stays on for that tab until
the run ends.

## How

- `agent/web/cdp.py`: the one reader of the websocket keeps a bounded list (400 per tab) of the
  recorded events it reads while waiting for an answer (`Runtime.consoleAPICalled`,
  `Runtime.exceptionThrown`, `Log.entryAdded`, `Network.requestWillBeSent`,
  `Network.responseReceived`, `Network.loadingFinished`, `Network.loadingFailed`), by session.
  Every other event is still dropped. Events that arrived while no call waited are read by the
  next call, so the tool makes one cheap call first.
- `cuse/tools/browser_devtools.py`: the tool, reading that list for the page's session.

## Safety

- No request or response headers, ever (cookies, authorization). No `Network.getCookies`,
  no storage reads. Bodies only one at a time, by id, cut, and labelled outside like any page
  text, so the provenance rules (`provenance.py`) apply to anything taken from them.
- Read-only: nothing is evaluated in the page except fixed expressions (the timings).

## Done when

- Tests (`tests/harness/test_browser_devtools.py`) against a real headless Chrome with a local
  page that logs, throws, and fetches a local JSON file and a missing one: `console` shows the
  log and the error, `network` shows both requests with 200 and 404 and no headers, `response`
  returns the JSON, `performance` gives timings. Event buffering in `cdp.py` tested with a fake
  socket.
- The browser bench set still passes (`--set web`).
- Live: one real run whose answer is only in a fetched JSON, read through `response`.

## As built (7 Dec)

- As designed. The live run (a page whose answer, a quote id and currency, came only from a
  fetched JSON) answered through `network` then `response`.
- That run showed one false stall: `network` called twice on the same page (once to start
  capture, once to read) was taken for "the same arguments twice on an unchanged surface".
  Fix: `console` and `network` set `data["new"]` when their list differs from the last one for
  the same arguments in this tab, and `loop.watch()` does not count such a repeat as a stall. A
  repeat that finds nothing new still does. Tested in `test_console_network_response`.

## Performance trace (24 Dec, open issue 66)

`trace`: the first call starts a trace of the open tab, the run acts or reloads, and the next call
ends it and sums it up: main-thread time by kind (script, style and layout, paint, parsing, garbage
collection, other), the long tasks (over 50 ms) with the script that took most, layout shifts without
input as the web's score, and the largest contentful paint when the page loaded meanwhile.

- **Limits** (`cuse/tools/browser_trace.py`): a thread ends it after 30 s when no second call comes;
  the browser stops recording at a 64 MB buffer; at most 40 MB are read. A trace that was cut or
  whose buffer filled says so and is still summed up.
- **The raw trace** goes to `<workdir>/.cuse/traces/trace-<ms>.json`, for Chrome's Performance panel.
  Taken out of it always, and out of the summary: the query, the fragment and the user and password
  of every URL, also inside a longer text; what a `data:` or `javascript:` URL holds and all text after
  it; and the `detail`
  a page gave its marks and measures. Headers, cookies and posted data too, unless `[limits]
  devtools.headers` is on. **Left in**, so a secret that a page puts there stays in the file: the path
  of a URL with its `;` parameters, the names of marks and measures, function names, and the text of
  `console.timeStamp`. No pictures, network log or script sources are recorded.
- A `.gitignore` in `.cuse/traces/` keeps the traces out of the project's git.
- **Stop** ends the wait for a trace at once; its own thread closes the connection.
- **Its own connection** to the same browser, as the browser pane's: so it works whether cuse or
  control drives the page, and the timer never touches the run's connection.
- **Never in the person's own browser** (`everyday`, or through cuse's extension): it could hold their other tabs, and a second
  connection would ask them again.
- Tests: `tests/harness/test_browser_trace.py`, with a stand-in connection and made-up events in
  Chrome's shape. Not yet run against a real browser: the event names, the buffer setting and that a
  tab's session records only its own processes are to be checked there.
- Not built: a Lighthouse audit. It is a Node package that would have to be installed on demand.

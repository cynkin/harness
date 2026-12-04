# The browser pane (25 Nov 2026)

`claude-code-adoption.md`, section 9: the isolated, seeded browser shown inside the app window,
so the person can watch work done in a browser that has no window of its own, and take over.
It builds on `live-view.md` (display only, safe against what a page controls) and on
`agent/web/hidden.py` (the seeded throwaway profile, one isolated browser at a time).

## What it is

- A **Browser** pane in the task view that shows the run's tab live, as pictures, when the run
  works in the **hidden** browser (`[browser] use = "headless"`) or the **isolated** one
  (`browser_open` with `isolated: true`). Nothing else is ever shown in it: the person's
  everyday Chrome (`use = "everyday"`) and the separate visible browser (`use = "own"`) have
  windows of their own and stay out of the pane. The everyday browser stays the default.
- **Take over**: the run pauses (the same pause as the Pause button, between steps) and the
  person's clicks, wheel and key presses in the pane go to that tab. **Hand back** resumes.
- On by default whenever a run uses the hidden or isolated browser. A Settings switch
  (`[browser] pane = false`) turns it off: no screencast is started and every pane route
  answers that the pane is off.

## Flow

1. **Registration.** `loop.run` copies its `state`, so the app hands in a box (a dict) the way it
   does for the task board: `state["pane_box"] = live.pane`. `cuse/tools/browser.py` puts the run's
   `Page` there when it opens a hidden (`use = "headless"`) or isolated tab, and takes it out in
   `close()`. A visible or everyday page is never put there.
2. **Its own connection.** The run's `CDP` object is synchronous and reads its replies inline,
   so the pane never shares it. `cuse/app/pane.py` opens a second websocket to the same browser
   (the browser-level URL, which `agent/web/cdp.CDP` now keeps as `url`), attaches to the run's
   target (`Target.attachToTarget`, `flatten`), and calls `Page.startScreencast`
   (`format = "jpeg"`, `quality = 60`, `maxWidth = maxHeight = 1280`). A reader thread acks each
   `Page.screencastFrame` and keeps the newest one, at most 8 a second (frames in between are
   acked and dropped). When the run switches tabs (`page.target` changes) the pane detaches and
   attaches to the new one; when the page leaves the box the screencast ends.
   One screencast per session, shared by every window that watches; stopped when the last one
   leaves.
3. **Relay.** `GET /api/sessions/<sid>/pane/frames` is a server-sent event stream of
   `{"seq", "w", "h", "jpeg": <base64>}`, newest frame only (a slow window skips frames, never
   queues them). It needs the app token **in the header** (`X-Cuse-Token`; the UI reads it with
   `fetch` and a stream reader, so the token is never in a URL). It ends with `{"end": true}`
   when the page goes, the run ends or the pane is off. `GET /api/sessions/<sid>/pane` answers
   `{enabled, available, taken}` for the toggle.
4. **Take over.** `POST /api/sessions/<sid>/pane/take`: refused (409) unless the run is going and
   its page is registered; pauses the run through `Runs.pause` (the event log gets the usual
   `pause {on: true}`) unless the person had paused it already. `POST .../pane/give`: ends the
   take-over and resumes the run only if the take-over paused it.
5. **Input.** `POST /api/sessions/<sid>/pane/input` with one event, refused (409) unless taken:
   - `{"kind": "click" | "dblclick", "x", "y", "button"}`: x and y are fractions (0..1) of the
     picture; the server turns them into page pixels from the frame's own metadata
     (`deviceWidth`, `deviceHeight`, `offsetTop`) and sends `Input.dispatchMouseEvent`
     `mouseMoved`, `mousePressed`, `mouseReleased`.
   - `{"kind": "wheel", "x", "y", "dx", "dy"}`: `mouseWheel`, deltas capped at 2000.
   - `{"kind": "key", "key", "code", "modifiers"}`: `Input.dispatchKeyEvent` `keyDown` (with
     `text` for one printable character) then `keyUp`; named keys (Enter, Tab, Backspace,
     arrows, Escape, Delete, Home, End, PageUp, PageDown) carry their Windows key codes.
   Anything else is a 400. Input goes only to the pane's own connection, fire-and-forget.

## Rules

- **The run never receives the person's input.** Nothing of an input event is written to the
  session's events, published on the hub, logged by the server (the request log prints only the
  path), or put in the run's state. The run sees the page as it is when it next reads it, the same
  as after any handover; password fields stay masked by `observe.js` as always.
- **Token.** Every pane route is under `/api/` and needs the token; the frame stream takes it
  from the header only (`?token=` stays the event stream's alone).
- **One browser.** The pane starts no browser. It attaches to the one the run started (seeded,
  one at a time, `hidden.isolated`), and closing the pane closes only its own websocket; the
  browser's processes are stopped by the run's `close()` as before.
- **Display only while watching.** Without a take-over the pane only reads pictures; the
  screencast does not change what the agent sees (it reads the DOM, and screenshots for the
  model are taken by its own connection).
- **Settings switch.** `[browser] pane` (default on); off: `GET .../pane` says
  `enabled: false`, the frame stream ends at once, take and input are refused.

## UI

- `cuse/app/ui/views/pane.js`: a docked panel at the right of the task view, opened by a
  **Browser** button in the strip (added by `app.js`). The button shows only while the shown run
  is live and `available` is true (polled once a second while a run is live). The panel draws
  each frame on a canvas (`createImageBitmap`, no HTML from the page), with **Take over** /
  **Hand back** and a line saying who has the browser. While taken, the canvas takes focus;
  clicks, double clicks, wheel and keys are sent as above (keys are not sent while the person
  types in another field). The pane closes itself when the run ends.
- `cuse/app/ui/views/settings.js`: a switch "Show the hidden browser in the app" in Workspace.
- *Since app v4 (4 Dec): the floating panel and its Browser button are gone. The picture shows in
  the Screen module (`views/screen.js`, `app-v4.md` 6a) and in Research's Browser view, both fed by
  one frame stream per window (`views/pane.js` `watchFrames`). Server side unchanged.*

## Done when

- A run in the hidden or isolated browser shows its tab in the Browser pane, about 5 to 8
  pictures a second, at most 1280 px wide; the everyday and own browsers never appear there.
- The frame stream refuses a request without the token (401) and with the token only in the
  query (401).
- Take over pauses the run; input before it is refused, input during it reaches the tab as CDP
  `Input.*` events; Hand back resumes the run (and does not resume one the person had paused).
- No typed character of the person's appears in the session's `events.jsonl` or on the hub.
- `[browser] pane = false` turns the pane off: no screencast, stream ends, take refused.
- Tests: `tests/harness/test_browser_pane.py` with a fake CDP connection (no browser).
- `docs/status/` says what was run live and what was not.

## As built (25 Nov)

- `cuse/app/pane.py` (new): `enabled(cfg)`, `Wire` (the pane's websocket), `Cast` (one
  screencast: attach, follow the target, ack, newest frame, input), `Panes` (per session:
  info, frames, take, give, input). `agent/web/cdp.py`: `CDP.url`. `cuse/app/runs.py`:
  `Live.pane` box passed as `state["pane_box"]`. `cuse/tools/browser.py`: `_register_pane`
  for headless and isolated tabs, dropped in `close()`. `cuse/app/server.py`: the pane routes
  in their own block at the end, and one line in `_handle` for the frame stream.
  `cuse/app/ui/views/pane.js` (new), one mount line in `app.js`, the switch in `settings.js`.
- Not run live in this job (see `docs/status/harness.md`).

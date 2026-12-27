# Everyday Chrome: the person's running browser, three ways (22 Nov)

`[browser] use = "everyday"` works in the person's own, running Chrome, with their sign-ins.
cuse never starts it and never makes a profile (so `agent.web.hidden.seed_profile` is not needed
here; the sign-in counter is still checked around live runs).

Beside it since 24 Nov (`computer-use-next.md` section 6), `browser_open(isolated=true)` opens a
headless throwaway browser in a profile seeded by `agent.web.hidden.seed_profile`
(`agent.web.hidden.isolated`). Its rules:
- it is never started when no older profile can seed it;
- one at a time on the PC, with a lock file;
- its profile is deleted when the run ends.

The person's everyday Chrome stays the default.

## The order (`cuse/tools/browser.py`, `_everyday_page`)

1. **CDP**, when the person ticked "Allow remote debugging" at chrome://inspect/#remote-debugging
   (their consent; lasts until Chrome restarts). `agent/web/everyday.py`: the port from
   DevToolsActivePort, used only if Chrome itself listens on it (a stale file from a closed
   Chrome is ignored); Chrome's "Allow remote debugging?" is answered as before.
2. **cuse's extension** (`agent/web/bridge.py`, `tab.py`), when it is connected: a new tab opened
   by the extension, wrapped as `ExtensionPage` so the browser tools work. What it cannot do is
   said plainly: no JavaScript dialogs, no arbitrary script (`evaluate` gives None and the callers
   fall back), fills one by one.
   Since 25 Dec, with neither there, the person is asked once whether cuse may tick that box for them
   (`browser-setup.md` 5). Edge is used the same way when it is the browser cuse picks.
3. **UI Automation and sight**: neither is there; `browser_open` refuses with what to tick or
   load, and names `app_*` / `screen_*`, which work the Chrome window as any app.

`ctx.state["browser_route"]` says which was used ("cdp", "extension", "uia").
Only tabs the run opened are closed (as before, `shared=True`).

## Done when

- A test of the order with each rung missing: `tests/harness/test_vision_click.py`. Done.
- Live, Chrome closed with a stale DevToolsActivePort: endpoint None, no extension, refusal in
  1.5 s, route "uia". Done 22 Nov; BadPasswordAttempts 0 before and after.
- Live with the owner's Chrome open and the box ticked (23 Nov): attached over CDP to the running
  Chrome (port 9222, no Chrome started), `--browser everyday "Open example.com in my browser and
  tell me its main heading"`: done in 18 s, $0.003, one new tab, closed at the end. Failed sign-ins:
  0 before and after. Fault found and fixed: Chrome shows one "Allow remote debugging?" at a time, and
  a question left by an earlier connection came first; the watcher answered that one and stopped, so
  cuse's own connection timed out. It now answers each question until its own connection is through
  (test in `test_vision_click.py`). Two connections in a row then attached.
- Not yet live: the extension rung (the extension is not loaded in that Chrome).

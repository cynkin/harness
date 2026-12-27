# A browser set up after one yes (25 Dec 2026)

A person who installs the app may have Chrome, only Edge, or neither. Until now the browser tools were
silently missing without Chrome, and a hidden Edge could start with an unseeded profile. The owner asked
that cuse configures the browser on the person's PC itself, after they approve, and said yes to this
shape on 25 Dec.

As built, 25 Dec: all of it. Not tried: a Windows without Chrome, an unseeded first start, the box in the
person's real browser.

## The rule that shapes everything

One yes from the person sets up a browser of cuse's **own**: a lasting profile, kept between runs, apart
from theirs. After it nothing else has to be done by hand. The person's own open browser, with their tabs
and sign-ins, is a separate choice in Settings and never the default.

## Where things stand

- `agent/browser.py`: `find()` and `start()` know Chrome and Edge, each with a port and a lasting profile
  (`config.CHROME_PROFILE`, `config.EDGE_PROFILE`). A new profile is seeded, but started unseeded too.
- `cuse/tools/browser.py`: `available()` and every start ask for Chrome only.
- `agent/web/hidden.py`: `isolated()` refuses without a seed; `browser()` (`use = "headless"`, and
  `web_fetch`'s second reading, `agent/webtools.py` `rendered`) does not.
- `agent/web/everyday.py`: the person's own browser, Chrome or Edge, once they ticked "Allow remote debugging".

## 1. Which browser

- `agent.browser.pick(wanted=None)`: `wanted` (`[browser] program`, `"chrome"` or `"edge"`) when it is
  installed, else Chrome, else Edge, else None. `find()` looks in the known places, then where Windows says
  the program is (`surface.browser_exe`).
- Everything that starts a browser asks `pick`: the visible one, the hidden one, the isolated one, the
  research pane, the everyday one. With neither installed the browser tools are absent, as before.

## 2. The one question

- Asked by `_open_link` when the visible browser (`use = "own"`, the default) is opened and its profile was
  never set up (`browser.is_set_up`: its `Local State` exists).
- "Use Microsoft Edge for web tasks? cuse opens its own separate Edge window. Your tabs, passwords and
  sign-ins stay out of it." with **Set it up** and **Not now**.
- **Set it up**: the profile is made, seeded and started. The profile being there is the memory of the yes:
  no second question, no setting to go stale.
- **Not now**, or no answer: nothing is started, the model is told so and not to try again; the question is
  not repeated in that run. The next run may ask again.
- Nobody to ask (a scheduled run, a sub-agent, the MCP server): it starts only when the profile can be
  seeded, as today; else it is refused with what to do.

## 3. No unseeded start without a yes

- `hidden.browser()` refuses on Windows when no older profile can seed the new one, whoever asks. The
  refusal is `hidden.NoProfile`, and `web_fetch` tries again later instead of giving that browser up for good.
- cuse's own profiles in `config.RUNS_DIR` are donors: in the installed app they are not under the program.
- The first start after a yes may count as one failed Windows sign-in when nothing can seed it. One, not ten.
- Off Windows there is no such sign-in: hidden and isolated browsers start without a seed.

## 4. Settings

- "Browser program": Automatic (Chrome, else Edge), Chrome, Edge → `[browser] program`.
- "Your current browser" stays the separate opt-in, and the card says what it opens up: every account signed
  in there.

## 5. The person's own browser, let in after a yes

- With `use = "everyday"`, when the browser lets cuse in neither way (no debugging port, no extension), a
  second question comes before anything is touched: "Let cuse work in your own Google Chrome? It can then use
  every account you are signed in to there. ..." with **Let cuse in** and **Not now**, once in a run.
- After the yes `everyday.tick` opens a new tab, puts `<browser>://inspect/#remote-debugging` in its address
  bar and ticks "Allow remote debugging for this browser instance" through UI Automation. The browser takes
  that address from no command line. One key press, Enter, and only while that window is in front.
- The tick ends when the browser restarts, so the question comes again then. That is the browser's rule.
- If any step fails, or the answer is no: the refusal that says how to do it by hand, as before.
- Never asked for by a sub-agent, a scheduled run or the MCP server. Windows only.

## 6. It stays signed out

A new Edge profile signs itself in with the Windows account and syncs it, hidden too (measured 25 Dec: 1
account, sync set up; Chrome: none). cuse starts Edge with `browser.apart`: no sync, no sign-in by itself
(measured: 0 accounts, no sync). A person who signs in to cuse's own Edge by hand gets no sync there.

## Safety

- The gate is not changed: `browser_open` is judged as before, and the question comes on top of it.
- The question's text is cuse's own; no page and no model writes any part of it.
- Never the person's profile, never a password or cookie copied: the seed is two values about the Windows
  password (`hidden.seed_profile`).

## Not doing

- Firefox, and other Chromium browsers (Brave, Vivaldi): later.
- Changing Windows' default browser, or installing one.

## Build order

One job, sections 1 to 5 in order.

## Done when

1. With Chrome missing and Edge there, the browser tools are offered and Edge is started; with both, Chrome; `program = "edge"` takes Edge.
2. The first visible start asks once, names the browser, and starts nothing before the yes.
3. "Not now" and no answer start nothing, and a second try in the run does not ask again.
4. A profile that exists is started without a question.
5. With nobody to ask, a seedable profile starts and an unseedable one does not.
6. No hidden start on Windows without a seed: headless, isolated, `web_fetch`. A later seed is used.
7. The box in the person's own browser is ticked only after the second yes, asked at most once in a run.
8. Live, seeded: the box is ticked in a throwaway Chrome and Edge, and a tab open there before is still there.
9. Live, seeded: cuse's own Edge starts, opens a local page, and the count of failed Windows sign-ins does not move.

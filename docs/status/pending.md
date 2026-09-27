# Features not built yet

Last updated 28 Sept 2026.

Value: **H** next, **M** when a run shows the need, **L** only if a use comes
up, **—** not for cuse.

## 1. From the reference repos

| Feature | From | Value | Note |
|---|---|---|---|
| A GIF of each run, with its cost and Jev's probabilities and pauses | browser-use `generate_gif`, cua record-and-render, jev-ultrafast inspector | M | the owner asked for it: "later" |
| One HTML page per run: steps, screenshots, choices | agent-desktop `trace export`, cua trajectory viewer | M | |
| Cost per run (Jev, DeepSeek) | browser-use `calculate_cost` | L | part of the GIF |
| Cross-origin frames through the extension | browser-use | M | built over CDP only |
| Clickable `<li>`/`<div>`s with only a click handler offered | browser-use's clickable detection | M | issue 39 |
| Background input for every desktop app | cua-driver | M | issue 36; Win32/WinForms done, XAML and others still front the app |
| Replanning when a plan's step fails (today the run stops and names the step) | LangChain plan-and-execute's replanner | M | `docs/designs/planning.md` |
| Press an off-screen control through UIA | typesafe `press_offscreen` | L | |
| A cursor overlay showing the next move | agent-desktop | L | |
| Offline replay of a Jev step from its saved state | typesafe `replay` | L | |
| Scenario tests on a simulated computer | typesafe `world.py` | L | |
| A code agent for data and file work | Agent-S | — | built 28 Sept as the command-line agent (`docs/designs/cli-agent.md`) |
| An OS-level sandbox for the command-line agent (Windows Sandbox, a container) | Claude Code's sandbox | L | a fence of words and a before-and-after listing today; Windows Sandbox needs Pro |
| Deletes to the Recycle Bin instead of for good | — | M | every delete is asked today |
| Backup lists per capability for search and reading | Agent-Reach | L | |
| Invisible headless reader measured on the bench | moli | L | |
| Best of N runs with a judge | Agent-S bBoN | — | N times the person's screen |
| TOTP codes from a stored secret | browser-use | — | secrets are a line not to cross |
| Expose cuse over MCP | browser-use, cua-driver | — | waits with the plugin connectors |
| Sandboxes, VMs, cloud fleets | cua, UI-TARS | — | cuse is for the person's own PC |

## 2. From Claude's computer use

What Claude's computer-use tool and its desktop harness do that cuse does not.

| Feature | In Claude's computer use | In cuse today | Value |
|---|---|---|---|
| Zoom into a region at full resolution | `zoom` | MAI-UI sees a whole screenshot | M |
| Free mouse paths: press, move, release | `left_mouse_down`, `mouse_move`, `left_mouse_up` | DRAG only from one control onto another | M (sliders, drawing, resizing) |
| Horizontal scrolling, and scrolling by an amount at a point | `scroll` with direction and amount | up and down only, a page or a panel | L |
| Hold a key for a time | `hold_key` | keys are pressed, not held | L |
| Middle click | `middle_click` | none | L |
| Several displays | `switch_display` | the main display only, untested elsewhere | L |
| Access asked per app, with tiers (browsers read-only, terminals click-only) | `request_access` | one list of apps asked before opening; no tiers once open | M |
| Links in mail and messages treated as suspicious; the full address seen before following | harness rules | off-site links refused unless the goal names the site; no special rule for mail | M |
| Trades and money transfers never done | harness rules | card fields refused, words like "pay" need a yes; no rule for trading apps | M |
| The person teaches a task step by step | teach mode | how-to notes written by hand | L |
| A shell and a file editor beside the GUI | bash and text editor tools | the command-line agent (`agent/shell.py`), WRITE_FILE | built (28 Sept); no in-place file editor |

Already in cuse from the same list: screenshot, type, key, left, right,
double and triple click, Ctrl/Shift+click, wait, cursor position read back,
the clipboard, page text treated as data.

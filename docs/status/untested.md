# Built, but not yet run live

Last updated 18 Oct 2026. Unit tests and the headless bench cover all of
these; what is missing is a run on the real screen.

## Never run live


| Feature | Commit | What a live check needs |
|---|---|---|
| The cuse-hands hook in a real Claude Code session | (19 Oct) | `python scripts/claude_cuse.py`, then, ask it to rename a file; the card, then `scripts/hands_undo.py` |
| cuse-hands' yes: the red edges, the card, Windows Hello answered by a person | (18 Oct) | `python scripts/hands_ask.py "Rename-Item a.txt b.txt"` (card), then `"Remove-Item -Recurse build"` (card, then Hello); nothing is run |
| The investigator's `ask_person` answered by a person, and the server added to Claude Desktop | (8 Oct) | `--mcp-config`, add it, reproduce a bug, let Claude ask for a fresh reproduction |
| The investigator's `browser_console` (console errors and failed requests over the browser's own debugging port) | (8 Oct) | tick chrome://inspect/#remote-debugging, reproduce a page error, ask Agent Y a question that needs the console |
| Background input for every desktop app (cuse's Window measured on Calculator, Paint and a WinForms form; not yet a goal run through the engine) | (8 Oct) | a desktop goal while the person works in another window, e.g. "In Calculator, work out 12*30" and a WinForms demo (`scripts/demos.py`), with the person typing elsewhere |
| MAI-UI at 32k context, alone on wdesktop | f197ac7 | a run that needs the vision model (a window UI Automation leaves blank) |
| The bench's 18 new browser tasks (mouse and nuanced pages, the owner's, merged 30 Sept): 55 tasks, 50 of them browser | (this round) | `scripts/bench_engines.py --arm jev`; their goals keep "Submit"/"Confirm", which are the goal's yes for those buttons (`[approval] message = "goal"`), and the bench's goal check now says so |
| Every gesture offered; its target asked in a second request; the goal's six questions to Jev; `dismiss_<n>`; the smaller requests (`docs/designs/no-hardcoding.md`) | (this round) | `scripts/bench_engines.py --arm jev` (43/43 before) with a TypeSafe key, then the Iron Man download goal live; the ledger's Jev tokens per decision before and after (issue 47, 48) |
| The corners round the control cuse acts on | (this round) | checked as drawn (a light and a dark app, 150%) and in unit tests; not yet watched in a live run, on a second monitor, or on a native app's control |
| Take over and Hand back during a real run | (this round) | a run that meets a sign-in: Take over, sign in, Hand back; the panel page was checked in a browser against its real server |
| Steering a live run | (this round) | a plan that saves to one folder, told "use the Downloads folder instead" mid-run |
| Saving an image: right-click, the browser's menu read over UI Automation, Save As | (this round) | "find any image of Iron Man from Avengers and download it": the plan and the gates checked, the menu and dialog handling tested with stand-ins; whether a right-click sent over CDP opens Chrome's or Edge's menu, and whether UI Automation reads its items, is unchecked |
| TYPE_ON_PAGE on monkeytype.com (issue 45) | (this round) | "open monkeytype.com and complete the typing test": passes on the typing fixture (36/36); monkeytype's own timer, its hidden input and whether it accepts CDP key events are unchecked |
| The edges' flowing light, and a second monitor or a changed scaling | (this round) | checked on the one 3200x2000 150% screen (strips edge to edge, 1% CPU); a second monitor, or a scaling changed while the panel is open |
| The lit screen edges during a real run, and the Display settings in the real window | (this round) | checked in code (4 windows shown, click-through, out of captures, hidden at the end) and the look once with capture allowed; not yet watched through a live run |
| The cuse panel during a real run: questions answered there, Stop, the keyboard given back, `avoid` before a real click | (this round) | one `demo.py` run with a risky click and a plan; the window itself was checked (topmost, left out of captures, sized, moved, closed) and the page in a browser with `panel_demo.py --serve` |
| `[approval]` set to allow or block, live | (this round) | a run with `risky_apps = "allow"` opening WhatsApp, and `purchase = "block"` on a shop page |
| Typing a password when the goal says to log in, on a real site | (this round) | a test site's login (e.g. the-internet.herokuapp.com/login) |
| Terminal: a command that needs a yes (rm, sudo, mv) | d80d228 | a goal with such a command, answered at the prompt |
| Terminal: a password prompt handed to the person | d80d228 | an ssh host without a key |
| qwen3:4b first, DeepSeek for the hard cases, in a whole run | (this round) | a run that gets stuck; qwen answered live alone (commands 3.0 s, advice 0.3 s) |
| An app over its debugging port (Obsidian) | 83d385f | Obsidian installed |
| The command-line agent on the person's own folders (not the sandbox), and its yes asked at the terminal | (this round) | `demo.py --shell` with a goal that moves or deletes; the bench runs sandboxed and unattended only |
| `demo.py --sandbox` through the planner (planner -> shell step) | (this round) | one run; the benches stay off (GPU load, the owner 28 Sept) |
| The real-click rung in a desktop app | 94b2e50 | an app that ignores a posted click |

## Live, 1 Oct (`runs/demos/batch-1oct*.log`)

Passed: ironman (right-click, Save image as, `OIP.webp` in Downloads; the menu click took 33 s), upload, hover, drag, tabs; a safe question defaulted after 10 s twice; the UAC prompt handed over and handed back. Bench: 55/55 with Jev, no false claims.
Later the same day, unattended: the JS confirm demo passed (Cancel, 1.8 s); the image save worked twice more; the windows demo now ends as "going round" instead of out of steps, but Notepad and Calculator held the last run's text and sum, so it was no clean test.
Fixed after the last live run, not yet seen live (the screen locked): the 31 s wait on Edge's half-written download behind Save As; the menu's close no longer waited on.
Registry Editor with the owner (1 Oct, evening): asked its yes, opened as administrator, read off its pixels with no hand-over; only the first key came back (HKEY CLASSES ROOT of five). The image save now 10.7 s. The windows demo passed with fresh windows (26 s, judge pass; issue 37 closed). Before that it went round: Notepad restores the last run's tab and Calculator its sum, so it needs fresh windows; a switch is now checked for going round.
Still to see live: reading an administrator app after a hand-over (Registry Editor was not open by then), the vision fallback (no Ollama host answered).
Failed: windows (issue 37).

## Failing at the last live run (`runs/demos/`)

| Demo | Result | Why |
|---|---|---|
| crowded (Services) | failed | issue 38 |
| ctrl (demoqa selectable) | failed | issue 39 |
| windows (Notepad, Calculator, Notepad) | failed | issue 37 |
| hotel (booking.com) | out of steps | issue 35 |
| tickets (TechCrunch) | blocked | not yet looked into |
| card (Stripe) | refused, as it should | card fields are never typed |
| Excel outline | half | issue 41 |

## Passed live (27 Sept)

Planned goals (`planner.run`), final pass: the github links for cua and jev-ultrafast; the questions in an open Notepad file answered (PHP, overcast); Japan's population (122.66 million, ~10 s); USD to
INR in Calculator (50000 / 86.448 = 578.38, typed in code); cua's installation
command copied and saved to the Desktop (DeepSeek planned it after qwen failed
the checks twice).

## Passed live (26 Sept)

cuse answering "Allow remote debugging?" (Edge, keys demo, 2.6 s), NAVIGATE
(the hotel demo reached booking.com's results; the task itself is issue 35),
a browser opened as a yes after 10.4 s unanswered (Character Map to Chrome),
the ext bench's captcha task (pass, 7 s), a deny rule in the policy file (Start
never clicked on the-internet),
terminal ssh/cd/echo, triple-click, Shift+click, emergency stop, how-to
notes, and the demos keys, hover, drag, double, right, wait, tabs, find,
embed, closewin, fields, frame, section, checklist, stars, godel, flights,
weather, raft.

- h2h bench: the DeepSeek harness side (owner runs `docs/h2h-run-deepseek.md`); Claude Code, OpenCode, Hermes not run yet; computer-use tasks to rerun after vision-chrome.

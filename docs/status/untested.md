# Built, but not yet run live

Last updated 26 Sept 2026. Unit tests and the headless bench cover all of
these; what is missing is a run on the real screen.

## Never run live

| Feature | Commit | What a live check needs |
|---|---|---|
| Typing a password when the goal says to log in, on a real site | (this round) | a test site's login (e.g. the-internet.herokuapp.com/login) |
| Opening a browser taken as a yes after 10 s | 47f4bfe | a goal that opens Chrome from a desktop app, nobody answering |
| Terminal: a command that needs a yes (rm, sudo, mv) | d80d228 | a goal with such a command, answered at the prompt |
| Terminal: a password prompt handed to the person | d80d228 | an ssh host without a key |
| qwen3:4b first, DeepSeek for the hard cases, in a whole run | (this round) | a run that gets stuck; qwen answered live alone (commands 3.0 s, advice 0.3 s) |
| An app over its debugging port (Obsidian) | 83d385f | Obsidian installed |
| The real-click rung in a desktop app | 94b2e50 | an app that ignores a posted click |
| The `ext` bench arm's captcha task, after its fix | — | `bench_engines.py --arm ext` |
| Policy file edits (a deny or ask rule) on a real site | 6fb8673 | a rule added to `policy.toml` |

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

## Passed live (26 Sept)

cuse answering "Allow remote debugging?" (Edge, keys demo, 2.6 s), NAVIGATE
(the hotel demo reached booking.com's results; the task itself is issue 35),
terminal ssh/cd/echo, triple-click, Shift+click, emergency stop, how-to
notes, and the demos keys, hover, drag, double, right, wait, tabs, find,
embed, closewin, fields, frame, section, checklist, stars, godel, flights,
weather, raft.

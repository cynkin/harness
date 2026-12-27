# App in the site's look (6 Dec 2026)

The owner approved the cuse website's look (`D:\code\design-system`, round 7 "Stage") and
wants the desktop app to match it. This pass reskins `cuse/app/ui/` on the design system's tokens.
It keeps v4's structure and behaviour (`app-v4.md`): the sidebar, the bar and its capsule, the
conversation, the modules, the springs, and colour meaning state.

Sources: `design-system/TASTE.md`, `design-system/CLAUDE.md`, `design-system/tokens/tokens.css`,
`design-system/mockups/round-7/c-stage.html`, the owner's answers of 6 Dec and the app mockups
`design-system/mockups/app-1/` (A "Steps", B "Frames", C "Pixel").

## The owner's choices (6 Dec)

| Question | Answer |
|---|---|
| How much of the website's expression | Quiet everywhere; the 28 px grid with the pixel trail on the New task screen and behind the conversation; the side panels float on it with a 12 px gap |
| New task screen | The type-to-pixel run plays once when the app opens, then the pixel wordmark stays still. Never replayed by a click |
| Violet | As on the website (focus, selection, links, the running state, the prompt glyph) and also the primary button, without emphasis |
| Default theme | Follow Windows, as before |
| Mockup | Build both A "Steps" and B "Frames"; after comparing, Frames is the default and Steps stays as an option |
| Layout | Free to change; three layouts were mocked (`mockups/app-2/`: Rail, Stage, Board). The owner kept v4's layout |

## What changes from v4

v4's "monochrome; colour means state" becomes "warm neutrals; violet means cuse, amber and red mean
state". Violet is cuse's own colour, so it marks what cuse is doing (the running dot and capsule)
and what the person can do next (focus, links, the one primary button). It is never decoration:
no gradients, glow or glass in the app (Product register, `design-system/CLAUDE.md`).

### 1. Tokens

`cuse/app/ui/tokens.css` takes its values from `design-system/tokens/tokens.css` and keeps every
app token name, so the existing rules follow:

| App token | Dark | Light | Site token |
|---|---|---|---|
| `--bg` | `#0c0a0e` | `#fbf7f2` | `--bg` |
| `--surface-1` | `#120f15` | `#f6f1eb` | between `--bg` and `--surface` |
| `--surface-2` | `#151119` | `#f3ede6` | `--surface` |
| `--surface-3` | `#1b1620` | `#fffcf8` | one step above |
| `--select` | text at 6 % | text at 5 % | `--glass` |
| `--line` / `--line-strong` | text at 12 % / 28 % | text at 12 % / 30 % | same |
| `--text` / `--text-2` | `#f6f1ec` / `#b3a8b1` | `#1e1320` / `#5f4f5b` | `--text`, `--text-2` (lifted for AA on surfaces) |
| `--text-3` | `#9c919a` | `#6b5a67` | `--text-2` |
| `--violet`, `--violet-soft` | `#a98bff`, 16 % | `#6d3fd6`, 12 % | `--accent` |
| `--focus-ring` | `#c9b6ff` | `#6d3fd6` | `--focus` |
| `--needs` | `#f0b44c` | `#8a5300` | `--needs` |
| `--bad` | `#ff6b6b` | `#c22a2a` | `--failed` |
| `--primary` / `--on-primary` | per frame style (section 4) | | |
| `--grid-line`, `--grid-dot` | site values | site values | same |

Type: `--font-text`, `--font-display` and `--font-mono` all become JetBrains Mono; `--font-pix` is
Silkscreen, for the wordmark only. Both fonts are OFL and ship in `cuse/app/ui/fonts/` (woff2), so
the app needs no network. Weights 400 and 600 only. The app keeps its own scale (12/13/15/17/22/28)
because a work tool reads at desk distance; mono is wider, so body text drops to 14 px and the
large title to 26 px with the site's tight tracking.

Radii, springs and durations are unchanged (the site took them from the app).

### 2. Identity

- The wordmark at the top of the sidebar is the logo (TASTE.md, "Logo": a solid left half disc
  and an outlined right half, raised apart) beside "cuse" in Silkscreen.
- The window and the installer icon move to the same mark (`desktop/icon.svg`).

### 3. The New task screen

- Behind the empty conversation only: the site's fixed 28 px grid of faint lines and dots. Cells
  the pointer crosses fill briefly (the pixel trail); a click sends a small diamond of cells.
  Not behind the sidebar, the bar or any task. No trail on touch or with reduced motion.
- Above the question, the type-to-pixel run from the site (crosshair, box drag, "cuse" typed in
  JetBrains Mono, switched to Silkscreen, the box snaps tight, the last log lines stay dimmed).
  It plays once per app start (kept in `sessionStorage`); every later visit shows the end frame.
  Reduced motion shows the end frame. It is decorative: `aria-hidden`, never focusable, and the
  question under it stays the screen's heading.
- The composer, chips and options are unchanged in behaviour.

### 4. Two frame styles: Frames by default, Steps as an option

`html[data-frame]`, chosen in Settings > Appearance > Style and applied before first paint by
`theme.js` (key `cuse.frame`). The default is `frames` (the owner's choice, 6 Dec); `steps` is
kept as an option, and the CSS treats any value but `steps` as Frames.

- **Steps** (mockup A): v4's structure. Depth by surface steps; no outlines around the composer
  and cards. Status dots are round. The primary button is solid violet softened toward the page
  (`--primary` = violet 82 % on `--bg`, text `--bg`).
- **Frames** (mockup B): the site's hairline frames. The composer, the approval card and the
  modules sit in a 1 px `--line-strong` frame at `--r-lg` on the page colour; buttons are pills;
  state marks are small squares (as the site's lists). The primary button is cream (dark) or ink
  (light) tinted 14 % violet, as on the site.

### 4b. The Rail layout, to try (owner, 6 Dec)

After keeping v4's layout the owner asked to try the Rail mockup (`mockups/app-2/`, "Rail") as an
option. `html[data-layout="rail"]`, chosen in Settings > Appearance > Layout, applied before first
paint by `theme.js` (key `cuse.layout`); default `sidebar` (v4). Windows narrower than 760 px keep
the sidebar. Rail changes only CSS over the same views:

- The sidebar folds into one 52 px row across the top: the mark and wordmark, the tasks as pill
  tabs (status dot and name; the row scrolls sideways; dates, group names, pin and remove are
  hidden, Ctrl K still finds every task), New task, search, and Plugins, Scheduled, Settings and
  the profile as icons. In a desktop window the row is the drag region and the window buttons sit
  at its right.
- The task's large title uses the site's oversized type (44 px, tracked -0.045 em, up to three
  lines).
- Step rows sit on a rail: a square node on the line for each step, grey when done, violet for the
  step running now.
- The bar with the capsule, the conversation, the modules and every behaviour are unchanged.

### 5. Violet in the app

Focus rings, text selection, links, the prompt glyph, the composer caret, the running dot (still
the one loop, breathing) and the capsule's running dot, the open module's tab mark, and the
primary button. Not on hover backgrounds, headings, icons or charts (the Cost chart keeps its
neutral ramp, now warm).

### 6. Window chrome

The window background before the page loads follows the theme (`#0c0a0e` / `#fbf7f2`) so no black
or white flash shows. The frameless bar and window buttons keep their v4 behaviour.

## Tools

- `cuse/app/ui/dev/shoot.py`: screenshots through one seeded hidden browser
  (`agent.web.hidden.isolated`, never a fresh profile). `--app <mock url>` shoots every state in
  both themes and both frame styles as `<state>-<theme>-<frame>.png`.

## Not changed

The gate, the API, the event stream, the layout engine, every view's behaviour and copy, the
capsule's morph, the approval flow, the modules and their order. The CLI (`cuse/tui/`) is
redesigned separately.

## Done when

1. `tokens.css` holds the site's values under the app's names; `--violet`, `--focus-ring`,
   `--font-pix`, `--grid-line`, `--grid-dot` exist; JetBrains Mono and Silkscreen load from
   `ui/fonts/` with no network; `ui_token_lint.py --all` reports no more raw values than before
   (110 before, 78 after).
2. The sidebar shows the logo and the Silkscreen wordmark; the window icon is the new mark.
3. The New task screen has the grid and trail behind it only, and the run plays once per app
   start, then stays still; reduced motion shows the still.
4. Frames is the default; Settings > Appearance switches to Steps and back, and Sidebar and Rail, live, kept across
   restarts, no flash on start.
5. Every state is screenshotted dark and light in both styles with `ui-check` (empty, running,
   needs you, paused, done, failed, long, docked, Screen live, Settings), and text meets AA.
6. The whole suite (`python scripts/test_shards.py`) passes; the design-system skill and `app-v4.md` point here.

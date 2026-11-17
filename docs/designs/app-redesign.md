# App redesign: "Calm desk" (17 Nov)

Builds on `app-visual.md` ("Whose turn"): the turn band, the numbered rail and the state notches
stay. This pass makes the rest calm and finished: one type scale, one spacing scale, one
alignment column, fewer borders, less repetition.

## Audit (before)

Checked in the mock at 1440x900 dark, 1100x700, 800x600, light.

1. **The goal said three times**: top bar title, band line (for done runs the answer's first
   line, repeated again in the result card), and the page heading.
2. **Sidebar names cut to ~18 characters**: a 60 px date column on every row, at 260 px wide,
   with no way to widen the panel. Filters were 22 px pills at 11 px.
3. **Header actions scattered**: Pause floated to the far right of the facts line; Export and
   Remove wrapped to a second line at random widths.
4. **The working band shouted**: a full-width solid teal slab at 28 px while nothing was asked
   of the person, as loud as "Your answer is needed".
5. **Result figures flat**: seven facts at equal weight; "Check: Agreed" looked like "Reasoning:
   610"; "Not checked" was not marked at all. A done run with no check read "Done".
6. **Composer cramped**: a one-line field, then hint, meter, mode, effort, Options, New task,
   Stop and the primary all in one bar; the hint took the left edge.
7. **Tiny grey text** in many places: 11 px filters, group heads, times, kbd, fact labels.
8. **Borders everywhere**: run head rule, band rule plus border, card borders, telemetry
   separators.
9. **Home kept the last run's scroll position** (opened half-way down).

## Design system

### Surfaces (dark / light)

| Token | Dark | Light | Use |
|---|---|---|---|
| `--bg-side` | `#131b22` | `#eaeef1` | runs panel, status bar (a step below) |
| `--bg` | `#0f151b` | `#f4f6f8` | the work surface |
| `--bg-raised` | `#18222b` | `#ffffff` | cards, result, composer (a step above) |
| `--bg-sunk` | `#0b1015` | `#eef1f4` | code, output, filter track |
| `--bg-hover` / `--bg-sel` | `#1d2832` / `#24323e` | `#e1e6ea` / `#d6dde3` | rows |
| `--line` / `--line-strong` | `#212c36` / `#33424e` | `#dce2e7` / `#bfc9d1` | the few borders left |
| `--text` / `-2` / `-3` | `#e4e9ee` / `#a5b2be` / `#8f9eab` | unchanged | AA on every surface |

Accents unchanged and still mean one thing each: teal working, amber needs you, red wrong.
Optional colour themes keep their own values (the edits are in the default blocks only).

### Type

| Role | Size / line | Font |
|---|---|---|
| Band, person's turn | 26/32, 600 | Bahnschrift semi-condensed |
| Band, other states | 20/26, 600 | Bahnschrift |
| Page title (goal, home) | 20/1.35 (home 26) 600 | Segoe UI Variable Display |
| Section (result head) | 16/1.35 600 | Segoe UI Variable Display |
| Body, step text, answer | 14/1.55 (answer 15/1.65) | Segoe UI Variable Text |
| Secondary, sidebar rows | 13 | Segoe UI Variable Text |
| Metadata (times, labels) | 12, never below | Bahnschrift for numbers |
| Code | 12.5/1.55 | Cascadia Mono |

Tokens: `--fs-xs 12, --fs-sm 13, --fs-md 14, --fs-lg 16, --fs-xl 20, --fs-2xl 26`.

### Spacing, sizes, radii

- Spacing: `--s1 4, --s2 8, --s3 12, --s4 16, --s5 24, --s6 32, --s7 48`.
- Heights: row `--row 34`, control `--ctl 32`, small `--ctl-sm 28`, approval buttons 36,
  top bar 44, status bar 26.
- Radii: `--r-sm 4` (kbd), `--r 6` (buttons, rows), `--r-md 8` (blocks, filter track),
  `--r-lg 12` (cards, result, composer, sheets).
- Shadows only on floating layers (menus, sheets, toasts, the floating panels).

## Layout decisions

- **One column** (max 840 px) for band text, title, rail, result and composer; centred in the
  work surface, padding 32 / 24 / 16 px by width.
- **Top bar** keeps brand and tools; its title is blank while a run is open (the page heading
  names it) and says "New task", "Settings" or "Harness" otherwise.
- **Band**: working is now a teal *tint* with teal words; only the person's turn is a solid
  fill (amber, 26 px). Done-and-verified shows no line (the answer is in the result card);
  not-verified, doubted and stopped keep their reason line.
- **Status words**, the same in band and header pill: Running / Waiting for you / Done,
  verified / Done, not verified / Doubted: check disagreed / Failed, Stopped, Gave up, Out of
  budget. Band headings: "cuse is working", "Your answer is needed", "Done and verified",
  "Done, not verified", "Doubted: needs your review".
- **Header**: title, then a facts line led by a coloured status pill, then a toolbar row of
  quiet actions (Pause, Checkpoint, Run again, Show folder, Export, Remove).
- **Rail**: 34 px rows, step text in ink, details in small mono, durations right-aligned; the
  expand chevron appears on hover, focus or when open (always shown with reduced motion).
  Agent narration in secondary colour at 14/1.6, capped at 76 characters.
- **Result card**: raised surface, 12 px radius. Heading says the outcome ("Done and
  verified", "Done, not verified", "Doubted"); then the answer at 15 px; then a meta line led by
  a verification chip (Verified by the check / Not verified / The check did not agree, the last
  two in amber and red), steps, time, cost; tokens, reasoning and cache fold under "Details".
  Not-verified and doubted cards get a 3 px amber or red left edge.
- **Approval card**: unchanged in content and guards; padding up, radius 12, amber edge 4 px,
  every answer 36 px tall, "Don't allow" the same size as the rest.
- **Composer**: field first (60 px minimum, grows to 280), a bar under it: effort and mode on
  the left, context meter, then the shortcut hint, secondary actions and the one primary on the
  right. Ctrl+Enter sends (unchanged); Esc leaves the field and keeps the text.
- **Sidebar**: New task (36 px), search, filters as a segmented track, then history by day.
  Rows 34 px, the name gets the full width; the time and status are in the tooltip. Only
  "Needs you" (amber), "Doubted" and "Failed" (red) are written; the notch carries the rest;
  finished rows are secondary colour, the selected row is ink, semibold, on `--bg-sel`.
- **Resizable sidebar**: a 1 px handle (9 px hit area) on its right edge; drag, arrow keys
  (Shift for 48 px), Home/End, double-click resets; 220 to 440 px, remembered in
  `localStorage['cuse.leftW']`. Hidden under 760 px, where the panel floats.

## Done when

- Tokens, type scale, spacing scale and radii above are in `app.css`; light and dark checked.
- Sidebar resizes and remembers; selected and attention rows are distinct.
- Status words as above in band, header and result; nothing says "Done" for an unchecked run.
- Result card puts the answer first and folds secondary figures; verification stays visible.
- Composer as above; Esc leaves the field.
- Approval and question cards no smaller; keyboard guards untouched.
- `pytest tests/harness -q -k "app or ui or render"` passes.

## As built (17 Nov)

Files: `cuse/app/ui/app.css` (default token blocks edited; a "Calm desk" section at the end),
`views/run.js` (status words, header toolbar, band lines, result card, composer order, Esc,
home scroll reset), `views/sessions.js` (row tooltip, flags, no date column), `app.js`
(resizer, top bar title), `index.html` (the resize handle).

Checked in the mock: dark 1440 running, approval, done, doubted; light 1440 doubted; 1100x700
approval; 800x600 doubted; home at 1100. Screenshots: `docs/status/shots/redesign-*.png`.
Tests: 282 passed, 2 skipped.

Left, and why:
- The older CSS layers (Nov 15 additions, "Whose turn") are overridden, not merged; a
  consolidation pass would touch every view and was not worth the risk in one go.
- Settings, Harness and the inspector only inherit the new tokens and controls; not
  redesigned.
- The composer's primary button stays teal while an approval is open, so two teal fills show
  at once; demoting it needs the composer to listen to pending requests.
- The screenshots are 800 px wide JPEG captures saved as PNG (the browser pane's capture
  limit), not full-resolution.
- Not checked: Windows display scaling above 150 %, high-contrast mode, the Tauri shell.

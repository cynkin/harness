# Prompt colours, diffs and separate screens (9 Dec 2026)

The owner's five asks of 9 Dec, after the command highlighting (`command-highlight.md`) was
built. Mock-ups: a private page. The owner took every
recommendation: menu option A, diffs fold after 40 lines, and in the app the agent's questions
stay the card they are now.

## 1. The prompt line takes the colour of what is typed

- The rule over the caret line and the `›` caret take the colour of the line's **lead**: the kind
  of the span that starts at column 0 (`cmd` violet, `file` teal) or `shell` rose for a `!` line.
  Plain text, or a typo such as `/compcat`, keeps the grey rule. Tokens later in the line keep
  their own colours (`/compact keep @a.md`: violet rule, violet `/compact`, teal `@a.md`).
- `highlight.lead(text, is_command, choices, exists)`: the lead kind or None (from `spans`).
- Terminal: `window.rule(theme, width, kind)` and `window.message(theme, width, kind)`; the full
  screen's rule and marker ask `Screen._lead()`. Colours are `theme.tok(kind)`.
- App: `highlight()` in `compose.js` sets `data-lead` on the field; the composer box
  (`.dock-box`, `.ec-composer`) takes `--tok-<kind>` as its border and glyph colour through `:has`.

## 2. The app's slash menu, option A

No card and no shadow: a solid band joined to the top of the composer box, the box's width, two
columns (name with the typed part bold; description), the chosen row in `--violet-soft` with
violet text, and a foot row "N of M" and the keys. `menu.root` moves inside the box
(`.dock-box`, `.ec-composer`); the box loses its top corners while the menu is open.

## 3. The terminal's list of options hides what is under it

The completion menu floats across the whole width (`left=0, right=0`) and every row, padding
included, is painted (`completion-menu` takes `PALETTE[...]["menu"]`); the chosen row takes
`menu_on`. Nothing of the log shows through.

## 4. The window's title

`Screen` sets the terminal title before each draw when it changes: `cuse` while idle, and
`<spinner> <first 40 characters of the goal>` while a run works. The spinner is the cuse mark
turning, `◐◓◑◒` (the owner, 9 Dec: not `✳`; a title has no colour, so the mark stands for the
design's purple and white).

## 5. File changes show their diff

- `cuse/diffview.py` `compute(before, after, context=3, cap=200)`: `{added, removed, rows, more,
  new}`; each row `[kind, old_no, new_no, text]` with kind `" "`, `"-"`, `"+"` or `"…"` (a gap
  between hunks). A new file's rows are its first lines, all `+`. Binary or over 1 MB: no diff.
- `edit_file` and `write_file` put it in `ToolResult.data["diff"]` (the model's text is unchanged).
- Terminal (`render.py`): under the tool row, the header `Updated <path> +a −r`, then rows with
  line numbers and red or green backgrounds across the full width; after 40 rows "… N more
  lines". mono: no background, the sign only.
- App (`steps.js`): under an edit or write row of an open group, the same rows in a box, 12
  shown, "Show N more lines" opens the rest.

## 6. Separate screens

- Terminal, full screen only: `/usage`, `/cost`, `/context`, `/help` and `/commands` with no
  arguments open one screen with those five tabs over the log, the typed one chosen. `←/→` switch,
  `↑/↓`, PgUp/PgDn scroll, `Esc`, `q` or Ctrl+C close; nothing is printed into the history. A tab
  is the command's own output, caught on a thread-local capture in `LogConsole`. An approval or
  question that opens while the screen is up closes it.
- Terminal: the agent's questions and approvals draw in their own panel above the caret line (a
  rule in the accent, the panel on the menu colour), not into the log, and the log is dimmed
  while one is open. When it is answered (or times out) the panel is written into the log once,
  so the history keeps it.
- App: `/usage`, `/cost`, `/context`, `/help` and `/commands` open one sheet with the tabs Usage,
  Context (cost and context), Help and Commands, in place of a card in the thread. Questions
  stay as they are.

## 7. The person's prompts stand out in the history

(The owner, 9 Dec, after the first build.) Every line the person sent (a goal, a follow-up, a
command, a note while a run works, and the same lines when a session is shown again) is drawn by
`render.prompt_bar`: `› text` in bold on a band of `theme.PANELS[...][1]` (dark: `#2c2342`, the
design's dark purple; light: `#e4d9f7`) across the full width, with its valid words in their
token colours. mono: plain bold, no band.

## Done when

- [x] The rule and caret take the lead's colour in the terminal; the app box border does too.
- [x] The terminal menu covers the log across the full width; the app menu is option A.
- [x] The terminal title says `cuse`, or the spinner and the task while a run works.
- [x] An edit or write shows its diff in the terminal and the app, folded as above.
- [x] The five commands open the tabbed screen in the terminal and the sheet in the app.
- [x] Questions and approvals draw in their own panel in the terminal with the log dimmed.
- [x] Tests for `diffview`, `lead`, the pane and the panel; the app checked from the mock.
- [x] Sent prompts on a full-width band in the terminal (section 7).
- [ ] The owner's look in a real terminal and the real app window.

## As built (9 Dec)

- The typed line (`› /usage`) stays in the history when a tab screen opens; only the output goes
  to the screen.
- The app adds `/cost` (its Context tab) and `/commands` to its local commands.
- The app's lead colour beats the frame styles' focus border with `:root`-prefixed rules at the
  end of `app.css`.
- 9 Dec, the owner's second look: the full screen's caret line had no lexer (only the plain
  prompt had one), so typed words were not coloured; it has `conv._lexer()` now. The title is
  also set with `SetConsoleTitleW` on Windows, once before the window opens, and the earlier
  title is given back when it closes. (The owner's running cuse already had the console title
  `cuse`; Windows Terminal's tab still read "Windows PowerShell": watch for it.)
- 9 Dec, commands later in a prompt (owner): `read @x and /compact after this` sends the words
  without the command, then runs `/compact` when the turn ends. Only `highlight.AFTER` (no
  argument, no question: compact, clear, new, cost, usage, context, changes, copy, export) do
  this, and only they are coloured mid-line; any other /word stays plain, since it will not run.
- 9 Dec: `/` later in a prompt opens the menu with only the run-after commands ("runs when the
  turn ends"), CLI and app. The app's run-after set is its own sheets (/usage, /cost, /context),
  opened when the run ends. Ctrl+Enter queues a prompt while a run goes: the CLI sends
  `/queue <text>` (now allowed during a run, with /now); the app keeps the queue itself and
  sends each as a follow-up once the run ends.
- 9 Dec, owner: mid-line `/` offers every command (CLI: all but exit, quit, queue, now, btw; app:
  its five sheets), each run without an argument when the turn ends; the CLI's menu now opens
  for it (`window.wants_menu`). The app menu's foot row ("1 of 5 · keys") is gone.

# Command highlighting and Tab completion (9 Dec 2026)

The owner asked that slash commands and other special words be highlighted in the input box and
in the list of options, so a person can see a word is a real command and not plain text, and that
Tab complete them, in the app and in the terminal. He chose the four kinds below, accent-coloured
text, shell-style Tab, and a bold typed part in the menu; of three mock-ups he chose scheme A
("Cool": a private page).

## The rule that shapes everything

**Only what is valid is coloured.** A word takes a colour only when sending it would act on it:
a command that exists, an argument from that command's own choices, an `@path` that exists in
the working folder, a `!` shell line. A typo stays plain, so colour is a promise. One tokenizer
per side (Python for the terminal, JS for the app) applies the same rules, with the same tests.

## Where things stand

- App: `cuse/app/ui/ui/compose.js` `slashMenu(ta, {local, onLocal})`: a `/` at the start lists the
  app's commands (`views/task.js` `COMMANDS`: /usage, /context, /help) and the custom ones
  (`GET /api/commands`, `cuse/app/server.py` `commands_list`). Tab or Enter takes the highlighted
  row. Used by the New task box (`views/home.js`, `.ec-input`) and the task's box (`views/task.js`
  `dock()`, `.dock-input`). No `@` completion in the app; no colour in either textarea.
- Terminal: `cuse/tui/commands.py` `COMMANDS` and `Completer` (`/` at the start; `@path` under the
  working folder); `cuse/tui/window.py` Tab binding (`menu-complete`, then the grey suggestion,
  then an indent) and `wants_menu`; `!` lines run in the shell (`cuse/tui/app.py`). No lexer.
- Colours: `cuse/app/ui/tokens.css`; terminal palette in `cuse/tui/theme.py` `PALETTE`.

## Colours (scheme A)

| Kind | Dark | Light | App token | Terminal key |
|---|---|---|---|---|
| /command | `#a98bff` (the violet) | `#6d3fd6` | `--tok-cmd` | `cmd` |
| argument | `#8fb0ff` periwinkle | `#3d5fb8` | `--tok-arg` | `arg` |
| @path | `#6cc4b4` teal | `#1f7a6c` | `--tok-file` | `file` |
| ! shell | `#e39bb8` rose | `#a3416e` | `--tok-shell` | `shell` |

Weight 400 in the box (no bold, no background: "not too prominent"). Amber and red are not used.
Terminal themes other than `cuse`: command in the accent, argument and `@path` in the shade,
`@path` underlined, shell in the shade; `mono`: command bold, `@path` underlined, the rest plain.

## Tokens (both sides)

- **Command**: the first word, when the text starts with `/` and the word (case folded) is a known
  command: the terminal's `COMMANDS` and custom commands; the app's local commands (task box only)
  and custom commands.
- **Argument**: a later word on that line that is one of the command's choices (below). Free-text
  arguments (a custom command's hint, `/search words`) are never coloured.
- **@path**: a word starting with `@` whose path, relative to the working folder, exists
  (forward or back slashes; a trailing `/` allowed for a folder). Anywhere in the text.
- **Shell** (terminal only): a line starting with `!` is coloured whole.

## Terminal

- `cuse/tui/highlight.py` (new): `spans(text, ctx) -> [(start, end, kind)]`, pure; `ctx` gives
  `is_command(name)`, `choices(name) -> [(value, meta)]` and `exists(rel)`. `Lexer` (a
  prompt_toolkit `Lexer`) maps spans to the style classes `class:tok.cmd` etc.; `window.style()`
  and the plain prompt both get those classes from the theme. `exists` caches per folder for 2 s so
  typing stays fast.
- `commands.py`: a `CHOICES` map from command to a function `conv -> [(value, meta)]`: `mode`
  (the modes), `effort`, `theme` (themes and appearances), `intro` (on, off), `scale` (1 2 3),
  `tools` (`+set`/`-set` for each set), `model` (roles and known `provider:model` specs).
  `Completer` completes the argument word after `/cmd ` from `CHOICES`; `wants_menu` also returns
  true there. Completions' `display` is formatted: the typed part bold, all in the kind's colour.
- Tab (`window.py`): (1) the menu has a selected row: take it; (2) otherwise, matches exist: one
  match is taken; several fill their longest common prefix, and when that adds nothing the first
  row is selected so the next Tab takes it; (3) else today's fallbacks (grey suggestion, indent).
  A taken command with choices gets a space and opens the argument menu; a taken folder keeps its
  `/` and the menu shows its contents. Shift+Tab moves the selection up.

## App

- `compose.js`: `highlight(ta, ctx)` wraps the textarea in `.hl-wrap` with a `.hl-mirror` (a
  `div`, `aria-hidden`) behind it holding the same text with `<span class="tok-cmd">` etc. The
  textarea's text is transparent with a visible caret (`caret-color: var(--text)`); its selection
  stays visible. The mirror copies the textarea's font, padding, line height, width and wrapping,
  and follows its scroll. Redrawn on `input` and on resize. The text is set with text nodes only,
  never HTML. If the browser lacks what is needed, the textarea is left as it is (plain text,
  never hidden text).
- `slashMenu` becomes one menu for `/` (at the start), the argument after a command with choices,
  and `@path` (the word at the caret). Rows: the name in its kind's colour, the typed part bold.
  The Tab rules above; Tab with nothing to complete moves focus as usual (keyboard access).
- Server: `GET /api/complete/path?q=<typed>&workdir=<folder>` lists entries of the typed folder
  under the working folder (folders first, hidden names skipped, 60 at most), and the client
  caches each folder's listing for 2 s for both the menu and the colour. A `q` that resolves
  outside the working folder (`..`, an absolute path, a drive) returns an empty list. The route is
  not added to the phone router's table, so it stays a laptop route.
- Both composers use it: the New task box (custom commands, `@path` in the chosen workspace) and
  the task box (local and custom commands, `@path` in the task's working folder).

**As built (9 Dec).** Punctuation right after a path (`@a.txt,` `@a.txt.` `@a.txt)`) is left out
of it when the whole word is not a path, on both sides. The terminal menu and colour also take
the custom commands (`commands.custom_commands`, read at most every 2 s). The route returns up
to 500 names (the colour needs the whole folder); the menu shows 60. Tab on `/mo`: `/model` and
`/mode` share `/mode`, so the first Tab fills `/mode`, the next selects `/model`, the next takes
it. `phone_router.py` lists the route as laptop-only (its table must name every route). Mock:
`dev/mock_server.py` serves a canned folder for the route.

## Safety

Read-only. The path route lists names only, never contents, and only inside the working folder.
No gate rule, tier-1 file or default changes. Nothing a person typed is sent anywhere new.

## Not doing

- An `@path` in the app does not become an attachment (the paperclip does that); it stays text the
  agent reads, as today.
- No `!` shell lines in the app; no fuzzy matching; no colour in sent messages in the thread.

## Build order

1. Terminal: `highlight.py`, `commands.py` (`CHOICES`, completer), `window.py` (Tab), `theme.py`
   (colours), `app.py` (lexer on the prompt). Tests: `tests/test_tui_highlight.py`.
2. App: `tokens.css`, `compose.js`, `app.css`, `home.js`, `task.js`, `server.py` route. Tests:
   the route in `tests/test_app_server*.py`; the tokenizer through a node check if the suite has
   one, else the ui-check screenshots.

## Done when

- `tests/test_tui_highlight.py` passes: spans for a valid command, a typo, a valid and an invalid
  argument, an existing and a missing `@path`, a `!` line; Tab: one match taken, common prefix
  filled, argument menu after `/mode `.
- The path route test passes, with `..` and an absolute path returning nothing.
- ui-check screenshots of both composers, dark and light, Frames and Steps: `/mo` with its menu,
  `/model flash`-style valid argument (terminal), `@` with its menu, a typo left plain; the caret
  and a selection line up with the coloured text on one and on three lines.
- In a real terminal: `/effo`, Tab gives `/effort ` and the efforts; `/mode e`, Tab gives
  `/mode edits`; `! dir` is rose; `@` lists the working folder.

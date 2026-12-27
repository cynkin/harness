# The terminal in the website's look (6 Dec 2026)

The cuse website's approved design (design-system round 7, page C "Stage") carried into the
terminal interface, `cuse/tui/`, as far as a terminal allows. The look was chosen by the owner
from rendered options (`D:\code\design-system\mockups\cli-1\`): start screen **A Stage**,
approvals and steps **A amber bar**, the hero run **on every interactive start**, the old themes
**kept**.

Builds on `terminal.md` (the conversation, libraries, plain mode), which stays the contract for
behaviour. This file only changes how it looks.

## Decisions

- **Register.** The terminal is a product surface: colour means state. The website's one stage
  moment, the type-to-pixel run, plays once at the top of the start screen and then holds still.
- **Never paint the background.** The terminal's own background and foreground stay. Body text
  uses the terminal's default colour; the palette supplies the secondary grey, the violet accent,
  amber and red. This keeps cuse readable on any scheme.
- **One new theme, `cuse`, the default.** The earlier eight themes stay selectable with `/theme`
  and `--theme`; a person who saved one keeps it.

## The palette

From `design-system/tokens/tokens.css`. The dark set is used on dark terminals, the light set on
light ones.

| Style   | Meaning                                   | Dark      | Light     |
|---------|-------------------------------------------|-----------|-----------|
| text    | body (terminal default foreground)        | `#f6f1ec` | `#1e1320` |
| muted   | secondary text, times, the dimmed log     | `#9c919a` | `#6b5a67` |
| accent  | the prompt `›`, finished steps, the model | `#a98bff` | `#6d3fd6` |
| needs   | amber: only when the person must act      | `#f0b44c` | `#8a5300` |
| fail    | red: only when something failed           | `#ff6b6b` | `#c22a2a` |

- **Colour depth.** Styles are given in truecolor. `rich` reduces them to 256 or 16 colours when
  the terminal reports less, and drops colour entirely with `NO_COLOR`; the `mono` theme does the
  same by choice. Marks (✓ ✗ › ▸) carry state without colour.
- **Light or dark.** Setting `appearance`: `auto` (default), `dark` or `light`; `/theme cuse
  light` sets it. `auto` reads `COLORFGBG` when set; otherwise, on an interactive terminal, it
  asks the terminal for its background (OSC 11, closed by a DA1 request every terminal answers,
  at most 0.2 s) and takes light when the background's luminance is above one half. No answer:
  dark.

## The start screen (A Stage)

```

  ▓▓▓▓▓▓  ▓▓    ▓▓  ▓▓▓▓▓▓  ▓▓▓▓▓▓▓▓      the pixel wordmark, 5 rows, 2 columns a pixel
  ...

  Your computer, on autopilot.            bold

  model    flash                          labels muted, the model in accent
  mode     ask
  folder   D:\work\reports
  reach    41 tools  3 skills  1 MCP server  1 hook

  /help for commands    Esc stops a run    0.1.0
```

- No panel box: hierarchy by type and space. The tool names by set move from the start screen to
  `/tools` with no arguments, which now lists them (nothing is lost).
- The wordmark takes the text colour in the `cuse` theme, the accent in the older themes. ASCII
  terminals draw it with `#`.
- Under 80 columns: one line, `cuse 0.1.0  flash  ask mode`.

## The hero run (the intro)

A terminal version of the website hero (`briefs/hero-type-to-pixel.html`, "Box dragged"), drawn
over the 7 rows the wordmark occupies, at 30 frames a second, with the website's own timings
(scaled to about 4.3 s) and eases. Rebuilt in the third round: the first version typed `cuse` in
four small cells and then a scan line wiped in a much bigger pixel word, so the type-to-pixel
moment, the point of the hero, did not read. Now, as on the site, the word is the same size in
both faces and the letters switch face where they stand:

1. A faint grid of dots appears (muted), a crosshair `┼` with its cell readout fades in and
   makes two quick hops to the box's corner.
2. It presses and drags the selection box open to the opposite corner: dashed and marching
   while dragged, with the size readout at its corner (the readout of the crosshair steps aside);
   on release the box goes solid and its `▪` handles appear.
3. It hops into the box and clicks (a ring opens and fades); a blinking block caret appears.
4. `cuse` is typed letter by letter in the "type" face: a light outline face drawn with box
   lines (`╭─╴ │ ╰`), 5 rows tall, the same size as the pixel letters.
5. Select all: the word's band turns to inverse violet.
6. Set font: all four letters switch to the pixel face at once while still selected, with
   pixel chunks flickering over the word for a moment; then the selection lets go, left to
   right.
7. The box springs tight around the word (one cell of overshoot), then it, its handles and the
   grid go; the still wordmark remains.

Beside it, the agent's log is written line by line in the muted grey (`› screenshot()`,
`› move_to(…)`, `› drag_to(…)`, `› click(…)`, `› type("cuse")`, `› select_all()`,
`› set_font("Silkscreen")`, `› done` in violet); as on the site only the newest five lines show,
older ones scroll out; the newest is violet until the fade. It is cleared at the end.

Plays on every interactive start (`cuse` with no goal), and only when all hold: output is a
terminal at least 80 columns wide, the theme draws Unicode, `NO_COLOR` and `TERM=dumb` are not
set, reduced motion is off (`CUSE_REDUCED_MOTION=1`, or Windows "Show animations in Windows"
off), and the `intro` setting is on (`/intro off`). Any key skips to the last frame and is not
typed into the prompt. `cuse "goal"` keeps its one-line header and never plays it.

## Steps and approvals (A amber bar)

- Finished steps: `✓` in the accent; failed `✗` in red; "changed nothing" `–` in amber; times
  muted at the right. The plan row and the end line keep their shape.
- An approval is an amber bar down its left edge, no box:

```
  ▌ Allow this?                           amber, bold
  ▌ Write notes/summary.md                bold
  ▌ Creates a file in your working folder muted
  ▌
  ▌ 1 once   2 this run   3 always   4 no keys amber
```

- A question from the agent has the same bar, titled "The agent asks".
- Older themes draw the bar in their own warning colour.

## The window (added 6 Dec, second round)

`cuse` with no goal is a terminal app of its own: it fills the terminal it was typed in, and the
Start menu entry ("cuse terminal") and `cuse window` open it in a new maximized Windows Terminal
window. Chosen by the owner from rendered options (`design-system\mockups\cli-window-1\`, then
`cli-window-2\`, layout **F Tab bar**); kitty's way of typing (from the owner's Arch/Hyprland
setup) carried over: a grey suggestion, a block caret, word jumps, a menu while typing.

```
  ▄▀▀ █ █ ▄▀▀ █▀▀   cuse  0.1.0                 the small mark: the wordmark in half blocks,
  █   █ █  ▀▄ █▀    deepseek-chat · ask mode    3 rows x 19 columns; beside it name, version,
   ▀▀  ▀▀ ▀▀  ▀▀▀   D:\work\reports             model (accent), mode, the working folder

  (the log: the goal echoed, steps, the reply; it scrolls in the terminal's own scrollback)

────────────────────────────────────────────    one thin muted rule over the prompt
 › Sum the Mar█h invoices into summary.md       block caret; the grey rest is the suggestion

 ▐ask▌ deepseek-chat │ effort medium │ no agents        → accepts  ↑ history  /help
```

- **Full screen** (third round, the owner's choice): the window is the terminal's whole screen
  (the alternate screen, as vim or htop), laid out top to bottom: the header, pinned; the log,
  which scrolls; the run's spinner rows and any list being picked; the rule and the caret line;
  a blank row; the status line, pinned to the last row. Nothing moves when the window is resized
  or the log is cleared, and there is nothing above the header or below the status line.
  - The log starts under the header and grows down; past the window it keeps the newest lines in
    view. The mouse wheel, `PgUp`/`PgDn` and `Ctrl+Home`/`Ctrl+End` scroll it; while scrolled up
    the status line says so (`↑ 12 lines · Ctrl+End`), and new output does not pull it back.
  - Everything printed to the log is kept as what was printed (rich renderables), not as text,
    so a resize or a theme change draws the whole log again at the new width and in the new
    colours.
  - The terminal's own scrollback is not used: text is selected with `Shift`+drag (the mouse is
    the window's), and `/copy` copies the last answer.
  - `cuse "goal"` (one-shot) and anything not on a terminal keep the plain scrolling output.
- **The start.** The hero run plays in the header's place at full size (5 rows, "The hero run"),
  then the header takes its size (`/scale`, below). A key skips it. (Built: the run plays on the
  alternate screen, then the window opens with its header.) The header starts at scale 2, the
  run's own size, rows and columns: the wordmark stays where the run left it, no shrink (owner,
  8 Dec). The setting is kept as `header_scale`; the old `scale` key, saved with its old default
  1 by every settings write, is dropped on load.
- **Painting the background.** The cuse theme with an appearance chosen (`/theme cuse dark`,
  `/theme cuse light`) paints the window in the site's background (`#0c0a0e` / `#fbf7f2`) and
  text colour, so the choice shows on any terminal; `cuse auto` and the older themes keep the
  terminal's own colours.
- **The menu.** The completion menu floats over the log, always above the rule over the caret
  line, with one blank row between, however short the list (owner, 8 Dec: a cursor float went
  under the caret when a short list fit there). Lists offered during a run or by a command
  (Choices, below) also end one blank row above the rule.
- **`/scale 1|2|3`** (kept in the terminal settings): the header's size. 1, the small half-block
  mark (3 rows); 2, the 5-row pixel wordmark; 3, the wordmark at double size (10 rows). The
  font is the terminal's (Windows Terminal: `Ctrl+=`/`Ctrl+-`), which a program cannot set.
- **No past tasks on the start screen.** `/history` lists them, numbered; `/history n` carries
  task n on. `cuse -c` opens the window carrying on the newest task of the folder; `cuse -r`
  (`--resume` with no id) opens it with the `/history` list shown.
- **The prompt.** A muted rule, then `›` and the caret line. Empty, it shows the placeholder
  "Give this PC a goal  ·  / for commands" in muted. Typing:
  - a suggestion from the history in muted after the caret; `→` or `End` takes all of it,
    `Ctrl+→` takes its next word;
  - `Ctrl+←` / `Ctrl+→` jump a word, `Home` / `End` the line, `Ctrl+W` deletes a word (Windows
    consoles send Backspace and Ctrl+Backspace as the same key);
  - the caret is a block (where the terminal lets a program set it);
  - `/` and `@` open the completion menu as you type, styled in the theme (the picked row
    in the accent).
  The typed line is erased when sent and echoed into the log as `› goal` in bold, so the log
  holds no prompt furniture.
- **The status line** (the window's last line, under a blank line): the mode as a filled
  accent tab, then model `│` effort `│` agents (`no agents`, `1 agent running`, `n agents
  running`: the run's background tasks not yet ended), keys on the right in muted. During a run
  the spinner line sits above the caret line as before and the status line stays.
  Older themes draw the tab in their accent; `mono` and ASCII terminals draw `[ask]`.
- **Narrow terminals** (under 80 columns): the header is the one line `cuse 0.1.0  model  mode`,
  the status line keeps only the mode tab and the model.
- **The launcher.** `cuse window [args]` starts `wt.exe -w new --maximized --title cuse` running
  `cuse [args]` in the current folder; without Windows Terminal it opens a console window. The
  installer adds a Start menu shortcut "cuse terminal" that runs `cuse window` minimized (the
  helper's own console never shows) in the person's home folder.
- **One-shot is unchanged.** `cuse "goal"` keeps its one-line header and plain scrolling, no
  status line, no intro.

### Choices (added 6 Dec, the owner's second list)

Every list the terminal offers is picked with the arrow keys (`cuse/tui/picker.py`):
`↑`/`↓` (also `k`/`j`, `PgUp`/`PgDn`) move a `▸` in the accent, a digit jumps to that row, `Enter`
takes the row, `Esc` or `Ctrl+C` leaves without a choice; ten rows show at once and the list
scrolls. Where several answers may be taken, `Space` ticks rows (`[x]`) and `Enter` takes the ticked
ones (the row under the cursor when none is ticked). The list is drawn under the log and erased
when done; the log keeps one line saying what was chosen. Under every list, in the accent,
"Choose one" or "Choose any" says which kind it is, then the keys (owner, 8 Dec).

**The other row** (owner, 8 Dec). Where the person may want something the rows do not offer, the
list ends with a muted row. Taking it hides the rows; the caret line takes their own words, and
`↑`/`↓` bring the rows back. It never ticks. It is offered on:
- the agent's questions with options: "Type something else" (the tool says never to add one);
- approvals: "No, tell it what to do instead". The call is refused ("no") and the words go to the
  run as a note sent now (`/now`), read at its next step;
- `/model`: "Type another model" puts `/model ` on the caret line for a `provider:model`.

- `/history` (past tasks with when and how they ended; Enter carries one on), `/model` (every
  `provider:model` the configuration names, the roles that use each beside it; the pick becomes the
  driver for this conversation), `/theme` (cuse auto, dark, light, then the older themes), `/mode`
  (with what each mode does), `/effort`. With an argument each still works as before
  (`/history 3`, `/model deepseek:x`, `/theme amber`).
- During a run, the agent's question with options and an approval show their rows above the input
  line: the arrow keys move, `Enter` on an empty line takes the row (a question with several
  answers: `Space` ticks). Typing still works: a question takes the typed answer, an approval the
  keys 1 to 4. A question's rows answer with their numbers, which `tools.core.chosen` reads.

### Shell lines

A line that starts with `!` is the person's own shell command (`cuse/tui/bang.py`). While it is
typed the `›` marker turns amber. It runs in the working folder, in Git's bash when installed (else
PowerShell), until it ends, `Ctrl+C` stops it (its process tree, by id) or 10 minutes pass. The last
20 lines of output show in the log, muted, with the shell, how it ended and the time. The output
(its last 8000 characters) is attached to the next message under "[Shell output I ran before this
message]"; the status line counts what is attached. Typed during a run, it goes to the agent at once
as a note. It is not the agent's call, so the gate does not see it (the person typed it).

### Resizing

In full screen the whole window is drawn again at the new size (prompt_toolkit polls the size
every 0.5 s); the log is laid out again at the new width. (The inline drawing before it left the
old rule behind when Windows Terminal re-wrapped it; that path, still used off the full screen,
keeps the fix: the rule stops one column short and the redraw moves up over the re-wrapped rows.)

### Done when (the window)

- `cuse` clears the terminal, plays the run, settles into the small header, and shows the rule,
  the caret line with its placeholder and the status line at the bottom; no past task shown.
- The suggestion, `→`/`End`/`Ctrl+→`, word jumps and the menu work; the typed goal is echoed.
- The status line shows mode, model, effort and agents, also during a run.
- `/history`, `/history n`, `cuse -c` and `cuse -r` work.
- `cuse window` opens a new maximized Windows Terminal window; the installer adds the shortcut.
- The hero run draws on its seven rows (it ran into one line: its rows end without a newline).
- `/history`, `/model`, `/theme`, `/mode`, `/effort`, the agent's options and approvals are picked
  with the arrow keys; `!command` runs, shows its output and attaches it to the next message;
  narrowing or widening the window leaves one input area, not a stale one.
- Full screen: the header and the status line stay put through resizes, `/clear` and a long log;
  the log scrolls with the wheel and the keys; a theme change redraws the log in its colours;
  `/theme cuse light` on a dark terminal paints the window light; `/scale` 1 to 3 changes the
  header; `/copy` copies the last answer.
- The hero run reads as on the website: same-size letters switching face one by one.
- Tests: the small mark, the header, the status line, `/history`, the launcher's command line,
  the picker, picking an approval and a question's options, `!` attached, the re-wrap count;
  the full suite passes. Screenshots of the real window in a dark and a light scheme.

## Not in scope

The desktop app (`cuse/app/ui/`, redesigned by another session), fonts (a terminal uses its
own; JetBrains Mono is recommended in the README, not required), painting a background grid.

## Done when

- `cuse` starts in the `cuse` theme with the A Stage screen; the intro plays once on a wide
  interactive terminal and is skipped under every condition above.
- Dark and light terminals each get their colour set: `auto` picks correctly on Windows Terminal
  with a dark and a light scheme, and `appearance` overrides it.
- Approvals and questions draw the amber bar; steps draw as above.
- The old themes, `/theme` and `--theme` still work; `/tools` lists the tool names.
- Tests: the banner, the intro frames, theme resolution, the approval drawing; the full suite
  passes.
- A live run of `python -m cuse "goal"` and of the start screen, screenshotted in a dark and a
  light terminal.

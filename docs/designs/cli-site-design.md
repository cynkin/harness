# The terminal in the website's look (6 Dec 2026)

The cuse website's approved design (design-system round 7, page C "Stage") carried into the
terminal interface, `cuse/tui/`, as far as a terminal allows. The look was chosen by the owner
from rendered options (`D:\PROJECTS\design-system\mockups\cli-1\`): start screen **A Stage**,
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

A terminal version of the website hero (`briefs/hero-type-to-pixel.html`, "Box dragged"), about
3.5 s, drawn in place over the 7 rows the wordmark occupies, at 30 frames a second:

1. A crosshair `┼` with a cell readout appears and makes two hops to the box's corner.
2. It drags a violet selection box with `▪` corner handles and a size readout.
3. A violet caret; `cuse` is typed letter by letter.
4. Select all: the word turns to inverse violet.
5. Set font: a violet scan line sweeps left to right and leaves the pixel wordmark behind it,
   with a few chunks breaking through ahead of it.
6. The box snaps tight around the word, then goes; the still wordmark remains.

Beside it, the agent's log is written line by line in the muted grey (`› screenshot()`,
`› move_to(…)`, `› drag_to(…)`, `› click(…)`, `› type("cuse")`, `› select_all()`,
`› set_font("Silkscreen")`, `› done` in violet); it is cleared at the end so the still banner is
exactly the A Stage screen.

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

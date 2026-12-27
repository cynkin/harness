# The island: how it looks and behaves (25 Dec 2026)

The look of section 3 of `island.md`, for the C# WPF program in `island/`. The mockup is `docs/designs/mock/island.html`
(open it from disk; it uses these numbers). Where the two differ, this file wins.

**In five sentences.** Closed, it is the app's capsule: one 34 px pill at the top centre with a state mark, what cuse does now,
the task and the key. The mouse goes through it, and it fades when the pointer is on it, so it never blocks a tab or a title bar.
Alt+X opens it downward into a 560 px box whose first line is the text field, where the pill was, so the eye does not move.
Under the field: who gets the change, a running command if there is one, and the two ways out: Enter hands the PC back, Esc
keeps it. Words always say the state; colour only repeats it.

All sizes are device-independent pixels (DIP). "Alt X" is written as the app writes keys: no plus sign.

## 1. The window

- One WPF window, made at program start and kept: `WindowStyle=None`, `AllowsTransparency=True`, `Background=Transparent`,
  `ShowInTaskbar=False`, `Topmost=True`, `ShowActivated=False`, `ResizeMode=NoResize`.
- **It has one fixed size, 592 x 500, and is never resized or moved by an animation.** Only what is drawn inside it changes.
  Both the pill and the box are laid out once at start, so opening creates nothing.
- Styles, box closed: `WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TRANSPARENT`. Box open: the last two are off.
- Left out of captures: `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)`. `island --preview <state>` (section 11) turns this off.
- `UseLayoutRounding` and `SnapsToDevicePixels` on. `TextFormattingMode=Display` below 150 % scaling, `Ideal` from 150 %.
  `TextRenderingMode=Grayscale`. Text is moved by whole device pixels and never scaled while the person types.
- No shadow, blur or `Effect`: the 1 px line gives the edge, and a shadow would cost time on every frame.

**Place.** Centred on the monitor's work area; the pill's top is 6 below the top of the work area (so it sits under a taskbar at
the top). The same place over maximised and fullscreen windows. Set topmost again, without activating, each time the window
in front changes, and when another program's window lies over it without having come in front (looked for 20 times a second while
the island shows). Windows' own surfaces in a higher band (Start, for one) stay above: going over those needs `uiAccess`, so a signed program.

**Which monitor.** The one that holds the window in front. While closed it follows that window to another monitor, at most once
a second: it fades out (120 ms), moves, fades in. It never moves while the box is open. On a change of scaling, lay out again
for the new DPI before showing. A game in exclusive fullscreen hides it; Alt X still works and brings the box out.

**Narrow.** On a monitor whose work area is under 1400 wide, the working pill leaves the title out. The pill is never wider than
530 or the work area less 32; the box never wider than 560 or the work area less 32.

## 2. The mouse

| | Box closed | Alt X taken by another program | Box open |
|---|---|---|---|
| Clicks and wheel | go through to what is under it, cuse's own too | the pill takes them; mouse down opens the box | the box takes them |
| Pointer on it | the pill fades to 12 % opacity in 120 ms, back to 100 % 300 ms after it leaves | background `Hover`, hand pointer, no fade | normal |

- Click-through matters for cuse as well as the person: cuse must be able to click a tab that lies under the pill.
- The fade: read the pointer 20 times a second while the pill shows (not a mouse hook). "On it" is the pill plus 4 on each side.
  It is the same for cuse's own pointer. A new state shows at full opacity for 1.5 s first.
- Nothing can be dragged.

## 3. Type, shape, marks

- Font: JetBrains Mono, weights 400 and 600, ligatures off; then Cascadia Mono, Consolas; other scripts by WPF's own fallback.
  **WPF cannot read the woff2 in `cuse/app/ui/fonts/`, nor pick weights from a variable font:** ship two static files,
  `island/fonts/JetBrainsMono-Regular.ttf` and `-SemiBold.ttf`, from the font's own release, with its OFL licence.
- Sizes (size/line): 15/22 the pill; 14/22 the text field and its `›`; 13/20 the pill's key and the words after it, task titles, buttons;
  12/16 keys in the box, notes, second words. (The owner asked for a slightly larger closed pill, 25 Dec.)
- Pill: height 34, corner 17. Box: corner 16. Task row: corner 6. Buttons: height 28, corner 14. Keys on the pill: height 22,
  corner 11. Keys in the box: height 18, corner 4, 5 inside left and right. All lines are 1.
- The state mark is the app's Frames mark: an 8 x 8 square, corner 1, 8 before the text; on the pill 9 x 9, 9 before it.

| Mark | Colour | Means |
|---|---|---|
| filled, breathing | `Violet` | cuse is working or reading |
| filled, still | `Text3` | paused |
| filled, still | `Needs` | the person must answer |
| filled, still | `Bad` | stopped, failed, not sent |
| outline 1.5 | `Text3` | cuse cannot be reached |
| none | | done |

## 4. The pill

`[13] mark [9] main · meta +n [13] (Alt X) [5]`, all on one line, centred by height. With no key, 15 at the right.

- `main`: `Text`, 15/400, at most 236 wide. `meta`: `Text2`, at most 208, after " · ". `+n`: `Text2`, 8 before it: how many
  other tasks there are. Key: 13/400 `Text2`, line `LineStrong`, 9 inside left and right, never cut.
- When it does not fit in 530, `meta` gives way first, then `main`. Both end in "…". Line breaks and tabs become one space.
- Copy marked * below is never cut.

| State | Mark | main | meta | Key, then words after it |
|---|---|---|---|---|
| Working | violet | the task's `now` | the task's title | `Alt X` |
| Working, `now` empty | violet | `Working` | the title | `Alt X` |
| Paused | grey | `Paused for you` | | `Alt X` `Type or hand back` |
| Paused, text kept | grey | `Paused for you` | `Your text is kept` | `Alt X` |
| Reading the change | violet | `Reading your change` | from 2 s: ` · 4s`; then the change's first words | `Alt X` |
| After an empty hand-back | violet | `Carrying on` until the next `now` | the title | `Alt X` |
| Not sent | red | `Your change was not sent` | | `Alt X` `See why` |
| Needs you, from the app | amber | `Needs you` | `Answer in the cuse window` * | `Alt X` |
| Needs you, from the CLI | amber | `Needs you` | `Answer in the terminal` * | `Alt X` |
| Done | none | `Done` | `1m 7s`, then the title | |
| Failed | red | `Stopped` | the reason in one plain line, at most 346 wide | |
| Failed, no reason | red | `Stopped` | `See the task for the reason` * | |
| Stopped by the person | none | `Stopped` | the title | |
| Lost touch | outline | `Lost touch with cuse` | the title | |

- Times are written as the capsule writes them: `9s`, `1m 7s`, `2h 5m`.
- **It must not twitch.** While working, the slot of `main` grows at once and never gets narrower until the state changes.
- **The wait for the model is shown as it is:** seconds that count, no bar and no guess. It ends when cuse says the task works
  again. Real input still under way is not shown as reading.

**Several tasks.** One is shown, in this order: needs you; not sent; reading; failed or lost touch (while its time lasts);
paused; working. Among equals: a task that uses the real mouse, then the one started last. It does not take turns.

**Coming and going**

| Moment | What happens |
|---|---|
| First task starts | the pill comes in (section 7) |
| A task is done | `Done` for 4 s, then it goes; at once if another task lives, then that one shows after 1.5 s |
| Failed, or lost touch | 8 s, then it goes |
| Stopped by the person | 2.5 s, then it goes |
| A new task during one of these | working, at once |

Alt+X belongs to the island only while a task lives; with none it is given back to other programs. The program leaves 5 s after
the last pill has gone.

**Alt X taken by another program.** For the first 6 s of the task `main` is `Another program uses Alt X` (a longer key the
person picked, `island.md` "The keys": `Ctrl Alt K in use`); the key's place holds
`Click to type` for as long as it lasts, and `Type or hand back` and `See why` are left out. Try to take Alt+X again every 5 s.
A mouse down on the pill does all that Alt X does.

**The person clicks, types or scrolls while cuse uses the real mouse.** The pill turns to Paused in the next frame. No box, no
keyboard. It stays so until Alt X.

## 5. The box

560 wide, from the pill's own top edge downward. From top to bottom:

1. **Text.** `›` at x 16, 14/600 `Violet`. Text from x 36 to 16 before the right edge, 12 above and below. One line of 22, up to 8
   (176), then it scrolls with a 6 wide thumb in `LineStrong`, no arrows. Placeholder `What should cuse do differently?` in
   `Text3`. Caret `Violet`, 1 wide, Windows' blink rate. Selection `Selection`.
2. **Note**, only when there is something to say: 12/16, from x 36, 12 below it. `Bad` for a problem, `Text2` otherwise.
3. **Line**, then **task rows**: 6 above and below, 8 at the sides. A row is 28 high, 8 inside, the title in `Text` and at the right,
   12/16 `Text3`, what it was doing. The right-hand words keep up to 208; the title gives way.
4. **Line**, then the **command row** (40 high), only when the picked task has a running command.
5. **Line**, then the **foot** (48 high, lines included): the pause at the left, the two buttons at the right.

Heights with one line of text: one task 137; two tasks 189; each more task 28, up to four rows; a command 40; a note of one line 28.

**The foot**

- Left: `Pausing` with a violet mark until cuse confirms; then `Paused` with a grey one. With no answer after 1 s: `Not paused yet`,
  violet, and the note `cuse has not answered yet. It may still finish the action it is on.`
- Right: a quiet button `Keep the PC` `Esc`, then the primary button: `Hand back` `Enter` while the field is empty or only spaces,
  `Send and hand back` `Enter` once there is text. The words come first, then the key. The primary is `Primary` with
  `OnPrimary` 13/600 words; hovered `PrimaryHover`.

**Keys**

| Key | Does |
|---|---|
| Enter, Ctrl+Enter | sends the text and hands the PC back; empty: hands it back |
| Shift+Enter | a new line |
| Esc | closes the box; the person keeps the PC; the text is kept |
| Tab, Shift+Tab | several tasks: picks the next or the one before. One task: moves between the controls |
| Alt+S | Stop command |
| F6 | moves between field, Stop command, Keep the PC and the primary button |
| Alt+X | the box is open already: puts the caret back in it. Never closes it, never clears it |
| Alt+F4 | the same as Esc |

- While an input method (Japanese, Hindi and so on) is composing, Enter and Esc belong to it.
- **The Alt of Alt X may still be down when the first letter comes.** Until Alt is released once, take letters as plain text
  (WPF gives them in `SystemText`); only then does Alt+S work. No letter may be lost.
- Paste keeps line breaks, and the caret stays in view. An image or a file: nothing is put in, and the note is `Only text can go in this box.`
- At most 20,000 characters. Past that nothing is cut; the primary button is off and the note is
  `Too long to send: 23,410 characters, and the most is 20,000.`
- A kept text lives in memory only, until it is sent or the last task ends. Opening again shows it, the caret at its end, the
  same task picked.
- **The person clicks another window with the box open.** Empty box: the same as Esc. With text: the box stays, still paused, so
  they can copy something; a click on it, or Alt X, gives it the keys again.

**Several tasks.** A 24 high head: `Send to` at the left, `Next` `Tab` at the right, 12/16 `Text3`. Every title starts at x 36, in `Text2`;
the picked one is `Text` on `Select` with a violet mark at x 18. A click picks too. Picked at first: the task the pill showed. Past
four, the rows scroll to keep the picked one in view and the head says `Send to · 5 of 6`. The change goes to the picked task;
Enter lets all of them go on.

**A running command.** `$` in `Text2`, the command in `Text` (it gives way), ` · running 2m 14s` in 12/16 `Text2`, and an outline button
`Stop command` `Alt S`. No second question: a press stops it. Then the button is off and reads `Stopping`; when cuse confirms, the
button goes and the row reads ` · stopped`. The box stays open and paused. Several commands: the newest one.

**When things change while the box is open.** The text is never lost and the picked task never changes by itself.

| What | Row, at the right | Note | Foot |
|---|---|---|---|
| The task needs an answer | `Needs you in the cuse window` or `Needs you in the terminal`, `Needs` | | as usual; the change waits for the answer |
| The task ended, it was the only one | `Ended`, `Bad` | `This task has ended. Copy your text if you need it, then press Esc.` | left empty; `Close` `Esc`; primary off |
| The task ended, others live | `Ended`, `Bad` | `This task has ended. Pick another with Tab, or press Esc.` | primary off |
| Lost touch with cuse | `Lost touch`, `Text3` | `Lost touch with cuse, so nothing can be sent. Copy your text if you need it, then press Esc.` | left empty; `Close` `Esc`; primary off |
| Opened from "not sent" | | `Not sent: cuse could not confirm that you typed it. Type a letter, then send it again.` | as usual, with the text back |

## 6. Colours

**Tokens used** (`tokens.css`). WPF gets solid colours: a see-through line would change with what lies under the window, so the
three marked "on bg" are the token already mixed with `--bg`. Follow Windows' app theme (`AppsUseLightTheme`), live.

| Name | Token | Dark | Light |
|---|---|---|---|
| `Bg` | `--bg` | `#0C0A0E` | `#FBF7F2` |
| `Hover` | `--surface-2` | `#151119` | `#F3EDE6` |
| `Select` | `--select` on bg | `#1A181B` | `#EFEAE6` |
| `Line` | `--line` on bg | `#282629` | `#E0DCD9` |
| `LineStrong` | `--line-strong` on bg | `#4E4B4C` | `#B9B3B3` |
| `Text` | `--text` | `#F6F1EC` | `#1E1320` |
| `Text2` | `--text-2` | `#B3A8B1` | `#5F4F5B` |
| `Text3` | `--text-3` | `#9C919A` | `#6B5A67` |
| `Violet` | `--violet` | `#A98BFF` | `#6D3FD6` |
| `Focus` | `--focus-ring` | `#C9B6FF` | `#6D3FD6` |
| `Needs` | `--needs` | `#F0B44C` | `#8A5300` |
| `Bad` | `--bad` | `#FF6B6B` | `#C22A2A` |
| `Primary` | `--primary` (Frames) | `#EBE3EF` | `#291939` |
| `PrimaryHover` | `--primary-hover` (Frames) | `#E0D4F1` | `#341F53` |
| `OnPrimary` | `--on-primary` | `#0C0A0E` | `#FBF7F2` |
| `KeyOnPrimary` | `--on-primary` 80 % on primary | `#39353B` | `#D1CBCD` |
| `Selection` | `--violet` 31 % (dark), 24 % (light) on bg | `#3D3455` | `#D9CCF4` |

The pill and the box are `Bg` with a 1 px `LineStrong` edge. Every text colour reaches 4.5:1 or more on `Bg` and on `Select` (the lowest is `Bad` on
`Select`, light, 4.8:1). A button that is off is at 50 % opacity. Focus ring: 2 px `Focus`, 1 px outside the control.

**High contrast** (`SystemParameters.HighContrast`, live): `Bg` = `WindowColor`; every text, mark and line = `WindowTextColor`; `Primary`,
`Selection` and `Focus` = `HighlightColor` with `HighlightTextColor` on them. The edge is 2 px, the picked row gets a 2 px `Focus` ring, buttons that
are off use `GrayTextColor` at full opacity, and the pill does not fade under the pointer below 40 %.

## 7. Motion

Springs, unit mass, given as stiffness / damping; the app's own. Integrate them per frame and keep the speed when the target
changes, so a move can turn round half-way. Draw one rounded rectangle (width, height, corner) that also clips the content; the
content is not laid out again on each frame.

| Move | How |
|---|---|
| Alt X opens the box | width and height together, spring 400/30, from the pill's present size, corner 17 to 16. 90 % there after 140 ms |
| The box closes | the same spring back; the pill's words are there from the first frame |
| The pill's width changes | spring 300/20 (the capsule's) |
| The pill comes in | opacity 0 to 1 in 120 ms ease-out; from 8 higher and scale 0.92, spring 300/20 |
| The pill goes | opacity to 0 in 120 ms ease-out, then hidden |
| The mark breathes | opacity 1 to 0.65 and back, 2400 ms, ease in and out, **at 20 frames a second** |
| A new line of text, a paste | none: the box has its new height in the same frame as the letter |
| Tab, a note, a stopped command | height on spring 400/30; colours at once |
| Pill words, button words, colours | at once |

**The first frame after Alt X** already has: the focus in the field, the caret drawn, the `›`, and the field's whole line inside the pill's
34 px. For that the text line starts 6 higher than its place (y 6, not 12) and comes down with the height. The box's content hangs on the surface's
left edge. Nothing is faded in. The keyboard focus is set before the first frame is drawn, and a letter typed then shows in the next one.

**Reduced motion** (`SystemParameters.ClientAreaAnimation` is false, live): sizes change at once, the box is whole in its first frame, the mark
is still, the pill comes and goes with its 120 ms fade only.

## 8. Order of work, for speed

On Alt X, in this order, waiting for none of it: send `interrupt` on the pipe (from its own thread); drop the two styles, activate
the window, focus the field; draw. On Enter: send `change`, then `resume`; give the keyboard back to the window that had it; draw the pill. Neither
waits for a drawing, an animation or an answer. No timer faster than 20 a second runs while the pill is still.

## 9. Screen readers

- The window's name is `cuse island`. The pill is one text element whose name is its words in full, uncut, without the key.
- Announced, politely (`LiveSetting=Polite`), once at each change: `Paused. You have the PC.` · `cuse needs you. Answer in the cuse window.` (or
  `in the terminal.`) · `Sent. cuse is reading your change.` · `Your change was not sent.` · `Done.` · `Stopped.` and the reason · `Lost touch with cuse.`
  What cuse does now is not announced.
- The field: name `Change for cuse`, help `Enter sends it and hands the PC back. Escape closes the box and you keep the PC.`
- The rows: a list named `Send to`; an item's name is its title, then what it does. Buttons: their words, without the key; the key goes in
  `AcceleratorKey`. Notes are announced when they appear.

## 10. What the pipe must also carry

`island.md` names the messages; the states above need these too. Names are for the coder to settle.

- On a task: how it was started (`app`, `cli`, `schedule`), headless or not, the running command (`id`, first line, start time), the reason and the
  run time at its end, and whether the person stopped it.
- From cuse: the interrupt is confirmed; the change was read (the task's state is working again); a change was dropped, and why.
- A task of a schedule that needs an answer says `Answer in the cuse window`.

## 11. Previews

`island --preview <state> [--theme dark|light] [--tasks n] [--text short|long]` draws a state with sample words, takes no hotkey, and can be captured. The
state names are the mockup's (`?state=`): working, paused, open, open-pausing, open-stuck, open-needs, open-ended, open-lost, reading, notsent,
needs, needs-cli, done, failed, lost.

## Done when

From screenshots of the previews beside the mockup's, dark and light, at 100, 150 and 200 %:

1. The pill is 34 high, 6 from the top, centred, never over 530 wide; nothing in it is cut but titles, activities and reasons.
2. Working, paused, reading, not sent, needs you (both), done, failed and lost touch have the exact words of section 4.
3. The box is 560 wide and 137 high with one task and no text; its text starts at x 36; 8 lines of text show whole, more scroll.
4. Three tasks: the picked one has the violet mark and the filled row. Six: four rows and `5 of 6`.
5. A command shows `Stop command` `Alt S`; pressed, it reads `Stopping`, then ` · stopped`.
6. Text that is ended, lost or too long is still there, the primary button is off, and the note says what to do.
7. Violet is only on cuse at work, the `›`, the caret, the selection and focus; amber only on needs you; red only on a stop or a problem.
8. High contrast: every state can be told from its words alone.

By hand or by a test:

9. Alt X, then `only` typed as fast as possible with Alt still down: all four letters are in the box.
10. A recording of the first frame after Alt X shows the caret and the whole field line.
11. Closed: a click on the pill reaches the browser tab under it; the pill fades under the pointer; the window in front keeps the keys.
12. Esc with text, then Alt X: the text is back. Enter: the window that was in front has the keys again.
13. With Alt X taken: the pill says so and a click opens the box.
14. Reduced motion: the box is whole in its first frame.
15. A second monitor with another scaling: the pill follows the window in front and is sharp.

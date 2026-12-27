# app_type: type text where the keyboard is (11 Dec 2026)

The owner asked for a typing tool after the everyday-app bench (speed-screen.md 17): 0 of 12
runs on a spreadsheet, a document, a file manager and a clock passed, and the largest single loss
was typing into a document body or a grid of cells. `app_key` takes only key names and
`app_fill` replaces one field's value, so the driver juggled `screen_type`, the clipboard and one
cell at a time. `app_type` types a whole paragraph or a table in one call.

## The rule that shapes everything

Text goes to whatever has the keyboard focus in the window being worked in, as a person's
typing does, and nowhere else. A tab in the text is the Tab key and a line break is the Enter
key, so "a\tb\nc\td" fills two rows of two cells in a grid and two lines in a document. Nothing is
typed unless that window is confirmed in front; if it leaves the front part way, typing stops.

## Where things stand

- `cuse/tools/app.py`: `app_fill` (`_fill_field`: message, Value pattern, then `_type_real`),
  `app_key` (`_keys`, `_press_combo`, `_real_key`), `_focus_filled` (a key after a fill goes to
  the filled field), `_report` (what an action changed, a dialog it opened).
- `agent/native/window.py`: `Window._borrowed()` (the person's pause, the app brought in front,
  refused when it is not; the person's window and pointer put back), `post_chars` (WM_CHAR).
- `agent/primitives.py`: `type_text` (a multi-line RichEdit page gets the text whole by EM_REPLACESEL, issue 102; else SendInput keys of the layout in front, 4 at a time, Unicode units
  for the rest; checks the lock and cuse's own windows before each batch), `bring_forward`.
- `cuse/tools/screen.py`: `screen_type` (since 26 Dec it presses line breaks and tabs as keys too, with the same checks after each) types into a window found by sight; it needs a
  `screen_find` first and reports only a changed picture.
- `cuse/gate.py`: `TYPING_TOOLS` (text that arms YOLO is refused) and `OWN_UI_INPUT` (no input to
  cuse's own window) list the typing tools by name.

## The tool

`app_type(text)`, toolset "app", effect "act".

1. The window last used (`_here`). A window run as administrator is refused (app_fill and
   app_key work through the helper there). A terminal window (the gate's `TERMINAL_EXES`, a
   class of program, not an app) is refused: commands run through `shell_run`, where the gate
   sees them.
2. `_focus_filled`: right after an `app_fill`, the text goes to that field.
3. The text is split into runs of characters, tabs and line breaks (`\r\n` and `\r` count as one
   line break). Up to `app.type_max_chars` (4000) characters.
4. Real keyboard, borrowed (`_borrowed`): the window is brought in front; the foreground window
   must be this window or one it owns (a same-program popup), else nothing is typed and the
   call is refused. A run is `type_text`; a tab is the Tab key, a line break Enter. Before each
   run the front is checked again; if it was lost, typing stops and the report says how much
   was typed.
5. A focused password field is refused before anything is typed (ask the person).
6. Where real input is not allowed (cuse's own desktop, a manifest with background input), the
   same parts are posted: characters as WM_CHAR (`post_chars`), Tab and Enter as posted keys.
7. The report (`_report`): whether the window changed, its changes and new controls, a dialog
   the text opened, and one line on where the keyboard is now (the focused control's role and
   name and up to 120 characters of what it holds).

## Safety

- The gate treats it as it treats `screen_type`: `app_type` joins `TYPING_TOOLS` and
  `OWN_UI_INPUT`. It is not in `REAL_INPUT_TOOLS`: under a background-only manifest it posts.
  The manifest's `apps` list applies (toolset "app"). Tier-1 change: second Opus review.
- Never the clipboard: the person's clipboard is left as it was.
- Never a password field; never a terminal; never cuse's own window; never a window not in front.

## Not doing

- No formatting (bold, headings): those are keys (`app_key ctrl+b`) or controls.
- No choosing a cell or a place in a document: click it first (`app_click`, `app_click_at`).
- No change to `app_fill`, `app_key` or `screen_type`.

## Build order

1. Design (this file), committed alone.
2. `cuse/tools/app.py` (tool, description), `cuse/summary.py` (its line), `cuse/limits.py`
   (`app.type_max_chars`), `cuse/gate.py` (two sets; tier 1), `tests/harness/test_app_type.py`,
   `tests/harness/test_app_tools.py` (tool list).

## Done when

- `tests/harness/test_app_type.py` passes: parts split right; Tab and Enter pressed as keys;
  refused when the window is not in front, for a terminal, for a password field, for an
  administrator window, for empty text; stops when the front is lost part way; posts where real
  input is not allowed; the gate refuses YOLO text and cuse's own window for it.
- Live: Notepad takes two lines with a tab; a new spreadsheet takes a 3-row table with tabs and
  line breaks into nine cells.
- Bench: the spreadsheet and document tasks run twice each with it; pass rate and run seconds
  reported.

## As built (11 Dec 2026)

- `cuse/tools/app.py`: `app_type`, with `_type_parts`, `_in_front`, `_bring_front`,
  `_is_terminal`, `_focused`, `_type_chars`, `_press_key`. The focused control is read inside the
  borrowed moment, before the person's window comes back. `app_key`'s refusal for words now
  points to `app_type`.
- `cuse/limits.py`: `app.type_max_chars` = 4000. `cuse/summary.py`: "Typed ...".
- `cuse/gate.py`: `app_type` in `TYPING_TOOLS` and `OWN_UI_INPUT`. Card numbers and held
  secrets in its text are judged as `app_fill`'s are (its facts take the `_browser` path).
- Live, 11 Dec: a new spreadsheet took "Item\tCost\nRent\t1200\nFood\t300\n" into six cells in
  1.9 s (the window's read showed every value). Notepad took three texts with tabs and line
  breaks exactly; one earlier try dropped a single character, not seen again in three.
- Added from the bench: a line with fewer cells than the lines above it (`_short_row`) is
  refused before anything is typed, unless `as_is=true`. In a grid, Enter after Tabs goes back to
  the column the row started in, so "...\n=SUM(B1:B3)" under two columns landed in A4. Twice
  the driver read past a warning after typing; asked before, it wrote "\t=SUM(B1:B3)".
- Bench, 11 Dec (run seconds from the run's own end event): the document task 2/2 (30.3 s,
  29 s); the spreadsheet task 0/4 before the short-row refusal (formula in column A), 2/2 after
  (54.5 s, 124.3 s). The table itself takes about 2 s; the rest is the Save panel and file
  dialog (speed-screen.md 17, open).

## After the second review of 50e15499 (11 Dec 2026)

- The focused control is read again after every Tab and Enter (both ways of typing), and typing
  stops before the next part when it is a password field, a field whose name says it is a code
  (`SECRET_LABEL`, as `app_fill`'s `_secret`), or a terminal: the role "terminal", a
  `TermControl` class, a console class, or an xterm text area named "Terminal N, ...".
- A terminal window is also told by its class (`ConsoleWindowClass`,
  `CASCADIA_HOSTING_WINDOW_CLASS`, `PseudoConsoleWindow`), and counts as one when the program
  lookup fails (fails closed).
- The window in front is recorded once brought there; typing stops when it changes, a dialog
  of the same program that an Enter opened included.
- The short-row refusal applies only when the focused control is a grid's cell by control type
  (DataItem, DataGrid or Table, itself or up to three parents), so code and lines in an editor
  are typed as they are. Not yet checked live on a spreadsheet's focused cell.
- Control characters other than tab and line breaks are refused.
- Gate: for a typing tool, a card number split by tabs or line breaks is caught by
  `split_card`.

## After the review of 81932245 (11 Dec 2026)

- Gate (M1): `split_card` takes a whole run of pieces of 4 to 6 digits, apart only by tabs,
  line breaks and spaces, 13 to 19 digits in all, with the Luhn check: 4-4-4-4 and 4-6-5 typed
  over cells are refused. Never a window of a longer run, so a column of six 4-digit amounts
  or a table of 1 to 3 digit numbers is typed. Four 4-digit amounts alone in a column can still
  read as a card (about one in ten pass the Luhn check).
- Posted typing (M2): the focused control is the window's own GUI thread's focus window
  (`_focused_posted`, the process-wide UI Automation focus being the person's desktop's), a
  Win32 edit with `ES_PASSWORD` counts as a password, and the characters and keys are posted to
  that same window, re-read after each Tab and Enter, never to the child at the window's
  centre. When that window cannot be told, posted typing is refused.
- A program that cannot be told (`_exe_path` gives "" or fails) counts as a terminal (S1).
- After a Tab or Enter the focus is read until it is another control, for at most 0.25 s, before
  the next part (S2). A multi-line text surface (role document) keeps the focus on both keys, so
  it is read once there: a long document is not slowed by a quarter second a line.
- "Terminal input", xterm.js's default label, is a terminal (S3).
- When the focused control cannot be read: text with Tab or Enter is refused before anything is
  typed (they could move the keyboard into a password field or a terminal unseen), and typing
  stops if it cannot be read after one of them; text with neither goes on (S4).
- `SECRET_LABEL` is applied to the focused control's name only for fields, not a page (N2): a
  document named "Pin board" is typed into.

## After the review of 0f28b655 (11 Dec 2026)

- Gate (M1): `split_card` reads a piece between tabs and line breaks as one group of 3 to 8
  digits or several apart by a space, a dash or a no-break space; groups next to each other form
  a run. Only a run's first and last 2 to 5 groups are judged, in a card's shape (4-4-4-4,
  4-6-5, 4-6-4, 4-4-4-4-3, 8-8), with a card's prefix and the Luhn check. A card beside an
  expiry and a CVV, after a ZIP code, or with mixed separators is refused. Measured by the
  reviewer: years 0%, four 4-digit amounts 3.3%, a 4x4 grid of them 6.5% refused. The second
  review's column "5276 4164 9282 1859 3102 3292" is one of those: its first four amounts are a
  valid card number, and it is refused now.
- M2: the focused control's framework is kept; the no-wait rule after a key holds only for a
  document of a native framework (Win32, DirectUI, XAML, WPF, WinForms). A web page says
  "document" until its field has the focus, so it is polled like any control.
- Posted typing: the focus window must be the target, its child, or in a window it owns (S1);
  its class is always read and it is judged as a terminal window itself; a focus that cannot be
  described refuses text with Tab or Enter (S2).
- Just before each run of characters after a key, the focus is read again, and another control
  than the one checked is checked too (S3), on both ways of typing.
- The code-label check skips only pages (roles document, window, pane), never a field of any role.
- Not checked live: the screen was locked during this round.

## After the review of 18287e87 (round 4, 11 Dec 2026)

- Gate (M1): card prefixes also take RuPay (60, 81, 82, 508), Maestro (50, 56-58, 63, 67) and
  Mir (2200-2204).
- Gate (S1, an older hole in `is_card`): a card with its expiry or CVV after it in the same field
  ("4111 1111 1111 1111 12/27", or all run together) was a longer number whose whole failed
  Luhn. A run of 14 or more digits that starts with a card prefix is now also judged by its
  first card-length digits (16; 15 for Amex, 14 for Diners). A long order or account number that
  does not start with a card prefix is typed; one that does is refused when those digits pass
  Luhn (one in ten).
- Gate (S2): the 8-8 shape counts only when the run is exactly those two groups, so a column of
  8-digit order numbers is typed.
- N1: the read-once rule after Tab or Enter holds only for an Edit or RichEdit class control of a
  native framework, outside a dialog (#32770); every other control is polled for up to 0.25 s.

## The open items built (11 Dec 2026, after cc8774cb, with two Opus review rounds)

- Command boxes (item 10, N5): `gate._typed_command`. Text from app_type, app_fill, screen_type,
  app_key and screen_key (their characters: "f o r m a t space c : enter") can be run by a box
  that takes a command (a run box, an address bar, a "run new task" box), outside the sandbox.
  Each line is judged as shell_run would judge it, from the home folder where such a box runs
  it; the line being typed is joined with the typing just before it in the same app, so a
  command split over calls ("form", "at c: /q") is one line. app_fill judges the first line of
  its text (a one-line box keeps that). Whether or not an Enter follows: a box is also sent by
  its OK button. `%COMSPEC%`, `%SystemRoot%`, `%windir%` are read as what they name.
  - A line is a command line when it has a command's shape (a switch, a path, a wildcard, a
    file extension starting with a letter, so not a version like 3.12, a pipe or redirect, a
    variable) or is one or two words.
  - What shell_run refuses is refused on a command line (`format c: /q`, `diskpart`); on three
    words without a command's shape it is asked (system); a longer line ("how to format c:
    drive") is a sentence and typed.
  - A delete, an overwrite or a write outside the working folder is asked when the line has a
    command's shape ("Del Rio" is a name); an install or a system change also on three words or
    fewer ("winget install foo"); a credential when shaped.
  - A program runner given arguments on a command line (powershell, cmd, mshta, rundll32,
    regsvr32, python, robocopy, setx, winget, scp and the others in `RUNNERS`, `cmd/c` too), a
    line that starts with a script or program file (`C:\x\a.bat`, `%TEMP%\a.vbs`), or a file
    on a share (`\\host\share\x.exe`) is asked as `outside_sandbox`.
  - Not judged: the focused control is a document or a multi-line Win32 edit outside a dialog,
    or a grid cell. app_type's and app_key's facts carry that control (`app._typing_facts`:
    the window's own focus from its GUI thread, only when it lies in that window; the field just
    filled when there is one), described lightly (role, grid parents, dialog, multi-line; no text
    read). app_fill's carry the control's role. An unread focus is judged.
- Split YOLO text (item 11): the last 200 characters typed per app (`ctx.state["typed_recent"]`)
  are joined with the call's own (app_key's characters, Shift+letter as the letter, Backspace
  taking one back) and the whole join is searched before it is cut. A line that opens the mode
  command ("/mo", "/mode") sent with Enter or completed with Tab is refused too: the picker could
  choose YOLO without the word typed. Recorded by `Gate.check` once per call, whatever the verdict
  (classify runs several times per call and must not record).
- Card separators (round 4, N2, and the review's S5): `is_card` and `split_card` read the text
  through NFKC (full-width digits, thin and narrow no-break spaces), every dash and middle dot is
  "-", and invisible format characters (a zero-width space) are dropped. `ODD_GROUPS` takes
  4-4-4-4 and 4-6-5 groups apart by one odd separator used throughout (two or more spaces, "-"
  or "." with or without a space each side), with a card prefix and Luhn.
- A cell with the last group and other text (round 4, N3): `split_card` ends the run with the
  groups that start such a cell ("1111 12/27"), and starts the next run with the groups that end
  one ("Card 4111").
- Rates on 20,000 random samples, before and after: four 4-digit amounts in a column 5.0% and
  5.0% (round 4 measured about 4% on another sample), four HHMM times 0.7% and 0.7%. New ones:
  four random dotted 4-digit groups (1234.5678.9012.3456) 4.3%; three 4-digit cells and a fourth
  "1234 units" 4.7%, as for a column of four amounts.
- Review findings left: a program runner followed by a "/" in prose ("net 30/60 payment terms")
  is asked; screen_type and screen_key carry no focus, so a command-shaped line typed by sight
  into a document is judged; card separators "_", "/", "," and mixed separators, and a letter
  glued to the last group, are not taken (each would raise the rate on lists of numbers).
- Second review (484bdcf5): a caret or edit key (Home, End, the arrows, Delete, a Ctrl or Alt
  shortcut) no longer ends a line: text typed after it can land before the earlier text, so a
  command-shaped line edited that way is asked (system), what the box would run being unknown;
  in a document it is not judged. A program runner is asked at any line length when what
  follows it looks like code (a command's shape, a Verb-Noun word such as Stop-Computer, or
  `(`, `#`, `$`, `@`), and not for a form entry ("Python Developer", "Control Panel", "net 30").
- Tests: `tests/harness/test_app_type.py`, the "open items", "review of the open items" and
  "second review" parts.

## The last open items built (round 5, 11 Dec 2026)

- Item 7, posted typing into a drawn surface (`_focused_posted`): when the focus window is a
  surface that draws its own fields, UI Automation's keyboard focus is looked for among its
  descendants (`_inner_focus`) and that field is judged (a password refused, its id followed
  after Tab and Enter). When no focused field is found and the surface holds a password field,
  or could not be searched for one (`sight.password_boxes`), it is "unsure" and typing is
  refused before anything is posted. A plain Win32 edit has no descendants: typed as before.
- Item 12, cuse's own window (`gate._own_window`): also a window of a process of cuse's own
  (`agent.native.own.pids()`: this process, the app and its shell as claimed), or a python.exe or
  pythonw.exe whose command line runs the cuse package (`-m cuse`, `-m cuse.app`,
  `cuse\__main__.py`, `Scripts\cuse.exe`), read with psutil. A script that only lies in the cuse
  folder (a bench's test app) is not cuse.
- N4, web sheets (`_in_sheet`, only for text with a short row): the focused control counts as a
  grid's when it or a parent up to eight levels is a grid by control type or by ARIA role (grid,
  treegrid, gridcell, row, header), or when the page document it is in holds a DataGrid or an
  ARIA grid or treegrid anywhere. A page with a grid and a code editor: code with a short row is
  refused once, and `as_is=true` types it.
- Command boxes, round 5:
  - A program opened bare is asked: a shell (`cmd`, `powershell`, `pwsh`, `powershell_ise`,
    `wsl`, `bash`) as outside_sandbox, the registry, policy, account, task, console and
    management editors (`regedit`, `mmc`, `msconfig`, `taskmgr`, `gpedit`, ...) as system; with a
    folder or `%windir%` in front too. Not common words ("Services", "Control").
  - A line whose first word is a system program (`FIRST_WORDS`: net, reg, sc, wsl, rmdir,
    taskkill, diskpart, ...) is judged at any length without a switch or a path: a system change,
    a delete, an install or a credential is asked ("net user bob pass"), and what shell_run
    refuses is asked (prose can start with such a word). Not English words that start sentences
    (format, del, start, copy, shutdown): they still need a command's shape.
  - A shell given a command (`cmd /c`, `wsl`, `bash`, `powershell -c`, `wt`, `conhost`): what
    it runs is judged as a line of its own ("wsl rm -rf ~" is refused as `rm -rf ~` is), and a
    command word right after the shell is asked as outside_sandbox ("wsl rm rf home").
  - Keys: a caret move (Home, End, arrows, Page keys) is CARET; Delete, Insert and any shortcut
    or selection (ctrl+a, ctrl+v, shift+left) is EDIT, whose result cannot be told; a backspace
    after either in the same line adds EDIT. Shift+Tab, a key with Win, Enter, Tab, Escape and
    the F keys end a line. A shift+arrow selection used to end the line, so "formatXXXX",
    four shift+left, " c: /q" was two harmless lines; it is now an edit, asked.
  - Caret edits (`_caret_form`): moves before any text of the line or after the last of it
    change nothing. After moves alone, when the line is two parts that are each one word, every
    place the second part can land in the first is checked (`_token_risky`: a program or script
    file, a share, a shell character, or a command's name in any path part); when none can run,
    the line is judged as typed and not asked (editing a path with Home or the arrows). Any EDIT,
    more parts, or spaces: asked as before when the line has a command's shape.
  - A backspace alone is judged again (it changes the line).
- Item 5, screen_type and screen_key: their facts carry the same focus as app_type's
  (`app.focus_of` for the window looked at), so a command-shaped line typed by sight into a
  document, a multi-line edit or a grid cell is not judged; an unread focus is judged.
- Item 6, card separators: `ODD_GROUPS` takes 4-4-4-4 and 4-6-5 groups apart by two or more
  spaces, or "-", ".", "_", "/" with or without a space each side, each gap its own kind (mixed),
  with a card prefix and Luhn, never inside a longer run of such groups. `split_card` takes "_"
  and "/" inside a cell, and a letter glued to a run's last group ("1111x") or first ("Card4111").
  Not ",": a CSV row of four 4-digit numbers reads as a card about one time in twenty, and a CSV
  has many rows.
- Rates on 20,000 random samples each (seed 7), before and after: four 4-digit amounts in a column
  5.03% and 5.03%; four HHMM times 0.77% and 0.77%; dotted groups 4.50% and 4.50%; three cells and
  "1234 units" 4.79% and 4.79%. New forms now taken, at the same rate as a column of amounts:
  "1234units" glued 0% -> 4.79%, slash groups 0% -> 5.03%, underscore groups 0% -> 5.03%, mixed
  separators 0% -> 4.50%; four HHMM times apart by "/" 0% -> 0.77%. Comma lists stay 0%.
- After the Opus review of round 5 (all eleven findings fixed, with tests):
  - R1: screen_type and screen_key pass a document focus on only for a native Edit or RichEdit
    window (`_focus_kind` now gives the class): a browser engine's surface says "document" for
    a terminal drawn in it too (xterm.js), so it is judged as before.
  - R2: app_key's own aliases ("spacebar", "arrowleft") are read as app_key reads them, and a
    key not known to the gate is an EDIT, never a line end.
  - R3, R4, R6: an edit whose result cannot be told is asked when any part starts with a
    program's or command's name ("user bob pass", Home, "net "), when the line is one word that
    could run ("skpart", Home, "di" is "diskpart"), or after a paste or ctrl+a at its start.
  - R5: rm, rd and erase need a command's shape again ("Rm 204", "Erase the whiteboard").
  - R7: bare wt, conhost, python, py, node are shells; logoff, tsdiscon, systemreset, rstrui,
    optionalfeatures are system.
  - R8, R9: any cmd switch, bash's -lc, wsl's --user X, --distribution X, --cd X and ~, wt's
    new-tab, and "start" or "call" in front are skipped before the rest is judged, its outer
    quotes taken off ("bash -lc 'rm -rf ~'", "start /b rd /s /q C:\" are refused).
  - R10: card gaps also take a doubled separator ("--", "..") with spaces around, and ":", "|",
    "+", "*", "~", ";", a backslash. The measured rates above did not change.
  - R11: a field found inside a surface never clears the surface's own password mark.
  - Second round: no must-fix. Its should-fix done: ctrl+a then typing replaces the line
    (SELECT_ALL), so "report.docx" retyped over a field is judged alone and not asked. Left as
    accepted: "Wt / height" is asked (read as wt with a switch).
- Tests: `tests/harness/test_app_type.py`, "open items, round 5" and "the review of round 5".

## Fewer wrong refusals (24 Dec 2026, open issue 71; owner: yes)

- An e-mail address or a bare `.com` domain alone in a one-line field is not a program (`ADDRESS`,
  `_runs_file`). Still asked: a path, quotes or arguments with it, a command's own name (`command.com`,
  `mode.com`), a name likelier to be a program (`setup.com`, `install.com`, `calc.com`, `run.com` and a
  few more in `DOS_COM`), a file this run made or one in the home folder, and a line edited with the caret keys.
- `is_card` judges a longer number by its first card-length digits only when a space or a dash ends the
  card there, or an expiry (years 20 to 39) or CVV follows (`_card_then`). Refused, of 20,000 random
  numbers with a card's prefix each: 17 and 18 digits 19% before, 11% now; 20 digits and more 10%
  before, under 1% now; 16 (as before 10 to 12%) and 19 digits (18 to 19%) do not change: they are card
  lengths, and three digits after 16 can be a CVV. A 20-digit number written in fours is still refused
  one time in ten: its first four groups stand like a card.
- "at 10:30 dentist" in a box is a note, not the old `at` command, but only when `at` is the one cause:
  a line that also holds another command that changes the system is asked (`Call.later == "at"`).

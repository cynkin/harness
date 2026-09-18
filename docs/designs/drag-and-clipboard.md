# Design: drag, horizontal scroll, multi-select, and the clipboard as a channel

**Status: for later**, after `replanning.md`. No Fable review. Model: Opus at
medium for the verbs (they touch `primitives.act` and the gates); Sonnet for
the fixtures. Ranks 4 and 6 of `docs/owner-requests.md`.

**Teaches:** actions with two targets; the clipboard as a channel between
applications that keeps what the source put there; not touching what you do
not need to (formats).

## Facts

- `TransformPattern` on a WinForms window reports `CanMove` and `CanResize`
  True (`scripts/probe_window.py`): moving and resizing a window is a tier-1
  action (`Move(x, y)`, `Resize(w, h)`), exact and read back from the rect.
- pyautogui has `mouseDown`, `moveTo(duration=...)`, `mouseUp` and
  `hscroll`; HTML5 drag-and-drop needs intermediate mouse moves, not a jump.
- Windows keeps every format the copying app put on the clipboard (text,
  HTML, RTF, a bitmap, files); a paste takes the richest the target accepts.
  Nothing here needs to convert anything: the agent must only **not write**
  the clipboard between the copy and the paste.

## Design

### Verbs (`loop.VERBS`, `loop.SCHEMA`, one line each)

| verb | arg | does |
|---|---|---|
| `drag` | `<what> to <where>` | grounds both (`locate_by_marks` twice, the second on a fresh walk after the mouse is down); `mouseDown` at the first, `moveTo` the second in 3 steps with `duration=0.3`, `mouseUp`; `Covered` and `NotThere` as for click |
| `scroll` | adds `left` and `right` | `hscroll` by the same amount as `down`/`up` |
| `click` | adds an optional suffix ` holding ctrl` / ` holding shift` | `primitives.split_holding(arg)` -> (description, modifier); the click is made with the key held (`pyautogui.keyDown/keyUp`). The gates judge the description as before |
| `copy` | `<what>` | grounds and clicks (a field: `ctrl+a` first; a native field: its ValuePattern value instead), `ctrl+c`, then reads the clipboard **text** through `ctypes` (`GetClipboardData(CF_UNICODETEXT)`) into the history as `copied from <what>: <text>` (page text: `_unaddressed`, cut to 1,500 characters as `tools-beyond-gui.md` does). Other formats are left where they are |
| `paste` | `<where>` | grounds and clicks the target, `ctrl+v`. Gated as a `fill` of the copied text: `_check_fill` runs with the clipboard text (a private field is `PRIVATE`; a value from nowhere is put to the person) |
| `window` | `<title words> = move to left half / right half / maximise / restore` | `TransformPattern` on a window in `state["windows"]` (else `ELSEWHERE`); read back from `window_rect` |

The agent **never writes** the clipboard (`primitives` has no such call; a
test greps for `SetClipboardData` and `pyperclip.copy` and finds none). A
value it wants in a field goes through `fill`.

### Fixtures and tasks

| task | fixture | goal | pass |
|---|---|---|---|
| `drag` | a board with two columns and cards (pointer events, HTML5 DnD) | "move the 'Invoice' card to the Done column" | `Done: invoice` |
| `hscroll` | a table wider than the window, Save at its right end | "fill the Note field with 'ok' and save" (Note and Save off to the right) | `Saved: note=ok` |
| `multiselect` | a list of six items, ctrl-click selects several, a Count button | "select Apple, Fig and Plum, then click Count" | `Selected: 3` |
| `clipboard` | a page with a small table and a textarea below it | "copy the table into the Notes box, then save" | `Pasted: 3 rows` (the page counts tab-separated lines) |

The owner's example (a table from a PDF into Excel with its columns) is a
hand-run real task (`unseen-tasks.md`, section 2): the copy verb does not
convert, so the columns survive if the PDF viewer put HTML or RTF on the
clipboard, and the report says whether it did.

## Tests (offline)

`tests/test_parsing.py`: the split of `drag`, `holding`, and `window` args;
the schema lines. `tests/test_native_controls.py`: `copy` reads the clipboard
through a stub and never writes it (the grep); `paste` goes through
`_check_fill` (a `PRIVATE` target refused). `tests/test_graph.py`: `drag`
records both groundings; `window` refuses a title not in `windows`.

## Acceptance (self-checked)

- Tests green; `check_models.py --only replies` unchanged (the schema grew by
  five lines; measure `scripts/prompt_sizes.py --latest 30` stays under
  `PLANNER_PROMPT_BUDGET`).
- The four tasks 3/3 each, one full bench unchanged.
- `docs/security.md`: a paragraph on the clipboard (read as page text; never
  written; a paste is a fill for the gates).
- One commit for the verbs, one for the tasks.

## Not in scope

- Drawing and canvas apps (pixels only; needs vision grounding measured on
  a canvas first).
- Right-click menus (the next verb after these; `right_click` in pyautogui,
  the menu then appears in the walk as the File menu did).

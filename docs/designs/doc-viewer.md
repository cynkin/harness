# Document viewer (26 Dec 2026)

The owner wants to read documents (Markdown, PDF, text, C, C++ and most others) inside the app, in
a viewer that looks native to cuse. His choices (26 Dec): a side panel that can expand; only files
the run wrote or edited; Word and sheets too; view only, plus "ask cuse" about a passage.

## The rule that shapes everything

**One door, one reach.** Every place that opens a file calls `openPreview(sid, path)`
(`views/sheets.js`), and every byte comes from `GET /api/sessions/{sid}/file`, whose checks are
unchanged. The viewer adds ways to draw a file, never a way to reach one.

## Where things stand

- `openPreview` opens a drawer: raw monospaced text or a picture. Markdown shows as source, a PDF
  as broken characters. The drawer makes the app behind it inert.
- `/file` (`cuse/app/server.py`) serves the session's folder, its working folder and files the
  run wrote; never keys and secrets. Text to `server.file_cap`, pictures to `server.image_cap`.
- `ui/markdown.js` builds Markdown as DOM nodes; `ui/panes.js` docks modules;
  `cuse/office_text.py` reads Office files with the standard library.

## Server (`cuse/doc_view.py`, the `/file` route)

`/file?path=P` answers as before. `/file?path=P&view=1`, after the same checks, adds `kind`:

| `kind` | Files | Also in the answer |
|---|---|---|
| `text` | anything that decodes (UTF-8, or UTF-16 with its mark) | `content`, `truncated` |
| `image` | as today | `content` (data URL), `image: true` |
| `pdf` | `.pdf` with `%PDF-` in its first 1024 bytes | no content: the bytes come from `&raw=1` |
| `doc` | `.docx`, `.docm` | `blocks` |
| `sheet` | `.xlsx`, `.xlsm`, `.csv`, `.tsv` | `sheets` |
| `binary` | a file with a NUL byte that is none of these, or one that is damaged or too big to unpack | `why`, one plain sentence |

- `&raw=1` gives the bytes of a PDF only (415 for anything else): `application/pdf`, `nosniff`,
  `Content-Disposition: attachment`, `Cache-Control: no-store`. Over `server.doc_cap` (new in
  `cuse/limits.py`, 50 MB; `DOC_CAP` in `server.py` is its default): 413 with a plain sentence.
- The phone gets no raw PDF (403): its masking of secrets cannot read one.
- `blocks`: `{"t":"h","level":1-6,"runs"}`, `{"t":"p","runs"}`, `{"t":"li","level":0-,"ordered":bool,"runs"}`,
  `{"t":"table","rows":[[runs, ...], ...]}`, `{"t":"img","src":data URL,"alt"}` (`src` is `""` for a picture that cannot
  be shown: linked, too big, or of a kind the page cannot draw; the viewer says so). A run is
  `{"s":text}` with `"b"`, `"i"`, `"u"`, `"x"` (struck) set to `true` only when so, and `"href"`
  for http, https and mailto links only. Blocks keep the document's order; a table's text is not
  repeated outside it. Deleted tracked text is left out.
- `sheets`: `[{"name", "rows": [[text, ...], ...], "more": bool}]`. Rows and columns keep their
  place (a gap is `""`); hidden sheets are left out. A cell shows its saved value as a person sees
  it: a date format as `YYYY-MM-DD` (with `HH:MM` when the format has a time), a percent format as
  `12.5%`, a number rounded to the decimals of its format, a whole number without `.0`, a formula with no saved value as the formula. At most 5,000 rows and 200 columns a sheet, else `more`.
- The XML limits of `office_text.py` hold (`MAX_PART`, `TooLarge`): a zip bomb is `binary`.

## The Document module (`views/doc.js`, `views/docbody.js`, `doc.css`)

- A module `doc`, "Document", Ctrl+7, closed by default. Opening a file reveals it on the right at a
  readable width; the conversation keeps its 560 px. The composer stays usable while reading.
- **Tabs**: one per open file, per task; opening an open file shows its tab. Middle click or x closes.
- **No file open**: the run's files, grouped by folder, newest first, each opening here. Pictures
  cuse took of the screen are left out. A run without files says what will appear there.
- What counts as the run's: what the file tools wrote, what it backed up, what a command is recorded to have
  created, and a file of the working folder that a command or a program named (in its text or output)
  and that was written since the task began (`Runs.artifacts`). A file it only read is not listed.
- **Bar**: name, folder in the tooltip, then only what fits the file: Rendered | Source (Markdown),
  page n of m and zoom (PDF), sheet names (workbook), wrap (text), Find, Copy, Show in folder, Expand.
- **Expand** fills the workspace; Esc or the button goes back.
- **Find** (Ctrl+F while the module has focus): count, next, previous.
- **Live**: when the run changes an open file it is read again, keeping the place in it.
- `openPreview` hands the file to the viewer set with `setViewer(fn)`; a modal sheet that opens a
  file closes first. The old look (`classic/`) sets none: it keeps the drawer, with the same
  renderers (`drawDoc(box, sid, path)` in `views/docbody.js`).

## Renderers

- Markdown through `md()`; front matter as a quiet block; fenced code coloured. Links as in the thread.
- Text and code with line numbers that are not part of a selection. `ui/highlight.js`:
  `langOf(name)` and `highlight(text, lang)`, one array of `{s, k}` per line, `k` one of `''`,
  `com`, `str`, `num`, `key`, `typ`, `fn`, `tag`. Table-driven, no library. A name it does not know
  is plain. Joined, the pieces are always the text exactly. Colours reuse the `--tok-*` family.
- PDF through pdf.js (Apache-2.0), vendored in `ui/vendor/pdfjs/`, loaded only when a PDF opens.
  Its parser runs in the page's worker, never in the server. Pages draw as they come into sight;
  text can be selected and found; no scripts, forms or XFA; links are http, https and mailto only.
  `ui/pdfview.js`: `openPdf(box, bytes, { onPage, onError })` returns a promise of
  `{ pages, page(), goTo(n), zoom(), setZoom(z | 'width'), find(text) -> count, next(), prev(), pageOf(node), destroy() }`.
- Word on a reading column; sheets as a table with fixed row and column headers.

## Ask cuse

Selecting text in the viewer offers "Ask cuse". It puts a quote into the task's message box at the
cursor and never sends it. `ui/docquote.js` `quoteFor({name, where, text})`:

    From `notes.md`, lines 3-5:
    > first line
    > second line

`where` is `line 3`, `lines 3-5`, `page 2` or `''`. Over 2,000 characters the text is cut and ends
with `…`.

## As built (26 Dec 2026)

- The module asks for 640 px. With room it takes a column of its own; else it stands on top of the right dock,
  whose modules fold to their headers until it closes (`openWide` in `ui/panes.js`). A window too narrow
  for a dock opens the file large at once.
- 'width' in the PDF view stops at 150%, so a page on a wide screen stays a page.
- While a document is large, a digit does not answer the approval it covers.
- A quoted line in the message box runs no `/command`.
- `packaging/minify_ui.ps1` copies `doc.css`, `pdf.css` and `vendor/pdfjs` into a release.
- Liberation Sans is not shipped (GPL with exceptions): such text uses a font of the PC.

## Safety

Everything in a document is untrusted. Text goes in as text nodes, never `innerHTML`; no picture or
font is fetched from the network; no link that is not http, https or mailto; a document runs no code.
Keys and secrets stay refused by `/file`. No tier-1 file changes.

## Not doing

Editing, a file browser over whole folders, PowerPoint, notebooks, rendered HTML, printing.

## Build order

1. `cuse/doc_view.py`, the route, the limit (`coder`).
2. The module, its panes entry, text, Markdown, Word, sheets, `docquote.js`, the mock (app UX agent).
3. `highlight.js`, `pdfview.js`, the vendored pdf.js and its notice (app UX agent).

## Done when

- `tests/harness/test_doc_view.py` and `tests/harness/test_ui_docview.py` pass.
- The mock shows each kind of file, dark and light, Frames and Steps, docked and expanded, and the
  loading, empty, error, cut and very long states, with no rule of the design system broken.
- A real PDF, a real Word file and a real workbook open in the real app.

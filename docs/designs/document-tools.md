# Document tools: convert, render, recalculate (7 Dec 2026)

compare-four row 96 ("finish real tasks: preview documents, sheets, HTML, code and PDF"): cuse
could show a diff and read a document's text (`read_document`, OCR), but it could not turn a
document into another format, look at a page as a picture, or get a spreadsheet's formulas
worked out. These tools do that with converters the PC has (LibreOffice, pandoc) and one
optional library.

## Tools (toolset `documents`, off until turned on, like `media`)

- **`convert_document {path, to, out?}`**: one file into another format (`to` is an extension:
  pdf, docx, odt, html, md, txt, xlsx, csv, pptx, png and so on). The output goes into the
  working folder (`out`, default the input's name with the new extension). The tool picks the
  converter:
  1. pandoc, for text formats (md, rst, html, docx, odt, epub, txt, latex) when both ends are
     ones pandoc knows and the target is not pdf;
  2. LibreOffice (`soffice --headless --convert-to`), for Office and OpenDocument files, to and
     from pdf, csv and xlsx, and png of the first page;
  3. built in: csv or tsv to html (a table). Nothing else is built in.
  With no converter that can do it, the call fails and says what to install (`winget install
  JohnMacFarlane.Pandoc` or `TheDocumentFoundation.LibreOffice`; on Linux the package names).
  The tool never installs anything itself; the agent may, through the gate, as with any library.
- **`render_document {path, pages?}`**: pictures of pages for the model to look at, plus each
  page's text. PDF through `pypdfium2` (Apache-2.0, an optional library); other documents are
  first made into a PDF by LibreOffice in the session's folder. At most `documents.render_pages`
  pages a call (default 4), at `documents.render_scale` (default 1.5). The pictures go to
  `<session>/shots/` and reach the model the way screen pictures do (`data["image_path"]`), so
  only a model that sees images gets them; the page text always comes back. Without
  `pypdfium2` the call fails and says `pip install pypdfium2`.
- **`recalculate_sheet {path, save?}`**: opens a workbook (xlsx, xls, ods, csv) in LibreOffice
  with recalculation on load set to "always", and returns every sheet's values as CSV text, up
  to `documents.text_chars`. With `save: true` the recalculated workbook replaces the file
  (judged as a write; the usual copy is kept for undo). LibreOffice runs with its own profile
  folder in `<home>/documents/libreoffice-profile`, so the owner's LibreOffice settings stay as
  they are; macros stay at LibreOffice's default (they do not run).

Text that comes out of a document is untrusted, like a web page: it passes through
`browser_render.clean`.

## Office first, each engine falling back to the next (8 Dec 2026)

The owner's choice, 8 Dec. Microsoft Office does Office files
best, and it is on this PC; LibreOffice is no longer needed here. Each job tries its engines in
order and falls back to the next when one is missing or fails. The result says which engine did
the work and why each earlier one was skipped.

| Job | Engines, in order |
|---|---|
| Word, Excel or PowerPoint file to PDF | Office through COM, then LibreOffice |
| Recalculating a workbook | Excel through COM, then LibreOffice |
| PDF pages to pictures | pypdfium2, then PyMuPDF only if it is already installed (a non-PDF is made a PDF first, by the row above) |
| Text formats (md, docx, html, epub, ...) | pandoc, then python-docx for the basics (docx to md or txt, md or txt to docx: headings, paragraphs, lists) |
| Other Office conversions (docx to odt, xlsx to csv, ...) | LibreOffice, as before |
| csv or tsv to html | built in |

PyMuPDF is AGPL-3.0, which would bind the installers and the public export if they bundled it.
So pypdfium2 (Apache-2.0) comes first, and PyMuPDF is used only when the person has already
installed it: cuse never installs or bundles it, and it is not in pyproject or the installers.

**Office through COM** (`cuse/tools/office.py`, Windows only):
- The work runs in a child Python process (`python -m cuse.tools.office <job>`), so a hung
  Office dialog cannot hang the run: the parent waits at most `documents.timeout_seconds`.
- **Only its own instance.** The worker asks COM for a new instance (`DispatchEx`), finds that
  instance's process by its window (Excel `Hwnd`, PowerPoint `HWND`, Word's main window found by
  a caption the worker sets), and counts it as its own only if that process started after the
  request. PowerPoint is single-instance, so COM may hand back the owner's open PowerPoint:
  then the worker opens its file with no window, exports, and closes only that file. It never
  quits, hides or changes an instance that is not its own.
- Its own instance: no window (`Visible = False`), alerts off, macros off
  (`AutomationSecurity = msoAutomationSecurityForceDisable`, so no document's macros run,
  AutoOpen included), Excel events off, files opened read-only (a recalculation that saves opens
  read-write), not added to recent files, and links not updated. Excel started by automation
  loads no add-ins. Word and PowerPoint load the COM add-ins the owner installed: switching them
  off would change the owner's own Office settings, so cuse does not; the live check reports how
  many were connected.
- **Quitting:** the worker closes its file without saving, then quits its own instance. If that
  process is still there after 10 seconds, or the job runs out of time, the parent stops it by
  the id the worker recorded, after checking that the process with that id started at the
  recorded time. Never by name: the owner may have his own Word or Excel open.
- Excel recalculation: `CalculateFull`, then every sheet's used range as CSV; with `save: true`,
  `Save` in the workbook's own format.

## Done when (Office first)

- `test_document_tools.py`, with fakes and no Office: each job's engine order and fallback,
  and a message that names every engine tried when none works; the python-docx basics both
  ways (when python-docx is installed); `office.py`'s choice of whose instance it is (started
  after the request: its own; started before, or unknown: not); no Quit, no Visible change and
  no stop for an instance that is not its own; the stop by recorded id refused when the start
  time does not match.
- Live on this PC: render a real PDF; convert a docx and an xlsx to PDF through Office;
  recalculate an xlsx through Excel; with the owner's own Word or Excel open, it is still open
  afterwards.

## The gate

A convert reads one file and writes another; a recalculation reads one and may write it. The
tools say so with `parts` (as `move_file` does): a part with `"reads": True` is judged as a read
(credential stores refused, private and outside reads ask), the output part as a write. This is
the one gate change: `_file` treats a part marked `reads` as a read, whatever the tool's own
effect. Rendering is a read.

## Limits (Settings)

`documents.timeout_seconds` (120), `documents.render_pages` (4), `documents.render_scale` (1.5),
`documents.text_chars` (20,000), `documents.bytes` (100 MiB, the largest input).

## Done when

- `tests/harness/test_document_tools.py` passes with no network and no LibreOffice or pandoc:
  the converter choice, the built-in csv to html, the failure that names what to install, the
  output inside the working folder, a fake `soffice` and `pandoc` on the path for the command
  lines (the recalculation's profile setting included), and render with `pypdfium2` when it is
  installed.
- `test_gate.py` gains both sides of the `reads` part: a convert of a credential file is
  refused, a convert of a work file asks nothing, the output over an existing file is judged as
  an overwrite.
- Live: render a real PDF and convert a csv. LibreOffice and pandoc are not on this PC; a live
  convert and recalculation with them waits for the owner to install them.

## Review (7 Dec, second reader)

No must-fix. Taken: the convert's and the save's write part carries the call's arguments, so the
injection guard reads them; a documents tool's result is labelled by its path like a `files`
read (a file outside the working folder is "private"); the parallel same-path check walks the
parts. Left as is: `recalculate_sheet` is a write tool even without `save`, so plan mode does
not offer it.

"""Document tools: convert a file to another format, look at its pages, work out a sheet's formulas.

docs/designs/document-tools.md. Toolset "documents", off until turned on. Office first (8 Dec): Word,
Excel and PowerPoint through COM (office.py), then pandoc, python-docx or LibreOffice, each falling
back to the next; pypdfium2 (or PyMuPDF, if already installed) for page pictures. With none that
can do a job, the call fails and names every engine tried. Nothing here installs anything.
"""
from __future__ import annotations

import csv
import html
import io
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from .. import limits, platform_paths
from ..types import Context, Tool, ToolResult
from .registry import params, register

INSTALL_PANDOC = ("pandoc is not installed. Install it (Windows: winget install JohnMacFarlane.Pandoc; "
                  "Linux: the pandoc package) and try again.")
INSTALL_SOFFICE = ("LibreOffice is not installed. Install it (Windows: winget install "
                   "TheDocumentFoundation.LibreOffice; Linux: the libreoffice package) and try again.")
INSTALL_PDFIUM = "pypdfium2 is not installed. Install it (pip install pypdfium2) and try again."

# pandoc's reader and writer names for the extensions it handles.
PANDOC_IN = {"md": "markdown", "markdown": "markdown", "rst": "rst", "html": "html", "htm": "html",
             "docx": "docx", "odt": "odt", "epub": "epub", "txt": "markdown", "tex": "latex", "org": "org"}
PANDOC_OUT = {"md": "gfm", "markdown": "gfm", "rst": "rst", "html": "html", "docx": "docx", "odt": "odt",
              "epub": "epub", "txt": "plain", "tex": "latex", "org": "org"}
OFFICE_IN = {"doc", "docx", "odt", "rtf", "txt", "html", "htm", "xls", "xlsx", "ods", "csv", "ppt", "pptx",
             "odp", "odg", "wpd", "pages", "numbers", "key"}
OFFICE_OUT = {"pdf", "docx", "doc", "odt", "rtf", "txt", "html", "xlsx", "xls", "ods", "csv", "pptx", "ppt",
              "odp", "png"}
SHEETS = {"xlsx", "xls", "xlsm", "ods", "csv"}
# LibreOffice's CSV export: comma, double quote, UTF-8, from row 1, ..., every sheet (-1).
CSV_ALL_SHEETS = 'csv:Text - txt - csv (StarCalc):44,34,76,1,,0,false,true,false,false,false,-1'
RECALC_ITEMS = "".join(
    f'<item oor:path="/org.openoffice.Office.Calc/Formula/Load"><prop oor:name="{name}" oor:op="fuse">'
    f'<value>0</value></prop></item>' for name in ("OOXMLRecalcMode", "ODFRecalcMode"))


# ---------------------------------------------------------------- finding the converters

def find_pandoc() -> str | None:
    found = shutil.which("pandoc")
    if found:
        return found
    for base in (os.environ.get("LOCALAPPDATA", ""), os.environ.get("ProgramFiles", "")):
        p = Path(base) / "Pandoc" / "pandoc.exe" if base else None
        if p and p.is_file():
            return str(p)
    return None


def find_soffice() -> str | None:
    for name in ("soffice", "libreoffice"):
        found = shutil.which(name)
        if found:
            return found
    for base in (os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", "")):
        p = Path(base) / "LibreOffice" / "program" / "soffice.exe" if base else None
        if p and p.is_file():
            return str(p)
    return None


def has_pdfium() -> bool:
    try:
        import pypdfium2  # noqa: F401
        return True
    except ImportError:
        return False


def has_fitz() -> bool:
    """PyMuPDF, only when the person installed it: AGPL-3.0, so cuse never installs or bundles it."""
    try:
        import fitz  # noqa: F401
        return True
    except ImportError:
        return False


def has_docx() -> bool:
    try:
        import docx  # noqa: F401
        return True
    except ImportError:
        return False


def _ext(p: Path | str) -> str:
    return Path(p).suffix.lower().lstrip(".")


# The pairs python-docx does when pandoc is missing: the basics only.
DOCX_BASICS = {("docx", "md"), ("docx", "markdown"), ("docx", "txt"),
               ("md", "docx"), ("markdown", "docx"), ("txt", "docx")}


def plan(src_ext: str, to: str) -> list[str]:
    """The engines that may do src_ext -> to, in the order they are tried (Office first)."""
    from . import office
    if src_ext in ("csv", "tsv") and to in ("html", "htm"):
        return ["builtin"]
    engines = []
    if to == "pdf" and office.app_for(src_ext):
        engines.append("office")
    if src_ext in PANDOC_IN and to in PANDOC_OUT:
        engines.append("pandoc")
        if (src_ext, to) in DOCX_BASICS:
            engines.append("python-docx")
    if (src_ext in OFFICE_IN or src_ext == "pdf") and to in OFFICE_OUT and src_ext != to:
        engines.append("soffice")
    return engines


def choose(src_ext: str, to: str, *, pandoc: bool, soffice: bool) -> str | None:
    """The first engine of `plan` that is here, Office left out (kept for the older callers)."""
    have = {"builtin": True, "pandoc": pandoc, "soffice": soffice, "python-docx": False, "office": False}
    return next((e for e in plan(src_ext, to) if have[e]), None)


# ---------------------------------------------------------------- python-docx, the basics

def docx_to_text(path: Path, markdown: bool) -> str:
    import docx
    lines = []
    for p in docx.Document(str(path)).paragraphs:
        text, style = p.text.strip(), (p.style.name if p.style is not None else "") or ""
        if not text:
            lines.append("")
            continue
        if markdown and style.startswith("Heading") and style[7:].strip().isdigit():
            text = "#" * min(6, int(style[7:].strip())) + " " + text
        elif markdown and style.startswith("List Bullet"):
            text = "- " + text
        elif markdown and style.startswith("List Number"):
            text = "1. " + text
        lines.append(text)
    return "\n".join(lines).strip() + "\n"


def text_to_docx(text: str, out: Path) -> None:
    import re
    import docx
    doc, para = docx.Document(), []

    def flush():
        if para:
            doc.add_paragraph(" ".join(para))
            para.clear()
    for line in text.splitlines():
        s = line.strip()
        if not s:
            flush()
        elif m := re.match(r"(#{1,6})\s+(.*)", s):
            flush()
            doc.add_heading(m.group(2), level=len(m.group(1)))
        elif m := re.match(r"[-*+]\s+(.*)", s):
            flush()
            doc.add_paragraph(m.group(1), style="List Bullet")
        elif m := re.match(r"\d+[.)]\s+(.*)", s):
            flush()
            doc.add_paragraph(m.group(1), style="List Number")
        else:
            para.append(s)
    flush()
    doc.save(str(out))


# ---------------------------------------------------------------- running them

def _run(cmd: list[str], timeout: float) -> tuple[int, str]:
    """Run `cmd`; on timeout stop it and its children by their process id. (returncode, output)."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            creationflags=flags if os.name == "nt" else 0,
                            start_new_session=os.name != "nt")
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
        else:
            import signal
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                proc.kill()
        proc.communicate()
        return -1, f"stopped after {timeout:g} seconds"
    return proc.returncode, (out or b"").decode("utf-8", "replace").strip()


def _home(ctx: Context) -> Path:
    root = getattr(ctx.config, "root", None)
    return Path(root) if root else Path(tempfile.gettempdir()) / "cuse"


def _profile(ctx: Context, recalc: bool) -> Path:
    """LibreOffice's own profile folder for cuse, so the owner's settings are left alone. The
    recalculation profile says "always recalculate on load" for Excel and OpenDocument files."""
    folder = _home(ctx) / "documents" / ("libreoffice-recalc" if recalc else "libreoffice-profile")
    if recalc:
        xcu = folder / "user" / "registrymodifications.xcu"
        xcu.parent.mkdir(parents=True, exist_ok=True)
        text = xcu.read_text(encoding="utf-8") if xcu.is_file() else ""
        if "OOXMLRecalcMode" not in text:
            if "</oor:items>" in text:
                text = text.replace("</oor:items>", RECALC_ITEMS + "</oor:items>")
            else:
                text = ('<?xml version="1.0" encoding="UTF-8"?>\n<oor:items '
                        'xmlns:oor="http://openoffice.org/2001/registry" '
                        'xmlns:xs="http://www.w3.org/2001/XMLSchema" '
                        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">' + RECALC_ITEMS + "</oor:items>\n")
            xcu.write_text(text, encoding="utf-8")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _scratch(ctx: Context) -> Path:
    base = getattr(getattr(ctx, "session", None), "dir", None)
    base = Path(base) if base else _home(ctx) / "documents"
    (base / "documents").mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=f"{int(time.time() * 1000)}-", dir=base / "documents"))  # never shared


def soffice_cmd(soffice: str, profile: Path, to: str, outdir: Path, src: Path) -> list[str]:
    return [soffice, f"-env:UserInstallation={profile.resolve().as_uri()}", "--headless", "--norestore",
            "--nolockcheck", "--convert-to", to, "--outdir", str(outdir), str(src)]


def _soffice(ctx: Context, src: Path, to: str, *, recalc: bool = False) -> tuple[Path | None, str]:
    """Convert with LibreOffice into a scratch folder: (the folder, "") or (None, why not)."""
    soffice = find_soffice()
    if not soffice:
        return None, INSTALL_SOFFICE
    out = _scratch(ctx)
    code, text = _run(soffice_cmd(soffice, _profile(ctx, recalc), to, out, src),
                      limits.get(ctx.config, "documents.timeout_seconds"))
    if code != 0 or not any(out.iterdir()):
        return None, f"LibreOffice did not convert it ({text or f'exit {code}'})"
    return out, ""


INSTALL_OFFICE = "Microsoft Office (Word, Excel or PowerPoint) is not installed"
INSTALL_DOCX = "python-docx is not installed (pip install python-docx)"


def _office(ctx: Context, src: Path, kind: str, out: Path | None = None, save: bool = False
            ) -> tuple[dict | None, str]:
    """A job for Office through COM (office.py): (result, "") or (None, why not)."""
    from . import office
    app = "excel" if kind == "recalc" else office.app_for(_ext(src))
    if not app or (kind == "recalc" and _ext(src) not in office.EXCEL):
        return None, "not an Office file"
    if not office.available(app):
        return None, INSTALL_OFFICE
    scratch = _scratch(ctx)
    try:
        return office.run({"app": app, "kind": kind, "src": str(src.resolve()),
                           "out": str(out.resolve()) if out else "", "save": save},
                          float(limits.get(ctx.config, "documents.timeout_seconds")), scratch)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _make_pdf(ctx: Context, src: Path) -> tuple[Path | None, Path | None, list[str]]:
    """A PDF of an Office file in a scratch folder, Office first: (pdf, folder to remove, tried)."""
    tried = []
    folder = _scratch(ctx)
    res, why = _office(ctx, src, "pdf", out=folder / f"{src.stem}.pdf")
    if res is not None and (folder / f"{src.stem}.pdf").is_file():
        return folder / f"{src.stem}.pdf", folder, tried
    tried.append(f"office: {why}")
    shutil.rmtree(folder, ignore_errors=True)
    lo, why = _soffice(ctx, src, "pdf")
    if lo is not None and (pdf := next(lo.glob("*.pdf"), None)) is not None:
        return pdf, lo, tried
    tried.append(f"soffice: {why or 'made no PDF'}")
    return None, None, tried


def _resolve(path: str, ctx: Context) -> Path:
    from .files import resolve
    return resolve(path, ctx)


def _too_big(p: Path, ctx: Context) -> str:
    cap = limits.get(ctx.config, "documents.bytes")
    if cap and p.stat().st_size > cap:
        return f"the file is {p.stat().st_size / 1048576:.1f} MiB; the limit is {cap / 1048576:.1f} MiB"
    return ""


def _clean(text: str, ctx: Context) -> str:
    from .browser_render import clean
    text = clean(text)
    cap = limits.get(ctx.config, "documents.text_chars")
    if cap and len(text) > cap:
        text = text[:cap] + f"\n[cut: {len(text) - cap} more characters]"
    return text


# ---------------------------------------------------------------- convert

def _out_path(args: dict, ctx: Context, src: Path, to: str) -> Path:
    if str(args.get("out") or "").strip():
        return _resolve(str(args["out"]), ctx)
    return platform_paths.resolved(ctx.workdir) / f"{src.stem}.{to}"


def _to(args: dict) -> str:
    return str(args.get("to") or "").strip().lower().lstrip(".")


def csv_to_html(text: str, delimiter: str, title: str) -> str:
    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    body = []
    for i, row in enumerate(rows):
        cell = "th" if i == 0 else "td"
        body.append("<tr>" + "".join(f"<{cell}>{html.escape(c)}</{cell}>" for c in row) + "</tr>")
    return ("<!doctype html><meta charset=\"utf-8\"><title>" + html.escape(title) + "</title>\n<table>\n"
            + "\n".join(body) + "\n</table>\n")


def convert_document(args: dict, ctx: Context) -> ToolResult:
    src, to = _resolve(str(args.get("path") or ""), ctx), _to(args)
    if not src.is_file():
        return ToolResult(f"convert_document: {src} is not a file.", ok=False)
    if not to:
        return ToolResult("convert_document: say which format to convert to (to: pdf, docx, html, ...).", ok=False)
    if why := _too_big(src, ctx):
        return ToolResult(f"convert_document: {why}.", ok=False)
    out, ext = _out_path(args, ctx, src, to), _ext(src)
    engines = plan(ext, to)
    if not engines:
        return ToolResult(f"convert_document: no converter here turns .{ext} into .{to}", ok=False)
    out.parent.mkdir(parents=True, exist_ok=True)
    tried = []
    for how in engines:                 # Office first, each falling back to the next (8 Dec)
        why = _convert_with(how, ctx, src, ext, to, out)
        if not why:
            size = out.stat().st_size
            note = f" Tried first: {'; '.join(tried)}." if tried else ""
            return ToolResult(f"Converted {src.name} to {out} ({size} bytes, with {how}).{note}",
                              data={"path": str(out), "converter": how, "bytes": size, "tried": tried})
        tried.append(f"{how}: {why}")
    return ToolResult(f"convert_document: no engine could do it. {'; '.join(tried)}.", ok=False)


def _convert_with(how: str, ctx: Context, src: Path, ext: str, to: str, out: Path) -> str:
    """Convert with one engine: "" when `out` was made, else why not."""
    if how == "builtin":
        text = src.read_text(encoding="utf-8-sig", errors="replace")
        out.write_text(csv_to_html(text, "\t" if ext == "tsv" else ",", src.stem), encoding="utf-8")
        return ""
    if how == "office":
        res, why = _office(ctx, src, "pdf", out=out)
        return "" if res is not None and out.is_file() else why or "Office made no file"
    if how == "pandoc":
        pandoc = find_pandoc()
        if not pandoc:
            return INSTALL_PANDOC
        cmd = [pandoc, "-f", PANDOC_IN[ext], "-t", PANDOC_OUT[to], "-o", str(out), str(src)]
        if to in ("html", "epub"):
            cmd.insert(1, "--standalone")
        code, text = _run(cmd, limits.get(ctx.config, "documents.timeout_seconds"))
        return "" if code == 0 and out.is_file() else f"pandoc failed ({text or f'exit {code}'})"
    if how == "python-docx":
        if not has_docx():
            return INSTALL_DOCX
        try:
            if ext == "docx":
                out.write_text(docx_to_text(src, markdown=to != "txt"), encoding="utf-8")
            else:
                text_to_docx(src.read_text(encoding="utf-8-sig", errors="replace"), out)
        except Exception as e:
            return f"python-docx failed ({type(e).__name__}: {e})"
        return ""
    folder, why = _soffice(ctx, src, to)
    if folder is None:
        return why
    made = sorted(folder.iterdir(), key=lambda p: p.stat().st_mtime)[-1]
    shutil.move(str(made), str(out))
    shutil.rmtree(folder, ignore_errors=True)
    return ""


# ---------------------------------------------------------------- render

def page_numbers(spec, count: int, most: int) -> list[int]:
    """1-based pages from "2", "1-3", "1,4-5" (default the first `most`), inside 1..count."""
    spec = str(spec or "").replace(" ", "")
    if not spec:
        return list(range(1, min(count, most) + 1))
    pages: list[int] = []
    for piece in spec.split(","):
        if "-" in piece:
            a, _, b = piece.partition("-")
            lo, hi = int(a or 1), int(b or count)
            pages += range(lo, hi + 1)
        elif piece:
            pages.append(int(piece))
    seen = [p for p in dict.fromkeys(pages) if 1 <= p <= count]
    return seen[:most]


def _stack(images, width: int = 1100):
    """One picture of the pages, one under the other (one picture per call reaches the model)."""
    from PIL import Image
    scaled = []
    for im in images:
        if im.width > width:
            im = im.resize((width, max(1, round(im.height * width / im.width))))
        scaled.append(im.convert("RGB"))
    gap = 12
    out = Image.new("RGB", (max(i.width for i in scaled), sum(i.height for i in scaled) + gap * (len(scaled) - 1)),
                    "white")
    y = 0
    for im in scaled:
        out.paste(im, (0, y))
        y += im.height + gap
    return out


def _pages_pdfium(pdf: Path, spec, ctx: Context):
    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(str(pdf))
    try:
        count = len(doc)
        wanted = page_numbers(spec, count, int(limits.get(ctx.config, "documents.render_pages")))
        scale = float(limits.get(ctx.config, "documents.render_scale"))
        images, texts = [], []
        for n in wanted:
            page = doc[n - 1]
            images.append(page.render(scale=scale).to_pil())
            texts.append(f"--- page {n} of {count} ---\n" + page.get_textpage().get_text_range().strip())
        return count, wanted, images, texts
    finally:
        doc.close()


def _pages_fitz(pdf: Path, spec, ctx: Context):
    """PyMuPDF, only when already installed (AGPL-3.0: never installed or bundled by cuse)."""
    import importlib
    fitz = importlib.import_module("fitz")   # never a hard import: the server bundle must not need it
    from PIL import Image
    doc = fitz.open(str(pdf))
    try:
        count = doc.page_count
        wanted = page_numbers(spec, count, int(limits.get(ctx.config, "documents.render_pages")))
        scale = float(limits.get(ctx.config, "documents.render_scale"))
        images, texts = [], []
        for n in wanted:
            page = doc[n - 1]
            pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale))
            images.append(Image.frombytes("RGB", (pix.width, pix.height), pix.samples))
            texts.append(f"--- page {n} of {count} ---\n" + page.get_text().strip())
        return count, wanted, images, texts
    finally:
        doc.close()


def render_document(args: dict, ctx: Context) -> ToolResult:
    src = _resolve(str(args.get("path") or ""), ctx)
    if not src.is_file():
        return ToolResult(f"render_document: {src} is not a file.", ok=False)
    if why := _too_big(src, ctx):
        return ToolResult(f"render_document: {why}.", ok=False)
    renderer = "pypdfium2" if has_pdfium() else "PyMuPDF" if has_fitz() else ""
    if not renderer:
        return ToolResult(f"render_document: {INSTALL_PDFIUM}", ok=False)
    pdf, folder = src, None
    if _ext(src) != "pdf":                      # Office first, then LibreOffice (8 Dec)
        pdf, folder, tried = _make_pdf(ctx, src)
        if pdf is None:
            return ToolResult(f"render_document: no PDF could be made of it. {'; '.join(tried)}.", ok=False)
    try:
        open_pages = _pages_pdfium if renderer == "pypdfium2" else _pages_fitz
        count, wanted, images, texts = open_pages(pdf, args.get("pages"), ctx)
    except ValueError:
        return ToolResult("render_document: pages is like 2, 1-3 or 1,4-5.", ok=False)
    finally:
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)
    if not wanted:
        return ToolResult(f"render_document: the document has {count} pages.", ok=False)
    data = {"pages": wanted, "page_count": count, "renderer": renderer}
    try:
        base = Path(getattr(getattr(ctx, "session", None), "dir", None) or tempfile.gettempdir()) / "shots"
        base.mkdir(parents=True, exist_ok=True)
        path = base / f"{int(time.time() * 1000)}-document.png"
        _stack(images).save(path)
        from ..gate import made_by_tool
        made_by_tool(ctx, path)
        data.update(image_path=str(path), surface=f"document {src.name}")
    except Exception as e:                      # the text still helps without the picture
        data["image_error"] = f"{type(e).__name__}: {e}"
    text = _clean("\n".join(texts), ctx)
    note = ("A picture of the pages follows for a model that sees images." if "image_path" in data else "")
    return ToolResult(f"{src.name}: pages {', '.join(map(str, wanted))} of {count}. {note}\n{text}".strip(),
                      data=data)


# ---------------------------------------------------------------- recalculate

def recalculate_sheet(args: dict, ctx: Context) -> ToolResult:
    src = _resolve(str(args.get("path") or ""), ctx)
    if not src.is_file():
        return ToolResult(f"recalculate_sheet: {src} is not a file.", ok=False)
    if _ext(src) not in SHEETS:
        return ToolResult(f"recalculate_sheet: {src.name} is not a workbook ({', '.join(sorted(SHEETS))}).", ok=False)
    if why := _too_big(src, ctx):
        return ToolResult(f"recalculate_sheet: {why}.", ok=False)
    res, office_why = _office(ctx, src, "recalc", save=bool(args.get("save")))   # Excel first (8 Dec)
    if res is not None:
        parts = [f"--- sheet {s['name']} ---\n" + str(s.get("csv") or "").strip() for s in res.get("sheets") or []]
        saved = f" Saved the recalculated workbook over {src.name}." if res.get("saved") else ""
        text = _clean("\n".join(parts), ctx)
        return ToolResult(f"{src.name}, recalculated in Excel ({len(parts)} sheets).{saved}\n{text}",
                          data={"sheets": len(parts), "saved": bool(saved), "engine": "excel"})
    folder, why = _soffice(ctx, src, CSV_ALL_SHEETS, recalc=True)
    if folder is None:
        return ToolResult(f"recalculate_sheet: no engine could do it. excel: {office_why}; soffice: {why}.", ok=False)
    parts = []
    for f in sorted(folder.glob("*.csv")):
        name = f.stem[len(src.stem) + 1:] if f.stem.startswith(src.stem + "-") else f.stem
        parts.append(f"--- sheet {name} ---\n" + f.read_text(encoding="utf-8-sig", errors="replace").strip())
    shutil.rmtree(folder, ignore_errors=True)
    saved = ""
    if args.get("save"):
        again, why = _soffice(ctx, src, _ext(src), recalc=True)
        if again is None:
            return ToolResult(f"recalculate_sheet: the values were worked out, but saving failed: {why}.", ok=False)
        made = next(iter(sorted(again.iterdir())), None)
        if made is not None:
            shutil.copyfile(made, src)
            saved = f" Saved the recalculated workbook over {src.name}."
        shutil.rmtree(again, ignore_errors=True)
    text = _clean("\n".join(parts), ctx)
    return ToolResult(f"{src.name}, recalculated in LibreOffice ({len(parts)} sheets; excel: {office_why})."
                      f"{saved}\n{text}", data={"sheets": len(parts), "saved": bool(saved), "engine": "soffice"})


# ---------------------------------------------------------------- the gate's facts

def _read_part(p: Path) -> dict:
    return {"path": str(p), "exists": platform_paths.exists(p), "reads": True}


def convert_facts(args: dict, ctx: Context) -> dict:
    """document-tools.md: a read of the input and a write of the output, each judged as such."""
    src = _resolve(str(args.get("path") or ""), ctx)
    out = _out_path(args, ctx, src, _to(args) or "out")
    write = {"path": str(out), "exists": platform_paths.exists(out)}
    return dict(write, parts=[({}, _read_part(src)), (args, write)])     # the guard reads the args


def recalc_facts(args: dict, ctx: Context) -> dict:
    src = _resolve(str(args.get("path") or ""), ctx)
    read = _read_part(src)
    if not args.get("save"):
        return dict(read, parts=[({}, read)])
    write = {"path": str(src), "exists": platform_paths.exists(src)}
    return dict(write, parts=[({}, read), (args, write)])


def render_facts(args: dict, ctx: Context) -> dict:
    from .files import file_facts
    return file_facts(args, ctx)


register(Tool(
    name="convert_document",
    description="Convert a document to another format (pdf, docx, odt, html, md, txt, xlsx, csv, pptx, png ...) "
                "(Office first for PDF, then pandoc, python-docx or LibreOffice); the result goes into the working folder. Says what to install "
                "when no converter here can do it.",
    parameters=params({"path": {"type": "string", "description": "The file to convert."},
                       "to": {"type": "string", "description": "The format to make, as an extension: pdf, docx, html ..."},
                       "out": {"type": "string", "description": "Output file (default: same name, new extension, "
                                                                "in the working folder)."}},
                      optional=("out",)),
    run=convert_document, toolset="documents", effect="write", facts=convert_facts))

register(Tool(
    name="render_document",
    description="Look at pages of a PDF (or an Office file, through Office or LibreOffice): a picture of the pages "
                "for a model that sees images, and each page's text.",
    parameters=params({"path": {"type": "string", "description": "The document."},
                       "pages": {"type": "string", "description": "Pages, like 2, 1-3 or 1,4-5 (default the first few)."}},
                      optional=("pages",)),
    run=render_document, toolset="documents", effect="read", facts=render_facts))

register(Tool(
    name="recalculate_sheet",
    description="Work out every formula of a workbook (xlsx, xls, ods, csv) in Excel (or LibreOffice) and return each "
                "sheet's values as CSV; save=true writes the recalculated workbook back.",
    parameters=params({"path": {"type": "string", "description": "The workbook."},
                       "save": {"type": "boolean", "description": "Save the recalculated workbook over the file "
                                                                  "(default false)."}},
                      optional=("save",)),
    run=recalculate_sheet, toolset="documents", effect="write", facts=recalc_facts))

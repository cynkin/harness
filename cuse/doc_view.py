"""A document as the app's viewer draws it (docs/designs/doc-viewer.md, "Server"): `view(path)` gives
its `kind` and, for text, Word files and sheets, what is in it as plain data.

Every file is untrusted. A damaged, locked or oversized one is `binary` with one sentence, never an
error; no document type declaration (DTD) is read, so no entity expands; and what a small file
can unfold into (padding, pictures, one long text used by many cells) is bounded.
"""
from __future__ import annotations

import base64
import codecs
import csv
import io
import itertools
import math
import posixpath
import re
import zipfile
import zlib
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from xml.etree import ElementTree as ET
from xml.parsers import expat

from . import office_text
from .office_text import A, PR, R, S, W, TooLarge

WORD, BOOK, TABLE = (".docx", ".docm"), (".xlsx", ".xlsm"), (".csv", ".tsv")
MAX_ROWS, MAX_COLS = 5000, 200          # of one sheet
MAX_CELL = 32_767                       # characters: the most a spreadsheet cell holds
MAX_PADDING = 100_000                   # empty table cells that merged ones may add to a document
PICTURES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
            ".webp": "image/webp"}

NOT_TEXT = "This is not a text file, so it cannot be shown here."
DAMAGED = "This file is damaged or locked with a password, so it cannot be shown."
TOO_BIG = "This file is too big to unpack here."


def is_pdf(path: Path) -> bool:
    if path.suffix.lower() != ".pdf":
        return False
    with open(path, "rb") as f:
        return b"%PDF-" in f.read(1024)


def view(path: Path | str, cap: int | None = None, picture_cap: int | None = None) -> dict:
    """`kind` and what goes with it. `cap`: bytes read of a text, csv or tsv file; `picture_cap`:
    bytes of one picture in a Word file (None: no limit of its own)."""
    path = Path(path)
    suffix = path.suffix.lower()
    if is_pdf(path):
        return {"kind": "pdf"}
    if suffix in WORD + BOOK:
        try:
            with zipfile.ZipFile(path) as z:
                if suffix in WORD:
                    return {"kind": "doc", "blocks": _Word(z, picture_cap).read()}
                return {"kind": "sheet", "sheets": _book(z)}
        except TooLarge:
            return {"kind": "binary", "why": TOO_BIG}
        except Exception:           # zip, zlib, XML, recursion, numbers: a hostile file fails in any of them
            return {"kind": "binary", "why": DAMAGED}
    if suffix in TABLE and cap is None:
        cap = office_text.MAX_PART
    text, cut = _text(path, cap)
    if text is None:
        return {"kind": "binary", "why": NOT_TEXT}
    if suffix in TABLE:
        try:
            return {"kind": "sheet", "sheets": [_table(path, text, cut)]}
        except csv.Error:           # one field too long, as after a quote that never closes: show it as text
            pass
    return {"kind": "text", "content": text, "truncated": cut}


def _text(path: Path, cap: int | None) -> tuple[str | None, bool]:
    """The file's text up to `cap` bytes (None when it is not text), and whether it was cut there."""
    with open(path, "rb") as f:
        data = f.read() if cap is None else f.read(cap + 1)
    cut = cap is not None and len(data) > cap
    data = data[:cap]
    wide = data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))
    decoder = codecs.getincrementaldecoder("utf-16" if wide else "utf-8-sig")("replace")
    text = decoder.decode(data, final=not cut)      # a letter the cap splits is left out
    return (None if "\0" in text else text), cut


# ---- the XML parts of an Office file

def _safe(z: zipfile.ZipFile, name: str) -> str:
    """`name`, once its start shows no DTD. Office files have none; entities are how a small one explodes."""
    started = []

    def refuse(*_):
        raise ValueError("a DTD")
    parser = expat.ParserCreate()
    parser.StartDoctypeDeclHandler = refuse
    parser.StartElementHandler = lambda *_: started.append(True)
    try:
        with z.open(name) as f:
            part = office_text._Part(f, [office_text.MAX_PART])
            while not started and (data := part.read(4096)):
                parser.Parse(data)
    except (KeyError, expat.ExpatError):
        pass                        # missing or broken: the reader that asked finds out itself
    return name


def _xml(z: zipfile.ZipFile, name: str):
    return office_text._xml(z, _safe(z, name))


def _rels_name(part: str) -> str:
    folder, name = posixpath.split(part)
    return posixpath.join(folder, "_rels", name + ".rels")


def _int(value: str | None, default: int = 0) -> int:
    try:
        return int(value or "")
    except ValueError:
        return default


# ---- Word

M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
V = "{urn:schemas-microsoft-com:vml}"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
# Deleted or moved-away text, properties, and the older copy of a drawing that is there twice.
SKIP = {W + "del", W + "moveFrom", W + "pPr", W + "rPr", W + "sdtPr", W + "trPr", W + "tcPr", MC + "Fallback"}
MARKS = (("b", "b"), ("i", "i"), ("u", "u"), ("x", "strike"), ("x", "dstrike"))
OFF = ("0", "false", "off", "none")


def _val(el, tag: str) -> str | None:
    """w:val of the child `tag` of `el`; None when either is missing."""
    child = el.find(W + tag) if el is not None else None
    return child.get(W + "val") if child is not None else None


def _runs(pieces) -> list[dict]:
    """(marks, text) pieces as runs: neighbours with the same marks are one."""
    return [{"s": "".join(s for _, s in same), **marks}
            for marks, same in itertools.groupby(pieces, key=lambda piece: piece[0])]


def _pieces(runs: list[dict]) -> list[tuple[dict, str]]:
    return [({k: v for k, v in run.items() if k != "s"}, run["s"]) for run in runs]


class _Word:
    def __init__(self, z: zipfile.ZipFile, picture_cap: int | None):
        self.z = z
        self.part = next((n for n in z.namelist() if re.fullmatch(r"word/document\d*\.xml", n)), "word/document.xml")
        self.picture_cap = office_text.MAX_PART if picture_cap is None else picture_cap
        self.pictures_left = office_text.MAX_PART
        self.padding_left = MAX_PADDING
        self.alt = ""
        self.links, self.media = {}, {}
        rels = _xml(z, _rels_name(self.part))
        targets = office_text._rels(z, self.part)
        for rel in (rels.iter(PR + "Relationship") if rels is not None else ()):
            rid, target = rel.get("Id") or "", rel.get("Target") or ""
            if re.match(r"https?://|mailto:", target, re.I):
                self.links[rid] = target
            elif rel.get("TargetMode") != "External":
                self.media[rid] = targets.get(rid, "")
        styles = _xml(z, "word/styles.xml")
        self.styles = {st.get(W + "styleId"): st for st in (styles.iter(W + "style") if styles is not None else ())}
        self.formats = self._numbering()

    def read(self) -> list[dict]:
        root = _xml(self.z, self.part)
        body = root.find(W + "body") if root is not None else None
        if body is None:
            raise ValueError("no document")
        return self.blocks(body)

    def _numbering(self) -> dict[tuple[str, int], str]:
        """(numId, level) -> number format."""
        root = _xml(self.z, "word/numbering.xml")
        if root is None:
            return {}

        def levels(el) -> dict[int, str]:
            return {_int(lvl.get(W + "ilvl")): _val(lvl, "numFmt") or "decimal" for lvl in el.iter(W + "lvl")}
        abstract = {a.get(W + "abstractNumId"): levels(a) for a in root.findall(W + "abstractNum")}
        out = {}
        for num in root.findall(W + "num"):
            for level, fmt in {**abstract.get(_val(num, "abstractNumId"), {}), **levels(num)}.items():
                out[num.get(W + "numId"), level] = fmt
        return out

    # -- blocks

    def blocks(self, el) -> list[dict]:
        out = []
        for child in el:
            if child.tag == W + "p":
                out += self.paragraph(child)
            elif child.tag == W + "tbl":
                out += self.table(child)
            elif child.tag not in SKIP:             # w:sdt, w:ins, w:customXml: what they wrap
                out += self.blocks(child)
        return out

    def paragraph(self, p) -> list[dict]:
        """The paragraph, split where a picture stands in it; the text boxes tied to it follow."""
        pieces, boxes = [], []
        self.inline(p, {}, pieces, boxes)
        head, out = self.kind(p), []
        for picture, some in itertools.groupby(pieces, key=lambda piece: piece[0] is None):
            if picture:
                out += [block for _, block in some]
                continue
            runs = _runs(some)
            if any(run["s"].strip() for run in runs):
                out.append({**head, "runs": runs})
                head = {"t": "p"}                   # the text after a picture is no second heading or bullet
        return out + boxes

    def kind(self, p) -> dict:
        ppr = p.find(W + "pPr")
        level = numbering = None
        style, seen = _val(ppr, "pStyle"), set()
        if style and style not in self.styles:
            level = self.heading(style, None)
        if ppr is not None:
            numbering = ppr.find(W + "numPr")
        while style in self.styles and style not in seen:       # the style, then the ones it is based on
            seen.add(style)
            st = self.styles[style]
            own = st.find(W + "pPr")
            if level is None:
                level = self.heading(_val(st, "name") or "", _val(own, "outlineLvl"))
            if numbering is None and own is not None:
                numbering = own.find(W + "numPr")
            style = _val(st, "basedOn")
        if level is None:
            level = self.heading("", _val(ppr, "outlineLvl"))
        if level:
            return {"t": "h", "level": level}
        number = _val(numbering, "numId")
        if number and number != "0":                # 0 takes the style's numbering away
            depth = min(max(_int(_val(numbering, "ilvl")), 0), 8)
            return {"t": "li", "level": depth,
                    "ordered": self.formats.get((number, depth), "bullet") not in ("bullet", "none")}
        return {"t": "p"}

    @staticmethod
    def heading(name: str, outline: str | None) -> int | None:
        """1-6; 0 when the outline level says body text; None when neither says."""
        if m := re.fullmatch(r"heading ?([1-9])", name, re.I):
            return min(int(m[1]), 6)
        if name.lower() == "title":
            return 1
        if outline is None:
            return None
        level = _int(outline, 9)
        return min(level + 1, 6) if 0 <= level < 9 else 0

    def table(self, tbl) -> list[dict]:
        """The table, then the pictures of its cells: a cell holds runs only."""
        rows, pictures = [], []
        for tr in self.wrapped(tbl, "tr"):
            props = tr.find(W + "trPr")
            if props is not None and props.find(W + "del") is not None:
                continue
            row = self.pad(_int(_val(props, "gridBefore")))
            for tc in self.wrapped(tr, "tc"):
                row.append(self.cell(tc, pictures))
                row += self.pad(_int(_val(tc.find(W + "tcPr"), "gridSpan")) - 1)
            rows.append(row)
        return [{"t": "table", "rows": rows}, *pictures]

    def wrapped(self, el, tag: str):
        """The rows of a table or the cells of a row, those inside a content control too."""
        for child in el:
            if child.tag == W + tag:
                yield child
            elif child.tag not in SKIP:
                yield from self.wrapped(child, tag)

    def pad(self, n: int) -> list[list]:
        n = max(0, min(n, MAX_COLS, self.padding_left))
        self.padding_left -= n
        return [[] for _ in range(n)]

    def cell(self, tc, pictures: list[dict]) -> list[dict]:
        """A cell's runs: a line for each paragraph and for each row of a table inside it."""
        lines = []
        for block in self.blocks(tc):
            if block["t"] == "img":
                pictures.append(block)
            elif block["t"] == "table":
                for row in block["rows"]:
                    lines.append(self.joined([_pieces(runs) for runs in row], "\t"))
            else:
                lines.append(_pieces(block["runs"]))
        return _runs(self.joined(lines, "\n"))

    @staticmethod
    def joined(parts: list[list], mark: str) -> list[tuple[dict, str]]:
        return [piece for n, part in enumerate(parts) for piece in ([({}, mark)] if n else []) + part]

    # -- inside a paragraph

    def inline(self, el, marks: dict, pieces: list, boxes: list) -> None:
        """Adds (marks, text) and (None, picture block) to `pieces`, in order; what a text box holds
        goes to `boxes`."""
        for child in el:
            tag = child.tag
            if tag in SKIP:
                continue
            if tag in (W + "t", M + "t"):
                pieces.append((marks, child.text or ""))
            elif tag == W + "tab":
                pieces.append((marks, "\t"))
            elif tag == W + "cr" or (tag == W + "br" and child.get(W + "type") in (None, "textWrapping")):
                pieces.append((marks, "\n"))
            elif tag == W + "noBreakHyphen":
                pieces.append((marks, "-"))
            elif tag == W + "r":
                self.inline(child, {**marks, **self.marks(child.find(W + "rPr"))}, pieces, boxes)
            elif tag == W + "hyperlink":
                href = self.links.get(child.get(R + "id") or "")
                self.inline(child, {**marks, "href": href} if href else marks, pieces, boxes)
            elif tag == W + "txbxContent":
                boxes += self.blocks(child)
            elif tag == WP + "docPr":               # stands before the picture it describes
                self.alt = child.get("descr") or child.get("title") or ""
            elif tag in (A + "blip", V + "imagedata"):
                picture = self.picture(child.get(R + ("embed" if tag == A + "blip" else "id")) or "")
                pieces.append((None, picture or {"t": "img", "src": "", "alt": self.alt}))
            else:
                if tag in (W + "drawing", W + "pict"):
                    self.alt = ""
                self.inline(child, marks, pieces, boxes)

    @staticmethod
    def marks(rpr) -> dict:
        if rpr is None:
            return {}
        return {key: True for key, tag in MARKS
                if (el := rpr.find(W + tag)) is not None and el.get(W + "val") not in OFF}

    def picture(self, rid: str) -> dict | None:
        """The picture block of an embedded part, while there is room; None for any other."""
        name = self.media.get(rid, "")
        mime = PICTURES.get(posixpath.splitext(name)[1].lower())
        try:
            if not mime or self.z.getinfo(name).file_size > min(self.picture_cap, self.pictures_left):
                return None
            data = self.z.read(name)
        except (KeyError, zipfile.BadZipFile, zlib.error, EOFError):    # the words are still worth showing
            return None
        self.pictures_left -= len(data)
        return {"t": "img", "src": f"data:{mime};base64,{base64.b64encode(data).decode()}", "alt": self.alt}


# ---- sheets

# The built-in number formats that are dates, times or percents, or say how many decimals show.
BUILTIN = {1: "0", 2: "0.00", 3: "#,##0", 4: "#,##0.00", 9: "0%", 10: "0.00%", 37: "#,##0", 38: "#,##0", 39: "#,##0.00", 40: "#,##0.00", 14: "m/d/yy", 15: "d-mmm-yy", 16: "d-mmm", 17: "mmm-yy", 18: "h:mm",
           19: "h:mm:ss", 20: "h:mm", 21: "h:mm:ss", 22: "m/d/yy h:mm", 45: "mm:ss", 46: "[h]:mm:ss", 47: "mm:ss",
           **{n: "yy/m/d" for n in (*range(27, 32), 36, *range(50, 59))},       # East Asian dates and times
           **{n: "h:mm" for n in range(32, 36)}}
LAST_DAY = 2_958_465                    # 9999-12-31 as a serial number
DAYS_TO_1904 = 1462


def _format(code: str) -> str:
    """What a number format makes of a number: "date", "datetime", "time", "elapsed", "percent" or ""."""
    code = re.sub(r'"[^"]*"|\\.|_.|\*.', "", code.lower())      # quoted text, escaped and padding letters
    elapsed = re.search(r"\[(h+|m+|s+)\]", code)
    code = re.sub(r"\[[^\]]*\]", "", code).split(";")[0]        # colours, conditions, locales; the first section
    if elapsed:
        return "elapsed"
    time = re.search(r"[hs]", code)
    if re.search(r"[yd]", code) or ("m" in code and not time):
        return "datetime" if time else "date"
    return "time" if time else "percent" if "%" in code else ""


def _places(code: str) -> int | None:
    """The decimals a number format shows; None when it says none (General, 1.2E+03, fractions, thousands)."""
    code = re.sub(r'"[^"]*"|\\.|_.|\*.|\[[^\]]*\]', "", code).split(";")[0]
    m = re.fullmatch(r"[^0#?./]*[0#?][0#?,]*(?<!,)(?:\.([0#?]*))?[^0#?./,]*", code)
    return len(m[1] or "") if m and not re.search(r"[eE][+-]", code) else None


def _formats(z: zipfile.ZipFile) -> list[tuple[str, int | None]]:
    """The `_format` and the `_places` of each cell style."""
    root = _xml(z, "xl/styles.xml")
    if root is None:
        return []
    codes = {**BUILTIN, **{_int(n.get("numFmtId")): n.get("formatCode") or "" for n in root.iter(S + "numFmt")}}
    kinds = {number: (_format(code), _places(code)) for number, code in codes.items()}
    return [kinds.get(_int(xf.get("numFmtId")), ("", None)) for xfs in root.findall(S + "cellXfs") for xf in xfs]


def _number(raw: str, fmt: str, epoch_1904: bool, places: int | None = None) -> str:
    try:
        n = float(raw)
    except ValueError:
        return raw
    if not math.isfinite(n):
        return raw
    if fmt == "percent":
        return _plain(_round(n * 100, places)) + "%"
    first = 0 if epoch_1904 or fmt in ("time", "elapsed") else 1    # day 0 of the 1900 system is no date
    if fmt and first <= n <= LAST_DAY:
        return _when(n, fmt, epoch_1904)
    return raw if re.fullmatch(r"-?\d+", raw) else _plain(_round(n, places))


def _round(n: float, places: int | None) -> float:
    """`n` to so many decimals, halves away from zero, as a spreadsheet does."""
    if places is None or abs(n) >= 1e15:
        return n
    return float(Decimal(f"{n:.15g}").quantize(Decimal(1).scaleb(-min(places, 30)), ROUND_HALF_UP))


def _plain(n: float) -> str:
    """The 15 digits a spreadsheet keeps, without float noise, a needless .0 or an exponent."""
    if n and not 1e-9 <= abs(n) < 1e21:
        return f"{n:.15g}"
    text = format(Decimal(f"{n:.15g}"), "f")
    return "0" if text == "-0" else text


def _when(n: float, fmt: str, epoch_1904: bool) -> str:
    days, seconds = divmod(round(n * 86400), 86400)
    hours, minutes = seconds // 3600, seconds // 60 % 60
    if fmt == "elapsed":
        return f"{days * 24 + hours}:{minutes:02}"
    clock = f"{hours:02}:{minutes:02}"
    if fmt == "time":
        return clock
    if epoch_1904:
        days += DAYS_TO_1904
    if days == 60:                      # the 1900 system counts a 29 February that never was
        day = "1900-02-29"
    else:
        day = str(date(1899, 12, 31 if days < 60 else 30) + timedelta(min(days, LAST_DAY)))
    return f"{day} {clock}" if fmt == "datetime" else day


def _string(el) -> str:
    """A shared or inline string, without the reading aids (rPh) kept beside it."""
    return "".join(t.text or "" for part in el
                   for t in ([part] if part.tag == S + "t" else part.findall(S + "t") if part.tag == S + "r" else ()))


def _book(z: zipfile.ZipFile) -> list[dict]:
    root = _xml(z, "xl/workbook.xml")
    if root is None:
        raise ValueError("no workbook")
    _safe(z, _rels_name("xl/workbook.xml"))
    rels = office_text._rels(z, "xl/workbook.xml")
    props = root.find(S + "workbookPr")
    book = _Book(z, props is not None and props.get("date1904") in ("1", "true"))
    out = [book.sheet(sh.get("name") or "", rels.get(sh.get(R + "id") or "", ""))
           for sh in root.iter(S + "sheet") if sh.get("state") not in ("hidden", "veryHidden")]
    if book.left[0] <= 0 and not any(sheet["rows"] for sheet in out):
        raise TooLarge("sheets")
    return out


class _Book:
    def __init__(self, z: zipfile.ZipFile, epoch_1904: bool):
        self.z, self.epoch_1904 = z, epoch_1904
        self.formats = _formats(z)
        self.left = [office_text.MAX_PART]          # bytes of sheet XML still to unpack
        self.chars_left = office_text.MAX_PART      # characters still to answer with: many cells may share a text
        self.shared = []
        left = [office_text.MAX_PART]
        try:
            for si in office_text._each(z, _safe(z, "xl/sharedStrings.xml"), S + "si", left):
                self.shared.append(_string(si)[:MAX_CELL])
        except KeyError:
            pass
        except ET.ParseError:
            if left[0] > 0:
                raise                               # broken; when only too long, a cell past the end says so

    def sheet(self, name: str, part: str) -> dict:
        rows, last, more = [], 0, False
        try:
            for row in office_text._each(self.z, _safe(self.z, part), S + "row", self.left):
                last = max(_int(row.get("r")), last + 1)
                cells, wide = self.row(row)
                more = more or wide
                if not cells:
                    continue
                if last > MAX_ROWS or self.chars_left <= 0:
                    more = True
                    break
                rows += [[] for _ in range(last - 1 - len(rows))]
                rows.append(cells)
        except KeyError:
            pass                                    # a part that is not there
        except ET.ParseError:
            if self.left[0] > 0:
                raise
            more = True
        return {"name": name, "rows": rows, "more": more}

    def row(self, row) -> tuple[list[str], bool]:
        """The cells at their columns, none empty at the end, and whether some lie past MAX_COLS."""
        cells, col, wide = [], 0, False
        for c in row.findall(S + "c"):
            col = _column(c.get("r") or "") or col + 1
            text = self.cell(c)
            if not text:
                continue
            if col > MAX_COLS:
                wide = True
                continue
            self.chars_left -= len(text)
            cells += [""] * (col - len(cells))
            cells[col - 1] = text
        return cells, wide

    def cell(self, c) -> str:
        v, kind = c.find(S + "v"), c.get("t")
        if kind == "inlineStr":
            inline = c.find(S + "is")
            return _string(inline)[:MAX_CELL] if inline is not None else ""
        raw = (v.text or "")[:MAX_CELL] if v is not None else ""
        if not raw:                                 # a formula nobody has worked out yet: the formula
            f = c.find(S + "f")
            return f"={f.text}"[:MAX_CELL] if f is not None and f.text else ""
        if kind in ("str", "e"):
            return raw
        if kind == "s":
            n = _int(raw, -1)
            return self.shared[n] if 0 <= n < len(self.shared) else "(text not read)"
        if kind == "b":
            return "TRUE" if raw == "1" else "FALSE"
        style = _int(c.get("s"))
        fmt, places = self.formats[style] if 0 <= style < len(self.formats) else ("", None)
        if kind == "d":                             # a date kept as ISO 8601 text
            return raw[:10] if fmt == "date" else raw[:16].replace("T", " ")
        return _number(raw, fmt, self.epoch_1904, places)


def _column(ref: str) -> int:
    """The column number of "C7", 3; 0 when the reference names none."""
    m, n = re.match(r"([A-Z]{1,3})\d", ref), 0
    for letter in m[1] if m else "":
        n = n * 26 + ord(letter) - 64
    return n


def _table(path: Path, text: str, cut: bool) -> dict:
    """A csv or tsv file as one sheet. The last row of a cut file may be half a row: it is left out."""
    rows, more = [], cut
    mark = "\t" if path.suffix.lower() == ".tsv" else _separator(text)
    for row in csv.reader(io.StringIO(text, newline=""), delimiter=mark):
        if len(rows) == MAX_ROWS:
            return {"name": path.stem, "rows": rows, "more": True}
        more = more or len(row) > MAX_COLS
        rows.append(row[:MAX_COLS])
    return {"name": path.stem, "rows": rows[:-1] if cut else rows, "more": more}


def _separator(text: str) -> str:
    """The mark that parts the first row most often, quoted text aside; a comma when none does."""
    lines = re.sub(r'"[^"]*"', "", text[:65536]).strip().splitlines()
    return max(",;\t|", key=(lines[0] if lines else "").count)

"""Office files (.docx, .xlsx, .pptx) as plain text, with the standard library only.

What a reader needs to judge the file, not just its words: each Word paragraph with its style
("[Heading 1] Trip notes") and list marks, each spreadsheet cell with its address, formula and
saved value ("A4: =SUM(B1:B3) -> 1950"), each slide's text. The finish check shows this in place
of "a binary file" (verify.py), and read_file returns it for .xlsx and .pptx.
"""
from __future__ import annotations

import posixpath
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

KINDS = (".docx", ".docm", ".xlsx", ".xlsm", ".pptx")
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PR = "{http://schemas.openxmlformats.org/package/2006/relationships}"
MAX_CELLS = 2000
MAX_PART = 32_000_000       # bytes of unpacked XML read at most: a part, all the slides, or all the sheets


class TooLarge(ValueError):
    """More XML than is worth unpacking (a huge export, a zip bomb): the file stays a binary one."""


class _Part:
    """A part of the file, unpacked as it is read and only while `left[0]` bytes remain."""

    def __init__(self, f, left: list[int]):
        self.f, self.left = f, left

    def read(self, n: int = -1) -> bytes:
        want = self.left[0] if n < 0 else min(n, self.left[0])
        data = self.f.read(want) if want > 0 else b""
        self.left[0] -= len(data)
        return data


def _each(z: zipfile.ZipFile, name: str, tag: str, left: list[int]):
    """Each `tag` element of a part, read as it goes and dropped after. A part that is missing or
    broken, or that runs out of `left`, raises KeyError or ET.ParseError after what was read."""
    with z.open(name) as f:
        for _, el in ET.iterparse(_Part(f, left)):
            if el.tag == tag:
                yield el
                el.clear()


def _xml(z: zipfile.ZipFile, name: str):
    try:
        if z.getinfo(name).file_size > MAX_PART:
            raise TooLarge(name)
        return ET.fromstring(z.read(name))
    except (KeyError, ET.ParseError):
        return None


def _rels(z: zipfile.ZipFile, part: str) -> dict[str, str]:
    """Relationship id -> the part it points at, for `part` (e.g. xl/workbook.xml)."""
    folder, name = posixpath.split(part)
    root = _xml(z, posixpath.join(folder, "_rels", name + ".rels"))
    out = {}
    for rel in (root if root is not None else ()):
        target = rel.get("Target") or ""
        out[rel.get("Id") or ""] = target.lstrip("/") if target.startswith("/") else \
            posixpath.normpath(posixpath.join(folder, target))
    return out


def _docx(z: zipfile.ZipFile) -> str:
    names = {}
    styles = _xml(z, "word/styles.xml")
    for st in (styles.iter(W + "style") if styles is not None else ()):
        n = st.find(W + "name")
        names[st.get(W + "styleId") or ""] = n.get(W + "val") if n is not None else ""
    body = _xml(z, "word/document.xml")
    if body is None:
        return ""
    lines = []
    for p in body.iter(W + "p"):
        text = "".join((t.text or "") if t.tag == W + "t" else "\t"
                       for t in p.iter() if t.tag in (W + "t", W + "tab"))
        if not text.strip():
            continue
        ppr = p.find(W + "pPr")
        style, listed = "", False
        if ppr is not None:
            ps = ppr.find(W + "pStyle")
            if ps is not None:
                sid = ps.get(W + "val") or ""
                style = names.get(sid) or sid
            listed = ppr.find(W + "numPr") is not None
        style = style or "Normal"
        style = style[:1].upper() + style[1:]           # "heading 1" as Word shows it: Heading 1
        mark = f"[{style}{', list item' if listed else ''}]"
        lines.append(f"{mark} {text.strip()}")
    return "\n".join(lines)


def _col_row(ref: str) -> tuple[str, int]:
    m = re.match(r"([A-Z]+)(\d+)", ref or "")
    return (m.group(1), int(m.group(2))) if m else ("", 0)


def _xlsx(z: zipfile.ZipFile) -> str:
    shared = []
    try:
        for si in _each(z, "xl/sharedStrings.xml", S + "si", [MAX_PART]):
            shared.append("".join(t.text or "" for t in si.iter(S + "t")))
    except (KeyError, ET.ParseError):
        pass                                # what was read stands; a cell past it says so
    book = _xml(z, "xl/workbook.xml")
    if book is None:
        return ""
    rels = _rels(z, "xl/workbook.xml")
    out, cells, left = [], 0, [MAX_PART]
    for sh in book.iter(S + "sheet"):
        part = rels.get(sh.get(R + "id") or "", "")
        out.append(f"Sheet \"{sh.get('name')}\":")
        try:
            for row in _each(z, part, S + "row", left):
                parts = [cell for c in row.findall(S + "c") if (cell := _cell(c, shared))]
                cells += len(parts)
                if parts:
                    out.append("  " + " | ".join(parts))
                if cells >= MAX_CELLS:
                    out.append(f"  ...(stopped after {MAX_CELLS} cells)")
                    return "\n".join(out)
        except (KeyError, ET.ParseError):
            if left[0] <= 0:
                out.append("  ...(stopped: too large to read whole)")
                return "\n".join(out)
            out.append("  (not readable)")
    return "\n".join(out)


def _cell(c, shared: list[str]) -> str:
    """One cell as "A4: =SUM(B1:B3) -> 1950"; "" when it is empty."""
    f, v = c.find(S + "f"), c.find(S + "v")
    kind = c.get("t") or ""
    value = v.text if v is not None and v.text is not None else ""
    if kind == "s" and value.isdigit():
        value = shared[int(value)] if int(value) < len(shared) else "(text not read)"
    elif kind == "inlineStr":
        value = "".join(t.text or "" for t in c.iter(S + "t"))
    elif kind == "b":
        value = "TRUE" if value == "1" else "FALSE"
    formula = f.text if f is not None and f.text else ("(shared formula)" if f is not None else "")
    if not value and not formula:
        return ""
    return f"{c.get('r')}: " + (f"={formula} -> {value or '(no saved value)'}" if formula else value)


def _pptx(z: zipfile.ZipFile) -> str:
    def number(name: str) -> int:
        m = re.search(r"(\d+)\.xml$", name)
        return int(m.group(1)) if m else 0
    slides = sorted((n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)), key=number)
    if sum(z.getinfo(n).file_size for n in slides) > MAX_PART:
        raise TooLarge("slides")
    out = []
    for name in slides:
        root = _xml(z, name)
        if root is None:
            continue
        paras = []
        for p in root.iter(A + "p"):
            t = "".join(r.text or "" for r in p.iter(A + "t")).strip()
            if t:
                paras.append(t)
        out.append(f"Slide {number(name)}: " + " / ".join(paras))
    return "\n".join(out)


def text(path: Path | str) -> str | None:
    """The file as described above, or None when it is not an Office file this reads, or one too
    large to unpack (MAX_PART)."""
    p = Path(path)
    suffix = p.suffix.lower()
    if suffix not in KINDS:
        return None
    try:
        with zipfile.ZipFile(p) as z:
            if suffix in (".docx", ".docm"):
                return _docx(z)
            if suffix in (".xlsx", ".xlsm"):
                return _xlsx(z)
            return _pptx(z)
    except (OSError, zipfile.BadZipFile, ValueError, RuntimeError):
        return None

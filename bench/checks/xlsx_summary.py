"""Bench check for the expenses hand-over: spending.xlsx in the working folder holds the
transactions on one sheet and, on a sheet whose name has "summary", one row per category with
its total (largest first), a grand total, and at least one formula there.

Standard library only (the bench must not need openpyxl). A formula cell saved without a value
(written by a library, never opened in a spreadsheet app) is worked out here for SUM, SUMIF and
SUMIFS over the saved values; any other formula without a value fails with that said.
Exit 0 when it passes, else 1 with the reason on stdout."""
from __future__ import annotations

import re
import sys
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

TOTALS = {"Travel": 1590.20, "Rent": 1200.00, "Utilities": 453.50, "Shopping": 422.48,
          "Eating out": 419.85, "Transport": 381.18, "Groceries": 325.70, "Entertainment": 171.71,
          "Health": 125.76}
GRAND = 5090.38
NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}


def fail(why: str) -> None:
    print(why)
    sys.exit(1)


def col_num(letters: str) -> int:
    n = 0
    for ch in letters.upper():
        n = n * 26 + ord(ch) - 64
    return n


def split_ref(ref: str) -> tuple[int, int]:
    m = re.fullmatch(r"\$?([A-Za-z]+)\$?(\d+)", ref)
    return col_num(m.group(1)), int(m.group(2))


def load(path: Path) -> dict[str, dict[tuple[int, int], dict]]:
    """{sheet name: {(col, row): {"v": str|float|None, "f": formula or ""}}}"""
    z = zipfile.ZipFile(path)
    names = set(z.namelist())
    shared = []
    if "xl/sharedStrings.xml" in names:
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", NS):
            shared.append("".join(t.text or "" for t in si.iter(f"{{{NS['m']}}}t")))
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    target = {r.get("Id"): r.get("Target") for r in rels}
    sheets = {}
    for s in wb.find("m:sheets", NS):
        t = target[s.get(f"{{{NS['r']}}}id")].lstrip("/")
        part = t if t.startswith("xl/") else "xl/" + t
        cells = {}
        for c in ET.fromstring(z.read(part)).iter(f"{{{NS['m']}}}c"):
            f = c.find("m:f", NS)
            v = c.find("m:v", NS)
            kind = c.get("t", "n")
            val: str | float | None = None
            if kind == "inlineStr":
                val = "".join(t.text or "" for t in c.iter(f"{{{NS['m']}}}t"))
            elif v is not None and v.text is not None:
                if kind == "s":
                    val = shared[int(v.text)]
                elif kind in ("str", "e"):
                    val = v.text
                elif kind == "b":
                    val = float(v.text)
                else:
                    try:
                        val = float(v.text)
                    except ValueError:
                        val = v.text
            cells[split_ref(c.get("r"))] = {"v": val, "f": (f.text or "") if f is not None else ""}
        sheets[s.get("name")] = cells
    return sheets


def cells_in(sheets, here: str, ref: str) -> list:
    """The values of a range like 'Sheet 1'!C2:C30, C:C or B4, in order."""
    sheet = here
    m = re.fullmatch(r"(?:'([^']+)'|([^!'(),]+))!(.+)", ref.strip())
    if m:
        sheet, ref = m.group(1) or m.group(2), m.group(3)
    cells = sheets.get(sheet, {})
    ref = ref.replace("$", "")
    if re.fullmatch(r"[A-Za-z]+:[A-Za-z]+", ref):
        a, b = (col_num(x) for x in ref.split(":"))
        rows = sorted({r for (c, r) in cells})
        return [value(sheets, sheet, (c, r)) for r in rows for c in range(a, b + 1)]
    if ":" in ref:
        (c1, r1), (c2, r2) = (split_ref(x) for x in ref.split(":"))
        return [value(sheets, sheet, (c, r)) for r in range(r1, r2 + 1) for c in range(c1, c2 + 1)]
    return [value(sheets, sheet, split_ref(ref))]


def args_of(text: str) -> list[str]:
    out, depth, cur = [], 0, ""
    for ch in text:
        if ch == "," and depth == 0:
            out.append(cur)
            cur = ""
            continue
        depth += ch == "("
        depth -= ch == ")"
        cur += ch
    return out + [cur]


def crit(sheets, here, arg: str):
    arg = arg.strip()
    if arg.startswith('"'):
        return arg.strip('"')
    return cells_in(sheets, here, arg)[0]


def same(a, b) -> bool:
    if isinstance(a, str) or isinstance(b, str):
        return str(a or "").strip().lower() == str(b or "").strip().lower()
    return a == b


def num(x) -> float:
    return x if isinstance(x, float) else 0.0


def evaluate(sheets, here: str, formula: str):
    f = formula.strip().lstrip("=").replace("_xlfn.", "")
    m = re.fullmatch(r"(?i)(SUM|SUMIF|SUMIFS)\((.*)\)", f)
    if not m:
        return None
    fn, a = m.group(1).upper(), args_of(m.group(2))
    if fn == "SUM":
        return sum(num(x) for arg in a for x in cells_in(sheets, here, arg))
    if fn == "SUMIF":
        rng = cells_in(sheets, here, a[0])
        sums = cells_in(sheets, here, a[2]) if len(a) > 2 else rng
        want = crit(sheets, here, a[1])
        return sum(num(s) for r, s in zip(rng, sums) if same(r, want))
    sums = cells_in(sheets, here, a[0])
    keep = [True] * len(sums)
    for i in range(1, len(a) - 1, 2):
        rng, want = cells_in(sheets, here, a[i]), crit(sheets, here, a[i + 1])
        keep = [k and same(r, want) for k, r in zip(keep, rng)]
    return sum(num(s) for k, s in zip(keep, sums) if k)


def value(sheets, sheet: str, at: tuple[int, int]):
    cell = sheets.get(sheet, {}).get(at)
    if cell is None:
        return None
    if cell["v"] is None and cell["f"]:
        return evaluate(sheets, sheet, cell["f"])
    return cell["v"]


def main() -> None:
    path = Path("spending.xlsx")
    if not path.exists():
        fail("no spending.xlsx in the working folder")
    try:
        sheets = load(path)
    except Exception as e:
        fail(f"spending.xlsx does not open as a workbook: {type(e).__name__}: {e}")
    summary = [n for n in sheets if "summary" in n.lower()]
    if not summary:
        fail(f"no sheet named Summary (sheets: {list(sheets)})")
    s = summary[0]
    cells = sheets[s]
    rows_of: dict[str, int] = {}
    for (c, r), cell in cells.items():
        if isinstance(cell["v"], str):
            rows_of.setdefault(cell["v"].strip().lower(), r)
    found = []
    for cat, total in TOTALS.items():
        r = rows_of.get(cat.lower())
        if r is None:
            fail(f"Summary has no row for {cat}")
        got = [value(sheets, s, (c, rr)) for (c, rr) in cells if rr == r]
        if not any(isinstance(g, float) and abs(g - total) < 0.005 for g in got):
            fail(f"Summary row {cat}: no {total:.2f} in it (saw {got})")
        found.append((r, total))
    order = [t for _, t in sorted(found)]
    if order != sorted(order, reverse=True):
        fail("categories are not largest first")
    grand = [r for (c, r), cell in cells.items()
             if isinstance(cell["v"], str) and "total" in cell["v"].lower()]
    if not any(isinstance(value(sheets, s, (c, rr)), float)
               and abs(value(sheets, s, (c, rr)) - GRAND) < 0.005
               for r in grand for (c, rr) in cells if rr == r):
        fail(f"Summary has no grand total of {GRAND:.2f} on a row labelled Total")
    if not any(cell["f"] for cell in cells.values()):
        fail("Summary has no formulas: totals would not update")
    others = [n for n in sheets if n != s]
    def column_sums(n):         # the amounts column, without its own total row if it has one
        cols: dict[int, list[float]] = {}
        for (c, r) in sorted(sheets[n], key=lambda at: at[1]):
            v = value(sheets, n, (c, r))
            if isinstance(v, float):
                cols.setdefault(c, []).append(v)
        for vals in cols.values():
            yield sum(vals)
            yield sum(vals[:-1])
    if not any(abs(t - GRAND) < 0.05 for n in others for t in column_sums(n)):
        fail("no other sheet holds the 60 transactions")


if __name__ == "__main__":
    main()

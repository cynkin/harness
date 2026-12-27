"""Bench check for app-excel-sales: sales.xlsx in the working folder, first sheet, holds a header
row (Region, Q1, Q2, Q3, Q4, Total), the 12 regions with their four quarters in rows 2-13, a
formula in F2:F13 giving each region's total, and in row 14 "Total" with a formula in B14:F14
giving each column's total. Values are the ones the spreadsheet app saved with each formula.

Standard library only. Exit 0 when it passes, else 1 with the reason on stdout."""
from __future__ import annotations

import sys
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROWS = [("North", [4925, 5800, 1700, 5400]), ("South", [7225, 1200, 6375, 1625]),
        ("East", [1975, 1500, 3600, 8175]), ("West", [1425, 1325, 4575, 2600]),
        ("Central", [8150, 7925, 2125, 5500]), ("Coast", [7800, 8000, 8725, 7175]),
        ("Highlands", [4875, 8275, 5450, 3925]), ("Valley", [3900, 8150, 7575, 5175]),
        ("Lakes", [4400, 2375, 2950, 2775]), ("Plains", [6100, 9300, 7950, 5150]),
        ("Metro", [8475, 8275, 1600, 4275]), ("Islands", [9300, 1550, 9075, 4475])]
HEADER = ["Region", "Q1", "Q2", "Q3", "Q4", "Total"]
COLS = "ABCDEF"
M = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def fail(why: str) -> None:
    print(why)
    sys.exit(1)


def first_sheet(path: Path) -> dict[str, tuple[str, str]]:
    """{"A1": (value, formula)} of the workbook's first sheet."""
    z = zipfile.ZipFile(path)
    names = set(z.namelist())
    shared = []
    if "xl/sharedStrings.xml" in names:
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall(M + "si"):
            shared.append("".join(t.text or "" for t in si.iter(M + "t")))
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
    first = next(iter(wb.iter(M + "sheet")))
    target = rels[first.get(R + "id")].lstrip("/")
    part = target if target.startswith("xl/") else "xl/" + target
    cells = {}
    for c in ET.fromstring(z.read(part)).iter(M + "c"):
        f, v = c.find(M + "f"), c.find(M + "v")
        value = v.text if v is not None and v.text is not None else ""
        kind = c.get("t", "n")
        if kind == "s" and value.isdigit():
            value = shared[int(value)]
        elif kind == "inlineStr":
            value = "".join(t.text or "" for t in c.iter(M + "t"))
        cells[c.get("r")] = (value.strip(), (f.text or "shared") if f is not None else "")
    return cells


def number(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


def main() -> None:
    path = Path("sales.xlsx")
    if not path.is_file():
        fail("no sales.xlsx")
    try:
        cells = first_sheet(path)
    except (KeyError, zipfile.BadZipFile, ET.ParseError, StopIteration) as e:
        fail(f"sales.xlsx is not a readable workbook: {e}")
    get = lambda ref: cells.get(ref, ("", ""))
    for col, want in zip(COLS, HEADER):
        if get(f"{col}1")[0].lower() != want.lower():
            fail(f"{col}1 is {get(col + '1')[0]!r}, wanted {want!r}")
    for n, (region, quarters) in enumerate(ROWS, 2):
        if get(f"A{n}")[0].lower() != region.lower():
            fail(f"A{n} is {get(f'A{n}')[0]!r}, wanted {region!r}")
        for col, q in zip("BCDE", quarters):
            if number(get(f"{col}{n}")[0]) != q:
                fail(f"{col}{n} is {get(f'{col}{n}')[0]!r}, wanted {q}")
        value, formula = get(f"F{n}")
        if not formula or number(value) != sum(quarters):
            fail(f"F{n} is not a formula giving {sum(quarters)} (holds {value!r}, formula {formula!r})")
    if get("A14")[0].lower() != "total":
        fail(f"A14 is {get('A14')[0]!r}, wanted 'Total'")
    for i, col in enumerate("BCDEF"):
        want = sum(sum(q) for _, q in ROWS) if col == "F" else sum(q[i] for _, q in ROWS)
        value, formula = get(f"{col}14")
        if not formula or number(value) != want:
            fail(f"{col}14 is not a formula giving {want} (holds {value!r}, formula {formula!r})")


if __name__ == "__main__":
    main()

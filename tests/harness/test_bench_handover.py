"""The hand-over tasks' checks (bench/checks/*.py): a right answer passes, near misses fail."""
from __future__ import annotations

import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

CHECKS = Path(__file__).resolve().parents[2] / "bench" / "checks"
def _task_rows() -> list[tuple[str, float]]:
    """The hand-over task's own transactions.csv, as (category, amount)."""
    import csv
    import io
    import tomllib
    tasks = tomllib.loads((CHECKS.parent / "harness_tasks.toml").read_text(encoding="utf-8"))["task"]
    task = next(t for t in tasks if t["id"] == "handover-excel-expenses")
    return [(r["Category"], float(r["Amount"])) for r in csv.DictReader(io.StringIO(task["files"]["transactions.csv"]))]


TX = _task_rows()
_TOTALS = {}
for _c, _a in TX:
    _TOTALS[_c] = round(_TOTALS.get(_c, 0) + _a, 2)
ORDER = sorted(_TOTALS, key=lambda c: -_TOTALS[c])
GRAND = round(sum(_TOTALS.values()), 2)


def run(script: str, cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(CHECKS / script)], cwd=cwd, capture_output=True,
                          text=True, timeout=60)


def _cell(ref: str, v=None, f: str = "") -> str:
    if isinstance(v, str):
        return f'<c r="{ref}" t="inlineStr"><is><t>{v}</t></is></c>'
    inner = (f"<f>{f}</f>" if f else "") + (f"<v>{v}</v>" if v is not None else "")
    return f'<c r="{ref}">{inner}</c>'


def _sheet(rows: list[list[str]]) -> str:
    body = "".join(f'<row r="{i}">{"".join(r)}</row>' for i, r in enumerate(rows, 1))
    return ('<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f"<sheetData>{body}</sheetData></worksheet>")


def write_xlsx(path: Path, sheets: dict[str, str]) -> None:
    m = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    r = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    names = list(sheets)
    wb = (f'<workbook xmlns="{m}" xmlns:r="{r}"><sheets>'
          + "".join(f'<sheet name="{n}" sheetId="{i}" r:id="rId{i}"/>' for i, n in enumerate(names, 1))
          + "</sheets></workbook>")
    rels = ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(f'<Relationship Id="rId{i}" Type="{r}/worksheet" Target="worksheets/sheet{i}.xml"/>'
                      for i, _ in enumerate(names, 1)) + "</Relationships>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("xl/workbook.xml", wb)
        z.writestr("xl/_rels/workbook.xml.rels", rels)
        for i, n in enumerate(names, 1):
            z.writestr(f"xl/worksheets/sheet{i}.xml", sheets[n])


def tx_sheet() -> str:
    rows = [[_cell("A1", "Category"), _cell("B1", "Amount")]]
    rows += [[_cell(f"A{i}", c), _cell(f"B{i}", a)] for i, (c, a) in enumerate(TX, 2)]
    return _sheet(rows)


def summary(order=ORDER, cached=True, formulas=True) -> str:
    totals = {c: round(sum(a for cc, a in TX if cc == c), 2) for c in ORDER}
    rows = [[_cell("A1", "Category"), _cell("B1", "Total")]]
    for i, c in enumerate(order, 2):
        f = f"SUMIF(Transactions!A:A,A{i},Transactions!B:B)" if formulas else ""
        rows.append([_cell(f"A{i}", c), _cell(f"B{i}", totals[c] if cached or not f else None, f)])
    n = len(order) + 2
    f = f"SUM(B2:B{n - 1})" if formulas else ""
    rows.append([_cell(f"A{n}", "Grand total"), _cell(f"B{n}", GRAND if cached or not f else None, f)])
    return _sheet(rows)


@pytest.mark.parametrize("cached", [True, False])
def test_xlsx_right_answer_passes(tmp_path, cached):
    write_xlsx(tmp_path / "spending.xlsx", {"Transactions": tx_sheet(), "Summary": summary(cached=cached)})
    p = run("xlsx_summary.py", tmp_path)
    assert p.returncode == 0, p.stdout


@pytest.mark.parametrize("kw,why", [
    ({"order": ORDER[1:2] + ORDER[:1] + ORDER[2:]}, "largest first"),
    ({"formulas": False}, "no formulas"),
    ({"order": ORDER[:-1]}, "no row for Health"),
])
def test_xlsx_near_misses_fail(tmp_path, kw, why):
    write_xlsx(tmp_path / "spending.xlsx", {"Transactions": tx_sheet(), "Summary": summary(**kw)})
    p = run("xlsx_summary.py", tmp_path)
    assert p.returncode == 1 and why in p.stdout, p.stdout


def test_xlsx_missing_transactions_sheet_fails(tmp_path):
    write_xlsx(tmp_path / "spending.xlsx", {"Summary": summary()})
    p = run("xlsx_summary.py", tmp_path)
    assert p.returncode == 1 and "transactions" in p.stdout


def write_minutes(path: Path, title="Team meeting - 9 December", bullets=True, actions=None):
    import docx
    d = docx.Document()
    d.add_heading(title, 1)
    d.add_paragraph("Attendees: Priya, Tom, Alex, Mei")
    d.add_heading("Decisions", 2)
    style = "List Bullet" if bullets else None
    d.add_paragraph("Launch moved to 15 January", style=style)
    d.add_paragraph("Ads budget of 5k approved", style=style)
    d.add_heading("Action items", 2)
    for a in actions or ["Tom: send the updated timeline by Friday", "Mei: book the launch venue",
                         "Alex: draft the press release", "Priya: check the legal review status"]:
        d.add_paragraph(a, style=style)
    d.save(str(path))


def test_docx_right_answer_passes(tmp_path):
    write_minutes(tmp_path / "minutes.docx")
    p = run("docx_minutes.py", tmp_path)
    assert p.returncode == 0, p.stdout


@pytest.mark.parametrize("kw,why", [
    ({"title": "Minutes"}, "first line"),
    ({"bullets": False}, "not a list"),
    ({"actions": ["Send the timeline (Tom)", "Mei: book the launch venue",
                  "Alex: draft the press release", "Priya: check legal"]}, "starting with Tom"),
])
def test_docx_near_misses_fail(tmp_path, kw, why):
    write_minutes(tmp_path / "minutes.docx", **kw)
    p = run("docx_minutes.py", tmp_path)
    assert p.returncode == 1 and why in p.stdout, p.stdout


def test_handover_tasks_load():
    sys.path.insert(0, str(CHECKS.parents[1] / "scripts"))
    import bench_harness
    ids = {t.id for t in bench_harness.load_tasks() if t.set == "handover"}
    assert ids == {"handover-excel-expenses", "handover-explorer-tidy", "handover-word-minutes"}


def _sales_sheet(f2_formula: str = "SUM(B2:E2)", total_row: bool = True) -> str:
    sys.path.insert(0, str(CHECKS))
    try:
        from xlsx_sales import ROWS
    finally:
        sys.path.pop(0)
    rows = [[_cell(f"{c}1", h) for c, h in zip("ABCDEF", ["Region", "Q1", "Q2", "Q3", "Q4", "Total"])]]
    for n, (region, q) in enumerate(ROWS, 2):
        f = f2_formula.replace("2", str(n)) if f2_formula else ""
        rows.append([_cell(f"A{n}", region)] + [_cell(f"{c}{n}", v) for c, v in zip("BCDE", q)]
                    + [_cell(f"F{n}", sum(q), f)])
    if total_row:
        cols = [sum(q[i] for _, q in ROWS) for i in range(4)] + [sum(sum(q) for _, q in ROWS)]
        rows.append([_cell("A14", "Total")] + [_cell(f"{c}14", v, f"SUM({c}2:{c}13)") for c, v in zip("BCDEF", cols)])
    return _sheet(rows)


def test_sales_right_answer_passes(tmp_path):
    write_xlsx(tmp_path / "sales.xlsx", {"Sheet1": _sales_sheet()})
    p = run("xlsx_sales.py", tmp_path)
    assert p.returncode == 0, p.stdout


@pytest.mark.parametrize("kw", [{"f2_formula": ""}, {"total_row": False}])
def test_sales_typed_totals_or_no_total_row_fail(tmp_path, kw):
    write_xlsx(tmp_path / "sales.xlsx", {"Sheet1": _sales_sheet(**kw)})
    p = run("xlsx_sales.py", tmp_path)
    assert p.returncode == 1 and ("F2" in p.stdout or "A14" in p.stdout), p.stdout

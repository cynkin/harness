"""convert_document, render_document, recalculate_sheet (docs/designs/document-tools.md).
No network and no LibreOffice or pandoc: the converters are found or not by patching, and their
command lines are checked through a fake _run that writes what the real one would."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from cuse import config as config_module
from cuse.tools import documents
from cuse.types import Context


@pytest.fixture
def ctx(tmp_path):
    cfg = config_module.Config()
    cfg.root = tmp_path / "home"
    work = tmp_path / "work"
    work.mkdir()
    return Context(goal="g", session=SimpleNamespace(dir=tmp_path / "session"), workdir=work, config=cfg)


@pytest.fixture(autouse=True)
def no_office(monkeypatch):
    """Tests never start Office: it is absent unless a test puts a fake in its place."""
    from cuse.tools import office
    monkeypatch.setattr(office, "available", lambda app: False)


@pytest.fixture
def none_installed(monkeypatch):
    monkeypatch.setattr(documents, "find_pandoc", lambda: None)
    monkeypatch.setattr(documents, "find_soffice", lambda: None)
    monkeypatch.setattr(documents, "has_docx", lambda: False)


def test_the_converter_choice():
    c = documents.choose
    assert c("csv", "html", pandoc=False, soffice=False) == "builtin"
    assert c("md", "docx", pandoc=True, soffice=True) == "pandoc"
    assert c("md", "pdf", pandoc=True, soffice=False) is None          # pandoc's pdf needs LaTeX
    assert c("docx", "pdf", pandoc=True, soffice=True) == "soffice"
    assert c("xlsx", "csv", pandoc=False, soffice=True) == "soffice"
    assert c("docx", "docx", pandoc=False, soffice=True) is None
    assert c("zip", "pdf", pandoc=True, soffice=True) is None


def test_csv_to_html_built_in(ctx, none_installed):
    (ctx.workdir / "t.csv").write_text('name,qty\n"a<b",2\n', encoding="utf-8")
    r = documents.convert_document({"path": "t.csv", "to": "html"}, ctx)
    assert r.ok, r.text
    page = (ctx.workdir / "t.html").read_text(encoding="utf-8")
    assert "<th>name</th>" in page and "<td>a&lt;b</td>" in page and r.data["converter"] == "builtin"


def test_no_converter_says_what_to_install(ctx, none_installed):
    (ctx.workdir / "a.md").write_text("# x\n", encoding="utf-8")
    (ctx.workdir / "a.docx").write_bytes(b"PK")
    r = documents.convert_document({"path": "a.md", "to": "docx"}, ctx)
    assert not r.ok and "pandoc" in r.text and "winget" in r.text
    r = documents.convert_document({"path": "a.docx", "to": "pdf"}, ctx)
    assert not r.ok and "LibreOffice" in r.text
    r = documents.recalculate_sheet({"path": "a.docx"}, ctx)
    assert not r.ok and "not a workbook" in r.text
    assert not documents.convert_document({"path": "nope.md", "to": "html"}, ctx).ok
    assert not documents.convert_document({"path": "a.md", "to": ""}, ctx).ok


def test_pandoc_command_and_output(ctx, monkeypatch):
    seen = []
    monkeypatch.setattr(documents, "find_pandoc", lambda: "pandoc")
    monkeypatch.setattr(documents, "find_soffice", lambda: None)

    def run(cmd, timeout):
        seen.append(cmd)
        Path(cmd[cmd.index("-o") + 1]).write_text("<html>", encoding="utf-8")
        return 0, ""
    monkeypatch.setattr(documents, "_run", run)
    (ctx.workdir / "a.md").write_text("# x\n", encoding="utf-8")
    r = documents.convert_document({"path": "a.md", "to": "html", "out": "site/index.html"}, ctx)
    assert r.ok, r.text
    assert seen[0][:2] == ["pandoc", "--standalone"] and seen[0][2:6] == ["-f", "markdown", "-t", "html"]
    assert (ctx.workdir / "site" / "index.html").is_file()


def fake_soffice(seen, make):
    """A _run that answers like `soffice --convert-to`: writes make(src, to) into --outdir."""
    def run(cmd, timeout):
        seen.append(cmd)
        outdir, src, to = Path(cmd[cmd.index("--outdir") + 1]), Path(cmd[-1]), cmd[cmd.index("--convert-to") + 1]
        for name, body in make(src, to).items():
            (outdir / name).write_bytes(body)
        return 0, ""
    return run


def test_soffice_convert_uses_its_own_profile(ctx, monkeypatch):
    seen = []
    monkeypatch.setattr(documents, "find_pandoc", lambda: None)
    monkeypatch.setattr(documents, "find_soffice", lambda: "soffice")
    monkeypatch.setattr(documents, "_run", fake_soffice(seen, lambda s, to: {f"{s.stem}.{to}": b"%PDF-1.4"}))
    (ctx.workdir / "r.docx").write_bytes(b"PK")
    r = documents.convert_document({"path": "r.docx", "to": "pdf"}, ctx)
    assert r.ok, r.text
    assert (ctx.workdir / "r.pdf").read_bytes() == b"%PDF-1.4"
    cmd = seen[0]
    assert cmd[0] == "soffice" and "--headless" in cmd
    profile = next(a for a in cmd if a.startswith("-env:UserInstallation="))
    assert "libreoffice-profile" in profile and "file:" in profile


def test_recalculate_reads_every_sheet_and_saves_only_when_asked(ctx, monkeypatch):
    seen = []
    monkeypatch.setattr(documents, "find_soffice", lambda: "soffice")

    def make(src, to):
        if to.startswith("csv"):
            return {f"{src.stem}-Sales.csv": b"a,b,total\n1,2,3\n", f"{src.stem}-Notes.csv": b"ok\n"}
        return {f"{src.stem}.{to}": b"RECALCULATED"}
    monkeypatch.setattr(documents, "_run", fake_soffice(seen, make))
    book = ctx.workdir / "book.xlsx"
    book.write_bytes(b"ORIGINAL")
    r = documents.recalculate_sheet({"path": "book.xlsx"}, ctx)
    assert r.ok, r.text
    assert "--- sheet Sales ---" in r.text and "1,2,3" in r.text and "--- sheet Notes ---" in r.text
    assert book.read_bytes() == b"ORIGINAL" and len(seen) == 1
    assert seen[0][seen[0].index("--convert-to") + 1] == documents.CSV_ALL_SHEETS
    xcu = ctx.config.root / "documents" / "libreoffice-recalc" / "user" / "registrymodifications.xcu"
    text = xcu.read_text(encoding="utf-8")
    assert "OOXMLRecalcMode" in text and "ODFRecalcMode" in text and "<value>0</value>" in text
    r = documents.recalculate_sheet({"path": "book.xlsx", "save": True}, ctx)
    assert r.ok and book.read_bytes() == b"RECALCULATED" and r.data["saved"]


def test_the_recalc_profile_keeps_what_libreoffice_wrote(ctx):
    xcu = ctx.config.root / "documents" / "libreoffice-recalc" / "user" / "registrymodifications.xcu"
    xcu.parent.mkdir(parents=True)
    xcu.write_text('<?xml version="1.0"?><oor:items xmlns:oor="x"><item oor:path="/mine"/></oor:items>',
                   encoding="utf-8")
    documents._profile(ctx, recalc=True)
    documents._profile(ctx, recalc=True)
    text = xcu.read_text(encoding="utf-8")
    assert '<item oor:path="/mine"/>' in text and text.count("OOXMLRecalcMode") == 1


def test_page_numbers():
    p = documents.page_numbers
    assert p("", 10, 4) == [1, 2, 3, 4] and p("", 2, 4) == [1, 2]
    assert p("2", 10, 4) == [2] and p("1-3,5", 10, 4) == [1, 2, 3, 5] and p("8-", 10, 4) == [8, 9, 10]
    assert p("1-9", 10, 4) == [1, 2, 3, 4] and p("12", 10, 4) == []
    with pytest.raises(ValueError):
        p("a", 10, 4)


def test_render_without_the_library_says_so(ctx, monkeypatch):
    monkeypatch.setattr(documents, "has_fitz", lambda: False)
    monkeypatch.setattr(documents, "has_pdfium", lambda: False)
    (ctx.workdir / "a.pdf").write_bytes(b"%PDF")
    r = documents.render_document({"path": "a.pdf"}, ctx)
    assert not r.ok and "pip install pypdfium2" in r.text


def _pdf(path: Path, lines: list[str]) -> None:
    """A small real PDF with one page per line of text."""
    objs, kids = [], []
    n = 3
    for text in lines:
        stream = f"BT /F1 24 Tf 72 700 Td ({text}) Tj ET".encode()
        kids.append(n)
        objs.append((n, f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {n + 1} 0 R "
                        f"/Resources << /Font << /F1 {3 + 2 * len(lines)} 0 R >> >> >>".encode()))
        objs.append((n + 1, b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream"))
        n += 2
    objs.append((n, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"))
    objs = [(1, b"<< /Type /Catalog /Pages 2 0 R >>"),
            (2, f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>".encode())] + objs
    out, offsets = bytearray(b"%PDF-1.4\n"), {}
    for num, body in objs:
        offsets[num] = len(out)
        out += b"%d 0 obj\n" % num + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for num in sorted(offsets):
        out += b"%010d 00000 n \n" % offsets[num]
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    path.write_bytes(bytes(out))


def test_render_a_pdf(ctx):
    pytest.importorskip("pypdfium2")
    _pdf(ctx.workdir / "doc.pdf", ["First page", "Second page", "Third page"])
    r = documents.render_document({"path": "doc.pdf", "pages": "2-3"}, ctx)
    assert r.ok, r.text
    assert "pages 2, 3 of 3" in r.text and "Second page" in r.text and "Third page" in r.text
    assert "First page" not in r.text
    shot = Path(r.data["image_path"])
    assert shot.is_file() and shot.parent.name == "shots" and r.data["surface"] == "document doc.pdf"
    from PIL import Image
    with Image.open(shot) as im:
        assert im.height > im.width                                  # two pages, one under the other

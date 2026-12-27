"""The document viewer's server half (docs/designs/doc-viewer.md): cuse/doc_view.py and /file?view=1."""
import http.client
import os
import zipfile
from urllib.parse import quote

import pytest

from cuse import doc_view, office_text, undo
from tests.harness.test_app_runs import only_core_and_test_tools, wait_for  # noqa: F401
from tests.harness.test_app_server import make  # noqa: F401
from cuse.types import ToolResult
from tests.harness.test_loop import PLAN, add, done, reply

R = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
W = f'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" {R}'
S = f'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" {R}'
RELS = '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">%s</Relationships>'
PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"


def packed(path, parts):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in parts.items():
            z.writestr(name, text)
    return path


def word(path, body, rels=""):
    return packed(path, {
        "word/document.xml": f"<w:document {W}><w:body>{body}</w:body></w:document>",
        "word/styles.xml": f'<w:styles {W}><w:style w:styleId="T2"><w:name w:val="heading 2"/></w:style></w:styles>',
        "word/numbering.xml": f'<w:numbering {W}><w:abstractNum w:abstractNumId="0">'
                              f'<w:lvl w:ilvl="0"><w:numFmt w:val="decimal"/></w:lvl>'
                              f'<w:lvl w:ilvl="1"><w:numFmt w:val="bullet"/></w:lvl></w:abstractNum>'
                              f'<w:num w:numId="7"><w:abstractNumId w:val="0"/></w:num></w:numbering>',
        "word/_rels/document.xml.rels": RELS % rels})


def book(path, rows):
    return packed(path, {
        "xl/workbook.xml": f'<workbook {S}><sheets><sheet name="Costs" sheetId="1" r:id="a"/>'
                           f'<sheet name="Secret" sheetId="2" state="hidden" r:id="a"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": RELS % '<Relationship Id="a" Target="worksheets/sheet1.xml"/>',
        "xl/sharedStrings.xml": f"<sst {S}><si><t>Item</t></si><si><r><t>Two </t></r><r><t>parts</t></r></si></sst>",
        "xl/styles.xml": f'<styleSheet {S}><numFmts><numFmt numFmtId="170" formatCode="dd/mm/yyyy hh:mm"/></numFmts>'
                         f'<cellXfs><xf numFmtId="0"/><xf numFmtId="14"/><xf numFmtId="10"/><xf numFmtId="170"/></cellXfs></styleSheet>',
        "xl/worksheets/sheet1.xml": f"<worksheet {S}><sheetData>{rows}</sheetData></worksheet>"})


def test_word_keeps_order_headings_lists_tables_and_marks(tmp_path):
    p = word(tmp_path / "a.docx", """
      <w:p><w:pPr><w:pStyle w:val="T2"/></w:pPr><w:r><w:t>Trip</w:t></w:r></w:p>
      <w:p><w:r><w:t xml:space="preserve">Plain </w:t></w:r><w:r><w:rPr><w:b/><w:i w:val="0"/></w:rPr><w:t>bold</w:t></w:r>
        <w:del><w:r><w:delText>gone</w:delText></w:r></w:del>
        <w:hyperlink r:id="ok"><w:r><w:t>site</w:t></w:r></w:hyperlink><w:hyperlink r:id="bad"><w:r><w:t>file</w:t></w:r></w:hyperlink></w:p>
      <w:tbl><w:tr><w:tc><w:p><w:r><w:t>cell</w:t></w:r></w:p></w:tc><w:tc><w:p/></w:tc></w:tr></w:tbl>
      <w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="7"/></w:numPr></w:pPr><w:r><w:t>one</w:t></w:r></w:p>
      <w:p><w:pPr><w:numPr><w:ilvl w:val="1"/><w:numId w:val="7"/></w:numPr></w:pPr><w:r><w:t>deep</w:t></w:r></w:p>""",
             '<Relationship Id="ok" Target="https://example.com/" TargetMode="External"/>'
             '<Relationship Id="bad" Target="file:///c:/x" TargetMode="External"/>')
    v = doc_view.view(p)
    assert v["kind"] == "doc"
    assert v["blocks"] == [
        {"t": "h", "level": 2, "runs": [{"s": "Trip"}]},
        {"t": "p", "runs": [{"s": "Plain "}, {"s": "bold", "b": True}, {"s": "site", "href": "https://example.com/"}, {"s": "file"}]},
        {"t": "table", "rows": [[[{"s": "cell"}], []]]},
        {"t": "li", "level": 0, "ordered": True, "runs": [{"s": "one"}]},
        {"t": "li", "level": 1, "ordered": False, "runs": [{"s": "deep"}]}]


def test_a_workbook_shows_what_a_person_sees(tmp_path):
    p = book(tmp_path / "b.xlsx",
             '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="C1" t="s"><v>1</v></c></row>'
             '<row r="3"><c r="A3" s="1"><v>45992</v></c><c r="B3" s="2"><v>0.125</v></c><c r="C3"><f>1+1</f><v>2.0</v></c>'
             '<c r="D3" t="b"><v>1</v></c><c r="E3" s="3"><v>45992.5</v></c><c r="F3"><v>3.25</v></c></row>')
    v = doc_view.view(p)
    assert v["kind"] == "sheet" and [s["name"] for s in v["sheets"]] == ["Costs"]
    rows = v["sheets"][0]["rows"]
    assert rows[0][:3] == ["Item", "", "Two parts"]
    assert not any(rows[1])                                     # the empty row keeps its place
    assert rows[2] == ["2025-12-01", "12.5%", "2", "TRUE", "2025-12-01 12:00", "3.25"]
    assert v["sheets"][0]["more"] is False


def test_csv_and_tsv_are_sheets_and_a_long_one_says_there_is_more(tmp_path):
    (tmp_path / "a.csv").write_bytes('\ufeffname;note\nAnn;"x;\ny"\n'.encode("utf-8"))
    v = doc_view.view(tmp_path / "a.csv")
    assert v["kind"] == "sheet" and v["sheets"][0]["rows"] == [["name", "note"], ["Ann", "x;\ny"]]
    (tmp_path / "b.tsv").write_text("a\tb,c\n1\t2\n", encoding="utf-8")
    assert doc_view.view(tmp_path / "b.tsv")["sheets"][0]["rows"][0] == ["a", "b,c"]
    (tmp_path / "long.csv").write_text("1,2\n" * 6000, encoding="utf-8")
    s = doc_view.view(tmp_path / "long.csv")["sheets"][0]
    assert len(s["rows"]) == 5000 and s["more"] is True


def test_the_rest_is_a_pdf_text_or_binary(tmp_path, monkeypatch):
    def kind(name, data):
        (tmp_path / name).write_bytes(data)
        return doc_view.view(tmp_path / name)
    assert kind("a.pdf", PDF)["kind"] == "pdf"
    assert kind("fake.pdf", b"\x00\x01nothing")["kind"] == "binary"
    code = kind("a.cpp", b"int main() {}\n")
    assert code["kind"] == "text" and code["content"] == "int main() {}\n"
    assert kind("u.txt", "héllo".encode("utf-16"))["content"] == "héllo"
    odd = kind("a.bin", b"\x00\x01\x07\x00")
    assert odd["kind"] == "binary" and odd["why"].endswith(".")
    assert kind("broken.docx", b"not a zip")["kind"] == "binary"
    monkeypatch.setattr(office_text, "MAX_PART", 50)
    assert doc_view.view(word(tmp_path / "bomb.docx", "<w:p/>" * 500))["kind"] == "binary"


@pytest.fixture
def opened(make, tmp_path):  # noqa: F811
    work = tmp_path / "work"
    work.mkdir()
    c = make([reply(PLAN), reply(done())])
    sid = c.call("POST", "/api/sessions", {"goal": "x", "workdir": str(work)})[1]["id"]
    wait_for(lambda: c.call("GET", f"/api/sessions/{sid}/events")[1]["status"] == "done")
    return c, work, lambda p, more="": f"/api/sessions/{sid}/file?path={quote(str(p))}{more}"


def test_the_route_names_the_kind_only_when_asked(opened):
    c, work, url = opened
    (work / "a.md").write_text("# Hi", encoding="utf-8")
    assert "kind" not in c.call("GET", url(work / "a.md"))[1]
    status, body, _ = c.call("GET", url(work / "a.md", "&view=1"))
    assert status == 200 and body["kind"] == "text" and body["content"] == "# Hi" and body["truncated"] is False
    word(work / "a.docx", "<w:p><w:r><w:t>x</w:t></w:r></w:p>")
    assert c.call("GET", url(work / "a.docx", "&view=1"))[1]["blocks"][0]["runs"] == [{"s": "x"}]
    (work / "p.png").write_bytes(b"\x89PNG")
    pic = c.call("GET", url(work / "p.png", "&view=1"))[1]
    assert pic["kind"] == "image" and pic["content"].startswith("data:image/png;base64,")


def test_the_same_files_are_refused_however_they_are_asked_for(opened, tmp_path):
    c, work, url = opened
    (work / ".env").write_text("KEY=1", encoding="utf-8")
    (tmp_path / "outside.pdf").write_bytes(PDF)
    for more in ("&view=1", "&raw=1"):
        assert c.call("GET", url(work / ".env", more))[0] == 403
        assert c.call("GET", url(tmp_path / "outside.pdf", more))[0] == 403
        assert c.call("GET", url(work / "none.pdf", more))[0] == 404


def test_raw_gives_a_pdf_and_nothing_else(opened, monkeypatch):
    c, work, url = opened
    (work / "a.pdf").write_bytes(PDF)
    (work / "a.html").write_text("<script>1</script>", encoding="utf-8")
    (work / "fake.pdf").write_text("<script>1</script>", encoding="utf-8")
    conn = http.client.HTTPConnection("127.0.0.1", c.port, timeout=10)
    conn.request("GET", url(work / "a.pdf", "&raw=1"), headers={"Host": f"127.0.0.1:{c.port}", "X-Cuse-Token": c.token})
    r = conn.getresponse()
    assert r.status == 200 and r.read() == PDF
    assert r.getheader("Content-Type") == "application/pdf"
    assert r.getheader("X-Content-Type-Options") == "nosniff"
    assert r.getheader("Content-Disposition", "").startswith("attachment")
    assert c.call("GET", url(work / "a.html", "&raw=1"))[0] == 415
    assert c.call("GET", url(work / "fake.pdf", "&raw=1"))[0] == 415
    from cuse.app import server
    monkeypatch.setattr(server, "DOC_CAP", 10)
    monkeypatch.setattr(server, "_limit", lambda key, default: default)
    assert c.call("GET", url(work / "a.pdf", "&raw=1"))[0] == 413


def test_nothing_is_left_out_without_a_word(tmp_path):
    p = book(tmp_path / "f.xlsx", '<row r="1"><c r="A1"><f>SUM(B1:B3)</f></c><c r="B1"><f>1+1</f><v></v></c></row>')
    assert doc_view.view(p)["sheets"][0]["rows"] == [["=SUM(B1:B3)", "=1+1"]]       # never worked out: the formula
    a = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
    p = word(tmp_path / "p.docx", f'<w:p><w:r><w:drawing><a:blip {a} r:embed="pic"/></w:drawing></w:r></w:p>',
             '<Relationship Id="pic" Target="media/image1.emf"/>')
    assert doc_view.view(p)["blocks"] == [{"t": "img", "src": "", "alt": ""}]         # the viewer says one is there


def test_the_phone_gets_no_raw_pdf(opened, monkeypatch):
    """The phone's masking of secrets cannot read a PDF's bytes."""
    c, work, url = opened
    (work / "a.pdf").write_bytes(PDF)
    from cuse.app import runs
    monkeypatch.setattr(runs, "from_full_phone", lambda: True)
    status, body, _ = c.call("GET", url(work / "a.pdf", "&raw=1"))
    assert status == 403 and "PC" in body["error"]


def test_what_a_command_or_a_program_made_is_the_runs_own(make, tmp_path):  # noqa: F811
    """A PDF or a workbook mostly comes from a program, not from write_file: the list shows it too."""
    work = tmp_path / "work"
    work.mkdir()
    old, outside = work / "old.csv", tmp_path / "outside.pdf"
    for f in (old, outside):
        f.write_bytes(PDF)
        os.utime(f, (1_000_000_000, 1_000_000_000))

    def program(a, ctx):
        (work / "sub").mkdir(exist_ok=True)
        for name in ("sub/my report.pdf", "sums.xlsx", "quiet.txt"):
            (work / name).write_bytes(PDF)
        outside.write_bytes(PDF)
        return ToolResult(f"saved {work / 'sums.xlsx'}, and more", changed=True)
    add("run_code", run=program, effect="write")
    code = "read('old.csv'); save('sub/my report.pdf'); save(r'%s')" % outside
    c = make([reply(PLAN), reply(("run_code", {"text": code})), reply(done())])
    sid = c.call("POST", "/api/sessions", {"goal": "x", "workdir": str(work)})[1]["id"]
    assert c.h.finished(sid) == "done"
    undo.back_up(c.h.runs.dir(sid), [str(work / "copy.csv"), str(work / "never.csv")], tool="shell_run", args={})
    (work / "copy.csv").write_text("a,b", encoding="utf-8")
    rows = {r["name"]: r for r in c.call("GET", f"/api/sessions/{sid}/artifacts")[1]}
    # Not what it only read, not what nothing names, not a file outside the task's folder that only a program's text names.
    assert set(rows) == {"my report.pdf", "sums.xlsx", "copy.csv"}
    assert {r["how"] for r in rows.values()} == {"command"} and all(r["exists"] for r in rows.values())
    status, _, _ = c.call("GET", f"/api/sessions/{sid}/file?path={quote(str(outside))}&view=1")
    assert status == 403


@pytest.mark.parametrize("raw, code, shown", [
    ("0.294117647058824", "0.0%", "29.4%"), ("0.125", "0%", "13%"), ("7.53333333333333", "0.00", "7.53"), ("2.675", "#,##0.00", "2.68"),
    ("7.53333333333333", "General", "7.53333333333333"), ("0.5", "# ?/?", "0.5"), ("1234567", "0,", "1234567"),
    ("0.000012", "0.00E+00", "0.000012"), ("12.5", "0.00", "12.5"), ("-0.004", "0.00", "0"), ("2.6", '0 "days"', "3")])
def test_a_number_is_rounded_as_its_format_says(raw, code, shown):
    assert doc_view._number(raw, doc_view._format(code), False, doc_view._places(code)) == shown

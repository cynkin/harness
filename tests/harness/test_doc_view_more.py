"""More of the document viewer's server half (cuse/doc_view.py): what real files hold beyond the
contract's own tests in test_doc_view.py, and files made to hurt."""
import base64
import json
import zipfile

import pytest

from cuse import doc_view, office_text
from tests.harness.test_app_runs import only_core_and_test_tools  # noqa: F401
from tests.harness.test_app_server import make  # noqa: F401
from tests.harness.test_doc_view import PDF, RELS, S, W, book, opened, packed, word  # noqa: F401

DRAWING = ('xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
           'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
           'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"')


def r(text, props=""):
    return f'<w:r><w:rPr>{props}</w:rPr><w:t xml:space="preserve">{text}</w:t></w:r>'


def p(text, props=""):
    return f"<w:p><w:pPr>{props}</w:pPr>{r(text)}</w:p>"


def tc(inner, props=""):
    return f"<w:tc><w:tcPr>{props}</w:tcPr>{inner}</w:tc>"


def blocks(tmp_path, body, rels=""):
    v = doc_view.view(word(tmp_path / "a.docx", body, rels))
    assert v["kind"] == "doc", v
    return v["blocks"]


def said(block):
    return "".join(run["s"] for run in block["runs"])


def unpacked(path):
    with zipfile.ZipFile(path) as z:
        return {n: z.read(n) for n in z.namelist()}


# ---- Word

def test_wrapped_text_stays_in_place(tmp_path):
    got = blocks(tmp_path, f"""{p("one")}<w:sdt><w:sdtPr><w:alias w:val="no"/></w:sdtPr><w:sdtContent>{p("two")}</w:sdtContent></w:sdt>
      <w:p>{r("a")}<w:ins>{r("b")}</w:ins><w:smartTag>{r("c")}</w:smartTag><w:sdt><w:sdtContent>{r("d")}</w:sdtContent></w:sdt>
      <w:moveFrom>{r("gone")}</w:moveFrom>{r("e")}</w:p>
      <w:tbl><w:sdt><w:sdtContent><w:tr><w:sdt><w:sdtContent>{tc(p("cell"))}</w:sdtContent></w:sdt></w:tr></w:sdtContent></w:sdt></w:tbl>""")
    assert [said(b) for b in got[:3]] == ["one", "two", "abcde"]
    assert got[3] == {"t": "table", "rows": [[[{"s": "cell"}]]]}


def test_breaks_tabs_and_equal_marks(tmp_path):
    [b] = blocks(tmp_path, f"""<w:p><w:r><w:t>a</w:t><w:br/><w:t>b</w:t><w:tab/><w:t>c</w:t><w:br w:type="page"/></w:r>
      {r("d")}{r("e", "<w:b/><w:u w:val='single'/>")}{r("f", "<w:u w:val='single'/><w:b w:val='1'/>")}
      {r("g", "<w:strike/><w:u w:val='none'/>")}</w:p>""")
    assert b["runs"] == [{"s": "a\nb\tcd"}, {"s": "ef", "b": True, "u": True}, {"s": "g", "x": True}]


def test_headings_by_name_outline_level_and_base_style(tmp_path):
    style = '<w:style w:styleId="{0}"><w:name w:val="{1}"/>{2}</w:style>'.format
    names = ("T", "Outline", "Child", "Toc", "Loop", "Heading3", "Nine", "List")
    path = packed(tmp_path / "h.docx", {
        "word/document.xml": f"<w:document {W}><w:body>" + "".join(p(s, f'<w:pStyle w:val="{s}"/>') for s in names)
            + p("direct", '<w:outlineLvl w:val="1"/>') + "</w:body></w:document>",
        "word/styles.xml": f"<w:styles {W}>" + style("T", "Title", "")
            + style("Outline", "Kapitel", '<w:pPr><w:outlineLvl w:val="2"/></w:pPr>')
            + style("Child", "Mine", '<w:basedOn w:val="Outline"/>')
            + style("Toc", "TOC Heading", '<w:basedOn w:val="Outline"/><w:pPr><w:outlineLvl w:val="9"/></w:pPr>')
            + style("Loop", "Loop", '<w:basedOn w:val="Loop"/>') + style("Nine", "heading 9", "")
            + style("List", "List Number", '<w:pPr><w:numPr><w:numId w:val="7"/></w:numPr></w:pPr>') + "</w:styles>",
        "word/numbering.xml": f'<w:numbering {W}><w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0"><w:numFmt w:val="bullet"/>'
                              f'</w:lvl></w:abstractNum><w:num w:numId="7"><w:abstractNumId w:val="0"/><w:lvlOverride w:ilvl="0">'
                              f'<w:lvl w:ilvl="0"><w:numFmt w:val="decimal"/></w:lvl></w:lvlOverride></w:num></w:numbering>'})
    got = doc_view.view(path)["blocks"]
    assert [(b["t"], b.get("level")) for b in got] == [
        ("h", 1), ("h", 3), ("h", 3), ("p", None), ("p", None), ("h", 3), ("h", 6), ("li", 0), ("h", 2)]
    assert got[7]["ordered"] is True


def test_merged_cells_keep_their_columns(tmp_path):
    [t] = blocks(tmp_path, f"""<w:tbl><w:tr>{tc(p("wide"), '<w:gridSpan w:val="2"/>')}{tc(p("c"))}</w:tr>
      <w:tr>{tc(p("1"))}{tc(p("2"))}{tc("<w:p/>", "<w:vMerge/>")}</w:tr>
      <w:tr><w:trPr><w:gridBefore w:val="1"/></w:trPr>{tc(p("late"))}</w:tr>
      <w:tr><w:trPr><w:del/></w:trPr>{tc(p("deleted"))}</w:tr></w:tbl>""")
    assert [["".join(run["s"] for run in cell) for cell in row] for row in t["rows"]] == [
        ["wide", "", "c"], ["1", "2", ""], ["", "late"]]


def test_a_cell_keeps_its_paragraphs_and_a_nested_table(tmp_path):
    inner = f"<w:tbl><w:tr>{tc(p('x'))}{tc(p('y'))}</w:tr></w:tbl>"
    got = blocks(tmp_path, f"<w:tbl><w:tr>{tc(p('one') + p('two') + inner)}</w:tr></w:tbl>")
    assert got == [{"t": "table", "rows": [[[{"s": "one\ntwo\nx\ty"}]]]}]


def with_pictures(path, body, rels, parts):
    return packed(path, {"word/document.xml": f"<w:document {W} {DRAWING}><w:body>{body}</w:body></w:document>",
                         "word/_rels/document.xml.rels": RELS % rels, **parts})


def drawing(rid, alt="", attr="embed"):
    return f'<w:drawing><wp:inline><wp:docPr descr="{alt}"/><a:blip r:{attr}="{rid}"/></wp:inline></w:drawing>'


def test_pictures_come_from_inside_the_file_only(tmp_path):
    rels = ('<Relationship Id="in" Target="media/a.png"/><Relationship Id="abs" Target="/word/media/b.jpg"/>'
            '<Relationship Id="out" Target="https://example.com/x.png" TargetMode="External"/>'
            '<Relationship Id="disk" Target="media/a.png" TargetMode="External"/>'
            '<Relationship Id="svg" Target="media/c.svg"/><Relationship Id="gone" Target="media/none.png"/>')
    body = (f'<w:p>{r("before")}<w:r><mc:AlternateContent><mc:Choice>{drawing("in", "A cat")}</mc:Choice>'
            f'<mc:Fallback>{drawing("in")}</mc:Fallback></mc:AlternateContent></w:r>{r("after")}</w:p>'
            + "".join(f"<w:p><w:r>{drawing(i)}</w:r></w:p>" for i in ("out", "disk", "svg", "gone", "nothing"))
            + f'<w:p><w:r>{drawing("out", attr="link")}</w:r></w:p>'
            + f"<w:tbl><w:tr>{tc('<w:p><w:r>' + drawing('abs') + '</w:r></w:p>')}</w:tr></w:tbl>")
    path = with_pictures(tmp_path / "p.docx", body, rels,
                         {"word/media/a.png": b"PNG!", "word/media/b.jpg": b"JPEG", "word/media/c.svg": b"<svg/>"})
    png = {"t": "img", "src": "data:image/png;base64," + base64.b64encode(b"PNG!").decode(), "alt": "A cat"}
    jpg = {"t": "img", "src": "data:image/jpeg;base64," + base64.b64encode(b"JPEG").decode(), "alt": ""}
    assert doc_view.view(path)["blocks"] == [
        {"t": "p", "runs": [{"s": "before"}]}, png, {"t": "p", "runs": [{"s": "after"}]},
        *[{"t": "img", "src": "", "alt": ""}] * 6,              # the six that cannot be shown leave a mark
        {"t": "table", "rows": [[[]]]}, jpg]
    assert not [b for b in doc_view.view(path, picture_cap=3)["blocks"] if b.get("src")]


def test_the_pictures_of_one_file_share_one_limit(tmp_path, monkeypatch):
    path = with_pictures(tmp_path / "p.docx", f"<w:p><w:r>{drawing('in')}</w:r></w:p>" * 10,
                         '<Relationship Id="in" Target="media/a.png"/>', {"word/media/a.png": b"x" * 1000})
    monkeypatch.setattr(office_text, "MAX_PART", 3500)
    assert [bool(b["src"]) for b in doc_view.view(path)["blocks"]] == [True] * 3 + [False] * 7


def test_a_text_box_is_read_once(tmp_path):
    box = f"<w:txbxContent>{p('boxed')}</w:txbxContent>"
    path = with_pictures(tmp_path / "t.docx", f"<w:p>{r('host')}<w:r><mc:AlternateContent><mc:Choice><w:drawing>{box}</w:drawing>"
                         f"</mc:Choice><mc:Fallback><w:pict>{box}</w:pict></mc:Fallback></mc:AlternateContent></w:r></w:p>", "", {})
    assert [said(b) for b in doc_view.view(path)["blocks"]] == ["host", "boxed"]


def test_only_web_and_mail_links(tmp_path):
    targets = ["HTTPS://a.b/c?d=1", "mailto:a@b.c", "javascript:alert(1)", " javascript:https://x", "data:text/html,x", "x.docx"]
    rels = "".join(f'<Relationship Id="r{n}" Target="{t}" TargetMode="External"/>' for n, t in enumerate(targets))
    got = blocks(tmp_path, "".join(f'<w:p><w:hyperlink r:id="r{n}">{r("x")}</w:hyperlink></w:p>' for n in range(6)), rels)
    assert [b["runs"][0].get("href") for b in got] == [*targets[:2], None, None, None, None]


# ---- sheets

@pytest.mark.parametrize("code, kind", [
    ("General", ""), ("0.00", ""), ("[Red]0.00", ""), ('0 "days"', ""), ("0\\d", ""), ("#,##0_d", ""), ("0.00E+00", ""),
    ('"Due "yyyy-mm-dd', "date"), ("mmm", "date"), ("[$-409]d-mmm-yy;@", "date"), ("[Red]dd/mm/yy", "date"),
    ("m/d/yy h:mm AM/PM", "datetime"), ("h:mm AM/PM", "time"), ("mm:ss", "time"), ("[h]:mm", "elapsed"),
    ("0.0%", "percent"), ('0"%"', ""), ("[Blue]0%;[Red]-0%", "percent"), ('0;"d"0', "")])
def test_what_a_number_format_means(code, kind):
    assert doc_view._format(code) == kind


@pytest.mark.parametrize("raw, fmt, old_mac, shown", [
    ("0.30000000000000004", "", False, "0.3"), ("2.0", "", False, "2"), ("-0.0", "", False, "0"),
    ("1E-5", "", False, "0.00001"), ("1.5E+30", "", False, "1.5e+30"), ("12345678901234567", "", False, "12345678901234567"),
    ("0.07", "percent", False, "7%"), ("0.28999999999999998", "percent", False, "29%"), ("nan", "date", False, "nan"),
    ("1", "date", False, "1900-01-01"), ("59", "date", False, "1900-02-28"), ("60", "date", False, "1900-02-29"),
    ("61", "date", False, "1900-03-01"), ("0", "date", True, "1904-01-01"), ("44530", "date", True, "2025-12-01"),
    ("2958465", "date", False, "9999-12-31"), ("2958465", "date", True, "9999-12-31"), ("1e300", "date", False, "1e+300"),
    ("-3", "date", False, "-3"), ("0.5", "time", False, "12:00"), ("1.25", "elapsed", False, "30:00"),
    ("45992.999999", "datetime", False, "2025-12-02 00:00"), ("45992.4375", "datetime", False, "2025-12-01 10:30")])
def test_numbers_as_a_person_sees_them(raw, fmt, old_mac, shown):
    assert doc_view._number(raw, fmt, old_mac) == shown


def test_the_1904_dates_errors_and_other_cells_of_a_workbook(tmp_path):
    path = packed(tmp_path / "b.xlsx", {
        "xl/workbook.xml": f'<workbook {S}><workbookPr date1904="1"/><sheets><sheet name="A" r:id="a"/><sheet name="Chart" r:id="no"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": RELS % '<Relationship Id="a" Target="/xl/worksheets/sheet1.xml"/>',
        "xl/sharedStrings.xml": f"<sst {S}><si><t>kanji</t><rPh><t>aid</t></rPh></si></sst>",
        "xl/styles.xml": f'<styleSheet {S}><cellXfs><xf numFmtId="0"/><xf numFmtId="14"/></cellXfs></styleSheet>',
        "xl/worksheets/sheet1.xml": f"""<worksheet {S}><sheetData><row><c s="1"><v>44530</v></c><c t="e"><v>#DIV/0!</v></c>
            <c t="inlineStr"><is><r><t>in</t></r><r><t>line</t></r></is></c><c t="s"><v>0</v></c><c t="s"><v>9</v></c>
            <c t="d" s="1"><v>2025-12-01T00:00:00</v></c><c t="str"><v>1.0</v></c><c><f>A1</f></c></row></sheetData></worksheet>"""})
    a, chart = doc_view.view(path)["sheets"]
    assert a["rows"] == [["2025-12-01", "#DIV/0!", "inline", "kanji", "(text not read)", "2025-12-01", "1.0", "=A1"]]
    assert chart == {"name": "Chart", "rows": [], "more": False}


def test_sparse_and_wide_sheets_stay_small(tmp_path):
    def sheet(rows):
        return doc_view.view(book(tmp_path / "b.xlsx", rows))["sheets"][0]
    one = '<row r="1"><c r="A1"><v>1</v></c><c r="B1" s="1"/></row>'
    assert sheet(one + '<row r="1048576"><c r="A1048576" s="1"/></row>') == {"name": "Costs", "rows": [["1"]], "more": False}
    assert sheet(one + '<row r="1048576"><c r="A1048576"><v>2</v></c></row>') == {"name": "Costs", "rows": [["1"]], "more": True}
    last = sheet('<row r="5000"><c r="GR5000"><v>1</v></c><c r="XFD5000"><v>2</v></c></row>')
    assert len(last["rows"]) == 5000 and len(last["rows"][4999]) == 200 and last["more"] is True


def test_one_long_text_in_many_cells_does_not_fill_the_memory(tmp_path, monkeypatch):
    path = book(tmp_path / "b.xlsx", '<row><c t="s"><v>0</v></c></row>' * 1000)
    packed(path, {**unpacked(path), "xl/sharedStrings.xml": f"<sst {S}><si><t>{'x' * 9000}</t></si></sst>"})
    monkeypatch.setattr(office_text, "MAX_PART", 40_000)
    v = doc_view.view(path)
    assert v["sheets"][0]["more"] is True and len(json.dumps(v)) < 60_000


def test_a_cut_csv_has_no_broken_last_row(tmp_path):
    f = tmp_path / "a.csv"
    f.write_bytes(b"a,b\n1,2\n3,456\n")
    assert doc_view.view(f, cap=12)["sheets"][0] == {"name": "a", "rows": [["a", "b"], ["1", "2"]], "more": True}
    f.write_bytes(b'a,b\n1,"x\ny,z"\n')
    assert doc_view.view(f, cap=9)["sheets"][0]["rows"] == [["a", "b"]]
    f.write_bytes(",".join("x" * 201).encode())
    s = doc_view.view(f)["sheets"][0]
    assert len(s["rows"][0]) == 200 and s["more"] is True
    f.write_bytes(b"")
    assert doc_view.view(f)["sheets"][0]["rows"] == []
    f.write_bytes(b'a,b\n1,"' + b"x" * 140_000)             # past the csv reader's own limit
    assert doc_view.view(f)["kind"] == "text"


# ---- text, and files made to hurt

def test_text_is_cut_between_letters(tmp_path):
    f = tmp_path / "a.txt"
    f.write_bytes("aé".encode("utf-8"))
    assert doc_view.view(f, cap=2) == {"kind": "text", "content": "a", "truncated": True}
    assert doc_view.view(f, cap=3) == {"kind": "text", "content": "aé", "truncated": False}
    f.write_bytes("héllo".encode("utf-16"))
    assert doc_view.view(f, cap=5)["content"] == "h"


def binary(path):
    v = doc_view.view(path)
    return v["kind"] == "binary" and v["why"].endswith(".") and set(v) == {"kind", "why"}


def test_hostile_and_damaged_office_files_are_binary(tmp_path):
    assert binary(packed(tmp_path / "empty.docx", {"x": "y"}))
    assert binary(packed(tmp_path / "empty.xlsx", {"x": "y"}))
    assert binary(packed(tmp_path / "cut.docx", {"word/document.xml": f"<w:document {W}><w:body>"}))
    assert binary(book(tmp_path / "cut.xlsx", "<row><c>"))
    assert binary(word(tmp_path / "deep.docx", "<w:sdt>" * 50_000 + "</w:sdt>" * 50_000))
    dtd = '<!DOCTYPE x [<!ENTITY a "aaaaaaaaaa">]>'
    assert binary(packed(tmp_path / "dtd.docx", {
        "word/document.xml": f"{dtd}<w:document {W}><w:body><w:p><w:r><w:t>&a;</w:t></w:r></w:p></w:body></w:document>"}))
    good = unpacked(book(tmp_path / "good.xlsx", ""))
    for part in ("xl/worksheets/sheet1.xml", "xl/sharedStrings.xml", "xl/_rels/workbook.xml.rels"):
        assert binary(packed(tmp_path / "dtd.xlsx", {**good, part: dtd.encode() + good[part]})), part


def test_one_wrong_byte_anywhere_is_an_answer_never_an_error(tmp_path):
    f = word(tmp_path / "bits.docx", p("text " * 50))
    whole = f.read_bytes()
    for at in range(0, len(whole), 7):
        f.write_bytes(whole[:at] + bytes([whole[at] ^ 0xFF]) + whole[at + 1:])
        assert doc_view.view(f)["kind"] in ("doc", "binary")


def test_huge_spans_and_odd_numbers(tmp_path):
    [t] = blocks(tmp_path, "<w:tbl><w:tr>" + tc(p("a"), '<w:gridSpan w:val="999999999"/>') * 3 + "</w:tr></w:tbl>")
    assert len(t["rows"][0]) < 1000
    [li] = blocks(tmp_path, p("x", '<w:numPr><w:ilvl w:val="z"/><w:numId w:val="404"/></w:numPr>'))
    assert li["t"] == "li" and li["level"] == 0 and li["ordered"] is False


# ---- the route

def test_the_route_answers_without_view_as_before(opened):  # noqa: F811
    c, work, url = opened
    (work / "a.csv").write_bytes(b"a,b\n")
    assert set(c.call("GET", url(work / "a.csv"))[1]) == {"path", "size", "truncated", "content"}
    (work / "p.png").write_bytes(b"\x89PNG")
    assert set(c.call("GET", url(work / "p.png"))[1]) == {"path", "size", "truncated", "image", "content"}
    assert c.call("GET", url(work / "p.png", "&raw=1"))[0] == 415


def test_the_route_caps_text_and_sheets_and_keeps_a_pdf_out_of_json(opened, monkeypatch):  # noqa: F811
    from cuse.app import server
    monkeypatch.setattr(server, "FILE_CAP", 10)
    c, work, url = opened
    (work / "a.txt").write_bytes(b"x" * 11)
    got = c.call("GET", url(work / "a.txt", "&view=1"))[1]
    assert got["truncated"] is True and got["content"] == "x" * 10 and got["size"] == 11
    (work / "a.csv").write_bytes(b"a,b\n1,2\n3,4\n")
    assert c.call("GET", url(work / "a.csv", "&view=1"))[1]["sheets"][0] == {"name": "a", "rows": [["a", "b"], ["1", "2"]], "more": True}
    (work / "a.pdf").write_bytes(PDF)
    got = c.call("GET", url(work / "a.pdf", "&view=1"))[1]
    assert got["kind"] == "pdf" and "content" not in got
    (work / "bad.docx").write_bytes(b"PK\x03\x04 no")
    status, got, _ = c.call("GET", url(work / "bad.docx", "&view=1"))
    assert status == 200 and got["kind"] == "binary" and got["why"]

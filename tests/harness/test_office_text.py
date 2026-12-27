"""Office files read as text: what the finish check and read_file show (cuse/office_text.py)."""
import zipfile

from cuse import office_text, verify

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
R = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


def docx(path, paras):
    body = "".join(
        f'<w:p><w:pPr>{f"<w:pStyle w:val=\"{s}\"/>" if s else ""}{"<w:numPr/>" if lst else ""}</w:pPr>'
        f'<w:r><w:t>{t}</w:t></w:r></w:p>' for s, t, lst in paras)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", f"<w:document {W}><w:body>{body}<w:p/></w:body></w:document>")
        z.writestr("word/styles.xml", f'<w:styles {W}><w:style w:styleId="Heading1"><w:name w:val="heading 1"/>'
                                      f'</w:style></w:styles>')
    return path


def xlsx(path, rows):
    cells = "".join(f'<row r="{n}">' + "".join(c for c in row) + "</row>" for n, row in enumerate(rows, 1))
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {S} {R}><sheets><sheet name="Sheet1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr("xl/sharedStrings.xml", f'<sst {S}><si><t>Rent</t></si><si><t>Food</t></si></sst>')
        z.writestr("xl/worksheets/sheet1.xml", f"<worksheet {S}><sheetData>{cells}</sheetData></worksheet>")
    return path


def test_a_word_file_shows_each_paragraphs_style(tmp_path):
    p = docx(tmp_path / "notes.docx", [("", "Trip notes", False), ("Heading1", "Pack the tent", False),
                                         ("", "Buy rope", True)])
    assert office_text.text(p).splitlines() == [
        "[Normal] Trip notes", "[Heading 1] Pack the tent", "[Normal, list item] Buy rope"]


def test_a_sheet_shows_cells_with_their_formula_and_saved_value(tmp_path):
    p = xlsx(tmp_path / "budget.xlsx", [
        ['<c r="A1" t="s"><v>0</v></c>', '<c r="B1"><v>1200</v></c>'],
        ['<c r="A2" t="s"><v>1</v></c>', '<c r="B2"><v>450</v></c>'],
        ['<c r="A3"><f>SUM(B1:B2)</f><v>1650</v></c>', '<c r="B3"><f>B1*2</f></c>']])
    got = office_text.text(p)
    assert 'Sheet "Sheet1":' in got
    assert "A1: Rent | B1: 1200" in got
    assert "A3: =SUM(B1:B2) -> 1650" in got          # the formula's cell is named: A3, not B3
    assert "B3: =B1*2 -> (no saved value)" in got


def test_the_finish_check_shows_an_office_file_not_a_binary_line(tmp_path):
    p = docx(tmp_path / "notes.docx", [("Heading1", "Pack the tent", False)])
    shown = verify._show(p)
    assert "binary" not in shown and "[Heading 1] Pack the tent" in shown


def test_a_broken_or_other_file_is_not_read_as_office(tmp_path):
    bad = tmp_path / "x.docx"
    bad.write_bytes(b"not a zip")
    assert office_text.text(bad) is None
    assert office_text.text(tmp_path / "x.txt") is None
    assert "binary" in verify._show(bad) or "x.docx" in verify._show(bad)


def test_read_file_reads_a_sheet(tmp_path):
    from cuse.tools import files
    p = xlsx(tmp_path / "b.xlsx", [['<c r="A1"><f>1+1</f><v>2</v></c>']])
    got = files._office_text(p)
    assert got and "A1: =1+1 -> 2" in got


def rezip(path, **parts):
    """The same Office file with some of its parts replaced."""
    with zipfile.ZipFile(path) as z:
        held = {n: z.read(n) for n in z.namelist()}
    held.update({n.replace("__", "/"): v for n, v in parts.items()})
    with zipfile.ZipFile(path, "w") as z:
        for n, v in held.items():
            z.writestr(n, v)


def test_a_sheet_is_not_read_past_the_cell_cap(tmp_path):
    """The rest of the sheet is broken on purpose: reading it all would find that out."""
    p = xlsx(tmp_path / "big.xlsx", [])
    rows = "".join(f'<row r="{n}"><c r="A{n}"><v>{n}</v></c></row>' for n in range(1, 6001))
    rezip(p, **{"xl__worksheets__sheet1.xml": f"<worksheet {S}><sheetData>{rows}<broken"})
    got = office_text.text(p)
    assert "A1: 1" in got and "A2000: 2000" in got and "A2001" not in got
    assert "stopped after 2000 cells" in got


def test_a_sheet_larger_than_the_limit_is_read_to_the_limit_and_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(office_text, "MAX_PART", 20_000, raising=False)
    p = xlsx(tmp_path / "wide.xlsx", [[f'<c r="A{n}"><v>{n}</v></c>'] for n in range(1, 1501)])
    got = office_text.text(p)
    assert "A1: 1" in got and "A1500" not in got and "too large" in got


def test_a_shared_text_past_the_limit_is_not_shown_as_its_number(tmp_path, monkeypatch):
    monkeypatch.setattr(office_text, "MAX_PART", 20_000, raising=False)
    p = xlsx(tmp_path / "s.xlsx", [['<c r="A1" t="s"><v>0</v></c>', '<c r="B1" t="s"><v>2999</v></c>']])
    rezip(p, **{"xl__sharedStrings.xml": f"<sst {S}>" + "<si><t>word</t></si>" * 3000 + "</sst>"})
    got = office_text.text(p)
    assert "A1: word" in got and "2999" not in got and "B1: (text not read)" in got


def test_a_document_or_slides_larger_than_the_limit_are_not_unpacked(tmp_path, monkeypatch):
    monkeypatch.setattr(office_text, "MAX_PART", 20_000, raising=False)
    p = docx(tmp_path / "bomb.docx", [("", "x" * 30_000, False)])
    assert office_text.text(p) is None
    assert "binary" in verify._show(p)
    a = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
    deck = tmp_path / "bomb.pptx"
    with zipfile.ZipFile(deck, "w") as z:           # each slide fits, all of them do not
        for n in range(1, 4):
            z.writestr(f"ppt/slides/slide{n}.xml", f"<s {a}><a:p><a:t>{'y' * 9000}</a:t></a:p></s>")
    assert office_text.text(deck) is None

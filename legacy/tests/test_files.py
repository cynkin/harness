"""A file the goal names, read as data for a form (agent/files.py, cua's recipe)."""
import json
import zipfile

import pytest

from agent import files, profile
from legacy.agent_engine import engine


def _pdf(path, text):
    """A one-page PDF holding `text`, written by hand: no PDF writer needed."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>",
               b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
               b"/Resources << /Font << /F1 5 0 R >> >> >>",
               b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for n, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % n + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    path.write_bytes(bytes(out))


def test_text_csv_docx_and_pdf_are_read(tmp_path):
    (tmp_path / "a.txt").write_text("Name: Ravi Kumar\n", encoding="utf-8")
    (tmp_path / "b.csv").write_text("name,city\nRavi,Pune\n", encoding="utf-8")
    with zipfile.ZipFile(tmp_path / "c.docx", "w") as z:
        z.writestr("word/document.xml", "<w:document><w:p><w:r><w:t>Ravi Kumar</w:t></w:r></w:p>"
                                        "<w:p><w:r><w:t>Pune</w:t></w:r></w:p></w:document>")
    assert files.read(tmp_path / "a.txt") == "Name: Ravi Kumar"
    assert files.read(tmp_path / "b.csv") == "name,city\nRavi,Pune"
    assert files.read(tmp_path / "c.docx") == "Ravi Kumar\nPune"
    assert files.read(tmp_path / "missing.txt") is None
    (tmp_path / "d.exe").write_bytes(b"MZ")
    assert files.read(tmp_path / "d.exe") is None
    pytest.importorskip("pypdf")
    _pdf(tmp_path / "e.pdf", "Ravi Kumar, Pune")
    assert "Ravi Kumar, Pune" in files.read(tmp_path / "e.pdf")


def test_a_form_is_filled_from_the_file_before_the_profile_and_only_locally(monkeypatch, tmp_path):
    cv = tmp_path / "resume.txt"
    cv.write_text("Ravi Kumar\nravi@example.com\n", encoding="utf-8")
    goal = f"fill in this form from {cv}"
    run = engine.Run(None, goal)
    assert run.from_files == [f"--- the file resume.txt ---\nRavi Kumar\nravi@example.com"]
    prompts = []
    monkeypatch.setattr(engine.advisor, "write", lambda *a, **k: pytest.fail("the file left the machine"))
    monkeypatch.setattr(engine.ollama, "generate", lambda model, prompt, **k: prompts.append(prompt)
                        or json.dumps({"text": "Ravi Kumar"}))
    state = {"text": "Application form", "controls": []}
    with profile.use({"name": "Ana"}):
        text, source, ask = run.value_for("1", {"label": "Full name"}, {}, state)
    assert (text, ask) == ("Ravi Kumar", None)
    assert "ravi@example.com" in prompts[0]
    # A value the file does not hold is not made up.
    monkeypatch.setattr(engine.ollama, "generate", lambda *a, **k: json.dumps({"text": "555-0100"}))
    text, why, ask = run.value_for("2", {"label": "Phone"}, {}, state)
    assert text is None and ask["options"] == [engine.TYPE_IT, engine.LEAVE_EMPTY]


def test_without_a_file_the_writer_may_use_the_advisor(monkeypatch):
    run = engine.Run(None, "fill the reference from the page")
    assert run.from_files == []
    monkeypatch.setattr(engine.advisor, "write", lambda *a, **k: json.dumps({"text": "R-77"}))
    assert json.loads(run.write_locally("prompt", 96)) == {"text": "R-77"}

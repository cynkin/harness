"""Office first (document-tools.md, owner 8 Dec).
Each job's engine order and fallback, the python-docx basics, and office.py touching only its
own instance. No real Office is started: it is absent, or a fake stands in its place."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from cuse import config as config_module
from cuse.tools import documents, office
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
    monkeypatch.setattr(office, "available", lambda app: False)


@pytest.fixture
def none_installed(monkeypatch):
    monkeypatch.setattr(documents, "find_pandoc", lambda: None)
    monkeypatch.setattr(documents, "find_soffice", lambda: None)
    monkeypatch.setattr(documents, "has_docx", lambda: False)


def _pdf_bytes() -> bytes:
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (60, 40), "white").save(buf, format="PDF")
    return buf.getvalue()


def _fake_office(monkeypatch, result=None, why="", calls=None):
    """Office present; its job answered by `result` (the PDF written) or failing with `why`."""
    monkeypatch.setattr(office, "available", lambda app: True)

    def run(job, timeout, scratch):
        if calls is not None:
            calls.append(job)
        if result is None:
            return None, why
        if job.get("out"):
            Path(job["out"]).write_bytes(_pdf_bytes())
        return dict(result, ok=True), ""
    monkeypatch.setattr(office, "run", run)


def test_the_engine_order():
    p = documents.plan
    assert p("docx", "pdf") == ["office", "soffice"]
    assert p("xlsx", "pdf") == ["office", "soffice"] and p("pptx", "pdf") == ["office", "soffice"]
    assert p("md", "docx") == ["pandoc", "python-docx"] and p("docx", "md") == ["pandoc", "python-docx"]
    assert p("docx", "odt") == ["pandoc", "soffice"]
    assert p("xlsx", "csv") == ["soffice"] and p("csv", "html") == ["builtin"]
    assert p("zip", "pdf") == []


def test_office_converts_first(ctx, monkeypatch, none_installed):
    calls = []
    _fake_office(monkeypatch, {}, calls=calls)
    (ctx.workdir / "r.docx").write_bytes(b"PK")
    r = documents.convert_document({"path": "r.docx", "to": "pdf"}, ctx)
    assert r.ok and r.data["converter"] == "office" and (ctx.workdir / "r.pdf").is_file()
    assert calls[0]["app"] == "word" and calls[0]["kind"] == "pdf"


def test_office_failing_falls_back_to_libreoffice(ctx, monkeypatch):
    _fake_office(monkeypatch, None, why="Word: the file is damaged")
    monkeypatch.setattr(documents, "find_soffice", lambda: "soffice")

    def run(cmd, timeout):
        (Path(cmd[cmd.index("--outdir") + 1]) / "r.pdf").write_bytes(b"%PDF")
        return 0, ""
    monkeypatch.setattr(documents, "_run", run)
    (ctx.workdir / "r.docx").write_bytes(b"PK")
    r = documents.convert_document({"path": "r.docx", "to": "pdf"}, ctx)
    assert r.ok and r.data["converter"] == "soffice" and "damaged" in r.text


def test_none_working_names_every_engine_tried(ctx, none_installed):
    (ctx.workdir / "r.xlsx").write_bytes(b"PK")
    r = documents.convert_document({"path": "r.xlsx", "to": "pdf"}, ctx)
    assert not r.ok and "office:" in r.text and "Microsoft Office" in r.text and "LibreOffice" in r.text


def test_recalculate_in_excel_first(ctx, monkeypatch, none_installed):
    calls = []
    _fake_office(monkeypatch, {"sheets": [{"name": "Data", "csv": "a,b\n1,2\n"}], "saved": False}, calls=calls)
    (ctx.workdir / "m.xlsx").write_bytes(b"PK")
    r = documents.recalculate_sheet({"path": "m.xlsx"}, ctx)
    assert r.ok and r.data["engine"] == "excel" and "--- sheet Data ---" in r.text and "1,2" in r.text
    assert (calls[0]["app"], calls[0]["kind"], calls[0]["save"]) == ("excel", "recalc", False)


def test_recalculate_falls_back_and_says_why(ctx, monkeypatch, none_installed):
    _fake_office(monkeypatch, None, why="Excel did not finish")
    (ctx.workdir / "m.xlsx").write_bytes(b"PK")
    r = documents.recalculate_sheet({"path": "m.xlsx"}, ctx)
    assert not r.ok and "excel: Excel did not finish" in r.text and "LibreOffice" in r.text


@pytest.mark.skipif(not documents.has_pdfium(), reason="pypdfium2 is not installed")
def test_render_an_office_file_through_office(ctx, monkeypatch, none_installed):
    _fake_office(monkeypatch, {})
    (ctx.workdir / "deck.pptx").write_bytes(b"PK")
    r = documents.render_document({"path": "deck.pptx"}, ctx)
    assert r.ok and r.data["page_count"] == 1 and r.data["renderer"] == "pypdfium2"


def test_render_with_no_renderer_says_what_to_install(ctx, monkeypatch):
    monkeypatch.setattr(documents, "has_pdfium", lambda: False)
    monkeypatch.setattr(documents, "has_fitz", lambda: False)
    (ctx.workdir / "a.pdf").write_bytes(_pdf_bytes())
    r = documents.render_document({"path": "a.pdf"}, ctx)
    assert not r.ok and "pip install pypdfium2" in r.text and "PyMuPDF" not in r.text   # never offered


@pytest.mark.skipif(not documents.has_docx(), reason="python-docx is not installed")
def test_python_docx_basics_both_ways(ctx, monkeypatch):
    monkeypatch.setattr(documents, "find_pandoc", lambda: None)
    (ctx.workdir / "n.md").write_text("# Title\n\nSome text\nwrapped.\n\n- one\n- two\n\n1. first\n",
                                      encoding="utf-8")
    r = documents.convert_document({"path": "n.md", "to": "docx"}, ctx)
    assert r.ok and r.data["converter"] == "python-docx" and "pandoc is not installed" in r.text
    r = documents.convert_document({"path": "n.docx", "to": "md", "out": "back.md"}, ctx)
    back = (ctx.workdir / "back.md").read_text(encoding="utf-8")
    assert r.ok and "# Title" in back and "Some text wrapped." in back and "- one" in back and "1. first" in back


# --- office.py: only its own instance

def test_whose_instance():
    assert office.owns(100.0, 99.0)                     # started after the request: ours
    assert not office.owns(90.0, 99.0)                  # already running: the owner's
    assert not office.owns(None, 99.0)                  # unknown: never ours


def test_the_app_for_each_file():
    assert office.app_for("DOCX") == "word" and office.app_for(".xlsx") == "excel"
    assert office.app_for("pptx") == "powerpoint" and office.app_for("pdf") is None


class _App:
    """A fake Office application that records what was set and whether it was quit."""
    def __init__(self):
        object.__setattr__(self, "set", {})
        object.__setattr__(self, "quit", False)

    def __setattr__(self, name, value):
        self.set[name] = value

    def Quit(self):
        object.__setattr__(self, "quit", True)


def _job(tmp_path, app="word", kind="pdf"):
    return {"app": app, "kind": kind, "src": str(tmp_path / "a.docx"), "out": str(tmp_path / "a.pdf"),
            "pid_file": str(tmp_path / "pid.json"), "result_file": str(tmp_path / "res.json")}


def _work(tmp_path, app, created, kind="word"):
    return office.work(_job(tmp_path, kind), dispatch=lambda progid: app,
                       pid_of=lambda a, k: (42, created), now=lambda: 100.0)


def test_an_instance_not_ours_is_left_alone(tmp_path):
    app = _App()
    res = _work(tmp_path, app, 50.0)
    assert not res["ok"] and "did not start" in res["why"]
    assert not app.quit and not app.set                 # no Quit, no Visible, no macro setting


def test_the_owners_powerpoint_is_used_but_never_changed_or_quit(tmp_path, monkeypatch):
    app = _App()
    monkeypatch.setattr(office, "_pdf", lambda a, kind, src, out: {"ok": True, "path": out})
    res = _work(tmp_path, app, 50.0, "powerpoint")
    assert res["ok"] and not app.quit and not app.set


def test_our_instance_is_quieted_and_quit(tmp_path, monkeypatch):
    app = _App()
    monkeypatch.setattr(office, "_pdf", lambda a, kind, src, out: {"ok": True, "path": out})
    res = _work(tmp_path, app, 101.0, "excel")
    assert res["ok"] and app.quit
    assert app.set["Visible"] is False and app.set["AutomationSecurity"] == office.FORCE_DISABLE
    assert app.set["EnableEvents"] is False
    assert json.loads((tmp_path / "pid.json").read_text())["ours"] is True


def test_our_instance_is_quit_even_when_the_job_fails(tmp_path, monkeypatch):
    app = _App()

    def boom(*a):
        raise RuntimeError("Excel cannot open the file")
    monkeypatch.setattr(office, "_pdf", boom)
    res = _work(tmp_path, app, 101.0, "excel")
    assert not res["ok"] and "cannot open" in res["why"] and app.quit


def test_stopping_is_by_recorded_id_and_start_time(tmp_path, monkeypatch):
    import psutil
    killed = []

    class Proc:
        def __init__(self, pid):
            self.pid = pid

        def create_time(self):
            return 101.0

        def wait(self, timeout=None):
            raise psutil.TimeoutExpired(timeout)

        def kill(self):
            killed.append(self.pid)
    monkeypatch.setattr(psutil, "Process", Proc)
    rec = tmp_path / "pid.json"
    rec.write_text(json.dumps({"pid": 42, "created": 101.0, "ours": True}))
    assert office.stop_recorded(rec, wait=0) == "stopped" and killed == [42]
    rec.write_text(json.dumps({"pid": 42, "created": 55.0, "ours": True}))      # that id is another process now
    assert office.stop_recorded(rec) == "another process now has that id" and killed == [42]
    rec.write_text(json.dumps({"pid": 42, "created": 101.0, "ours": False}))    # the owner's instance
    assert office.stop_recorded(rec) == "not ours" and killed == [42]

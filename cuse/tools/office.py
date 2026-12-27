"""Microsoft Office through COM, for the document tools (docs/designs/document-tools.md,
"Office first"). Windows only.

The parent (`run`) writes a job file and starts `python -m cuse.tools.office <job>`, so a hung
Office dialog cannot hang the run. The worker asks COM for a new instance, finds that instance's
process by its window, and counts it as its own only if the process started after the request.
Only its own instance is made quiet, quit, or stopped, and stopping is by the recorded process id
after checking the start time: never by name, since the owner may have Word or Excel open.
"""
from __future__ import annotations

import csv
import io
import json
import os
import sys
import time
import uuid
from pathlib import Path

PROGIDS = {"word": "Word.Application", "excel": "Excel.Application", "powerpoint": "PowerPoint.Application"}
WORD = {"doc", "docx", "docm", "dot", "dotx", "rtf", "odt"}
EXCEL = {"xls", "xlsx", "xlsm", "xlsb", "ods", "csv"}
POWERPOINT = {"ppt", "pptx", "pptm", "pps", "ppsx", "odp"}
FORCE_DISABLE = 3              # msoAutomationSecurityForceDisable: no document's macros run
QUIT_WAIT = 10.0               # seconds an instance of our own gets to exit after Quit
SLACK = 0.5                    # seconds of clock slack when comparing a start time to the request


def app_for(ext: str) -> str | None:
    ext = ext.lower().lstrip(".")
    return "word" if ext in WORD else "excel" if ext in EXCEL else "powerpoint" if ext in POWERPOINT else None


def available(app: str) -> bool:
    """Windows, pywin32 importable, and the Office application registered for COM."""
    if os.name != "nt" or app not in PROGIDS:
        return False
    try:
        import win32com.client  # noqa: F401
        import winreg
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, PROGIDS[app] + r"\CLSID"))
        return True
    except (ImportError, OSError):
        return False


def owns(created: float | None, asked_at: float) -> bool:
    """An instance is ours only if its process started after we asked for it. Unknown: not ours."""
    return created is not None and created >= asked_at - SLACK


# ---------------------------------------------------------------- the parent

def stop_recorded(pid_file: Path, wait: float = 0.0) -> str:
    """Stop the instance the worker recorded, if it was its own and is still running: by its
    process id, and only if the process with that id started at the recorded time."""
    try:
        rec = json.loads(Path(pid_file).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "no record"
    if not rec.get("ours") or not rec.get("pid"):
        return "not ours"
    import psutil
    try:
        p = psutil.Process(int(rec["pid"]))
        if abs(p.create_time() - float(rec.get("created") or 0)) > 0.01:
            return "another process now has that id"
        try:
            p.wait(timeout=wait)
            return "exited"
        except psutil.TimeoutExpired:
            p.kill()
            return "stopped"
    except psutil.NoSuchProcess:
        return "exited"


def run(job: dict, timeout: float, scratch: Path) -> tuple[dict | None, str]:
    """Do one job in a child process: ({"ok": True, ...}, "") or (None, why not)."""
    from .documents import _run
    scratch = Path(scratch)
    scratch.mkdir(parents=True, exist_ok=True)
    job = dict(job, pid_file=str(scratch / "office-pid.json"), result_file=str(scratch / "office-result.json"))
    job_file = scratch / "office-job.json"
    job_file.write_text(json.dumps(job), encoding="utf-8")
    code, text = _run([sys.executable, "-m", "cuse.tools.office", str(job_file)], timeout)
    if code == -1:                                   # out of time: a dialog, a hang
        stop_recorded(Path(job["pid_file"]))
        return None, f"Office did not finish in {timeout:g} seconds"
    stop_recorded(Path(job["pid_file"]), wait=QUIT_WAIT)
    try:
        res = json.loads(Path(job["result_file"]).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, f"Office gave no result ({text[-300:] or f'exit {code}'})"
    if not res.get("ok"):
        return None, str(res.get("why") or "Office failed")
    return res, ""


# ---------------------------------------------------------------- the worker

def _pid_of(app, kind: str) -> tuple[int | None, float | None]:
    """(process id, start time) of this instance, found by its main window."""
    try:
        import psutil
        import win32gui
        import win32process
        if kind == "excel":
            hwnd = int(app.Hwnd)
        elif kind == "powerpoint":
            hwnd = int(app.HWND)
        else:                                         # Word: its main window, by a caption we set
            old, mark = app.Caption, f"cuse-office-{uuid.uuid4().hex}"
            app.Caption = mark
            try:
                hwnd = win32gui.FindWindow("OpusApp", mark)
            finally:
                app.Caption = old
        if not hwnd:
            return None, None
        pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        return pid, psutil.Process(pid).create_time()
    except Exception:
        return None, None


def _quiet(app, kind: str) -> None:
    """Our own instance only: no window, no alerts, no macros, no events."""
    app.AutomationSecurity = FORCE_DISABLE
    if kind == "word":
        app.Visible = False
        app.DisplayAlerts = 0                         # wdAlertsNone
    elif kind == "excel":
        app.Visible = False
        app.DisplayAlerts = False
        app.EnableEvents = False
        app.AskToUpdateLinks = False
        app.ScreenUpdating = False
    else:
        app.DisplayAlerts = 1                         # ppAlertsNone; PowerPoint cannot hide itself


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if hasattr(v, "isoformat"):
        return v.isoformat(sep=" ") if hasattr(v, "hour") else v.isoformat()
    return str(v)


def _rows(value) -> list[list[str]]:
    if value is None:
        return []
    if not isinstance(value, tuple):
        return [[_cell(value)]]
    return [[_cell(c) for c in (row if isinstance(row, tuple) else (row,))] for row in value]


def _pdf(app, kind: str, src: str, out: str) -> dict:
    import pythoncom
    miss = pythoncom.Missing
    if kind == "word":
        # Open(FileName, ConfirmConversions, ReadOnly, AddToRecentFiles, PasswordDocument,
        #      PasswordTemplate, Revert, WritePasswordDocument, WritePasswordTemplate, Format,
        #      Encoding, Visible): an empty password fails at once instead of asking.
        doc = app.Documents.Open(src, False, True, False, "", "", False, "", "", 0, miss, False)
        try:
            doc.ExportAsFixedFormat(out, 17)                       # wdExportFormatPDF
        finally:
            doc.Close(0)                                           # wdDoNotSaveChanges
    elif kind == "excel":
        wb = _open_book(app, src, read_only=True)
        try:
            wb.ExportAsFixedFormat(0, out)                         # xlTypePDF
        finally:
            wb.Close(False)
    else:
        pres = app.Presentations.Open(src, True, False, False)     # ReadOnly, Untitled, WithWindow
        try:
            pres.SaveAs(out, 32)                                   # ppSaveAsPDF
        finally:
            pres.Close()
    return {"ok": True, "path": out}


def _open_book(app, src: str, read_only: bool):
    import pythoncom
    miss = pythoncom.Missing
    # Open(Filename, UpdateLinks, ReadOnly, Format, Password, WriteResPassword,
    #      IgnoreReadOnlyRecommended, Origin, Delimiter, Editable, Notify, Converter, AddToMru)
    return app.Workbooks.Open(src, 0, read_only, miss, "", "", True, miss, miss, False, False, miss, False)


def _recalc(app, src: str, save: bool) -> dict:
    wb = _open_book(app, src, read_only=not save)
    try:
        app.CalculateFull()
        sheets = []
        for ws in wb.Worksheets:
            buf = io.StringIO()
            csv.writer(buf, lineterminator="\n").writerows(_rows(ws.UsedRange.Value))
            sheets.append({"name": str(ws.Name), "csv": buf.getvalue()})
        if save:
            wb.Save()
    finally:
        wb.Close(False)
    return {"ok": True, "sheets": sheets, "saved": bool(save)}


def work(job: dict, dispatch=None, pid_of=None, now=time.time) -> dict:
    """One job against one instance. `dispatch` and `pid_of` are seams for the tests."""
    kind = job["app"]
    if dispatch is None:
        import win32com.client
        dispatch = win32com.client.DispatchEx
    pid_of = pid_of or _pid_of
    asked = now()
    app = dispatch(PROGIDS[kind])
    pid, created = pid_of(app, kind)
    ours = owns(created, asked)
    Path(job["pid_file"]).write_text(json.dumps({"pid": pid, "created": created, "ours": ours}), encoding="utf-8")
    if not ours and kind != "powerpoint":
        # DispatchEx makes a new Word or Excel; one we cannot tie to our request is left alone.
        return {"ok": False, "why": f"{PROGIDS[kind]} handed back an instance cuse did not start"}
    try:
        if ours:
            _quiet(app, kind)
        if job["kind"] == "recalc":
            return _recalc(app, job["src"], bool(job.get("save")))
        return _pdf(app, kind, job["src"], job["out"])
    except Exception as e:
        return {"ok": False, "why": f"{PROGIDS[kind]}: {getattr(e, 'excepinfo', None) and e.excepinfo[2] or e}"}
    finally:
        if ours:                                     # never quit the owner's own instance
            try:
                app.Quit()
            except Exception:
                pass


def main(argv: list[str]) -> int:
    job = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    import pythoncom
    pythoncom.CoInitialize()
    try:
        res = work(job)
    except Exception as e:
        res = {"ok": False, "why": f"{type(e).__name__}: {e}"}
    finally:
        pythoncom.CoUninitialize()
    Path(job["result_file"]).write_text(json.dumps(res), encoding="utf-8")
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

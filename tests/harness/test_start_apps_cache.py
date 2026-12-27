"""app_open's Start menu list is kept on disk (speed-screen.md 13, part 6)."""
import json
import time

from cuse.tools import app


def _fresh(monkeypatch, tmp_path, apps):
    calls = []

    def start_menu():
        calls.append(1)
        return dict(apps)
    monkeypatch.setattr(app.surface, "start_menu", start_menu)
    monkeypatch.setattr(app, "_apps_file", lambda: tmp_path / "start_apps.json")
    monkeypatch.setattr(app, "_APPS_MEMO", None)
    monkeypatch.setattr(app, "_APPS_AT", 0.0)
    return calls


def test_kept_list_is_used_without_a_read(monkeypatch, tmp_path):
    calls = _fresh(monkeypatch, tmp_path, {"Calc": "calc!App"})
    (tmp_path / "start_apps.json").write_text(json.dumps({"Kept App": "kept!App"}), encoding="utf-8")
    ops = app.DesktopOps() if hasattr(app, "DesktopOps") else type(app.DESKTOP)()
    assert ops.start_apps(cached=True) == {"Kept App": "kept!App"}
    time.sleep(0.2)                     # the background refresh
    assert calls and json.loads((tmp_path / "start_apps.json").read_text(encoding="utf-8")) == {"Calc": "calc!App"}


def test_an_app_missing_from_the_kept_list_is_read_fresh(monkeypatch, tmp_path):
    calls = _fresh(monkeypatch, tmp_path, {"New App": "new!App"})
    (tmp_path / "start_apps.json").write_text(json.dumps({"Old App": "old!App"}), encoding="utf-8")
    monkeypatch.setattr(app, "DESKTOP", type(app.DESKTOP)())
    spec, why = app._resolve("New App")
    assert spec and spec["id"] == "new!App", why
    assert calls


def test_no_kept_list_reads_and_keeps(monkeypatch, tmp_path):
    calls = _fresh(monkeypatch, tmp_path, {"Calc": "calc!App"})
    monkeypatch.setattr(app, "DESKTOP", type(app.DESKTOP)())
    spec, _ = app._resolve("calc")
    assert spec["id"] == "calc!App" and len(calls) == 1
    assert (tmp_path / "start_apps.json").exists()

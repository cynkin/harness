"""The `cuse` command's update notice (cuse/update_notice.py)."""
import io
import sys

from cuse import update_notice as un


def manifest(version="0.1.3", critical=False, min_version=""):
    return {"version": version, "critical": critical, "min_version": min_version, "notes": ""}


def run(tmp_path, monkeypatch, current, m, exe=None):
    monkeypatch.setenv("CUSE_APP_VERSION", current)
    if exe:
        monkeypatch.setattr(sys, "executable", str(exe))
    out = io.StringIO()
    why = un.at_start(tmp_path, out=out, fetcher=lambda url: m)
    return why, out.getvalue()


def test_a_checkout_never_checks(tmp_path, monkeypatch):
    monkeypatch.delenv("CUSE_APP_VERSION", raising=False)
    monkeypatch.delenv("CUSE_UPDATE_URL", raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "python.exe"))
    called = []
    assert un.at_start(tmp_path, out=io.StringIO(), fetcher=lambda u: called.append(u)) == ""
    assert called == []


def test_a_newer_release_is_one_line_and_the_run_goes_on(tmp_path, monkeypatch):
    exe = tmp_path / "venv" / "Lib" / "site-packages" / "cuse_cli" / "bin" / "cuse-cli.exe"
    why, said = run(tmp_path, monkeypatch, "0.1.2", manifest(), exe)
    assert why == ""
    assert said.strip() == "cuse 0.1.3 is available: run uv tool upgrade cuse-cli (or pip install -U cuse-cli)."


def test_the_desktop_copy_is_told_to_update_the_app(tmp_path, monkeypatch):
    exe = tmp_path / "cuse" / "server" / "cuse-cli.exe"
    _, said = run(tmp_path, monkeypatch, "0.1.2", manifest(), exe)
    assert "open the cuse app and press Update" in said


def test_up_to_date_says_nothing(tmp_path, monkeypatch):
    assert run(tmp_path, monkeypatch, "0.1.3", manifest()) == ("", "")


def test_a_critical_release_stops_new_tasks(tmp_path, monkeypatch):
    why, said = run(tmp_path, monkeypatch, "0.1.2", manifest(critical=True))
    assert "0.1.3 is a critical update" in why and "no new task starts" in why
    assert said.startswith("cuse: ")


def test_below_min_version_stops_new_tasks(tmp_path, monkeypatch):
    why, _ = run(tmp_path, monkeypatch, "0.1.0", manifest(min_version="0.1.2"))
    assert "no longer supported" in why


def test_the_answer_is_kept_and_offline_keeps_the_last_one(tmp_path, monkeypatch):
    monkeypatch.setenv("CUSE_APP_VERSION", "0.1.2")
    calls = []
    un.status(tmp_path, now=1000.0, fetcher=lambda u: calls.append(u) or manifest(critical=True))
    s = un.status(tmp_path, now=1001.0, fetcher=lambda u: calls.append(u) or manifest())
    assert len(calls) == 1 and s["required"]                    # within updates.every: no request

    def offline(u):
        raise OSError("offline")
    s = un.status(tmp_path, now=1000.0 + 4 * 3600, fetcher=offline)
    assert s["required"]                                        # offline: the last answer stands


def test_offline_with_nothing_kept_lets_the_command_run(tmp_path, monkeypatch):
    monkeypatch.setenv("CUSE_APP_VERSION", "0.1.2")

    def offline(u):
        raise OSError("offline")
    assert un.at_start(tmp_path, out=io.StringIO(), fetcher=offline) == ""


def test_the_version_file_of_the_build_is_read(tmp_path, monkeypatch):
    monkeypatch.delenv("CUSE_APP_VERSION", raising=False)
    (tmp_path / "VERSION").write_text("0.1.3", encoding="ascii")
    monkeypatch.setattr(sys, "executable", str(tmp_path / "cuse-cli.exe"))
    assert un.version() == "0.1.3"

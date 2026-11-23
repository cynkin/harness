"""Remote updates (docs/designs/distribution.md, "Updates"): the decision, and the server's guard."""
import json

from cuse.app import updates
from cuse.app.updates import Updates, decide

from .test_app_server import make  # noqa: F401  (the fixture)


def test_decide_newer_critical_and_min_version():
    assert decide("0.1.1", None)["required"] is False
    s = decide("0.1.1", {"version": "0.1.2", "notes": "fixes"})
    assert s["newer"] and not s["required"] and s["notes"] == "fixes"
    s = decide("0.1.1", {"version": "0.1.2", "critical": True})
    assert s["required"] and "critical" in s["reason"]
    # A critical flag on the release already installed asks nothing.
    assert decide("0.1.2", {"version": "0.1.2", "critical": True})["required"] is False
    s = decide("0.1.1", {"version": "0.1.1", "min_version": "0.1.2"})
    assert s["required"] and "0.1.2" in s["reason"]
    assert decide("0.10.0", {"version": "0.9.9", "min_version": "0.2"})["required"] is False


def test_checks_only_when_installed_or_told(monkeypatch):
    monkeypatch.delenv("CUSE_APP_VERSION", raising=False)
    monkeypatch.delenv("CUSE_UPDATE_URL", raising=False)
    calls = []
    u = Updates("0.1.1", fetcher=lambda url: calls.append(url) or {})
    assert u.status(refresh=True)["enabled"] is False and calls == []


def test_a_failed_read_keeps_the_last_answer(monkeypatch):
    monkeypatch.setenv("CUSE_UPDATE_URL", "x")
    answers = [{"version": "0.2.0", "critical": True}]
    def fetch(url):
        if answers:
            return answers.pop()
        raise OSError("offline")
    u = Updates("0.1.1", fetcher=fetch)
    assert u.status(refresh=True)["required"]
    s = u.status(refresh=True)
    assert s["required"] and "offline" in s["error"]


def test_a_local_manifest_file(tmp_path, monkeypatch):
    f = tmp_path / "latest.json"
    f.write_text(json.dumps({"version": "9.9.9", "min_version": "9.0.0"}), encoding="utf-8")
    monkeypatch.setenv("CUSE_UPDATE_URL", f"file:///{f}")
    assert Updates("0.1.1").status(refresh=True)["required"]


def test_the_server_refuses_runs_while_an_update_is_required(make, tmp_path, monkeypatch):  # noqa: F811
    f = tmp_path / "latest.json"
    f.write_text(json.dumps({"version": "9.9.9", "critical": True, "notes": "security fix"}), encoding="utf-8")
    monkeypatch.setenv("CUSE_UPDATE_URL", str(f))
    c = make()
    status, body, _ = c.call("GET", "/api/update?refresh=1")
    assert status == 200 and body["required"] and body["notes"] == "security fix"
    status, body, _ = c.call("POST", "/api/sessions", {"goal": "anything"})
    assert status == 426 and "Update cuse" in body["error"]
    assert c.call("POST", "/api/sessions/nope/message", {"text": "go on"})[0] == 426

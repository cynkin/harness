"""`python -m agent.doctor` (Agent-Reach's doctor): every piece checked before a run."""
from agent import config, doctor


def test_a_check_that_breaks_is_itself_a_failure():
    def broken():
        raise RuntimeError("no such thing")
    results = doctor.run([("fine", lambda: (doctor.OK, "all there", "")), ("broken", broken)])
    assert results[0][1] == doctor.OK
    assert results[1][:2] == ("broken", doctor.FAIL) and "no such thing" in results[1][2]


def test_a_missing_model_says_what_to_pull(monkeypatch):
    class Reply:
        def raise_for_status(self):
            pass

        def json(self):
            return {"models": [{"name": config.PLANNER}]}
    monkeypatch.setattr(doctor.requests, "get", lambda *a, **k: Reply())
    status, detail, fix = doctor._ollama()
    assert status == doctor.FAIL and config.VLM in detail and f"ollama pull {config.VLM}" in fix


def test_an_unreachable_host_fails_with_where_to_look(monkeypatch):
    def down(*a, **k):
        raise doctor.requests.ConnectionError()
    monkeypatch.setattr(doctor.requests, "get", down)
    status, detail, fix = doctor._ollama()
    assert status == doctor.FAIL and config.OLLAMA_URL in detail and config.HOST in fix


def test_the_exit_code_is_the_verdict(monkeypatch, capsys):
    monkeypatch.setattr(doctor, "CHECKS", [("a", lambda: (doctor.WARN, "meh", "do x"))])
    monkeypatch.setattr(doctor, "run", lambda checks=None: [("a", doctor.WARN, "meh", "do x")])
    assert doctor.main() == 0
    monkeypatch.setattr(doctor, "run", lambda checks=None: [("a", doctor.FAIL, "down", "fix it")])
    assert doctor.main() == 1
    assert "fix: fix it" in capsys.readouterr().out

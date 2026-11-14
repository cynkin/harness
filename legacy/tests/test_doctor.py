"""`python -m agent.doctor` (Agent-Reach's doctor): every piece checked before a run."""
from agent import config
from legacy.agent_engine import doctor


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
    from agent import ollama
    monkeypatch.setattr(ollama._HTTP, "get", lambda *a, **k: Reply())
    status, detail, fix = doctor._ollama()
    assert status == doctor.FAIL and config.VLM in detail and f"ollama pull {config.VLM}" in fix


def test_no_host_warns_when_the_text_api_can_do_the_text_work(monkeypatch):
    """wdesktop is not always on (29 Sept): with a text API key, a warning."""
    from agent import ollama
    monkeypatch.setattr(ollama, "base", lambda: (_ for _ in ()).throw(ollama.HostDown("none")))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    assert doctor._ollama()[0] == doctor.WARN
    monkeypatch.delenv("DEEPSEEK_API_KEY")
    status, _, fix = doctor._ollama()
    assert status == doctor.FAIL and "HOSTS" in fix


def test_the_exit_code_is_the_verdict(monkeypatch, capsys):
    monkeypatch.setattr(doctor, "CHECKS", [("a", lambda: (doctor.WARN, "meh", "do x"))])
    monkeypatch.setattr(doctor, "run", lambda checks=None: [("a", doctor.WARN, "meh", "do x")])
    assert doctor.main() == 0
    monkeypatch.setattr(doctor, "run", lambda checks=None: [("a", doctor.FAIL, "down", "fix it")])
    assert doctor.main() == 1
    assert "fix: fix it" in capsys.readouterr().out

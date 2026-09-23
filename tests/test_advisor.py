"""agent/advisor.py: which model advises, and that a bad answer never breaks a run."""
from agent import advisor, config


def test_off_means_no_advisor(monkeypatch):
    assert advisor.name() is None                   # conftest turns it off
    assert advisor.advise({"goal": "x"}, "stuck") is None


def test_deepseek_when_its_key_is_set_else_the_local_planner(monkeypatch):
    monkeypatch.setenv("CUSE_ADVISOR", "on")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    assert advisor.name() == f"ollama:{config.PLANNER}"
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    monkeypatch.delenv("CUSE_ADVISOR_MODEL", raising=False)
    assert advisor.name() == "deepseek:deepseek-flash"


def test_the_local_advisor_is_asked_for_json_and_read(monkeypatch):
    monkeypatch.setenv("CUSE_ADVISOR", "on")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    seen = {}

    def generate(model, prompt, **kw):
        seen.update(model=model, prompt=prompt, schema=kw.get("schema"))
        return '{"focus": "  Click \'No thanks\'  ", "question": ""}'
    monkeypatch.setattr(advisor.ollama, "generate", generate)
    reply = advisor.advise({"goal": "save the form", "controls": []}, "it answered BLOCKED")
    assert reply == {"focus": "Click 'No thanks'", "question": None}
    assert seen["model"] == config.PLANNER and seen["schema"] == advisor.SCHEMA
    assert "it answered BLOCKED" in seen["prompt"] and "save the form" in seen["prompt"]


def test_an_answer_that_is_not_json_is_no_advice(monkeypatch):
    monkeypatch.setenv("CUSE_ADVISOR", "on")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setattr(advisor.ollama, "generate", lambda *a, **k: "Click the button!")
    assert advisor.advise({"goal": "x"}, "stuck") is None


def test_deepseek_is_called_with_the_key_and_json_mode(monkeypatch):
    monkeypatch.setenv("CUSE_ADVISOR", "on")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    sent = {}

    class Reply:
        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {"content": '{"focus": null, "question": "13 or 15 inch?"}'}}]}

    def post(url, headers, json, timeout):
        sent.update(url=url, headers=headers, body=json)
        return Reply()
    monkeypatch.setattr(advisor.requests, "post", post)
    assert advisor.advise({"goal": "buy a laptop"}, "stuck") == {"focus": None, "question": "13 or 15 inch?"}
    assert sent["url"].endswith("/chat/completions")
    assert sent["headers"]["Authorization"] == "Bearer sk-test"
    assert sent["body"]["response_format"] == {"type": "json_object"}

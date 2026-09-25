"""agent/advisor.py: which model advises, and that a bad answer never breaks a run."""
from agent import advisor, config


def test_off_means_no_advisor(monkeypatch):
    assert advisor.name() is None                   # conftest turns it off
    assert advisor.advise({"goal": "x"}, "stuck") is None


def test_the_local_planner_first_and_deepseek_when_it_fails(monkeypatch):
    monkeypatch.setenv("CUSE_ADVISOR", "on")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    assert advisor.name() == f"ollama:{config.PLANNER}" and advisor.fallback() is None
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    monkeypatch.delenv("CUSE_ADVISOR_MODEL", raising=False)
    assert advisor.name() == f"ollama:{config.PLANNER}"
    assert advisor.fallback() == "deepseek:deepseek-flash"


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


def test_deepseek_answers_when_the_local_planner_is_down(monkeypatch):
    monkeypatch.setenv("CUSE_ADVISOR", "on")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    sent = {}

    def down(*a, **k):
        raise ConnectionError("the Ollama host is down")
    monkeypatch.setattr(advisor.ollama, "generate", down)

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


def test_a_goal_that_asks_to_know_something_gets_an_answer_from_the_pages(monkeypatch):
    monkeypatch.setenv("CUSE_ADVISOR", "on")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setattr(advisor.ollama, "generate",
                        lambda *a, **k: '{"answer": "The repo has 116k stars."}')
    pages = ["browser-use / browser-use  Star 116k  Fork 13k"]
    assert advisor.answer("Find the number of stars of the browser-use repo", pages) == \
        "The repo has 116k stars."
    assert advisor.answer("search for raft consensus", pages) is None     # asks for nothing


def test_a_number_the_pages_do_not_show_is_no_answer(monkeypatch):
    monkeypatch.setenv("CUSE_ADVISOR", "on")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setattr(advisor.ollama, "generate",
                        lambda *a, **k: '{"answer": "The repo has 118k stars."}')
    assert advisor.answer("Find the number of stars", ["Star 116k  Fork 13k"]) is None


def test_the_full_stop_after_a_number_is_not_part_of_it(monkeypatch):
    monkeypatch.setenv("CUSE_ADVISOR", "on")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setattr(advisor.ollama, "generate",
                        lambda *a, **k: '{"answer": "The latest release is Python 3.14.7."}')
    assert advisor.answer("what is the latest release", ["Latest: Python 3.14.7"]) == \
        "The latest release is Python 3.14.7."

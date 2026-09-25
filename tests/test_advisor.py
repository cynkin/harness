"""agent/advisor.py: which model advises, and that a bad answer never breaks a run."""
from agent import advisor, config


def test_off_means_no_advisor(monkeypatch):
    assert advisor.name() is None                   # conftest turns it off
    assert advisor.advise({"goal": "x"}, "stuck") is None


def test_deepseek_first_and_mai_ui_on_the_host_when_it_fails(monkeypatch):
    monkeypatch.setenv("CUSE_ADVISOR", "on")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    assert advisor.name() == f"ollama:{config.VLM}" and advisor.fallback() is None
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    monkeypatch.delenv("CUSE_ADVISOR_MODEL", raising=False)
    assert advisor.name() == "deepseek:deepseek-flash"
    assert advisor.fallback() == f"ollama:{config.VLM}"


def test_the_local_advisor_is_asked_for_json_and_read(monkeypatch):
    monkeypatch.setenv("CUSE_ADVISOR", "on")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    seen = {}

    def generate(model, prompt, **kw):
        seen.update(model=model, prompt=prompt, schema=kw.get("schema"))
        return '{"focus": "  Click \'No thanks\'  ", "question": "", "look": false}'
    monkeypatch.setattr(advisor.ollama, "generate", generate)
    reply = advisor.advise({"goal": "save the form", "controls": []}, "it answered BLOCKED")
    assert reply == {"focus": "Click 'No thanks'", "question": None, "look": False,
                     "who": f"ollama:{config.VLM}"}
    assert seen["model"] == config.VLM and seen["schema"] == advisor.SCHEMA
    assert "it answered BLOCKED" in seen["prompt"] and "save the form" in seen["prompt"]


def test_an_answer_that_is_not_json_is_no_advice(monkeypatch):
    monkeypatch.setenv("CUSE_ADVISOR", "on")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setattr(advisor.ollama, "generate", lambda *a, **k: "Click the button!")
    assert advisor.advise({"goal": "x"}, "stuck") is None


def test_mai_ui_answers_when_deepseek_is_down(monkeypatch):
    monkeypatch.setenv("CUSE_ADVISOR", "on")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    sent = {}

    def down(url, headers, json, timeout):
        sent.update(url=url, headers=headers, body=json)
        raise ConnectionError("DeepSeek is down")
    monkeypatch.setattr(advisor.requests, "post", down)
    monkeypatch.setattr(advisor.ollama, "generate",
                        lambda *a, **k: '{"focus": null, "question": "13 or 15 inch?", "look": false}')
    assert advisor.advise({"goal": "buy a laptop"}, "stuck")["question"] == "13 or 15 inch?"
    assert sent["url"].endswith("/chat/completions")
    assert sent["headers"]["Authorization"] == "Bearer sk-test"
    assert sent["body"]["response_format"] == {"type": "json_object"}


def test_a_file_of_the_persons_never_goes_to_deepseek(monkeypatch):
    monkeypatch.setenv("CUSE_ADVISOR", "on")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    monkeypatch.setattr(advisor.requests, "post", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("sent to DeepSeek")))
    monkeypatch.setattr(advisor.ollama, "generate", lambda model, *a, **k: '{"rows": []}')
    assert advisor._ask(advisor.name(), "my resume", {}, "x", local=True) == '{"rows": []}'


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


def test_the_reply_names_the_model_that_gave_it(monkeypatch):
    # A live check credited DeepSeek with MAI-UI's reply after a refused key.
    monkeypatch.setenv("CUSE_ADVISOR", "on")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-broken")
    monkeypatch.setattr(advisor.requests, "post", lambda *a, **k: (_ for _ in ()).throw(
        ConnectionError("401")))
    monkeypatch.setattr(advisor.ollama, "generate",
                        lambda *a, **k: '{"focus": "Click \'No thanks\'", "question": null, "look": false}')
    assert advisor.advise({"goal": "x"}, "stuck")["who"] == f"ollama:{config.VLM}"

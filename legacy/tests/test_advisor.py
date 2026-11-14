"""agent/advisor.py: which model advises, and that a bad answer never breaks a run."""
from agent import config
from legacy.agent_engine import advisor


def test_off_means_no_advisor(monkeypatch):
    assert advisor.name() is None                   # conftest turns it off
    assert advisor.advise({"goal": "x"}, "stuck") is None


def test_qwen_first_then_deepseek_and_mai_ui_never_for_text(monkeypatch):
    # qwen3:4b, then DeepSeek, for text; MAI-UI for the screen only (26 Sept; open issue 40).
    monkeypatch.setenv("CUSE_ADVISOR", "on")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    assert advisor.name() == "qwen3:4b" and advisor.on()
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    monkeypatch.delenv("CUSE_ADVISOR_MODEL", raising=False)
    assert advisor.name() == "qwen3:4b, then deepseek:deepseek-flash" and advisor.fallback() is None


def deepseek_says(monkeypatch, reply, seen=None, qwen=None):
    """DeepSeek's reply; qwen3:4b's is `qwen` (None: qwen is down)."""
    monkeypatch.setenv("CUSE_ADVISOR", "on")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")

    def post(url, headers, json, timeout):
        if seen is not None:
            seen.update(url=url, headers=headers, body=json)
        if isinstance(reply, Exception):
            raise reply
        return type("R", (), {"raise_for_status": lambda self: None,
                              "json": lambda self: {"choices": [{"message": {"content": reply}}]}})()
    monkeypatch.setattr(advisor.requests, "post", post)
    monkeypatch.setattr(advisor, "_qwen_advised", None)

    def generate(model, *a, **k):
        assert model == advisor.qwen.MODEL, "MAI-UI asked for text"
        if qwen is None:
            raise ConnectionError("qwen is down")
        if seen is not None:
            seen.setdefault("qwen", 0)
            seen["qwen"] += 1
        return qwen
    monkeypatch.setattr(advisor.ollama, "generate", generate)


def test_qwen_is_asked_first_and_deepseek_not_at_all(monkeypatch):
    seen = {}
    deepseek_says(monkeypatch, AssertionError("DeepSeek asked"), seen,
                  qwen='{"focus": "Click \'Save\'", "question": null, "look": false}')
    reply = advisor.advise({"goal": "save the form"}, "stuck")
    assert reply["focus"] == "Click 'Save'" and reply["who"] == "ollama:qwen3:4b"
    # The words cuse gets from qwen too: the goal's commands, a value.
    assert advisor.write("x", {}) is not None and seen["qwen"] == 2


def test_deepseek_when_qwen_has_no_move_or_its_move_did_not_help(monkeypatch):
    seen = {}
    deepseek_says(monkeypatch, '{"focus": "Click \'Next\'", "question": null, "look": false}', seen,
                  qwen='{"focus": null, "question": null, "look": false}')
    assert advisor.advise({"goal": "g"}, "stuck")["who"] == "deepseek:deepseek-flash"
    # A control's name is not a move (qwen live: "Save").
    deepseek_says(monkeypatch, '{"focus": "Click \'Next\'", "question": null, "look": false}', seen,
                  qwen='{"focus": "Save", "question": null, "look": false}')
    assert advisor.advise({"goal": "g"}, "stuck")["who"] == "deepseek:deepseek-flash"
    deepseek_says(monkeypatch, '{"focus": "Click \'Next\'", "question": null, "look": false}', seen,
                  qwen='{"focus": "Click \'Back\'", "question": null, "look": false}')
    assert advisor.advise({"goal": "g"}, "stuck")["who"] == "ollama:qwen3:4b"
    # Stuck again on the same goal after qwen's advice: the hard case, DeepSeek.
    assert advisor.advise({"goal": "g"}, "stuck")["who"] == "deepseek:deepseek-flash"
    assert advisor.advise({"goal": "g"}, "stuck")["who"] == "ollama:qwen3:4b"


def test_deepseek_is_asked_for_json_and_read(monkeypatch):
    seen = {}
    deepseek_says(monkeypatch, """{"focus": "  Click 'No thanks'  ", "question": "", "look": false}""",
                  seen)
    reply = advisor.advise({"goal": "save the form", "controls": []}, "it answered BLOCKED")
    assert reply == {"focus": "Click 'No thanks'", "question": None, "look": False,
                     "who": "deepseek:deepseek-flash"}
    prompt = seen["body"]["messages"][0]["content"]
    assert "it answered BLOCKED" in prompt and "save the form" in prompt
    assert seen["url"].endswith("/chat/completions")
    assert seen["headers"]["Authorization"] == "Bearer sk-test"
    assert seen["body"]["response_format"] == {"type": "json_object"}


def test_an_answer_that_is_not_json_is_no_advice(monkeypatch):
    deepseek_says(monkeypatch, "Click the button!")
    assert advisor.advise({"goal": "x"}, "stuck") is None


def test_deepseek_down_is_no_advice_and_mai_ui_is_not_asked_for_text(monkeypatch):
    deepseek_says(monkeypatch, ConnectionError("DeepSeek is down"))
    assert advisor.advise({"goal": "buy a laptop"}, "stuck") is None


def test_a_file_of_the_persons_never_goes_to_deepseek(monkeypatch):
    monkeypatch.setenv("CUSE_ADVISOR", "on")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    monkeypatch.setattr(advisor.requests, "post", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("sent to DeepSeek")))
    monkeypatch.setattr(advisor.ollama, "generate", lambda model, *a, **k: '{"rows": []}')
    assert advisor._ask(advisor.name(), "my resume", {}, "x", local=True) == '{"rows": []}'


def test_a_goal_that_asks_to_know_something_gets_an_answer_from_the_pages(monkeypatch):
    deepseek_says(monkeypatch, '{"answer": "The repo has 116k stars."}')
    pages = ["browser-use / browser-use  Star 116k  Fork 13k"]
    found = advisor.answer("Find the number of stars of the browser-use repo", pages, asks=True)
    assert found == "The repo has 116k stars."
    # A goal a model judged to ask for nothing is not answered at all.
    assert advisor.answer("search for raft consensus", pages, asks=False) is None


def test_a_number_the_pages_do_not_show_is_no_answer(monkeypatch):
    deepseek_says(monkeypatch, '{"answer": "The repo has 118k stars."}')
    assert advisor.answer("Find the number of stars", ["Star 116k  Fork 13k"], asks=True) is None


def test_the_full_stop_after_a_number_is_not_part_of_it(monkeypatch):
    deepseek_says(monkeypatch, '{"answer": "The latest release is Python 3.14.7."}')
    found = advisor.answer("what is the latest release", ["Latest: Python 3.14.7"], asks=True)
    assert found == "The latest release is Python 3.14.7."

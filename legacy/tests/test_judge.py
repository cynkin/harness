"""A verdict on a finished run from its last page (agent/judge.py, browser-use's judge)."""
import json

from legacy.agent_engine import judge

END = {"title": "Checkout", "url": "https://tickets.example/checkout", "text": "Total: $120"}
HISTORY = [{"action": "CLICK", "control": "Cheapest", "result": "done"}]


def test_the_judge_reads_the_page_the_actions_and_the_file_from_disk(monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(judge.advisor, "name", lambda: "ollama:qwen3:8b")
    monkeypatch.setattr(judge.advisor, "_ask", lambda who, prompt, schema, label: asked.append(prompt)
                        or json.dumps({"verdict": "pass", "why": "the list is in the file", "evidence": "milk eggs"}))
    written = tmp_path / "list.txt"
    written.write_text("milk\neggs\n", encoding="utf-8")
    v = judge.verdict("write a list", HISTORY, END, answer="$120", written=written)
    assert v == {"verdict": "pass", "why": "the list is in the file", "by": "ollama:qwen3:8b"}
    prompt = asked[0]
    assert "CLICK Cheapest -> done" in prompt and "Total: $120" in prompt
    assert "READ FROM DISK:\nmilk\neggs" in prompt and "THE AGENT'S ANSWER: $120" in prompt
    judge.verdict("write a list", HISTORY, END, written=tmp_path / "gone.txt")
    assert "IS NOT ON DISK" in asked[1]


def test_no_advisor_or_no_usable_verdict_is_no_verdict(monkeypatch):
    monkeypatch.setattr(judge.advisor, "name", lambda: None)
    assert judge.verdict("goal", HISTORY, END) is None
    monkeypatch.setattr(judge.advisor, "name", lambda: "ollama:qwen3:8b")
    monkeypatch.setattr(judge.advisor, "_ask", lambda *a: json.dumps({"verdict": "great", "why": "x"}))
    assert judge.verdict("goal", HISTORY, END) is None
    monkeypatch.setattr(judge.advisor, "_ask", lambda *a: "not json")
    assert judge.verdict("goal", HISTORY, END) is None


def test_a_pass_must_quote_what_is_there(monkeypatch):
    # The hotel demo: a pass for a results page that never named the hotel.
    monkeypatch.setattr(judge.advisor, "name", lambda: "ollama:qwen3:8b")
    history = [{"action": "TYPE_TEXT", "control": "Search", "text": "Ritz-Carlton",
                "result": "done: the field now holds 'Ritz-Carlton'"}]
    reply = {"verdict": "pass", "why": "the Ritz-Carlton is listed", "evidence": "Ritz-Carlton"}
    monkeypatch.setattr(judge.advisor, "_ask", lambda *a: json.dumps(reply))
    v = judge.verdict("open the Ritz-Carlton's page", history, END)
    assert v["verdict"] == "unsure" and "not on the page" in v["why"]
    reply["evidence"] = "total:  $120"                      # spacing and case aside, it is there
    assert judge.verdict("see the total", history, END)["verdict"] == "pass"

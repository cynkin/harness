"""The finish check's facts: what the checker is shown, and that it stays small."""
from cuse import verify
from cuse.config import Config
from cuse.types import Context


class Log:
    def __init__(self, events):
        self._events = events

    def events(self):
        return list(self._events)


def ctx_with(tmp_path, goal, events=(), **state):
    ctx = Context(goal=goal, session=Log(list(events)), workdir=tmp_path, config=Config())
    ctx.state.update(state)
    return ctx


def tool_event(name, content, ok=True):
    return {"type": "tool", "name": name, "args": {"x": 1}, "content": content, "ok": ok}


def test_the_file_the_goal_names_is_shown(tmp_path):
    out = tmp_path / "prices.csv"
    out.write_text("item,price\nhub,19.99\n" + "x" * 5000, encoding="utf-8")
    other = tmp_path / "notes.txt"
    other.write_text("not named", encoding="utf-8")
    ctx = ctx_with(tmp_path, "save the hub prices to prices.csv", [tool_event("shell_run", "SHELL OUT")],
                   files_read={str(out), str(other)})
    text = verify.facts(ctx.goal, "done", "wrote it", ctx)
    assert "hub,19.99" in text and str(out) in text and "not named" not in text
    assert "SHELL OUT" not in text                      # the file is the evidence, not the log
    assert len(text) < verify.QUESTION_CHARS


def test_without_a_named_file_or_a_value_found_the_last_four_results(tmp_path):
    events = [tool_event("echo", f"result {n}") for n in range(5)] + [{"type": "reminder", "content": "x"}]
    ctx = ctx_with(tmp_path, "find the price", events)
    text = verify.facts(ctx.goal, "9.99", "", ctx)
    assert "result 1" in text and "result 4" in text and "result 0" not in text
    assert "no tool result holds as written" in text and "9.99" in text.split("as written")[1]


def test_every_part_is_capped(tmp_path):
    big = "y" * 20000
    ctx = ctx_with(tmp_path, "g " + big, [tool_event("echo", big)] * 3, notes=[big], surface_read=lambda: big,
                   plan=[{"text": big, "status": "in_progress"}])
    text = verify.facts(ctx.goal, big, big, ctx)
    assert len(text) + len(verify.QUESTION) < verify.QUESTION_CHARS
    assert "Answer:" in text and "Evidence:" in text and "Notes:" in text


def test_a_binary_or_gone_file(tmp_path):
    blob = tmp_path / "out.bin"
    blob.write_bytes(b"\0\1\2" * 10)
    ctx = ctx_with(tmp_path, "write out.bin and gone.txt", files_read={str(blob), str(tmp_path / "gone.txt")})
    text = verify.facts(ctx.goal, "done", "", ctx)
    assert "a binary file, 30 bytes" in text and "gone.txt (" not in text

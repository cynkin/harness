"""The acceptance list and its code checks. A fake helper; no network."""
import json

from cuse import acceptance
from cuse.types import Reply, Usage


class Helper:
    def __init__(self, content="", error=None):
        self.content, self.error, self.seen = content, error, []

    def chat(self, messages, tools=None, *, max_tokens=None, thinking=None):
        self.seen.append(messages)
        if self.error:
            raise self.error
        return Reply(self.content, [], Usage(), {"role": "assistant"}, "fake")


def entry(**kw):
    base = {"lines": ["a"], "unchanged": [], "exists": [], "outputs": []}
    base.update(kw)
    return base


def checks(tmp_path, **kw):
    doc = acceptance.add(tmp_path / "s", entry(**kw), turn=1, request="r", workdir=tmp_path)
    return doc


def test_make_parses_fenced_json_and_caps_lines():
    body = {"lines": [f"line {i}" for i in range(15)], "unchanged": ["a.txt", ""],
            "exists": ["b.txt"], "outputs": [{"path": "o.csv", "format": "CSV"}, "p.bin",
                                             {"path": "q", "format": "weird"}, {"nope": 1}]}
    helper = Helper("here you go\n```json\n" + json.dumps(body) + "\n```")
    got = acceptance.make("do it", helper)
    assert len(got["lines"]) == acceptance.MAX_LINES
    assert got["unchanged"] == ["a.txt"] and got["exists"] == ["b.txt"]
    assert got["outputs"] == [{"path": "o.csv", "format": "csv"}, {"path": "p.bin", "format": ""},
                              {"path": "q", "format": ""}]
    assert helper.seen[0][0]["content"] == acceptance.PROMPT


def test_make_returns_none_when_it_cannot():
    assert acceptance.make("x", None) is None
    assert acceptance.make("x", Helper(error=RuntimeError("down"))) is None
    assert acceptance.make("x", Helper("no json here")) is None
    assert acceptance.make("x", Helper('{"lines": [], "exists": ["a"]}')) is None


def test_background_goes_into_the_user_message():
    helper = Helper('{"lines": ["x"]}')
    acceptance.make("second ask", helper, background="first ask")
    user = helper.seen[0][1]["content"]
    assert user.index("first ask") < user.index("second ask")
    assert "latest" in user


def test_snapshot_add_load_round_trip(tmp_path):
    (tmp_path / "a.txt").write_text("hi")
    snap = acceptance.snapshot(["a.txt", "gone.txt"], tmp_path)
    assert snap[str((tmp_path / "a.txt").resolve())] and snap[str((tmp_path / "gone.txt").resolve())] is None
    assert acceptance.load(tmp_path / "s") == {"turns": []}
    doc = acceptance.add(tmp_path / "s", entry(unchanged=["a.txt"]), turn=1, request="r", workdir=tmp_path)
    again = acceptance.load(tmp_path / "s")
    assert again == doc and acceptance.current(again)["request"] == "r"
    assert acceptance.current({"turns": []}) is None


def test_render_numbers_the_lines(tmp_path):
    assert acceptance.render({"turns": []}) == ""
    text = acceptance.render(checks(tmp_path, lines=["one", "two"]))
    assert text.startswith("[harness] The acceptance list for this request")
    assert "\n1. one\n2. two" in text


def test_unchanged_changed_and_deleted(tmp_path):
    (tmp_path / "keep.txt").write_text("v1")
    (tmp_path / "other.txt").write_text("v1")
    doc = checks(tmp_path, unchanged=["keep.txt", "other.txt", "never.txt"])
    assert acceptance.code_checks(doc, tmp_path) == []
    (tmp_path / "keep.txt").write_text("v2")
    (tmp_path / "other.txt").unlink()
    got = acceptance.code_checks(doc, tmp_path)
    assert len(got) == 2
    assert "was changed" in got[0] and "keep.txt" in got[0]
    assert "deleted or moved" in got[1] and "other.txt" in got[1]


def test_missing_outputs_once_per_path(tmp_path):
    doc = checks(tmp_path, exists=["x.txt"], outputs=[{"path": "x.txt", "format": "text"}])
    assert acceptance.code_checks(doc, tmp_path) == ["x.txt does not exist."]


def test_format_checks(tmp_path):
    (tmp_path / "r.csv").write_text("a,b\n1,2\n3\n")
    (tmp_path / "j.json").write_text("{bad")
    (tmp_path / "n.txt").write_text("twelve")
    (tmp_path / "e.txt").write_text("  \n")
    doc = checks(tmp_path, outputs=[
        {"path": "r.csv", "format": "csv"}, {"path": "j.json", "format": "json"},
        {"path": "n.txt", "format": "number"}, {"path": "e.txt", "format": "text"}])
    got = acceptance.code_checks(doc, tmp_path)
    assert len(got) == 4
    assert "row 3 has 1 fields but the first row has 2" in got[0]
    assert "not valid JSON" in got[1] and "single number" in got[2] and "empty" in got[3]


def test_all_well_passes(tmp_path):
    (tmp_path / "r.csv").write_text("a,b\n1,2\n\n3,4\n")
    (tmp_path / "j.json").write_text('{"a": 1}')
    (tmp_path / "n.txt").write_text(" 1,234.5 \n")
    (tmp_path / "t.txt").write_text("hello")
    (tmp_path / "k.txt").write_text("same")
    doc = checks(tmp_path, unchanged=["k.txt"], exists=["k.txt"], outputs=[
        {"path": "r.csv", "format": "csv"}, {"path": "j.json", "format": "json"},
        {"path": "n.txt", "format": "number"}, {"path": "t.txt", "format": "text"}])
    assert acceptance.code_checks(doc, tmp_path) == []


def test_a_pattern_is_met_by_any_match_and_never_read_as_a_file_name(tmp_path):
    from cuse import acceptance
    (tmp_path / "photos").mkdir()
    (tmp_path / "photos" / "a.json").write_text("{}", encoding="utf-8")
    doc = {"turns": [{"turn": 1, "exists": ["photos/*.json"], "outputs": [], "unchanged": []}]}
    assert acceptance.code_checks(doc, tmp_path) == []
    doc["turns"][0]["exists"] = ["photos/*.png"]
    assert acceptance.code_checks(doc, tmp_path) == ["nothing matches photos/*.png."]

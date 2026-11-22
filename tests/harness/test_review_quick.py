"""review.quick_pass: Jev's sure yes on the written files ends the review; anything else does not."""
from types import SimpleNamespace as NS

from cuse import review


class FakeJev:
    def __init__(self, p):
        self.p, self.models, self.asked = p, [NS(kind="jev")], []

    def jev_p(self, question, facts):
        self.asked.append((question, facts))
        return self.p(question) if callable(self.p) else self.p


def _file(tmp_path, text="name,city\nAsha,Pune\n"):
    f = tmp_path / "people.csv"
    f.write_text(text, encoding="utf-8")
    return [str(f)]


LINES = ["people.csv exists in the working folder", "people.csv has a header row name,city"]


def test_sure_yes_on_every_line_passes(tmp_path):
    jev = FakeJev(0.95)
    v = review.quick_pass("make people.csv", LINES, _file(tmp_path), "done", jev)
    assert v is not None and [x["verdict"] for x in v.lines] == ["met", "met"] and v.steps == 0
    assert "Asha,Pune" in jev.asked[0][1]          # the file's own text is the evidence


def test_one_unsure_line_goes_to_the_reviewer(tmp_path):
    jev = FakeJev(lambda q: 0.6 if "header" in q else 0.97)
    assert review.quick_pass("make people.csv", LINES, _file(tmp_path), "done", jev) is None


def test_jev_down_goes_to_the_reviewer(tmp_path):
    assert review.quick_pass("x", LINES, _file(tmp_path), "done", FakeJev(None)) is None


def test_computed_lines_always_go_to_the_reviewer(tmp_path):
    jev = FakeJev(0.99)
    assert review.quick_pass("x", ["the total is 42"], _file(tmp_path), "42", jev) is None
    assert not jev.asked


def test_no_readable_file_goes_to_the_reviewer(tmp_path):
    assert review.quick_pass("x", LINES, [str(tmp_path / "missing.txt")], "done", FakeJev(0.99)) is None


def test_no_jev_in_the_chain(tmp_path):
    chat_only = FakeJev(0.99)
    chat_only.models = [NS(kind="openai")]
    assert review.quick_pass("x", LINES, _file(tmp_path), "done", chat_only) is None

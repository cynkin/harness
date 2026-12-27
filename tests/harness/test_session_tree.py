"""The family of a session, and a session as HTML (docs/designs/session-tree.md)."""
import pytest

from cuse import export, tree
from cuse.session import Session


def make(root, goal="the goal", end="done", result="result text", cost=0.01):
    s = Session.new(goal, root=root)
    s.append("system", content="sys")
    s.append("user", content=f"Goal: {goal}", turn=1)
    s.append("assistant", message={"role": "assistant", "content": "I will look."})
    s.append("tool", call_id="c1", name="read_file", args={"path": "a.txt"}, content=result, ok=True)
    s.append("end", status=end, answer="42", steps=2, seconds=1.0, usage={"cost": cost})
    return s


def last_seq(s):
    return s.events()[-1]["seq"]


def test_family_from_any_member(tmp_path):
    root = tmp_path / "sessions"
    a = make(root)
    b = a.fork(last_seq(a))
    b.append("user", content="again", request="do it again", turn=2)
    b.append("end", status="out_of_budget", answer="", steps=1, seconds=1, usage={"cost": 0.02})
    c = a.fork(3)
    d = b.fork(last_seq(b))
    other = make(root, goal="unrelated")
    for sid in (a.id, b.id, c.id, d.id):
        nodes = tree.family(root, sid)
        ids = [n.id for n in nodes]
        assert ids[0] == a.id and set(ids) == {a.id, b.id, c.id, d.id}
        assert other.id not in ids
    by = {n.id: n for n in tree.family(root, d.id)}
    assert by[a.id].depth == 0 and by[a.id].parent == ""
    assert (by[b.id].parent, by[b.id].depth, by[b.id].status) == (a.id, 1, "out_of_budget")
    assert by[b.id].last == "do it again" and by[b.id].cost == 0.02
    assert (by[c.id].parent, by[c.id].at, by[c.id].status) == (a.id, 3, "")
    assert (by[d.id].parent, by[d.id].depth) == (b.id, 2)
    text = tree.render(tree.family(root, d.id), current=d.id)
    assert f"* " in text and d.id in text.splitlines()[[n.id for n in tree.family(root, d.id)].index(d.id)]


def test_siblings_at_a_fork_point_come_out_in_creation_order(tmp_path):
    root = tmp_path / "sessions"
    a = make(root)
    kids = [a.fork(3) for _ in range(3)]
    nodes = tree.family(root, kids[1].id)
    sibs = [n for n in nodes if n.parent == a.id and n.at == 3]
    assert [n.id for n in sibs] == [k.id for k in kids]
    assert nodes[0].children == [k.id for k in kids]


def test_unknown_session(tmp_path):
    with pytest.raises(ValueError):
        tree.family(tmp_path, "nope")


def test_export_page(tmp_path):
    s = make(tmp_path, result="<script>alert(1)</script> and ••• kept")
    page = export.html(s)
    assert page.startswith("<!DOCTYPE html>") and "<script>" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    assert "•••" in page
    for part in ("the goal", "read_file", "a.txt", "I will look.", "End: done"):
        assert part in page
    assert "http://" not in page and "https://" not in page


def test_export_cuts_long_results(tmp_path):
    s = make(tmp_path, result="x" * 10_000)
    page = export.html(s, result_chars=100)
    assert "9900 more characters in" in page and "x" * 101 not in page
    path = export.write(s)
    assert path.name == "session.html" and path.read_text(encoding="utf-8") == export.html(s)

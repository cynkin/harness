"""The timeline of a session (docs/designs/part-rows.md section 3)."""
from cuse import export
from cuse.session import Session


def _session(tmp_path):
    s = Session.new("do it", root=tmp_path)
    ev = [
        {"type": "start", "t": 100.0, "goal": "do it"},
        {"type": "assistant", "t": 102.0, "seconds": 2.0, "model": "m1", "message": {"content": "hi"}},
        {"type": "tool", "t": 106.0, "seconds": 4.0, "name": "shell_run", "ok": True},
        {"type": "tool", "t": 107.0, "name": "<b>x</b>", "ok": False},
        {"type": "end", "t": 109.0, "status": "done"},
    ]
    s._events = ev
    return s


def test_rows(tmp_path):
    rows = export.timeline(_session(tmp_path))
    assert [(r["kind"], r["name"]) for r in rows] == [("model", "m1"), ("tool", "shell_run"), ("tool", "<b>x</b>")]
    assert (rows[0]["start"], rows[0]["seconds"]) == (0.0, 2.0)
    assert (rows[1]["start"], rows[1]["seconds"]) == (2.0, 4.0)
    assert (rows[2]["start"], rows[2]["seconds"], rows[2]["ok"]) == (7.0, 2.0, False)   # gap to the end


def test_html_section_escaped(tmp_path):
    page = export.html(_session(tmp_path))
    assert "Timeline" in page and "&lt;b&gt;x&lt;/b&gt;" in page and "<b>x</b>" not in page
    assert "<script" not in page and "bad" in page


def test_html_cap(tmp_path):
    s = _session(tmp_path)
    s._events = [{"type": "tool", "t": float(i), "seconds": 0.5, "name": "t", "ok": True} for i in range(2003)]
    assert "3 more not shown" in export.html(s)


def test_cli_text(tmp_path):
    s = Session.new("g", root=tmp_path)
    s.append("tool", name="shell_run", ok=True, seconds=1.0)
    s.append("tool", name="shell_run", ok=False, seconds=2.0)
    text = export.timeline_text(s)
    assert "  tool  shell_run  ok" in text and "shell_run  2 calls  3.0s  1 failed" in text

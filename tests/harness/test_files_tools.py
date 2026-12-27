"""read_file, write_file, edit_file, list_dir, find_files, search_text: all inside tmp_path."""
import os
import time
import zipfile

import pytest

from cuse.config import load
from cuse.tools import files, registry
from cuse.types import Context

NAMES = ("read_file", "write_file", "edit_file", "list_dir", "find_files", "search_text")


@pytest.fixture
def ctx(tmp_path):
    return Context(goal="test", session=None, workdir=tmp_path, config=load())


def call(name, ctx, **args):
    return registry.get(name).run(args, ctx)


def test_schemas_are_flat_and_all_required():
    for name in NAMES:
        p = registry.get(name).parameters
        assert p["additionalProperties"] is False
        optional = {"glob", "mode", "context", "ignore_case", "multiline"} if name == "search_text" else set()
        assert sorted(p["required"]) == sorted(set(p["properties"]) - optional)


def test_read_numbers_lines_and_pages(ctx, tmp_path):
    (tmp_path / "a.txt").write_text("\n".join(f"line {i}" for i in range(1, 501)), encoding="utf-8")
    r = call("read_file", ctx, path="a.txt", offset=0, limit=0)
    assert r.ok and "500 lines" in r.text and "    1| line 1" in r.text
    assert "  400| line 400" in r.text and "line 401" not in r.text
    assert "offset 401" in r.text
    r = call("read_file", ctx, path="a.txt", offset=499, limit=10)
    assert "  499| line 499" in r.text and "  500| line 500" in r.text and "more lines" not in r.text


def test_read_refuses_binary_and_missing(ctx, tmp_path):
    (tmp_path / "x.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00" + bytes(100))
    r = call("read_file", ctx, path="x.png", offset=0, limit=0)
    assert not r.ok and "binary" in r.text and "image/png" in r.text and "bytes" in r.text
    r = call("read_file", ctx, path="nope.txt", offset=0, limit=0)
    assert not r.ok and "find_files" in r.text


def test_read_utf16_and_docx(ctx, tmp_path):
    (tmp_path / "ps.txt").write_bytes("héllo\r\nworld".encode("utf-16"))
    r = call("read_file", ctx, path="ps.txt", offset=0, limit=0)
    assert r.ok and "    1| héllo" in r.text and "    2| world" in r.text
    with zipfile.ZipFile(tmp_path / "d.docx", "w") as z:
        z.writestr("word/document.xml", "<w:document><w:p><w:r><w:t>First para</w:t></w:r></w:p>"
                                        "<w:p><w:t>Second para</w:t></w:p></w:document>")
    r = call("read_file", ctx, path="d.docx", offset=0, limit=0)
    assert r.ok and "First para" in r.text and "Second para" in r.text


def test_write_creates_folders_and_reports(ctx, tmp_path):
    tool = registry.get("write_file")
    assert tool.facts({"path": "sub/new.txt"}, ctx) == {"path": str(tmp_path / "sub" / "new.txt"), "exists": False}
    r = call("write_file", ctx, path="sub/new.txt", content="hi\nthere")
    assert r.ok and r.changed and "8 bytes" in r.text and "new file" in r.text
    assert (tmp_path / "sub" / "new.txt").read_bytes() == b"hi\nthere"
    assert tool.facts({"path": "sub/new.txt"}, ctx)["exists"] is True
    r = call("write_file", ctx, path="sub/new.txt", content="again")
    assert "replaced" in r.text


def test_edit_needs_a_read_and_a_unique_match(ctx, tmp_path):
    f = tmp_path / "c.py"
    f.write_text("x = 1\ny = 1\n", encoding="utf-8")
    r = call("edit_file", ctx, path="c.py", old="x = 1", new="x = 2")
    assert not r.ok and "read_file first" in r.text
    call("read_file", ctx, path="c.py", offset=0, limit=0)
    r = call("edit_file", ctx, path="c.py", old="= 1", new="= 3")
    assert not r.ok and "2 times" in r.text and "more surrounding text" in r.text
    r = call("edit_file", ctx, path="c.py", old="z = 1", new="")
    assert not r.ok and "does not occur" in r.text
    r = call("edit_file", ctx, path="c.py", old="y = 1", new="y = 5")
    assert r.ok and "line 2" in r.text
    assert f.read_text(encoding="utf-8") == "x = 1\ny = 5\n"


def test_edit_keeps_windows_line_ends(ctx, tmp_path):
    f = tmp_path / "w.txt"
    f.write_bytes(b"one\r\ntwo\r\nthree\r\n")
    call("read_file", ctx, path="w.txt", offset=0, limit=0)
    r = call("edit_file", ctx, path="w.txt", old="one\ntwo", new="one\n2")
    assert r.ok
    assert f.read_bytes() == b"one\r\n2\r\nthree\r\n"


def test_list_dir(ctx, tmp_path):
    (tmp_path / "folder").mkdir()
    (tmp_path / "b.txt").write_text("abc")
    r = call("list_dir", ctx, path="")
    assert r.ok and "1 folders, 1 files" in r.text
    assert r.text.index("folder/") < r.text.index("b.txt")
    assert not call("list_dir", ctx, path="b.txt").ok


def test_find_files_newest_first_and_capped(ctx, tmp_path):
    sub = tmp_path / "deep" / "er"
    sub.mkdir(parents=True)
    old, new = tmp_path / "old.pdf", sub / "new.pdf"
    old.write_text("x")
    new.write_text("y")
    os.utime(old, (time.time() - 1000, time.time() - 1000))
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "hidden.pdf").write_text("z")
    r = call("find_files", ctx, pattern="**/*.pdf", path="")
    assert r.ok and "2 files" in r.text
    assert r.text.index("new.pdf") < r.text.index("old.pdf") and "hidden" not in r.text
    r = call("find_files", ctx, pattern="*.pdf", path="")
    assert "1 files" in r.text and "old.pdf" in r.text
    many = tmp_path / "many"
    many.mkdir()
    for i in range(205):
        (many / f"f{i}.txt").write_text("")
    r = call("find_files", ctx, pattern="*.txt", path="many")
    assert "205 files" in r.text and "first 200" in r.text
    assert len(r.text.splitlines()) == 201


def test_search_text(ctx, tmp_path):
    (tmp_path / "a.py").write_text("def alpha():\n    return 'needle'\n", encoding="utf-8")
    (tmp_path / "bin.dat").write_bytes(b"needle\x00\x01")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "n.js").write_text("needle")
    r = call("search_text", ctx, pattern="needle", path="")
    assert r.ok and "1 matches" in r.text and "a.py:2: return 'needle'" in r.text
    r = call("search_text", ctx, pattern="(?i)ALPHA", path="a.py")
    assert "a.py:1:" in r.text
    assert not call("search_text", ctx, pattern="(", path="").ok
    (tmp_path / "lots.txt").write_text("hit\n" * 150)
    r = call("search_text", ctx, pattern="^hit$", path="lots.txt")
    assert "150 matches" in r.text and "first 100" in r.text


def test_paths_home_and_known_folders(ctx, tmp_path, monkeypatch):
    downloads = tmp_path / "RealDownloads"
    downloads.mkdir()
    monkeypatch.setattr(files, "_known", {"Downloads": downloads})
    assert files.resolve("Downloads/x.zip", ctx) == downloads / "x.zip"
    assert files.resolve("~/Downloads", ctx) == downloads
    assert files.resolve("~", ctx) == files.Path.home()
    # A folder of that name in the workdir is the one meant.
    (tmp_path / "Downloads").mkdir()
    assert files.resolve("Downloads/x.zip", ctx) == tmp_path / "Downloads" / "x.zip"
    assert files.resolve(str(tmp_path / "abs.txt"), ctx) == tmp_path / "abs.txt"


def test_write_checks_the_bytes_that_landed(ctx, monkeypatch):
    monkeypatch.setattr(files, "write_bytes", lambda p, data: p.write_bytes(b"other"))
    result = call("write_file", ctx, path="check.txt", content="hello")
    assert result.uncertain and not result.ok

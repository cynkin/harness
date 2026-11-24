"""search_text options (glob, mode, context, ignore_case, multiline), on the Python walk and on ripgrep."""
import shutil

import pytest

from cuse.config import load
from cuse.tools import files, registry
from cuse.types import Context

REAL_RG = shutil.which("rg")


@pytest.fixture(params=["python", "ripgrep"])
def engine(request, monkeypatch):
    """Runs a test twice; `used` says how many times ripgrep did the search."""
    used = {"rg": 0}
    if request.param == "python":
        monkeypatch.setattr(files.shutil, "which", lambda name: None)
    else:
        if not REAL_RG:
            pytest.skip("ripgrep is not installed")
        real = files._scan_ripgrep

        def counted(*a, **k):
            r = real(*a, **k)
            used["rg"] += r is not None
            return r
        monkeypatch.setattr(files, "_scan_ripgrep", counted)
    return used


@pytest.fixture
def ctx(tmp_path):
    return Context(goal="test", session=None, workdir=tmp_path, config=load())


@pytest.fixture
def tree(tmp_path):
    (tmp_path / "a.py").write_text("def alpha():\n    return 'Needle'\n# needle again\n", encoding="utf-8")
    (tmp_path / "b.txt").write_text("nothing\nneedle here\nmore\n", encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "c.js").write_text("const x = 'needle';\nlet y = 1;\n", encoding="utf-8")
    (tmp_path / "src" / "d.ts").write_text("// needle\n", encoding="utf-8")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "n.js").write_text("needle")
    (tmp_path / "bin.dat").write_bytes(b"needle\x00\x01")
    return tmp_path


def run(ctx, **args):
    args.setdefault("path", "")
    return registry.get("search_text").run(args, ctx)


def lines(r):
    return r.text.splitlines()[1:]


def test_schema_keeps_old_params_required_and_new_optional():
    p = registry.get("search_text").parameters
    assert p["required"] == ["pattern", "path"]
    assert {"glob", "mode", "context", "ignore_case", "multiline"} <= set(p["properties"])


def test_default_output_is_unchanged(engine, ctx, tree):
    r = run(ctx, pattern="needle")
    assert r.ok and r.text.startswith("4 matches in 4 text files")
    assert "b.txt:2: needle here" in r.text and "a.py:3: # needle again" in r.text
    assert "n.js" not in r.text and "bin.dat" not in r.text


def test_glob_star_matches_at_any_depth(engine, ctx, tree):
    r = run(ctx, pattern="needle", glob="*.js")
    assert [x.replace("\\", "/") for x in lines(r)] == ["src/c.js:1: const x = 'needle';"]


def test_glob_braces_and_double_star(engine, ctx, tree):
    r = run(ctx, pattern="needle", glob="**/*.{js,ts}", mode="files")
    assert sorted(x.replace("\\", "/") for x in lines(r)) == ["src/c.js", "src/d.ts"]


def test_glob_anchored_dir_and_exclusion(engine, ctx, tree):
    r = run(ctx, pattern="needle", glob="src/*", mode="files")
    assert sorted(x.replace("\\", "/") for x in lines(r)) == ["src/c.js", "src/d.ts"]
    r = run(ctx, pattern="needle", glob="!*.py", mode="files")
    assert "a.py" not in r.text and "b.txt" in r.text


def test_mode_files(engine, ctx, tree):
    r = run(ctx, pattern="needle", mode="files")
    assert r.text.splitlines()[0].startswith("4 files match")
    assert sorted(x.replace("\\", "/") for x in lines(r)) == ["a.py", "b.txt", "src/c.js", "src/d.ts"]


def test_mode_counts(engine, ctx, tree):
    r = run(ctx, pattern="needle", mode="counts")
    got = sorted(x.replace("\\", "/") for x in lines(r))
    assert got == ["a.py: 1", "b.txt: 1", "src/c.js: 1", "src/d.ts: 1"]
    assert r.text.startswith("4 matches in 4 files")


def test_bad_mode_is_refused(engine, ctx, tree):
    assert not run(ctx, pattern="needle", mode="everything").ok


def test_context_lines_and_separators(engine, ctx, tree):
    (tree / "long.txt").write_text("\n".join(f"row {i}" for i in range(1, 21)) + "\n", encoding="utf-8")
    r = run(ctx, pattern=r"^row (5|15)$", path="long.txt", context=1)
    assert lines(r) == ["long.txt-4- row 4", "long.txt:5: row 5", "long.txt-6- row 6", "--",
                        "long.txt-14- row 14", "long.txt:15: row 15", "long.txt-16- row 16"]
    r = run(ctx, pattern=r"^row (5|6)$", path="long.txt", context=1)
    assert lines(r) == ["long.txt-4- row 4", "long.txt:5: row 5", "long.txt:6: row 6", "long.txt-7- row 7"]
    r = run(ctx, pattern=r"^row 1$", path="long.txt", context=2)
    assert lines(r) == ["long.txt:1: row 1", "long.txt-2- row 2", "long.txt-3- row 3"]


def test_context_in_a_folder_search(engine, ctx, tree):
    r = run(ctx, pattern="needle here", context=1, glob="*.txt")
    assert [x.replace("\\", "/") for x in lines(r)] == ["b.txt-1- nothing", "b.txt:2: needle here", "b.txt-3- more"]


def test_ignore_case(engine, ctx, tree):
    assert run(ctx, pattern="needle", path="a.py").text.startswith("1 matches")
    r = run(ctx, pattern="needle", path="a.py", ignore_case=True)
    assert r.text.startswith("2 matches") and "a.py:2:" in r.text
    r = run(ctx, pattern="NEEDLE", ignore_case=True, mode="counts", glob="a.py")
    assert lines(r) == ["a.py: 2"]


def test_multiline(engine, ctx, tree):
    r = run(ctx, pattern=r"alpha\(\):\n\s+return", multiline=True, glob="a.py")
    assert r.ok and r.text.startswith("1 matches")
    assert lines(r) == ["a.py:1: def alpha():", "a.py:2: return 'Needle'"]
    r = run(ctx, pattern=r"let y\s*=\s*1;\n", multiline=True, mode="files")
    assert [x.replace("\\", "/") for x in lines(r)] == ["src/c.js"]


def test_multiline_counts_each_match(engine, ctx, tree):
    (tree / "m.txt").write_text("a\nb\n\na\nb\n", encoding="utf-8")
    r = run(ctx, pattern=r"a\nb", multiline=True, mode="counts", glob="m.txt")
    assert lines(r) == ["m.txt: 2"]


def test_match_cap_holds_with_options(engine, ctx, tree):
    (tree / "lots.txt").write_text("Hit\n" * 150)
    r = run(ctx, pattern="hit", path="lots.txt", ignore_case=True)
    assert "150 matches" in r.text and "first 100" in r.text and len(lines(r)) == 100
    r = run(ctx, pattern="hit", ignore_case=True, mode="counts", glob="lots.txt")
    assert lines(r) == ["lots.txt: 150"]


def test_file_cap_in_files_mode(engine, ctx, tree):
    many = tree / "many"
    many.mkdir()
    for i in range(130):
        (many / f"f{i}.txt").write_text("zzz\n")
    r = run(ctx, pattern="zzz", path="many", mode="files")
    assert "130 files match" in r.text and "first 100" in r.text and len(lines(r)) == 100


def test_harness_keys_are_still_skipped(engine, ctx, tree, monkeypatch):
    monkeypatch.setattr(files, "_never_read", lambda p, keys: p.name == "b.txt")
    r = run(ctx, pattern="needle", mode="files")
    assert "b.txt" not in r.text and "a.py" in r.text


def test_ripgrep_failure_falls_back_to_python(ctx, tree, monkeypatch):
    """A pattern ripgrep cannot take (look-ahead) is still searched, by the Python walk."""
    if not REAL_RG:
        monkeypatch.setattr(files.shutil, "which", lambda name: "rg-that-is-missing")
    r = run(ctx, pattern=r"needle(?= here)")
    assert r.ok and "b.txt:2: needle here" in r.text.replace("\\", "/")


def test_python_walk_never_uses_ripgrep(ctx, tree, monkeypatch):
    monkeypatch.setattr(files.shutil, "which", lambda name: None)
    monkeypatch.setattr(files, "_scan_ripgrep", lambda *a, **k: pytest.fail("ripgrep was used"))
    assert run(ctx, pattern="needle").ok


@pytest.mark.skipif(not REAL_RG, reason="ripgrep is not installed")
def test_a_folder_search_uses_ripgrep_and_a_file_search_does_not(ctx, tree, monkeypatch):
    used = []
    real = files._scan_ripgrep
    monkeypatch.setattr(files, "_scan_ripgrep", lambda *a, **k: used.append(1) or real(*a, **k))
    run(ctx, pattern="needle")
    assert used == [1]
    run(ctx, pattern="needle", path="b.txt")
    assert used == [1]

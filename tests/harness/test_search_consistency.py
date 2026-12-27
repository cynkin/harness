"""Both search engines process exactly the same eligible text and report incomplete reads."""
from pathlib import Path
import shutil
import subprocess

import pytest

from cuse.config import Config
from cuse.tools import files
from cuse.types import Context


@pytest.fixture
def corpus(tmp_path):
    for path, data in {
        "src/z.txt": b"xyz xyz\r\nsecond\r\nxyz\r\nsecond\r\n",
        "src/a.txt": b"xyz xyz\nsecond\nxyz\nsecond\n",
        "src/nest/b.txt": "xyz\nsecond\n".encode("utf-16"),
        "empty.txt": b"",
        "src/not.txt": b"absent",
        "src/raw.txt": b"xyz\n\0trailing\n",
        "late.bin": b"xyz\n" + b"x" * 8192 + b"\x00",
        "src/d.bin": b"xyz\0",
        "src/bom.bin": b"\xef\xbb\xbfxyz\0",
        "text.txt": b"first\nxyz\n\x96\n",
        ".git/a.txt": b"xyz",
        "node_modules/c.txt": b"xyz",
        ".git-credentials": b"xyz",
        "-": b"xyz",
    }.items():
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return Context(goal="search", session=None, workdir=tmp_path, config=Config())


@pytest.mark.parametrize("opts,header", [
    ({}, "7 matches in 7 text files"),
    ({"glob": r"src\*.txt"}, "4 matches in 3 text files"),
    ({"glob": "./src/*.txt !src/z.*"}, "2 matches in 2 text files"),
    ({"glob": "/text.txt"}, "1 matches in 1 text files"),
    ({"glob": "**/*.txt !**/nest/**"}, "5 matches in 5 text files"),
    ({"glob": "src/", "mode": "files"}, "3 files match among 4 text files"),
    ({"glob": "*.txt", "pattern": r"^xyz$", "context": 1}, "4 matches in 6 text files"),
    ({"glob": "*.txt", "pattern": r"xyz\nsecond$", "multiline": True}, "5 matches in 6 text files"),
    ({"glob": "*.txt", "pattern": "xyz\nsecond", "multiline": True}, "5 matches in 6 text files"),
    ({"multiline": True, "mode": "counts", "ignore_case": True, "pattern": "XYZ"},
     "9 matches in 5 files (7 text files searched)"),
    ({"pattern": "missing"}, "0 matches in 7 text files"),
    ({"pattern": "–"}, "1 matches in 7 text files"),
])
def test_same_corpus_and_output(corpus, monkeypatch, opts, header):
    rg = shutil.which("rg")
    args = {"pattern": "xyz", **opts}
    monkeypatch.setattr(files.shutil, "which", lambda _: None)
    expected = files.search_text(args, corpus)
    assert expected.ok and expected.text.startswith(header), expected.text
    if rg:
        monkeypatch.setattr(files.shutil, "which", lambda _: rg)
        actual = files.search_text(args, corpus)
        assert actual.ok and actual.text == expected.text


def test_failed_reader_marks_partial_and_keeps_hits(corpus, monkeypatch):
    monkeypatch.setattr(files.shutil, "which", lambda _: None)
    read = Path.read_bytes

    def flaky(path):
        if path.name == "a.txt":
            raise PermissionError("refused")
        return read(path)

    monkeypatch.setattr(Path, "read_bytes", flaky)
    result = files.search_text({"pattern": "xyz", "glob": "src/*.txt"}, corpus)
    assert not result.ok and "incomplete" in result.text.lower()
    assert "z.txt:1:" in result.text and "a.txt:" not in result.text


@pytest.mark.parametrize("cancelled", [False, True])
def test_interrupted_walk_is_not_a_success(corpus, monkeypatch, cancelled):
    monkeypatch.setattr(files.shutil, "which", lambda _: None)
    if cancelled:
        corpus.cancel.set()
    else:
        monkeypatch.setattr(files, "_deadline", lambda seconds: 0)
    result = files.search_text({"pattern": "xyz"}, corpus)
    assert not result.ok and "incomplete" in result.text.lower()


def test_ripgrep_receives_only_eligible_paths(corpus, monkeypatch):
    monkeypatch.setattr(files.shutil, "which", lambda _: "rg")
    original = subprocess.Popen
    commands = []

    def observe(cmd, *args, **kwargs):
        commands.append(cmd)
        return original(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", observe)
    result = files.search_text({"pattern": "xyz"}, corpus)
    assert result.ok and commands
    supplied = [arg for cmd in commands for arg in cmd[cmd.index("--") + 1:]]
    assert any(str(arg).endswith("z.txt") for arg in supplied)
    assert not any(".git" in str(arg) or "node_modules" in str(arg) for arg in supplied)


def test_broken_accelerator_falls_back_without_a_false_negative(corpus, monkeypatch):
    monkeypatch.setattr(files.shutil, "which", lambda _: "missing-rg-executable")
    result = files.search_text({"pattern": "xyz", "glob": "text.txt"}, corpus)
    assert result.ok and "text.txt:2: xyz" in result.text


def test_bare_name_classes_and_relative_dirs(corpus):
    result = files.search_text({"pattern": "xyz", "glob": "[az].txt"}, corpus)
    assert result.ok and result.text.startswith("4 matches in 2 text files")


@pytest.mark.skipif(not shutil.which("rg"), reason="requires a real ripgrep negative count")
def test_rg_filters_proven_negatives_without_python_rereading_them(corpus, monkeypatch):
    original = Path.read_bytes

    def read(path):
        assert path.name != "not.txt", "a complete negative count needs no second read"
        return original(path)

    monkeypatch.setattr(Path, "read_bytes", read)
    result = files.search_text({"pattern": "xyz", "glob": "src/*.txt"}, corpus)
    assert result.ok and result.text.startswith("4 matches in 3 text files")


@pytest.mark.parametrize("code,output", [(1, b""), (0, b"bad\0" + b"1"), (2, b"")])
def test_rg_crash_or_incomplete_counts_are_rechecked(corpus, monkeypatch, code, output):
    from contextlib import nullcontext
    from types import SimpleNamespace

    broken = SimpleNamespace(communicate=lambda timeout: (output, None), returncode=code)
    monkeypatch.setattr(files.shutil, "which", lambda _: "rg")
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: nullcontext(broken))
    result = files.search_text({"pattern": "xyz", "glob": "text.txt"}, corpus)
    assert result.ok and "text.txt:2: xyz" in result.text


def test_cancellation_during_rg_ends_only_its_child(corpus, monkeypatch):
    from contextlib import nullcontext

    stopped = []

    class Child:
        def communicate(self, timeout=None):
            if timeout is not None:
                corpus.cancel.set()
                raise subprocess.TimeoutExpired("rg", timeout)
            return b"", None

        def kill(self):
            stopped.append(True)

    monkeypatch.setattr(files.shutil, "which", lambda _: "rg")
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: nullcontext(Child()))
    result = files.search_text({"pattern": "xyz"}, corpus)
    assert stopped == [True] and not result.ok and result.data["partial"]

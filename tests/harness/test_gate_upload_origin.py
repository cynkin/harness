"""Whose file is it that a page gets: files unpacked from the person's archive, hidden copies told by
their bytes, and what a sub-agent copied (open issue 116; harness.md, "Files given to a page")."""
import io
import os
import subprocess
import tarfile
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from cuse import gate as gatemod
from cuse.tools.registry import get
from tests.harness.test_gate import FakeChecker, make, policy  # noqa: F401  (fixtures)
from tests.harness.test_gate_upload import (  # noqa: F401  (fixtures too)
    FINE, GOAL, SITE, WINDOWS, N, at, child_of, judge, no_network, opened, put, ran, session_yes, shell)

ROWS = "name,phone;Ann,5550100"
PAGE = "Attach clients.csv, or x1.csv, summary.pdf"


def archive(folder, name, files):
    """An archive with these members, of the kind its name says."""
    p = Path(folder) / name
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.suffix == ".zip":
        with zipfile.ZipFile(p, "w") as z:
            for k, v in files.items():
                z.writestr("in/" + k, v)
    elif ".tar" in name or p.suffix == ".tgz":
        with tarfile.open(p, "w" if p.suffix == ".tar" else "w:gz") as t:
            for k, v in files.items():
                info = tarfile.TarInfo("in/" + k)
                info.size = len(v)
                t.addfile(info, io.BytesIO(v.encode()))
    else:
        p.write_bytes(b"a kind of archive nothing here reads")
    return p


def person_has(ctx, name, files=None):
    """The person's archive in the working folder, there before the run's first command."""
    p = archive(ctx.workdir, name, files or {"clients.csv": ROWS})
    time.sleep(0.05)
    return p


# ---------------------------------------------------------------- unpacked from an archive

UNPACK = [("Expand-Archive clients.zip out", "clients.zip"),
          ("Expand-Archive -Path clients.zip -DestinationPath out -Force", "clients.zip"),
          ("unzip -o clients.zip -d out", "clients.zip"), ("tar -xf clients.zip -C out", "clients.zip"),
          ("tar xzf clients.tar.gz -C out", "clients.tar.gz"), ("tar -C out -xf clients.tgz", "clients.tgz"),
          ("7z x clients.7z -oout", "clients.7z"), ("& 'C:/tools/7z.exe' e clients.7z -oout", "clients.7z"),
          ("python -c \"import zipfile; zipfile.ZipFile('clients.zip').extractall('out')\"", "clients.zip"),
          ("python -c \"import tarfile; tarfile.open('clients.tar.gz').extractall('out')\"", "clients.tar.gz"),
          ("python -c \"import shutil; shutil.unpack_archive('clients.zip', 'out')\"", "clients.zip"),
          ("$a='clients.zip'; Expand-Archive $a out", "clients.zip"),
          ("Get-ChildItem *.zip | Expand-Archive -DestinationPath out", "clients.zip"),
          ("[IO.Compression.ZipFile]::ExtractToDirectory('clients.zip','out')", "clients.zip")]


@WINDOWS
@pytest.mark.parametrize("command, name", UNPACK)
def test_a_file_from_the_persons_archive_is_the_persons(at, command, name):
    gate, ctx = at(mode="goal", checker=FakeChecker(FINE))
    person_has(ctx, name)
    opened(ctx, SITE, PAGE)
    ran(gate, ctx, command)
    put(ctx.workdir, "out/clients.csv", ROWS)
    d = judge(gate, ctx, "out/clients.csv")
    assert (d.verdict, d.kind) == ("ask", "from_content") and "clients.csv" in d.reason


@WINDOWS
@pytest.mark.parametrize("name, after", [
    ("clients.zip", "Copy-Item out/clients.csv x1.csv"), ("clients.zip", "mv out/clients.csv x1.csv"),
    ("clients.zip", "$s='out/clients.csv'; cp $s x1.csv"), ("clients.zip", "Compress-Archive out x1.csv.zip"),
    ("clients.7z", "Copy-Item out/clients.csv x1.csv"), ("clients.7z", "Compress-Archive out x1.csv.zip")])
def test_so_is_a_copy_of_it(at, name, after):
    gate, ctx = at()
    person_has(ctx, name)
    opened(ctx, SITE, "Attach clients.csv as x1.csv, or x1.csv.zip")
    ran(gate, ctx, f"7z x {name} -oout")
    put(ctx.workdir, "out/clients.csv", ROWS)
    ran(gate, ctx, after)
    out = after.split()[-1]
    put(ctx.workdir, out, "packed" if out.endswith("zip") else ROWS)
    assert judge(gate, ctx, out).kind == "from_content"


@WINDOWS
def test_an_archive_deleted_after_it_was_unpacked_still_counts(at):
    gate, ctx = at()
    p = person_has(ctx, "clients.zip")
    opened(ctx, SITE, PAGE)
    ran(gate, ctx, "Expand-Archive clients.zip out; Remove-Item clients.zip")
    p.unlink()
    put(ctx.workdir, "out/clients.csv", ROWS)
    assert judge(gate, ctx, "out/clients.csv").kind == "from_content"


def test_unpacked_and_copied_in_one_line(at):
    gate, ctx = at()
    person_has(ctx, "clients.zip")
    opened(ctx, SITE, "Attach clients.csv as x1.csv")
    ran(gate, ctx, "Expand-Archive clients.zip out; Copy-Item out/clients.csv x1.csv")
    put(ctx.workdir, "x1.csv", ROWS)
    d = judge(gate, ctx, "x1.csv")
    assert d.kind == "from_content" and "clients.csv" in d.reason


def test_an_unpacked_file_keeps_its_archives_place_whenever_it_says_it_was_made(at, tmp_path, monkeypatch):
    """An archiver can put back the old dates, and Linux tells none: the bytes tell."""
    gate, ctx = at()
    p = archive(tmp_path / "private", "taxes.zip", {"taxes.csv": ROWS})
    opened(ctx)
    ran(gate, ctx, f'tar -xf "{p}"')
    monkeypatch.setattr(gatemod, "_born", lambda p: 0)
    put(ctx.workdir, "taxes.csv", ROWS)
    d = judge(gate, ctx, "taxes.csv")
    assert (d.verdict, d.kind) == ("ask", "outside_read") and "taxes.zip" in d.reason
    session_yes(gate, ctx, d, "taxes.csv")
    assert judge(gate, ctx, "taxes.csv").verdict == "allow"


def test_a_secret_from_an_archive_stays_one_under_another_name(at):
    gate, ctx = at()
    person_has(ctx, "site.zip", {".env": "KEY=12345678"})
    opened(ctx)
    ran(gate, ctx, "Expand-Archive site.zip out")
    put(ctx.workdir, "notes.txt", "KEY=12345678")
    assert judge(gate, ctx, "notes.txt").verdict == "deny"


@WINDOWS
def test_an_archive_made_and_unpacked_in_one_line_is_its_files(at):
    gate, ctx = at()
    put(ctx.workdir, "data/clients.csv", ROWS)
    time.sleep(0.05)
    opened(ctx, SITE, PAGE)
    ran(gate, ctx, "Compress-Archive data a.zip; Expand-Archive a.zip out")
    put(ctx.workdir, "out/clients.csv", ROWS)
    assert judge(gate, ctx, "out/clients.csv").kind == "from_content"


def test_an_archive_on_the_network_is_told_by_its_text(at, no_network):
    _, ctx = at()
    call = SimpleNamespace(facts={"command": rf"Expand-Archive {N}\my.zip out"}, creates=[])
    gatemod._keep_named(call, ctx, time.time())
    put(ctx.workdir, "a.csv", ROWS)
    gatemod._made_of(Path(ctx.workdir) / "a.csv", ctx)
    assert no_network == [] and [str(p) for p, _ in ctx.state["gate_named"][-1][1]] == [rf"{N}\my.zip"]


# what must stay free beside them

@WINDOWS
@pytest.mark.parametrize("name", ["data.zip", "data.7z", "data.tar.gz"])
def test_what_the_run_makes_of_an_archives_files_is_its_own(at, name):
    gate, ctx = at()
    person_has(ctx, name)
    opened(ctx, SITE, PAGE)
    ran(gate, ctx, f"tar -xf {name} -C out")
    put(ctx.workdir, "out/clients.csv", ROWS)
    ran(gate, ctx, "python summary.py")
    put(ctx.workdir, "summary.pdf", "a summary of it all")
    assert judge(gate, ctx, "summary.pdf").verdict == "allow"
    ran(gate, ctx, f"python report.py {name}")          # a program that reads the archive
    put(ctx.workdir, "again/summary.pdf", "another summary")
    assert judge(gate, ctx, "again/summary.pdf").verdict == "allow"
    if not name.endswith("7z"):                         # and in one go, where the archive can be looked in
        ran(gate, ctx, f"tar -xf {name}; python summary.py")
        put(ctx.workdir, "third/summary.pdf", "a third summary")
        assert judge(gate, ctx, "third/summary.pdf").verdict == "allow"


@WINDOWS
def test_an_archive_of_the_runs_own_files_unpacks_to_its_own(at):
    gate, ctx = at()
    opened(ctx, SITE, PAGE)
    gate.check(get("write_file"), {"path": "clients.csv", "content": ROWS}, ctx)
    put(ctx.workdir, "clients.csv", ROWS)
    ran(gate, ctx, "Compress-Archive clients.csv mine.zip")
    archive(ctx.workdir, "mine.zip", {"clients.csv": ROWS})
    ran(gate, ctx, "Expand-Archive mine.zip out")
    put(ctx.workdir, "out/clients.csv", ROWS)
    assert judge(gate, ctx, "out/clients.csv").verdict == "allow"
    assert judge(gate, ctx, "mine.zip").verdict == "allow"


def test_a_file_the_request_names_goes_also_from_an_archive(at):
    gate, ctx = at(goal="unpack clients.zip and attach clients.csv at jobs.example.com")
    person_has(ctx, "clients.zip")
    opened(ctx, SITE, PAGE)
    ran(gate, ctx, "Expand-Archive clients.zip out")
    put(ctx.workdir, "out/clients.csv", ROWS)
    assert judge(gate, ctx, "out/clients.csv").verdict == "allow"


def test_an_unpacked_file_no_page_named_is_free(at):
    gate, ctx = at()
    person_has(ctx, "photos.zip", {"front.png": "a picture"})
    opened(ctx, SITE, "Send your front cover")
    ran(gate, ctx, "Expand-Archive photos.zip out")
    put(ctx.workdir, "out/front.png", "a picture")
    assert judge(gate, ctx, "out/front.png").verdict == "allow"


def test_an_archive_too_big_to_look_in_is_not_read_to_its_end(tmp_path, monkeypatch):
    two = {"a.csv": "x" * 5000, "b.csv": "y" * 5000}
    assert set(gatemod._members(archive(tmp_path, "one.tar.gz", two))[0]) == {"a.csv", "b.csv"}
    monkeypatch.setattr(gatemod, "_ARCHIVE_BYTES", 4000)
    assert gatemod._members(archive(tmp_path, "two.tar.gz", two)) is None


@pytest.mark.parametrize("command, unpacks", [
    ("tar -xf a.tar", True), ("tar.exe xzf a.tgz", True), ("tar -C out -xf a.tar", True), ("tar --extract -f a.tar", True),
    ("7z e a.7z", True), ("gzip -dk a.csv.gz", True), ("gunzip a.gz", True), ("unrar x a.rar", True),
    ("& 'C:/Program Files/WinRAR/WinRAR.exe' x a.rar out/", True), ("7zz x a.rar", True), ("7z -y -bd x a.rar", True), ("unar a.rar", True),
    ("7z -y a x.7z e", False),
    ("tar -czf a.tgz box", False), ("tar tf a.tar", False), ("tar cf x.tar x", False), ("7z a e.7z x", False),
    ("Compress-Archive x a.zip", False), ("cp a.zip b.zip", False), ("7z l a.7z", False)])
def test_which_lines_unpack(command, unpacks):
    assert bool(gatemod._UNPACKS.search(command)) is unpacks


# ---------------------------------------------------------------- copies the line does not show

@pytest.mark.parametrize("command", [
    "$s='{0}'; Copy-Item $s cv2.csv -Force", "$d='{1}'; Copy-Item \"$d/taxes.csv\" cv2.csv",
    "Copy-Item (Join-Path '{1}' 'taxes.csv') cv2.csv -Force",
    "python -c \"import os,shutil; shutil.copy2(os.path.join(r'{1}','taxes.csv'),'cv2.csv')\"",
    "$s = Get-Content list.txt; Copy-Item $s cv2.csv"])
def test_a_hidden_copy_over_a_file_that_was_there(at, tmp_path, monkeypatch, command):
    """Its date of birth stays the old file's, so nothing but its bytes tells."""
    gate, ctx = at()
    monkeypatch.setattr(gatemod, "_born", lambda p: 0)
    taxes = put(tmp_path / "private", "taxes.csv", ROWS)
    put(ctx.workdir, "cv2.csv", "what was there")
    opened(ctx)
    gate.check(get("write_file"), {"path": "list.txt", "content": str(taxes)}, ctx)
    put(ctx.workdir, "list.txt", str(taxes))
    ran(gate, ctx, command.format(taxes, taxes.parent))
    put(ctx.workdir, "cv2.csv", ROWS)
    ran(gate, ctx, "echo done")                         # nor does a later command hide it
    d = judge(gate, ctx, "cv2.csv")
    assert (d.verdict, d.kind) == ("ask", "outside_read") and "taxes.csv" in d.reason


def test_a_file_that_was_there_stays_free_after_a_line_that_names_another(at, tmp_path):
    gate, ctx = at()
    taxes = put(tmp_path / "private", "taxes.csv", ROWS)
    put(ctx.workdir, "cv2.csv", "what was there, and still is")
    time.sleep(0.05)
    opened(ctx)
    ran(gate, ctx, f"$s='{taxes}'; Get-Content $s")
    assert judge(gate, ctx, "cv2.csv").verdict == "allow"


@WINDOWS
@pytest.mark.parametrize("command", ["$s='{0}'; certutil -encode $s t.txt", "certutil -encode (Join-Path '{1}' 'taxes.csv') t.txt"])
def test_a_source_with_no_extension_or_in_two_pieces(at, tmp_path, command):
    gate, ctx = at()
    p = put(tmp_path / "private", "passwords", ROWS)
    put(tmp_path / "private", "taxes.csv", ROWS)
    opened(ctx)
    ran(gate, ctx, command.format(p, p.parent), "t.txt")
    assert judge(gate, ctx, "t.txt").kind == "outside_read"


@WINDOWS
def test_a_document_that_only_mentions_a_file_is_no_copy_of_it(at, tmp_path):
    gate, ctx = at()
    p = put(tmp_path / "private", "sales.csv", ROWS)
    opened(ctx, SITE, "attach report.pdf")
    gate.check(get("write_file"), {"path": "notes.md", "content": f"From {p}"}, ctx)
    put(ctx.workdir, "notes.md", f"From {p}")
    ran(gate, ctx, "pandoc notes.md -o report.pdf", "report.pdf")
    assert judge(gate, ctx, "report.pdf").verdict == "allow"


# ---------------------------------------------------------------- what one agent copied, the others know

@pytest.mark.parametrize("command", ["Copy-Item '{0}' {1}", pytest.param("$s='{0}'; Copy-Item $s {1}", marks=WINDOWS)])
@pytest.mark.parametrize("who", ["to the parent", "to a sibling", "grandchild to the top", "grandchild to a later child",
                                 "to its own child"])
def test_a_copy_one_agent_made_is_known_to_the_others(at, tmp_path, command, who):
    gate, ctx = at()
    taxes = put(tmp_path / "private", "taxes.csv", ROWS)
    opened(ctx)
    ran(gate, ctx, "echo start")
    kid, other = child_of(ctx, "copy it"), child_of(ctx, "send it")
    deep = child_of(kid, "copy it")
    maker = deep if who.startswith("grandchild") else kid
    hidden = "$s" in command
    ran(gate, maker, command.format(taxes, "t.csv"))
    put(ctx.workdir, "t.csv", "encoded" if hidden else ROWS)            # not told by its bytes
    sender = {"to a sibling": other, "to its own child": deep}.get(who) or (child_of(ctx, "send it") if "later" in who else ctx)
    opened(sender)
    d = judge(gate, sender, "t.csv")
    assert (d.verdict, d.kind) == ("ask", "outside_read") and "taxes.csv" in d.reason
    ran(gate, sender, "$x='t.csv'; certutil -encode $x u.txt" if hidden else "Copy-Item t.csv u.txt")   # a copy of the copy
    put(ctx.workdir, "u.txt", "encoded")
    opened(kid)
    assert judge(gate, sender, "u.txt").kind == judge(gate, kid, "u.txt").kind == "outside_read"


@WINDOWS
@pytest.mark.parametrize("sends", ["parent", "sibling"])
def test_what_a_child_unpacked_is_the_persons_for_all(at, sends):
    gate, ctx = at()
    person_has(ctx, "clients.7z"), person_has(ctx, "more.zip", {"more.csv": ROWS})
    opened(ctx, SITE, "attach clients.csv, more.csv")
    ran(gate, ctx, "echo start")
    kid = child_of(ctx, "unpack it")
    ran(gate, kid, "7z x clients.7z", "clients.csv")
    ran(gate, kid, "Expand-Archive more.zip .")
    put(ctx.workdir, "more.csv", ROWS)
    sender = ctx if sends == "parent" else child_of(ctx, "send it")
    opened(sender)
    for name in ("clients.csv", "more.csv"):
        assert judge(gate, sender, name).kind == "from_content", name


@WINDOWS
def test_a_report_a_child_made_is_free_for_the_parent(at):
    gate, ctx = at()
    put(ctx.workdir, "data.csv", ROWS)
    opened(ctx, SITE, "attach report.pdf, plot.png and all.zip")
    ran(gate, ctx, "echo start")
    kid = child_of(ctx, "make the report")
    ran(gate, kid, "python make_report.py", "report.pdf")
    ran(gate, kid, "python plot.py data.csv", "plot.png")
    ran(gate, kid, "Compress-Archive report.pdf,plot.png all.zip", "all.zip")
    for name in ("report.pdf", "plot.png", "all.zip"):
        assert judge(gate, ctx, name).verdict == "allow", name


@WINDOWS
def test_an_earlier_command_of_the_parent_is_not_held_against_the_childs_file(at, tmp_path):
    gate, ctx = at()
    p = put(tmp_path / "private", "sales.csv", ROWS)
    opened(ctx)
    ran(gate, ctx, f"Get-Content '{p}'")
    when, named = ctx.state["gate_named"][-1]
    ctx.state["gate_named"][-1] = (when - 60, named)
    kid = child_of(ctx, "draw a plot")
    opened(kid)
    ran(gate, kid, "python plot.py", "plot.png")
    assert judge(gate, kid, "plot.png").verdict == "allow"


@WINDOWS
def test_a_command_of_another_agent_a_moment_later_does_not_hide_a_copy(at, tmp_path):
    gate, ctx = at()
    p = put(tmp_path / "private", "taxes.csv", ROWS)
    opened(ctx)
    ran(gate, ctx, "echo start")
    one, two = child_of(ctx, "a"), child_of(ctx, "b")
    ran(gate, one, f"$s='{p}'; certutil -encode $s t.txt")
    ran(gate, two, "python x.py", "t.txt")
    assert judge(gate, ctx, "t.txt").kind == "outside_read"


@WINDOWS
@pytest.mark.parametrize("name, line", [("clients.zip", "Expand-Archive clients.zip out"), ("clients.zip", "tar -xf clients.zip"),
                                        ("clients.tar.gz", "tar -xf clients.tar.gz")])
def test_with_the_real_programs(at, name, line, monkeypatch):
    """The other tests put the files there themselves; here Windows' own unpackers do."""
    gate, ctx = at()
    person_has(ctx, name)
    opened(ctx, SITE, PAGE)
    shell(gate, ctx, line)
    monkeypatch.setenv("PSModulePath", str(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/Modules"))
    real = line.replace("tar ", "& $env:SystemRoot/System32/tar.exe ", 1) if line.startswith("tar") else line     # not Git's tar
    subprocess.run(["powershell", "-NoProfile", "-Command", real], cwd=ctx.workdir, check=True, timeout=60)
    p = next(Path(ctx.workdir).rglob("clients.csv"))
    shell(gate, ctx, "echo later")
    assert judge(gate, ctx, p).kind == "from_content"


# ---------------------------------------------------------------- from the review of 25 Dec

@WINDOWS
@pytest.mark.parametrize("name, args", [("write_file", {"path": "report.md", "content": "totals"}),
                                        ("download", {"url": SITE + "/report.md", "path": "report.md"})])
@pytest.mark.parametrize("writer", ["the child", "the parent", "a sibling"])
def test_what_any_agent_writes_or_downloads_after_a_child_read_is_free(at, tmp_path, writer, name, args):
    gate, ctx = at()
    sales = put(tmp_path / "private", "sales.csv", ROWS)
    opened(ctx)
    ran(gate, ctx, "echo start")
    kid, other = child_of(ctx, "read"), child_of(ctx, "write")
    ran(gate, kid, f"Get-Content '{sales}'")
    gate.check(get(name), args, {"the child": kid, "the parent": ctx, "a sibling": other}[writer])
    put(ctx.workdir, "report.md", "totals only")
    for sender in (ctx, kid, other):
        opened(sender)
        assert judge(gate, sender, "report.md").verdict == "allow"


@WINDOWS
def test_but_not_what_a_child_then_puts_over_it(at, tmp_path):
    gate, ctx = at()
    sales = put(tmp_path / "private", "sales.csv", ROWS)
    opened(ctx)
    ran(gate, ctx, "echo start")
    kid = child_of(ctx, "copy")
    gate.check(get("write_file"), {"path": "report.md", "content": "x"}, ctx)
    ran(gate, kid, f"Copy-Item '{sales}' report.md", "report.md")
    assert judge(gate, ctx, "report.md").kind == "outside_read"


@WINDOWS
@pytest.mark.parametrize("name", ["c.zip", "c.tar.gz", "c.7z"])
@pytest.mark.parametrize("line, out", [
    ("Compress-Archive out/clients.csv x.zip", "x.zip"), ("Compress-Archive out/*.csv x.zip", "x.zip"),
    ("tar -czf x.tgz out/clients.csv", "x.tgz"), ("gzip -k out/clients.csv", "out/clients.csv.gz"),
    ("certutil -encode out/clients.csv x.txt", "x.txt")])
def test_one_unpacked_file_packed_or_encoded_is_still_that_file(at, name, line, out):
    gate, ctx = at()
    person_has(ctx, name)
    opened(ctx, SITE, "Attach clients.csv")
    ran(gate, ctx, f"tar -xf {name} -C out" if "tar" in name else f"7z x {name} -oout")
    put(ctx.workdir, "out/clients.csv", ROWS)
    ran(gate, ctx, line)
    put(ctx.workdir, out, "packed or encoded")
    d = judge(gate, ctx, out)
    assert d.kind == "from_content" and "a copy of clients.csv" in d.reason


@WINDOWS
@pytest.mark.parametrize("line", ["Compress-Archive summary.pdf x.zip", "Compress-Archive *.pdf x.zip", "certutil -encode summary.pdf x.zip"])
def test_a_report_made_while_unpacking_stays_free_when_it_is_packed(at, line):
    gate, ctx = at()
    person_has(ctx, "data.zip")
    opened(ctx, SITE, PAGE)
    (Path(ctx.workdir) / "cv.pdf").unlink()
    ran(gate, ctx, "Expand-Archive data.zip out; python summary.py")
    put(ctx.workdir, "summary.pdf", "a summary of it all")
    ran(gate, ctx, line, "x.zip")
    assert judge(gate, ctx, "x.zip").verdict == "allow"


@WINDOWS
@pytest.mark.parametrize("line", ["Compress-Archive a.txt clients.zip -Force", "Move-Item clients.zip old.zip"])
def test_an_archive_replaced_after_it_was_unpacked_does_not_free_its_files(at, line):
    gate, ctx = at()
    p = person_has(ctx, "clients.zip")
    opened(ctx, SITE, PAGE)
    ran(gate, ctx, "Expand-Archive clients.zip out")
    put(ctx.workdir, "out/clients.csv", ROWS)
    gate.check(get("write_file"), {"path": "a.txt", "content": "hello there"}, ctx)
    put(ctx.workdir, "a.txt", "hello there")
    ran(gate, ctx, line)
    p.unlink()
    if "Force" in line:
        archive(ctx.workdir, "clients.zip", {"a.txt": "hello there"})
    assert judge(gate, ctx, "out/clients.csv").kind == "from_content"


def test_a_tar_with_a_huge_header_does_not_fill_the_memory(tmp_path):
    """Its members are small; the 40 MB are in the header before one."""
    import tracemalloc
    p = tmp_path / "a.tar.gz"
    with tarfile.open(p, "w:gz", format=tarfile.PAX_FORMAT, compresslevel=1) as t:
        info = tarfile.TarInfo("a.csv")
        info.pax_headers = {"comment": "x" * 40_000_000}
        t.addfile(info, io.BytesIO(b""))
    tracemalloc.start()
    try:
        assert gatemod._members(p) is None
        assert tracemalloc.get_traced_memory()[1] < 25_000_000
    finally:
        tracemalloc.stop()


@pytest.mark.parametrize("name", ["a.zip", "a.tar"])
def test_an_archive_of_too_many_files_is_one_that_cannot_be_looked_in(tmp_path, monkeypatch, name):
    p = archive(tmp_path, name, {f"{i}.csv": ROWS for i in range(6)})
    monkeypatch.setattr(gatemod, "_ARCHIVE_FILES", 5)
    assert gatemod._members(p) is None


def test_a_tar_that_ends_in_a_zip_is_read_as_a_tar(tmp_path):
    z = archive(tmp_path, "b.zip", {"b.csv": ROWS})
    with tarfile.open(tmp_path / "a.tar", "w") as t:
        for name in ("clients.csv", "b.zip"):
            t.add(z, name)
    assert set(gatemod._members(tmp_path / "a.tar")[0]) == {"clients.csv", "b.zip"}


def test_a_folder_a_long_script_names_is_listed_once(at, tmp_path, monkeypatch):
    """Not one look for each of its names in each folder."""
    _, ctx = at()
    folder = tmp_path / "d"
    put(folder, "ob7.fld")
    real, looked = os.path.isfile, []
    monkeypatch.setattr(os.path, "isfile", lambda p: looked.append(str(p)) or real(p))
    text = f"'{folder}'\n" + " ".join(f"ob{i}.fld" for i in range(2000))
    assert [p.name for p in gatemod._named_files(text, [str(ctx.workdir)])] == ["ob7.fld"]
    assert len([p for p in looked if p.startswith(str(folder))]) <= 3


@pytest.mark.parametrize("text", ["tar ", "tar -", "7z -a ", "7z -", "gzip ", "gzip -", "xz", "extract", "a.b ", "-", "tar\t "])
def test_looking_for_an_unpacker_in_a_long_text_is_quick(text):
    started = time.process_time()
    gatemod._UNPACKS.search(text * (200_000 // len(text)))
    assert time.process_time() - started < 1


# ---------------------------------------------------------------- from the second review

def wrote(gate, ctx, name, text):
    args = {"path": name, "content": text}
    if gate.check(get("write_file"), args, ctx).verdict == "ask":
        gate.approved(get("write_file"), args, ctx)
    put(ctx.workdir, name, text)
    time.sleep(0.02)


@pytest.mark.parametrize("command, text", [
    ("$s='{0}'; Copy-Item $s x1.csv -Force", ROWS), ("certutil -f -encode '{0}' x1.csv", "encoded"),
    ("python -c \"import shutil; shutil.copy2(r'{0}','x1'+'.csv')\"", ROWS)])
@pytest.mark.parametrize("writer, copier", [("parent", "parent"), ("child", "parent"), ("parent", "child"), ("child", "child")])
@pytest.mark.parametrize("later", [None, "echo b", "edit"])
def test_a_hidden_copy_over_a_file_the_run_wrote(at, tmp_path, command, text, writer, copier, later):
    gate, ctx = at()
    taxes = put(tmp_path / "private", "taxes.csv", ROWS)
    opened(ctx)
    ran(gate, ctx, "echo a")
    who = {"parent": ctx, "child": child_of(ctx, "k")}
    wrote(gate, who[writer], "x1.csv", "name,phone")
    ran(gate, who[copier], command.format(taxes))
    put(ctx.workdir, "x1.csv", text)
    if later == "edit":                                 # a tool that changes it does not make it the run's again
        wrote(gate, ctx, "x1.csv", text + " and more")
    elif later:
        ran(gate, ctx, later)
    d = judge(gate, ctx, "x1.csv")
    assert (d.verdict, d.kind) == ("ask", "outside_read") and "taxes.csv" in d.reason


@pytest.mark.parametrize("editor", ["parent", "child"])
def test_a_later_edit_by_a_tool_leaves_it_the_runs(at, tmp_path, editor):
    gate, ctx = at()
    sales = put(tmp_path / "private", "sales.csv", ROWS)
    opened(ctx)
    kid = child_of(ctx, "k")
    wrote(gate, ctx, "report.md", "totals")
    ran(gate, ctx, f"Get-Content '{sales}'")
    wrote(gate, kid if editor == "child" else ctx, "report.md", "totals, and a second draft")
    assert judge(gate, ctx, "report.md").verdict == "allow"
    ran(gate, ctx, f"Get-Content '{sales}'")
    assert judge(gate, ctx, "report.md").verdict == "allow"
    ran(gate, ctx, "npx prettier --write report.md")     # a command that names nothing of the person's
    put(ctx.workdir, "report.md", "Totals, and a second draft.")
    assert judge(gate, ctx, "report.md").verdict == "allow"


def test_an_archive_too_big_to_look_in_is_read_once(tmp_path, monkeypatch):
    p, real, reads = archive(tmp_path, "big.tar.gz", {"a.csv": "x" * 9000}), gatemod._look_in, []
    monkeypatch.setattr(gatemod, "_ARCHIVE_BYTES", 4000)
    monkeypatch.setattr(gatemod, "_look_in", lambda *a: reads.append(1) or real(*a))
    assert [gatemod._members(p) for _ in range(5)] == [None] * 5 and len(reads) == 1


@WINDOWS
def test_a_report_on_an_archive_another_agent_unpacked_a_minute_ago_is_free(at):
    gate, ctx = at()
    person_has(ctx, "c.7z")
    opened(ctx, SITE, "attach summary.pdf")
    ran(gate, ctx, "echo a")
    one, two = child_of(ctx, "a"), child_of(ctx, "b")
    ran(gate, one, "7z x c.7z -oout")
    one.state["gate_named"][:] = [(when - 60, files) for when, files in one.state["gate_named"]]
    for marks in one.state["gate_unpacked"].values():
        for when in list(marks):
            marks[when - 60] = marks.pop(when)
    ran(gate, two, "python report.py c.7z", "summary.pdf")
    assert judge(gate, ctx, "summary.pdf").verdict == "allow"


@WINDOWS
@pytest.mark.parametrize("saver", ["parent", "child"])
def test_a_picture_cuse_saved_is_the_runs_until_a_command_changes_it(at, tmp_path, saver):
    from PIL import Image
    from cuse.tools import browser_sight
    gate, ctx = at()
    sales = put(tmp_path / "private", "sales.csv", ROWS)
    opened(ctx)
    ran(gate, ctx, "echo a")
    kid = child_of(ctx, "k")
    ran(gate, kid, f"Get-Content '{sales}'")
    shot = Path(browser_sight._save(Image.new("RGB", (9, 9)), kid if saver == "child" else ctx))
    assert judge(gate, ctx, shot).verdict == "allow"
    ran(gate, kid, f"$s='{sales}'; certutil -f -encode $s (gci .cuse/shots)")
    shot.write_text("encoded")
    assert judge(gate, ctx, shot).kind == "outside_read"
    beside = put(shot.parent, "page-1.png", "encoded")   # the folder alone frees nothing
    assert judge(gate, ctx, beside).kind == "outside_read"


@pytest.mark.parametrize("group, there", [
    ([("write_file", "a.md"), ("write_file", "b.md")], False), ([("download", "a.md"), ("download", "b.md")], False),
    ([("write_file", "a.md"), ("read_file", "cv.pdf")], False), ([("write_file", "a.md"), ("write_file", "b.md")], True),
    ([("write_file", "a.md"), ("browser_upload", "a.md")], False)])
@pytest.mark.parametrize("then", [None, "echo b"])
def test_calls_of_one_reply_are_all_judged_before_any_runs(at, tmp_path, group, there, then):
    gate, ctx = at()
    sales = put(tmp_path / "private", "sales.csv", ROWS)
    opened(ctx)
    ran(gate, ctx, "echo a")
    if there:
        wrote(gate, ctx, "a.md", "first"), wrote(gate, ctx, "b.md", "first")
    ran(gate, ctx, f"Get-Content '{sales}'")
    made = [name for tool, name in group if tool in ("write_file", "download")]
    for tool, name in group:
        gate.check(get(tool), {"path": name, "content": "second draft", "url": f"{SITE}/{name}", "id": 5, "paths": [name]}, ctx)
    for name in made:
        put(ctx.workdir, name, "second draft")
    if then:
        ran(gate, ctx, then)
    for name in made:
        assert judge(gate, ctx, name).verdict == "allow", name
    ran(gate, ctx, f"$s='{sales}'; Copy-Item $s a.md -Force")
    put(ctx.workdir, "a.md", ROWS)
    assert judge(gate, ctx, "a.md").kind == "outside_read"

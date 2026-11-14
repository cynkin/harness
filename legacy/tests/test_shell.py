"""The command-line agent: its gate, its sandbox and its loop, with the model stood in.

Commands really run (PowerShell and Git's bash), always in a sandbox home
under pytest's tmp_path; no model is asked.
"""
import json
import os
import time
from datetime import datetime, timedelta

import pytest

from agent import commands
from legacy.agent_engine import shell_agent as shell
from legacy.agent_engine import planner, sandbox


@pytest.fixture(autouse=True)
def no_models(monkeypatch):
    monkeypatch.setattr(shell, "make_room", lambda log=print: None)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)


@pytest.fixture
def home(tmp_path):
    return sandbox.make("home", root=tmp_path)


def stand_in(monkeypatch, steps, seen=None):
    """The model replaced by `steps`, given out in order; `seen` gets each prompt."""
    steps = list(steps)

    def reply(prompt, hard):
        if seen is not None:
            seen.append((prompt, hard))
        step = steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return step, "deepseek" if hard else "stand-in"
    monkeypatch.setattr(shell, "reply", reply)


def run(cmd, shell_="powershell"):
    return {"do": "run", "shell": shell_, "command": cmd, "thought": "t"}


def done(answer):
    return {"do": "done", "answer": answer, "thought": "t"}


# ------------------------------------------------------------------ the gate

GOAL = "Find the largest PDF in my Downloads folder and move it into a folder called Reports."


@pytest.mark.parametrize("command, kinds", [
    ("Get-ChildItem ~/Downloads -Filter *.pdf | Sort-Object Length -Descending", []),
    ("find ~/Downloads -type f -exec sha256sum {} + | sort", []),
    ("mkdir ~/Reports; Move-Item ~/Downloads/a.pdf ~/Reports", ["move", "create"]),
    ("Get-ChildItem | ForEach-Object { Remove-Item $_ }", ["delete"]),
    ("find . -name '*.tmp' -delete", ["delete"]),
    ("grep -rl x . | xargs -I{} cp {} out/", ["copy"]),
    ("taskkill /IM notepad.exe", ["kill"]),
    ("schtasks /create /tn check /tr x.ps1 /sc minute", ["admin"]),
    ("ren a.txt b.txt", ["rename"]),
    ("ssh wdesktop tasklist /FO CSV /NH | Select-String valorant", []),
])
def test_what_a_command_does(command, kinds):
    assert commands.kinds(command) == kinds


def test_the_goals_words_are_the_yes(tmp_path):
    assert commands.gate("New-Item -ItemType Directory ~/Reports; Move-Item a.pdf ~/Reports", GOAL)[0] == "run"
    # "in the Downloads folder" asks for no new folder, nor a file of results.
    listing = "Find duplicate files in the Downloads folder and list them"
    assert commands.gate("mkdir dupes", listing)[0] == "ask"
    assert commands.gate("sha256sum * > hashes.txt", listing, cwd=tmp_path)[0] == "ask"
    # A rename is a move within a folder.
    assert commands.gate("mv shopping.txt groceries.txt", "Rename shopping.txt to groceries.txt")[0] == "run"
    assert commands.gate("Start-Process notepad", "tidy my desktop")[0] == "ask"


def test_deleting_is_always_asked_and_refused_when_the_goal_forbids_it():
    assert commands.gate("rm setup.exe", "Delete setup.exe from my Downloads") == ("ask", "it deletes files")
    verdict, why = commands.gate("rm 'beach (1).jpg'", "Find duplicates and list them without deleting anything")
    assert verdict == "refuse" and "not to delete" in why
    assert commands.gate("Stop-Process -Id 42", "stop notepad")[0] == "ask"


def test_a_redirect_to_a_new_file_creates_and_to_an_old_one_overwrites(tmp_path):
    (tmp_path / "old.txt").write_text("x")
    goal = "save the list of PDFs to a file"
    assert commands.gate("ls *.pdf > list.txt", goal, cwd=tmp_path)[0] == "run"
    assert commands.gate("ls *.pdf > old.txt", goal, cwd=tmp_path) == ("ask", "it overwrites a file that is there")
    assert commands.gate("ls > $null", "list the files", cwd=tmp_path)[0] == "run"


# ------------------------------------------------------------------ the sandbox

def test_the_sandbox_has_a_persons_files(home):
    downloads = home / "Downloads"
    pdfs = sorted(downloads.glob("*.pdf"), key=lambda p: p.stat().st_size)
    assert pdfs[-1].name == "Annual Report 2025.pdf"
    assert pdfs[-1].read_bytes().startswith(b"%PDF") and b"startxref" in pdfs[-1].read_bytes()[-200:]
    for group in sandbox.DUPLICATES:
        assert len({(downloads / f).read_bytes() for f in group}) == 1
    now = datetime.now()
    monday = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    images = {p.name for p in downloads.iterdir() if p.suffix in (".jpg", ".jpeg", ".png", ".gif")}
    this_week = {p for p in images if monday <= (downloads / p).stat().st_mtime <= time.time()}
    assert this_week == sandbox.THIS_WEEKS_IMAGES
    # Made when downloaded, as a browser's file is: a command may go by either time.
    assert abs((downloads / "old-photo.jpg").stat().st_ctime - (downloads / "old-photo.jpg").stat().st_mtime) < 2


def test_the_fence_refuses_paths_outside_the_sandbox(home):
    assert sandbox.outside("Get-ChildItem ~/Downloads; ls ~/Documents/*.md", home) == []
    assert sandbox.outside(f"Move-Item '{home}\\Downloads\\a.pdf' '{home}\\Reports'", home) == []
    assert sandbox.outside(f"ls {shell.msys(home)}/Downloads", home) == []
    assert sandbox.outside("tasklist | findstr /i valorant; C:\\Windows\\System32\\where.exe x", home) == []
    for escape in [r"Get-ChildItem C:\Users\Owner\Downloads", "ls /c/Users/Owner", "ls ../..",
                   "[Environment]::GetFolderPath('Desktop')", "cd $env:OneDrive", "dir \\\\server\\share"]:
        assert sandbox.outside(escape, home), escape
    # What runs on another PC is that PC's.
    assert sandbox.outside('ssh wdesktop "dir C:\\Users"', home) == []


# ------------------------------------------------------------------ running

def test_commands_run_in_either_shell_in_the_home_folder(home):
    env = sandbox.env(home)
    code, out = shell.execute("powershell", "Write-Output 'héllo ₹'; (Get-ChildItem ~/Downloads -Filter *.pdf).Count",
                              home, env)
    assert (code, out) == (0, "héllo ₹\n4")
    code, out = shell.execute("bash", "ls ~/Downloads | grep -c '[.]jp'", home, env)
    assert (code, out) == (0, "4")
    code, out = shell.execute("powershell", "Get-Item nothere.txt", home, env)
    assert code == 1 and "Cannot find path" in out and "CLIXML" not in out


def test_a_command_that_runs_on_is_stopped(home):
    started = time.perf_counter()
    code, _ = shell.execute("powershell", "Start-Sleep 20; 'late'", home, timeout=2)
    assert code is None and time.perf_counter() - started < 10


def test_output_is_cut_at_both_ends():
    text = "a" * 3000 + "END"
    cut = shell.cut(text, 300)
    assert cut.endswith("END") and "characters cut" in cut and len(cut) < 400


# ------------------------------------------------------------------ the loop

def test_the_largest_pdf_is_found_and_moved(monkeypatch, home):
    seen = []
    stand_in(monkeypatch, [
        run("Get-ChildItem ~/Downloads -Filter *.pdf | Sort-Object Length -Descending | "
            "Select-Object -First 1 -ExpandProperty Name"),
        run("New-Item -ItemType Directory ~/Reports | Out-Null; Move-Item '~/Downloads/Annual Report 2025.pdf' ~/Reports"),
        run("(Get-ChildItem ~/Reports).Name"),
        done("Moved 'Annual Report 2025.pdf' into Reports.")], seen)
    result = shell.run(GOAL, home=home, log=lambda _: None)
    assert result["done"] and [p.name for p in (home / "Reports").iterdir()] == ["Annual Report 2025.pdf"]
    assert "Annual Report 2025.pdf" in result["turns"][0]["result"]
    # The model reads each output before its next step.
    assert "exit 0:\n   Annual Report 2025.pdf" in seen[1][0]
    assert str(home / "Downloads") in seen[0][0]


def test_a_delete_the_goal_forbids_is_refused_and_the_model_told(monkeypatch, home):
    seen = []
    stand_in(monkeypatch, [run("Remove-Item '~/Downloads/beach (1).jpg'"),
                           done("beach.jpg and beach (1).jpg are the same.")], seen)
    result = shell.run("Find duplicate files in Downloads and list them without deleting anything",
                       home=home, log=lambda _: None)
    assert (home / "Downloads" / "beach (1).jpg").exists()
    assert "refused by the rules: it deletes" in seen[1][0] and result["done"]


def test_what_nobody_says_yes_to_does_not_run(monkeypatch, home):
    asked = []
    stand_in(monkeypatch, [run("Remove-Item ~/Downloads/setup.exe"), done("Not deleted: nobody said yes.")])
    shell.run("Delete setup.exe from my Downloads", home=home, log=lambda _: None)
    assert (home / "Downloads" / "setup.exe").exists()
    stand_in(monkeypatch, [run("Remove-Item ~/Downloads/setup.exe"), run("Test-Path ~/Downloads/setup.exe"),
                           done("Deleted.")])
    shell.run("Delete setup.exe from my Downloads", home=home, log=lambda _: None,
              ask=lambda r: asked.append(r) or "Yes, run it")
    assert not (home / "Downloads" / "setup.exe").exists()
    assert "deletes files" in asked[0]["question"] and asked[0]["default"] == "No"


def test_a_path_outside_the_sandbox_is_refused(monkeypatch, home):
    seen = []
    stand_in(monkeypatch, [run("Get-ChildItem C:\\Users"), done("Could not look there.")], seen)
    shell.run("list the users", home=home, log=lambda _: None)
    assert "outside the folders you may use" in seen[1][0]


def test_a_script_is_saved_for_its_shell_and_run_by_its_content(monkeypatch, home):
    stand_in(monkeypatch, [
        {"do": "script", "file": "~/Documents/check.ps1", "thought": "t",
         "content": "param([switch]$Once)\nWrite-Output \"12:01 notepad is not running ₹\""},
        run(f"powershell -File '{home}/Documents/check.ps1' -Once"),
        {"do": "script", "file": "~/Documents/wipe.sh", "thought": "t", "content": "rm -rf ~/Downloads\r\n"},
        run("bash ~/Documents/wipe.sh", "bash"),
        done("check.ps1 says: 12:01 notepad is not running")])
    result = shell.run("Write a script to check if notepad is running every minute", home=home, log=lambda _: None)
    ps1 = (home / "Documents" / "check.ps1").read_bytes()
    assert ps1.startswith(b"\xef\xbb\xbf")                  # PowerShell 5.1 reads UTF-8 with a BOM only
    assert b"\r" not in (home / "Documents" / "wipe.sh").read_bytes()
    assert "notepad is not running" in result["turns"][1]["result"]
    # The script's own words go through the gate: its rm -rf is a delete.
    assert "the person said no" in result["turns"][3]["result"] or "nobody" in result["turns"][3]["result"]
    assert (home / "Downloads").is_dir()


def test_reading_a_saved_script_runs_none_of_it(monkeypatch, home):
    # Live, 7 Oct: Get-Content of a saved .ps1 was refused as the script's own write.
    stand_in(monkeypatch, [
        {"do": "script", "file": "~/Documents/wipe.sh", "thought": "t", "content": "rm -rf ~/Downloads\n"},
        run("cat ~/Documents/wipe.sh", "bash"),
        run("Get-Content ~/Documents/wipe.sh | Select-Object -First 1"),
        run("cat ~/Documents/wipe.sh | bash", "bash"),
        done("It deletes Downloads.")])
    result = shell.run("Write a script that clears my Downloads, but don't run it", home=home, log=lambda _: None)
    assert "rm -rf" in result["turns"][1]["result"] and "rm -rf" in result["turns"][2]["result"]
    assert "rm -rf" not in result["turns"][3]["result"] and (home / "Downloads").is_dir()


def test_done_after_a_change_is_sent_to_look_once(monkeypatch, home):
    seen = []
    stand_in(monkeypatch, [run("Rename-Item ~/Desktop/shopping.txt groceries.txt"),
                           done("Renamed."), done("Renamed.")], seen)
    result = shell.run("Rename shopping.txt on my Desktop to groceries.txt", home=home, log=lambda _: None)
    assert result["done"] and len(seen) == 3
    assert "list the result once" in seen[2][0]


def test_numbers_no_command_printed_are_sent_back_once(monkeypatch, home):
    seen = []
    stand_in(monkeypatch, [run("(Get-Item '~/Downloads/tax_form.pdf').Length"),
                           done("It is 999999 bytes."), done("It is 358292 bytes.")], seen)
    result = shell.run("How big is tax_form.pdf in Downloads?", home=home, log=lambda _: None)
    assert result["answer"] == "It is 358292 bytes." and "numbers no command printed" in seen[2][0]
    # A list's "1." and this year are not numbers to check.
    assert shell.problems(done(f"1. todo.md, {datetime.now().year}"), [], "x", False) == []


def test_deepseek_takes_over_when_the_local_model_is_stuck(monkeypatch, home):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test")
    seen = []
    stand_in(monkeypatch, [ValueError("bad JSON"), {"do": "nonsense", "thought": "t"},
                           run("(Get-ChildItem ~/Desktop).Name"), done("shopping.txt")], seen)
    result = shell.run("What is on my Desktop?", home=home, log=lambda _: None)
    assert [hard for _, hard in seen] == [False, False, True, True]
    assert result["done"] and result["by"][-1] == "deepseek"


def test_the_same_command_thrice_is_not_run(monkeypatch, home):
    same = run("Get-ChildItem ~/Desktop")
    stand_in(monkeypatch, [same, same, same, done("shopping.txt")])
    result = shell.run("What is on my Desktop?", home=home, log=lambda _: None)
    assert sum(t["do"] == "run" for t in result["turns"]) == 2


def test_the_person_is_asked_when_the_goal_is_unclear(monkeypatch, home):
    seen = []
    stand_in(monkeypatch, [{"do": "ask", "question": "Which report?", "options": ["tax_form.pdf", "Annual"],
                            "thought": "t"}, done("tax_form.pdf")], seen)
    shell.run("Open the report", home=home, log=lambda _: None, ask=lambda r: r["options"][0])
    assert "They answered: tax_form.pdf" in seen[1][0]


def test_the_shell_model_gets_the_host_to_itself(monkeypatch):
    monkeypatch.undo()                          # the real make_room
    gone = []
    monkeypatch.setattr(shell.ollama, "running", lambda: ["qwen3:4b", "hf.co/x/MAI-UI-8B-GGUF:Q8_0"])
    monkeypatch.setattr(shell.ollama, "unload", gone.append)
    shell.make_room(log=lambda _: None)
    assert gone == ["qwen3:4b", "hf.co/x/MAI-UI-8B-GGUF:Q8_0"]
    gone.clear()
    monkeypatch.setattr(shell.ollama, "running", lambda: [shell.MODEL])
    shell.make_room(log=lambda _: None)
    assert gone == []


# ------------------------------------------------------------------ in a plan

def plan_of(*steps, answer=None):
    return {"question": None, "options": [], "answer": answer, "by": "stand-in",
            "steps": [dict(tool=t, do=d, keep=k, file=None) for t, d, k in steps]}


def test_a_plan_sends_file_jobs_to_the_shell():
    goal = "Find the largest PDF in my Downloads folder and move it into a folder called Reports"
    by_hand = plan_of(("app", "Open File Explorer at Downloads and sort by size", None))
    assert any("shell" in p for p in planner.problems(by_hand, goal))
    assert not any("shell" in p for p in planner.problems(plan_of(("shell", goal, None)), goal))
    # Named in the request: the window it names is kept.
    assert not any("shell" in p for p in planner.problems(
        by_hand, "Open File Explorer at Downloads and sort the files by size"))
    kept = plan_of(("shell", "list the PDFs in Downloads", "pdfs"), answer="{pdfs}")
    assert planner.problems(kept, "list the PDFs in my Downloads folder") == []


def test_a_shell_step_hears_the_persons_words(monkeypatch):
    calls = []
    monkeypatch.setattr(shell, "run", lambda goal, **kw: calls.append((goal, kw)) or
                        {"done": True, "answer": "a.pdf, b.pdf", "turns": [], "by": []})
    found = plan_of(("shell", "move the PDFs into Reports", "moved"), answer="{moved}")
    claimed, _, values = planner.carry_out(found, "list my PDFs", None, 5, lambda _: None)
    assert claimed and values == {"moved": "a.pdf, b.pdf"}
    assert calls[0][1]["said"] == "list my PDFs"            # never the step's "move"


def test_a_sandbox_the_person_added_to_is_kept(tmp_path):
    home = sandbox.make("home", root=tmp_path)
    (home / "Downloads" / "notes - Copy (2).txt").write_bytes((home / "Downloads" / "notes.txt").read_bytes())
    assert sandbox.keep_or_make("home", root=tmp_path) == home
    assert (home / "Downloads" / "notes - Copy (2).txt").exists()
    assert (sandbox.keep_or_make("other", root=tmp_path) / "Downloads" / "notes.txt").exists()


def test_moving_many_into_a_folder_that_is_not_there_is_refused(monkeypatch, home):
    # Live, 28 Sept: Move-Item into a missing path renamed the first item to it.
    many = "Get-ChildItem ~/Downloads -File -Filter *beach* | Move-Item -Destination"
    assert shell.into_nothing(f'{many} "{home}\Documents\Beach"', home) == f"{home}\Documents\Beach"
    assert shell.into_nothing(f"{many} '~/Downloads'", home) is None
    assert shell.into_nothing("Move-Item a.txt b.txt", home) is None          # one item: a rename
    stand_in(monkeypatch, [run(f'{many} "{home}\Beach"'), done("Not moved.")])
    shell.run("move the beach photos into a folder called Beach", home=home, log=lambda _: None)
    assert (home / "Downloads" / "beach.jpg").exists() and not (home / "Beach").exists()


def test_deepseek_takes_over_after_the_first_error(monkeypatch, home):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test")
    seen = []
    stand_in(monkeypatch, [run("Get-Item ~/nothere.txt"), run("(Get-ChildItem ~/Desktop).Name"),
                           done("shopping.txt")], seen)
    shell.run("What is on my Desktop?", home=home, log=lambda _: None)
    assert [hard for _, hard in seen] == [False, True, True]


def test_powershell_errors_between_output_are_text():
    raw = ('#< CLIXML\nName\n----\nx\n<Objs Version="1.1.0.1" xmlns="x"><S S="Error">Get-Item : '
           'Cannot find path_x000D__x000A_</S></Objs>')
    assert shell._clean(raw) == "Name\n----\nx\nGet-Item : Cannot find path"


def test_a_reply_with_a_raw_newline_in_a_string_is_read(monkeypatch):
    monkeypatch.setattr(shell, "local", lambda prompt: '{"do": "done", "thought": "t", "answer": "a\nb"}')
    assert shell.reply("x", False)[0]["answer"] == "a\nb"


def test_deepseek_is_asked_again_when_its_json_breaks(monkeypatch, home):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test")
    seen = []
    stand_in(monkeypatch, [run("Get-Item ~/nothere.txt"), ValueError("Expecting ',' delimiter"),
                           done("It is not there.")], seen)
    result = shell.run("Is nothere.txt in my home folder?", home=home, log=lambda _: None)
    assert result["done"] and "not valid JSON" in seen[2][0]


def test_a_change_listed_in_the_same_command_needs_no_look_of_its_own(monkeypatch, home):
    seen = []
    stand_in(monkeypatch, [run("Rename-Item ~/Desktop/shopping.txt groceries.txt; Get-ChildItem ~/Desktop"),
                           done("Renamed.")], seen)
    result = shell.run("Rename shopping.txt on my Desktop to groceries.txt", home=home, log=lambda _: None)
    assert result["done"] and len(seen) == 2


def test_shell_steps_side_by_side_are_one_job():
    found = planner.one_shell(plan_of(("app", "Open Edge at python.org", None),
                                      ("read", "the logo's address", "url"),
                                      ("shell", "curl -o logo.png {url}", None), ("shell", "mkdir Logos", "done")),
                              "Download the Python logo into a Logos folder")
    assert [s["tool"] for s in found["steps"]] == ["app", "read", "shell"]
    assert found["steps"][2]["do"] == "curl -o logo.png {url}; then mkdir Logos"


def test_a_plan_that_drops_what_a_shell_step_found_fails():
    goal = "Look at the names of the PDFs in my Downloads and search Google for the one about tax"
    lost = plan_of(("shell", "list the PDFs in Downloads", None),
                   ("app", "Open Edge at google.com and search for 'tax pdf'", None))
    assert any("keep" in p for p in planner.problems(lost, goal))
    into = plan_of(("app", "Open Edge at github.com", None), ("read", "the install command", "cmd"),
                   ("save", "{cmd}", None))
    into["steps"][2]["file"] = "documents\cua\install.txt"
    assert any("shell" in p for p in planner.problems(into, "save the install command to cua\install.txt"))


# ------------------------------------------------------------------ the person's own folders, the web

def test_the_persons_folders_are_append_only(monkeypatch, tmp_path):
    seen = []
    target = tmp_path / "keep.txt"
    target.write_text("mine")
    stand_in(monkeypatch, [run(f"Remove-Item '{target}'"), run(f"Move-Item '{target}' '{tmp_path}\moved.txt'"),
                           run(f"Set-Content '{target}' 'new'"), done("Nothing changed.")], seen)
    shell.run("delete, move or rewrite keep.txt", home=None, log=lambda _: None,
              ask=lambda r: "Yes, run it")            # even a yes does not let it
    assert target.read_text() == "mine"
    assert "append-only" in seen[1][0]
    assert seen[3][0].count("append-only: it") == 3


def test_an_installer_comes_from_the_makers_site():
    turns = [shell.Turn(do="run", result="exit 0:\nIntel(R) Core(TM) Ultra 7 155H")]
    assert shell._foreign("https://downloadmirror.intel.com/1/driver.exe", "download my cpu drivers", turns) is None
    assert shell._foreign("https://us.download.nvidia.com/x/581.57-notebook.exe", "nvidia drivers", []) is None
    assert shell._foreign("https://drivers.softpedia.com/dl/nvidia.exe", "nvidia drivers", [])
    web = [shell.Turn(do="web", result="softpedia.com has it")]      # a search result names no maker
    assert shell._foreign("https://softpedia.com/a.exe", "my gpu driver", web)
    assert shell._foreign("https://example.com/readme.html", "anything", []) is None


def test_a_download_never_overwrites_and_refuses_a_page(monkeypatch, tmp_path):
    from agent import webtools
    there = tmp_path / "a.exe"
    there.write_bytes(b"old")
    assert not webtools.download("https://x/a.exe", there, log=lambda _: None)[0]
    assert there.read_bytes() == b"old"

    class Page:
        headers = {"Content-Type": "text/html"}
        text, url = '<title>Drivers</title><a href="/files/d.exe">Get it</a>', "https://maker.com/p"
        def raise_for_status(self): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
    monkeypatch.setattr(webtools.requests, "get", lambda *a, **k: Page())
    ok, why = webtools.download("https://maker.com/p", tmp_path / "d.exe", log=lambda _: None)
    assert not ok and "not a file" in why and "https://maker.com/files/d.exe" in why
    assert not (tmp_path / "d.exe").exists() and not (tmp_path / "d.exe.part").exists()


def test_a_download_to_a_named_file_is_a_write():
    assert commands.effective_kinds("curl.exe -L -o C:/nothere/a.exe https://x/a.exe", "C:/") == ["create"]
    assert commands.effective_kinds("curl -O https://x/a.exe", "C:/") == ["overwrite"]


def test_a_bulk_copy_is_listed_on_its_own_first(monkeypatch, home):
    pick = "Get-ChildItem '~/Downloads/*' -File -Include *.pdf"
    seen = []
    stand_in(monkeypatch, [run(f"{pick} | Copy-Item -Destination ~/Documents"), run(pick),
                           run(f"{pick} | Copy-Item -Destination ~/Documents; Get-ChildItem ~/Documents"),
                           done("Copied 4 PDFs.")], seen)
    result = shell.run("copy my PDFs into Documents", home=home, log=lambda _: None)
    assert "first, on its own with nothing changed" in seen[1][0]
    assert len(list((home / "Documents").glob("*.pdf"))) == 4 and result["done"]


def test_a_makers_page_vouches_for_the_file_it_links():
    goal = "Download the latest 64-bit Notepad++ installer"
    exe = "https://github.com/notepad-plus-plus/notepad-plus-plus/releases/download/v8.9/npp.8.9.Installer.x64.exe"
    assert shell.makers("https://notepad-plus-plus.org/downloads/", goal, [])      # "notepad" in its name
    assert shell._foreign(exe, goal, [])                                            # github: not by itself
    page = shell.Turn(do="fetch", url="https://notepad-plus-plus.org/downloads/v8.9/", ok=True,
                      result=f"PAGE: v8.9\nLINKS (files first):\n- x64 installer: {exe}")
    assert shell._foreign(exe, goal, [page]) is None
    aggregator = shell.Turn(do="fetch", url="https://www.softpedia.com/get/npp", ok=True, result=f"- {exe}")
    assert shell._foreign(exe, goal, [aggregator])                              # an aggregator vouches for nothing


def test_the_same_refused_step_three_times_ends_the_run(monkeypatch, home):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test")
    bad = {"do": "fetch", "url": "https://example.com/a", "thought": "t"}
    monkeypatch.setattr(shell.webtools, "page", lambda url: ("A", "text " * 200, []))
    stand_in(monkeypatch, [run("Get-Item ~/nothere"), bad, bad, bad, bad, done("x")])
    result = shell.run("read example.com", home=home, log=lambda _: None)
    assert not result["done"] and result["answer"].startswith("stuck")


def test_a_file_on_the_pages_own_site_is_taken_and_a_made_up_one_is_not():
    exe = "https://get.videolan.org/vlc/3.0.21/win64/vlc-3.0.21-win64.exe"
    assert "no page read" in shell._foreign(exe, "Download the latest VLC installer", [])
    page = shell.Turn(do="fetch", url="https://www.videolan.org/vlc/download-windows.html", ok=True,
                      result=f"- Download VLC: {exe}")
    assert shell._foreign(exe, "Download the latest VLC installer", [page]) is None
    assert "other makers" in shell._foreign("https://www.softpedia.com/dl/nvidia.exe", "nvidia drivers", [])

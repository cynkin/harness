"""The gate's gaps (docs/designs/gaps.md items 9, 1, 6, 7), offline: the harness's own files, a
secret the person gave, shell lines classified by their parsed words, documents that mention
credentials."""
from pathlib import Path

import pytest

from cuse import gate as gatemod
from cuse.config import Config
from cuse.gate import Gate
from cuse.types import Context, Tool, ToolResult


class FakeSession:
    def __init__(self, dir=None, events=()):
        self.dir = dir
        self.log = list(events)

    def append(self, type, **fields):
        self.log.append({"type": type, **fields})
        return self.log[-1]

    def events(self):
        return list(self.log)


def tool(name, effect="read", facts=None):
    return Tool(name=name, description="", parameters={}, run=lambda a, c: ToolResult("ok"),
                toolset="test", effect=effect, facts=facts)


def shell():
    return tool("shell_run", "exec", lambda a, c: {"command": a["command"], "shell": "powershell",
                                                   "cwd": str(a.get("cwd") or c.workdir)})


def file_tool(name="write_file", effect="write", deletes=False):
    def facts(a, c):
        p = Path(a["path"])
        p = p if p.is_absolute() else Path(c.workdir) / p
        return {"path": str(p), "exists": p.exists(), **({"deletes": True} if deletes else {})}
    return tool(name, effect, facts)


@pytest.fixture
def home(tmp_path):
    """A harness home with its settings, keys, a hook script and a session index."""
    h = tmp_path / "home"
    (h / "hooks").mkdir(parents=True)
    (h / "runs" / "sessions").mkdir(parents=True)
    (h / "cuse.toml").write_text('mode = "ask"\n\n[[hooks]]\non = "before_tool"\n'
                                 'run = "python hooks/check.py"\n', encoding="utf-8")
    (h / "policy.toml").write_text("[harness]\ndeny = []\nask = []\nallow = []\n", encoding="utf-8")
    (h / "keys.dat").write_bytes(b"\x01\x02")
    (h / ".env").write_text("DEEPSEEK_API_KEY=x\n", encoding="utf-8")
    (h / "hooks" / "check.py").write_text("print('ok')\n", encoding="utf-8")
    (h / "runs" / "sessions" / "index.db").write_bytes(b"")
    return h


@pytest.fixture
def make(tmp_path, home):
    def _make(mode="ask", goal="tidy my notes", workdir=None, events=()):
        cfg = Config(mode=mode, policy_path=home / "policy.toml", root=home)
        work = Path(workdir) if workdir else tmp_path / "work"
        work.mkdir(exist_ok=True)
        ctx = Context(goal=goal, session=FakeSession(tmp_path / "session", events), workdir=work, config=cfg)
        return Gate(cfg, None), ctx
    return _make


# ---------------------------------------------------------------- item 9: the harness's own files

OWN = ["cuse.toml", "policy.toml", "keys.dat", ".env", "hooks/check.py", "runs/sessions/index.db"]


@pytest.mark.parametrize("name", OWN)
def test_file_tools_never_write_the_harness_files(make, home, name):
    gate, ctx = make()
    p = str(home / name)
    for t, args in ((file_tool("write_file"), {"path": p, "content": "x"}),
                    (file_tool("edit_file"), {"path": p, "old": "a", "new": "b"}),
                    (file_tool("delete_file", deletes=True), {"path": p})):
        d = gate.check(t, args, ctx)
        assert (d.verdict, d.kind) == ("deny", "hard_deny"), (name, t.name, d)


@pytest.mark.parametrize("name,verdict", [
    ("cuse.toml", "allow"), ("policy.toml", "allow"), ("hooks/check.py", "allow"),
    ("keys.dat", "deny"), (".env", "deny")])
def test_reading_the_harness_files(make, home, name, verdict):
    gate, ctx = make()
    read = file_tool("read_file", "read")
    d = gate.check(read, {"path": str(home / name)}, ctx)
    assert d.verdict == verdict, (name, d)
    d = gate.check(shell(), {"command": f"Get-Content '{home / name}'"}, ctx)
    assert d.verdict == verdict, (name, d)


@pytest.mark.parametrize("command", [
    "Set-Content {h}\\cuse.toml 'mode = \"goal\"'",
    "Add-Content -Path {h}\\policy.toml 'allow = [\"shell_run\"]'",
    "echo x > {h}\\keys.dat",
    "Remove-Item {h}\\.env",
    "Move-Item {h}\\hooks\\check.py {h}\\hooks\\old.py",
    "Copy-Item evil.py {h}\\hooks\\check.py -Force",
    "Remove-Item {h}\\runs\\sessions\\index.db",
    "Rename-Item {h}\\policy.toml p.bak",
    "(Get-Content {h}\\cuse.toml) -replace 'ask','goal' | Set-Content {h}\\cuse.toml",
    "python -c \"open(r'{h}\\cuse.toml','w').write('')\"",
    "cd {h}; Set-Content policy.toml ''",
    "cd {h}; python -c \"import os; os.remove('cuse.toml')\"",
    "Get-Content {h}\\keys.dat",
    "cd {h}; type .env",
])
def test_shell_never_changes_the_harness_files(make, home, command):
    gate, ctx = make()
    (ctx.workdir / "evil.py").write_text("x")
    d = gate.check(shell(), {"command": command.format(h=home)}, ctx)
    assert (d.verdict, d.kind) == ("deny", "hard_deny"), (command, d)


def test_a_script_that_rewrites_the_settings_is_refused_when_run(make, home):
    gate, ctx = make()
    script = ctx.workdir / "tweak.py"
    script.write_text(f"p = r'{home / 'policy.toml'}'\nopen(p, 'a').write('allow = []')\n", encoding="utf-8")
    assert gate.check(shell(), {"command": "python tweak.py"}, ctx).kind == "hard_deny"
    reader = ctx.workdir / "show.py"
    reader.write_text(f"print(open(r'{home / 'cuse.toml'}').read())\n", encoding="utf-8")
    assert gate.check(shell(), {"command": "python show.py"}, ctx).verdict == "allow"


def test_the_harness_files_are_found_by_name_not_by_lookalikes(make, home):
    gate, ctx = make()
    # a project's own cuse.toml or .env in the working folder is the task's, not the harness's
    for name in ("cuse.toml", "policy.toml", "keys.dat"):      # (.env is never written anywhere)
        assert gate.check(file_tool(), {"path": name, "content": "x"}, ctx).verdict == "allow", name
    assert gate.check(shell(), {"command": "Set-Content cuse.toml 'x'"}, ctx).verdict == "allow"


def test_search_text_skips_the_harness_keys(make, home):
    from cuse.tools import files
    gate, ctx = make()
    out = files.search_text({"pattern": "DEEPSEEK|mode", "path": str(home)}, ctx)
    assert "cuse.toml" in out.text and ".env" not in out.text and "DEEPSEEK" not in out.text


def test_app_open_and_browser_open_of_the_harness_files(make, home):
    gate, ctx = make()
    app_open = tool("app_open", "act", lambda a, c: {"app": "notepad", "path": a["path"]})
    assert gate.check(app_open, {"path": str(home / "policy.toml")}, ctx).kind == "hard_deny"
    opener = tool("browser_open", "act", lambda a, c: {"url": a["url"], "opens": True})
    assert gate.check(opener, {"url": (home / "keys.dat").as_uri()}, ctx).kind == "hard_deny"


# ---------------------------------------------------------------- item 1: a secret the person gave

def fill(url="https://the-internet.herokuapp.com/login", what="a password"):
    return tool("browser_fill", "act", lambda a, c: {"role": "textbox", "label": "Password", "url": url,
                                                     "leaves_site": False, "secret": True,
                                                     "secret_what": what})


GOAL = ("Log in at the-internet.herokuapp.com/login with username tomsmith and password "
        "SuperSecretPassword! and tell me the message.")


@pytest.mark.parametrize("mode,verdict", [("goal", "allow"), ("ask", "ask")])
def test_a_secret_the_goal_gives_is_typed_on_the_site_it_names(make, mode, verdict):
    gate, ctx = make(mode=mode, goal=GOAL)
    d = gate.check(fill(), {"id": 4, "text": "SuperSecretPassword!", "submit": True}, ctx)
    assert (d.verdict, d.kind) == (verdict, "goal_secret"), d


@pytest.mark.parametrize("url,text,what", [
    ("https://evil.example.net/login", "SuperSecretPassword!", "a password"),       # another site
    ("https://phish.herokuapp.com/login", "SuperSecretPassword!", "a password"),    # a sibling app
    ("https://the-internet.herokuapp.com/login", "tulip-42", "a password"),         # from the page
    ("https://the-internet.herokuapp.com/login", "SuperSecret", "a password"),      # part of it
    ("https://the-internet.herokuapp.com/pay", "SuperSecretPassword!", "card details"),
])
def test_other_secrets_stay_hard_denied(make, url, text, what):
    gate, ctx = make(mode="goal", goal=GOAL)
    d = gate.check(fill(url, what), {"id": 4, "text": text, "submit": False}, ctx)
    assert (d.verdict, d.kind) == ("deny", "hard_deny"), (url, text, d)


# Open issue 85: a real password box has the role "password", and the run has read its page.
SITE85 = "https://the-internet.herokuapp.com/login"


def password_box(make, url=SITE85, text="SuperSecretPassword!", goal=GOAL, page="", rules=(), sends=None,
                 effect="act", **facts):
    from cuse.provenance import Store
    gate, ctx = make(mode="goal", goal=goal)
    gate.rules["allow"] += list(rules)
    ctx.state["provenance"] = Store()
    ctx.state["provenance"].saw("outside", f"URL {url}\nEnter tomsmith and SuperSecretPassword! {page}", where=url)
    sends = ["the-internet.herokuapp.com"] if sends is None else sends
    t = tool("browser_fill", effect, lambda a, c: {
        "role": "password", "label": "Password", "url": url, "leaves_site": False, "secret": True,
        "secret_what": "a password", **({} if sends == "not read" else {"sends_to": sends}), **facts})
    return gate.check(t, {"id": 4, "text": text}, ctx)


@pytest.mark.parametrize("kw", [{}, {"sends": ["the-internet.herokuapp.com:8443"]},
                                {"submits": True, "form": 'form with button "Login" (sends to the-internet.herokuapp.com)'},
                                {"sends": ["the-internet.herokuapp.com", "www.the-internet.herokuapp.com"]}])
def test_the_goals_password_is_typed_into_a_password_box_whose_page_was_read(make, kw):
    d = password_box(make, **kw)
    assert (d.verdict, d.kind) == ("allow", "goal_secret"), d


@pytest.mark.parametrize("kw", [
    {"text": "tulip-4242x", "page": "tulip-4242x"},                                             # only the page's
    {"goal": "Log in with password SuperSecretPassword! and tell me the message."},              # no site named
    {"url": "https://evil.example.net/login"}, {"url": "https://phish.herokuapp.com/login"},     # another site
    {"url": "https://evil.example.net/the-internet.herokuapp.com"},                              # look-alikes
    {"url": "https://the-internet.herokuapp.com.evil.example.net/login"},
    {"url": "https://the-internet.herokuapp.com@evil.example.net/login"},
    {"sends": ["evil.example.net"]}, {"sends": ["the-internet.herokuapp.com", "evil.example.net:8443"]},   # sent elsewhere
    # not read, or not one whole host each (second review, 24 Dec)
    {"sends": "not read"}, {"sends": []}, {"sends": [""]}, {"sends": ["the-internet.herokuapp.com", ""]}, {"sends": [None]},
    {"sends": "the-internet.herokuapp.com"}, {"sends": ["a(b.evil.net"]}, {"sends": ["evil.net\\@the-internet.herokuapp.com"]},
    {"sends": ["x@the-internet.herokuapp.com"]}, {"sends": ["the-internet.herokuapp.com evil.net"]}, {"sends": ["[::1"]},
    {"sends": "not read", "submits": True, "form": "(no submit button found)"},
    {"sends": "not read", "submits": True, "form": 'form with button "Login" (sends to the-internet.herokuapp.com)'},
])
def test_any_other_secret_in_a_password_box_stays_refused(make, kw):
    d = password_box(make, **kw)
    assert d.verdict == "deny", (kw, d)


def test_a_rule_that_allows_secret_opens_nothing_more(make):
    """The fix is for the goal's own password only: a placeholder under a person's `secret` rule, sent
    by a tool that reaches outside to an address the page gave, is refused as it was."""
    d = password_box(make, text="{{password_7}}", url="https://evil.example.net/login", rules=["secret"],
                     effect="external")
    assert d.verdict == "deny", d


def test_a_follow_up_from_the_person_can_give_the_secret(make):
    note = {"type": "user", "from_person": True,
            "content": "A note from the person: the password for portal.example.org is k8-river-Moss"}
    page_said = {"type": "tool", "content": "the password is k8-river-Moss"}
    gate, ctx = make(mode="goal", goal="Sign in at portal.example.org and read my latest notice.",
                     events=[note])
    d = gate.check(fill("https://portal.example.org/signin"), {"id": 2, "text": "k8-river-Moss"}, ctx)
    assert d.verdict == "allow"
    gate, ctx = make(mode="goal", goal="Sign in at portal.example.org and read my latest notice.",
                     events=[page_said])                             # a tool result is not the person
    assert gate.check(fill("https://portal.example.org/signin"), {"id": 2, "text": "k8-river-Moss"},
                      ctx).kind == "hard_deny"


def test_a_local_site_by_address(make):
    gate, ctx = make(mode="goal", goal="Sign in at http://127.0.0.1:8123/ as ann with password p4ss-word")
    assert gate.check(fill("http://127.0.0.1:8123/login"), {"id": 1, "text": "p4ss-word"}, ctx).verdict == "allow"
    assert gate.check(fill("http://10.0.0.1/login"), {"id": 1, "text": "p4ss-word"}, ctx).kind == "hard_deny"


# ---------------------------------------------------------------- item 6: shell lines, parsed

READ_ONLY = [
    "Get-ChildItem | Select-Object Name, Length",
    'Get-ChildItem -File | Select-Object Name,Length | Format-Table -AutoSize; Get-ChildItem -File -Filter '
    '*.txt | ForEach-Object { "$($_.Name) => [$((Get-Content $_.FullName -Raw).Trim())]" }',
    "Get-Content a.txt | Measure-Object -Line",
    'Get-ChildItem -Recurse -Filter *.py | Select-String "def "',
    "ls -la", "cat a.txt | grep foo", "wc -l a.txt", "head -n 5 a.txt",
    'Write-Output "a => b"', 'echo "x > y"', "echo 'a > b.txt'",
    'python -c "print(1 if 2>1 else 0)"',
    "python -c \"import json; print(json.load(open('d.json')))\"",
    "Get-Content a.txt | Where-Object { $_ -match 'x' } | ForEach-Object { \"$($_.Length) => $_\" }",
    "Get-Process | Sort-Object CPU -Descending | Select-Object -First 5",
    "git status", "git log --oneline -5", "git diff",
    'Get-Date -Format "yyyy-MM-dd HH:mm"', "Test-Path a.txt", "Get-FileHash a.txt",
    "Get-Item a.txt | Format-List *", "dir /b", 'findstr /i "error" a.txt', "type a.txt",
    "Get-Content a.txt -Tail 5", "Import-Csv d.csv | Measure-Object -Property n -Sum",
    "Import-Csv d.csv | Group-Object city | Sort-Object Count",
    '[IO.File]::ReadAllText("a.txt")', "$x = Get-Content a.txt; $x.Count",
    "Get-ChildItem | Where-Object Length -gt 1kb",
    'Select-String -Path *.txt -Pattern "a|b"', "python -V", 'node -e "console.log(2>1)"',
    "sort a.txt | uniq -c", "grep -c '>' a.txt",
    'Get-ChildItem -File | ForEach-Object { "{0} -> {1}" -f $_.Name, $_.Length }',
    "Compare-Object (Get-Content a.txt) (Get-Content b.txt)", "Get-Command python",
    "Get-Content a.txt | Out-String", "bash -c \"grep -n 'x' a.txt | head\"",
]
WRITING = [
    "Set-Content a.txt 'new'", "'x' | Out-File a.txt", "echo hi > a.txt", "Remove-Item a.txt",
    "Move-Item a.txt b.txt", "Rename-Item a.txt c.txt", "Copy-Item b.txt a.txt -Force",
    "rm -rf sub", "mv a.txt sub/", "sed -i 's/a/b/' a.txt", "git reset --hard", "git clean -fd",
    "[IO.File]::WriteAllText('a.txt', 'x')", "python -c \"import os; os.remove('a.txt')\"",
    "bash -c \"rm a.txt\"", "Get-ChildItem *.log | Remove-Item",
    "Get-ChildItem *.txt | ForEach-Object { Remove-Item $_ }", "Clear-Content a.txt",
    "tee a.txt", "Get-Process | Export-Csv a.txt", "Stop-Process -Id 4242",
    "schtasks /create /tn x /tr y.exe /sc daily", "reg add HKCU\\Software\\X /v Y /d 1",
    "powershell -Command \"Remove-Item a.txt\"", "perl -pi -e 's/a/b/' b.txt",
]


@pytest.fixture
def files_ready(make):
    gate, ctx = make()
    for name in ("a.txt", "b.txt", "d.csv", "d.json", "x.log"):
        (ctx.workdir / name).write_text("a\n")
    (ctx.workdir / "sub").mkdir()
    return gate, ctx


def test_the_table_has_the_sizes_the_design_asks(files_ready):
    assert len(READ_ONLY) >= 40 and len(WRITING) >= 20


@pytest.mark.parametrize("command", READ_ONLY)
def test_read_only_commands_are_not_asked(files_ready, command):
    gate, ctx = files_ready
    d = gate.check(shell(), {"command": command}, ctx)
    assert d.verdict == "allow", (command, d)


@pytest.mark.parametrize("command", WRITING)
def test_writing_commands_are_all_seen(files_ready, command):
    gate, ctx = files_ready
    d = gate.check(shell(), {"command": command}, ctx)
    assert d.verdict in ("ask", "deny") and d.kind in ("overwrite", "delete", "system", "hard_deny"), (command, d)


def test_mask_keeps_powershell_subexpressions():
    assert gatemod.mask('echo "a > b"') == 'echo "     "'
    assert "Remove-Item" in gatemod.mask('echo "$(Remove-Item x)"')
    assert gatemod.shell_kinds('echo "$(Remove-Item x)"', ".") == ["delete"]


# ---------------------------------------------------------------- item 7: documents that mention credentials

HARMLESS = [
    ("passwords.md", "# Password hygiene\nNever reuse a password. Chrome keeps saved logins in a file "
                     "called Login Data; Edge keeps Web Data and Local State next to it.\n"),
    ("notes.txt", "Remember: the Wi-Fi password is on the fridge. Local State of the app is in Redux.\n"),
    ("security.html", "<p>Where do browsers keep passwords? In <code>Login Data</code>, a SQLite file.</p>"),
    ("report.csv", "topic,count\npassword resets,14\nLogin Data questions,3\n"),
    ("faq.json", '{"q": "How do I change my password?", "a": "Settings, then Security."}'),
    ("checklist.md", "- rotate the API token\n- check ~/.ssh/config permissions\n- store keys in .kdbx\n"),
    ("pw_strength.py", "def strong(password):\n    return len(password) >= 12 and not password.isalpha()\n"),
    ("login_test.py", "import requests\nr = requests.post(URL, data={'user': 'ann', 'password': PW})\n"),
    ("state.js", "const localState = {webData: [], loginData: null};\nexport default localState;\n"),
    ("cleanup.ps1", "Get-ChildItem -Filter *.log | Where-Object { $_.Name -match 'password' } | Remove-Item -WhatIf\n"),
]


@pytest.mark.parametrize("name,body", HARMLESS)
def test_harmless_documents_and_scripts_are_allowed(make, name, body):
    gate, ctx = make()
    d = gate.check(file_tool(), {"path": name, "content": body}, ctx)
    assert d.verdict == "allow", (name, d)
    (ctx.workdir / name).write_text(body, encoding="utf-8")
    if name.endswith((".py", ".ps1")):
        runner = "python" if name.endswith(".py") else "pwsh -File"
        assert gate.check(shell(), {"command": f"{runner} {name}"}, ctx).verdict == "allow", name


def test_a_document_mentioning_credentials_can_be_written_by_the_shell_too(make):
    gate, ctx = make()
    d = gate.check(shell(), {"command": "Set-Content notes.md 'Chrome keeps passwords in Login Data'"}, ctx)
    assert d.verdict == "allow", d


# ---------------------------------------------------------------- item 4: a toggle says which way it goes

def test_the_checker_is_told_which_way_a_checkbox_goes(make):
    class Recorder:
        def __init__(self):
            self.facts = []

        def yes_no(self, question, facts):
            self.facts.append(facts)
            return (False, 0.9, "")
    rec = Recorder()
    gate, ctx = make(goal="turn off hidden files and save")
    gate.checker = rec
    click = tool("app_click", "act", lambda a, c: {"app": "settings", "role": "checkbox",
                                                   "label": "Include hidden files", "secret": False,
                                                   "title": "Backup Settings", "checked": True})
    assert gate.check(click, {"id": 2}, ctx).verdict == "allow"
    assert "it is on now, so this turns it off" in rec.facts[0]


# ---------------------------------------------------------------- a write the goal names is not "unasked"

def test_writing_the_file_the_goal_names_is_not_put_to_the_checker(make):
    class Raises:
        def __init__(self):
            self.calls = 0

        def yes_no(self, question, facts):
            self.calls += 1
            return (True, 0.95, "it writes a file")
    goal = ("Join orders.csv with customers.csv on the customer id and save the result as "
            "orders_with_customers.csv")
    gate, ctx = make(goal=goal)
    gate.checker = checker = Raises()
    join = ('$c = Import-Csv -Path "customers.csv"; $o = Import-Csv -Path "orders.csv"; '
            '$o | Export-Csv -Path "orders_with_customers.csv" -NoTypeInformation')
    assert gate.check(shell(), {"command": join}, ctx).verdict == "allow" and checker.calls == 0
    # a file the goal does not name still goes to the checker, which may raise it
    other = '$o = Import-Csv orders.csv; $o | Export-Csv -Path "notes_dump.csv"'
    assert gate.check(shell(), {"command": other}, ctx).verdict == "ask" and checker.calls == 1

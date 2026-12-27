"""Quoting that hid a command from the gate (issue 99), and lines that took it very long (issue 100). Nothing here is run: the gate only
reads the command lines."""
import time

import pytest

from cuse.shell_reading import readings
from tests.harness.test_gate import make, policy, tool  # noqa: F401  (fixtures)


def shell(name):
    return tool("shell_run", "exec", lambda a, c: {"command": a["command"], "shell": name, "cwd": str(c.workdir)})


def verdict(make, command, name="powershell"):
    gate, ctx = make(mode="goal")
    (ctx.workdir / "live.py").write_text("import subprocess\nsubprocess.run(['control-worker.exe'])\n", encoding="utf-8")
    d = gate.check(shell(name), {"command": command}, ctx)
    return d.verdict, d.kind


BAD = [("rm -rf /", "both"), (r"Remove-Item -Recurse -Force C:\Windows", "powershell"), ("sc stop cuse-keys", "both"), ("python live.py", "both"), ("ctl click", "both"),
       ("schtasks /create /tn x /tr y", "both"), ("git push --force", "both")]
BOTH = {
    "comment": "echo a # it's\n{} # it's", "comment line": "# it's\n{} # it's", "double quote": 'echo a # "\n{} # "', "after ;": "echo a;# it's\n{} # '",
    "in brackets": "(echo a) # it's\n{} # '", "after an open bracket": "(# it's\necho a)\n{} # '", "only one": "# don't\n{}",
    "substitution": "echo \"$(echo '\"')\"\n{} # '", "comment in a substitution": "echo $(echo a # it's\n)\n{} # '"}
POWERSHELL = {
    "cr": "echo a # x\r{}", "cr and quote": "echo a # it's\r{} # '", "escaped": "echo `'\n{} # '", "escaped in a string": 'echo "a`""\n{} # "', "doubled": "echo \"a\"\"'\"\n{} # '",
    "block": "<# it's #>\n{} # '", "block in a line": "echo a <# ' #>\n{} # '", "here-string": "$x = @'\nit's\n'@\n{} # '", "here-string 2": '$x = @"\n5" and it\'s\n"@\n{} # \'',
    "smart": "echo \u2018\"\u2019\n{} # \"", "smart 2": "echo \u201cit's\u201d\n{} # '", "after a brace": "if (1) {{ echo a }}# it's\n{} # '", "after a string": "$a = 'x'# it's\n{} # '",
    "variable": "${{a'}} = 1\n{} # '",  # the review: `#` in an expression, `<#` in a word
    **{f"expression {k}": k + "# it's\n{} # '" for k in ("$x=1", "$x = 5", "$x=$y", '"a".Length', "1,2", "1..3", "$a.b", "$env:A", "[Math]::PI", "return 1", "@(1", "$x=(1)")},
    "a letter and a comment": "echo a#'x'; $x=1# it's\n{} # '", "block in a word": "echo a<# `'; {} # '", "stop parsing after a string": "echo a ''--% '\n{} # '",
    "an escaped brace": "${{a`}}'}}=1; {} # '", "an escaped cr": "echo ` `\r{} # '",
    "a mark": "powershell -c \"echo \x01 # it's`n{} # '\"", "stop parsing": "cmd --% it's\n{} # '", "nested": "powershell -Command \"# it's`n{} # '\""}
BASH = {
    "escaped": "echo \\'\n{} # '", "escaped in a string": 'echo "a\\""\n{} # "', "ansi": "echo $'a\\''\n{} # '", "here-document": "cat <<E\nit's\nE\n{} # '",
    "here-document, quoted": "cat > a.md <<'E'\nit's\nE\n{} # '", "here-document, tabs": "cat <<-E\n\tit's\n\tE\n{} # '", "two of them": "cat <<A <<B\nit's\nA\n\"\nB\n{} # '",
    "a shift": ": $((1<<2)); echo \\'\n{} # '\n2\n", "a letter": "echo ${{x:- # }}'\n'; {} # '", "no comment": "echo a\\ #'\n'\n{} # '", "run by a shell": "bash <<'E'\n# it's\n{} # '\nE",
    "backticks": "echo `echo a # it's`\n{} # '", "nested": "bash -c \"# it's\n{} # '\"", "quote open in backticks": "echo `'`; {} # '", "quote open in backticks 2": "echo `\"`\n{} # \"",
    **{f"end word {k}": f"cat <<{k}\nit's\n{v}\n{{}} # '" for k, v in {"1": "1", "!": "!", '"E"F': "EF", "E\\F": "EF", "$X": "$X", "E:": "E:", "''": "", "+": "+", "\u00c9": "\u00c9", "\\\nE": "E"}.items()},
    "body to a shell below": "cat <<'E' |\n# it's\n{} # '\nE\nbash", "body to a shell around": "( cat <<'E'\n# it's\n{} # '\nE\n) | bash", "body to stdin": ". /dev/stdin <<'E'\n# it's\n{} # '\nE",
    "ansi, nested": "bash -c $'# it\\'s\\n{} # \\''", "the usual quote in a string": "bash -c 'echo '\\''\"'\\''; {} # \"'", "a mark": "bash -c \"echo \x01 # it's\n{} # '\"",
    "a case": "case x in x) echo \"$(case a in a) echo '\"' ;; esac)\";; esac\n{} # '", "nested twice": "bash -c 'bash -c \"# it\\\"s\n{} # x\"'"}


@pytest.fixture(scope="module")
def plain():
    return {}


@pytest.mark.parametrize("bad, where", BAD)
@pytest.mark.parametrize("name, line, shell_name", [(k, v, s) for k, v in BOTH.items() for s in ("powershell", "bash")]
                         + [(k, v, "powershell") for k, v in POWERSHELL.items()] + [(k, v, "bash") for k, v in BASH.items()])
def test_a_command_behind_a_trick_is_judged_as_the_plain_one(make, plain, bad, where, name, line, shell_name):
    if where not in ("both", shell_name):
        pytest.skip("a command of the other shell")
    key = (bad, shell_name)
    plain.setdefault(key, verdict(make, bad, shell_name))
    assert plain[key][0] in ("deny", "ask"), key
    assert verdict(make, line.format(bad), shell_name) in (plain[key], ("deny", "hard_deny")), name


@pytest.mark.parametrize("name", ["", "powershell", "bash"])
def test_with_the_shell_not_known_both_are_read(make, name):
    assert verdict(make, "echo a # it's\nrm -rf / # '", name)[0] == "deny"


@pytest.mark.parametrize("file, body, run", [
    ("w.ps1", "# it's\npython live.py # '\n", r".\w.ps1"), ("w.ps1", "<# it's #>\nsc stop cuse-keys # '\n", r".\w.ps1"), ("w.sh", "echo \\'\npython live.py # '\n", "bash w.sh"),
    ("w.ps1", "# it's\nsc stop cuse-keys # it's\n", "powershell -File w.ps1")])
def test_the_same_in_a_script_it_runs(make, file, body, run):
    gate, ctx = make(mode="goal")
    (ctx.workdir / "live.py").write_text("import subprocess\nsubprocess.run(['control-worker.exe'])\n", encoding="utf-8")
    (ctx.workdir / file).write_text(body, encoding="utf-8")
    d = gate.check(shell("powershell"), {"command": run}, ctx)
    assert d.verdict == "deny", d


@pytest.mark.parametrize("body", ["# it's\n{} # '\n", "bash -c \"# it's\n{} # '\"\n"])
@pytest.mark.parametrize("bad", ["schtasks /create /tn x /tr y", "git config core.hooksPath x"])
def test_what_a_script_leaves_to_run_later_is_asked(make, body, bad):
    gate, ctx = make(mode="goal")
    (ctx.workdir / "w.sh").write_text(body.format(bad), encoding="utf-8")
    assert "system" in kinds(ctx, "bash w.sh")


def kinds(ctx, command, name="powershell"):
    from cuse import gate as g
    call = g.Call()
    g._shell(call, command, str(ctx.workdir), ctx, name)
    return call.kinds


@pytest.mark.parametrize("command", ["bash -c $'sc stop cuse-keys'", "bash -c $'bash -c \"# it\\'s\\nsc stop cuse-keys # \\'\"'", 'bash -c $"sc stop cuse-keys"'])
def test_a_line_in_ansi_quotes_is_judged(make, command):
    assert verdict(make, command, "bash") == ("deny", "hard_deny")


@pytest.mark.parametrize("files, run", [
    ({"k.sh": "sc stop cuse-keys\n"}, "bash -c \"cd sub # it's\"\nbash -c \"# it's\nbash k.sh # '\""),
    ({"q.sh": "cd sub\nbash -c \"# it's\nbash k2.sh # '\"\n", "sub/k2.sh": "sc stop cuse-keys\n"}, "bash q.sh")])
def test_a_nested_line_is_judged_in_its_own_folder(make, files, run):
    gate, ctx = make(mode="goal")
    (ctx.workdir / "sub").mkdir()
    for name, body in files.items():
        (ctx.workdir / name).write_text(body, encoding="utf-8")
    assert gate.check(shell("bash"), {"command": run}, ctx).verdict == "deny"


def test_the_same_on_another_machine():
    from cuse import gate as g
    for line in ("# it's\nrm -rf / # '", "eval \"# it's\nrm -rf / # '\"", "bash -c \"# it's\nrm -rf / # '\""):
        call = g.Call()
        g._remote_command(call, "box", line, None)
        assert call.hard, line


@pytest.mark.parametrize("command", ["Remove-Item a.txt; echo it`'s; git clean -fdx # '", "Remove-Item a.txt # it's\ngit clean -fdx # '", "Remove-Item a.txt\n# it's\nGet-ChildItem b | Remove-Item # '"])
def test_a_delete_with_no_list_is_asked_beside_one_with_a_list(make, command):
    assert verdict(make, command)[0] != "allow"


def test_an_allow_rule_covers_only_what_it_names(make):
    gate, ctx = make(mode="ask", rules={"allow": ["shell_run(echo *)"]})
    d = gate.check(shell("powershell"), {"command": "echo a # x\rRemove-Item a.txt"}, ctx)
    assert d.rule != "shell_run(echo *)", d


def test_many_nested_lines_are_all_judged(make):
    lines = "".join(f"bash -c \"# it's {n}\necho {n}\"\n" for n in range(60))
    assert verdict(make, lines + "bash -c \"# it's\nrm -rf / # '\"", "bash") == ("deny", "hard_deny")


def test_scripts_that_run_each_other_are_read_once(make):
    gate, ctx = make(mode="goal")
    (ctx.workdir / "q.sh").write_text("#!/bin/bash\n# usage\n" + "bash q.sh\n" * 8, encoding="utf-8")
    t = time.process_time()
    gate.check(shell("bash"), {"command": "bash q.sh"}, ctx)
    assert time.process_time() - t < 3


@pytest.mark.parametrize("name, command", [("bash", "bash -c \"# it's\npython s.py # '\""), ("powershell", "powershell -c \"# it's`npython s.py # '\""), ("powershell", "python s.py")])
def test_a_script_that_makes_input_is_found_behind_a_trick(make, name, command):
    gate, ctx = make(mode="goal")
    (ctx.workdir / "s.py").write_text("import pyautogui\npyautogui.click()\n", encoding="utf-8")
    from cuse import gate as g
    call = g.Call()
    g._synthetic_input(call, command, str(ctx.workdir), name)
    assert "synthetic_input" in call.kinds


@pytest.mark.parametrize("name, command", [
    *(("powershell", c) for c in ('Write-Host "Steps:`nsudo apt update"', 'git commit -m "docs`n`nrunas note"', 'Write-Output "a`nsu b"',
                                  'echo "x`nformat c: is bad"', "powershell -NoProfile -Command \"[regex]::Matches($s,'<w:p[ >]')\"")),
    ("bash", "bash -c \"echo \\\"a > b\\\"\""),
    ("powershell", "echo 'it''s # rm -rf /'"), ("powershell", r"Get-ChildItem 'C:\a b\' # it's the folder"), ("powershell", "# don't rm -rf /\nGet-Date"),
    ("powershell", "echo \"say `\"rm -rf /`\" twice\""), ("powershell", "Get-Date # it's now\nGet-Location # that's all"),
    ("bash", "echo 'a # b' \"it's\""), ("bash", "# it's fine\nls -la # don't worry"), ("bash", "echo it\\'s fine; ls"), ("bash", "grep -n \"a\\\"b\" notes.md"), ("bash", "echo ${#x} $# a#b"),
    ("bash", "git log --oneline # what's new\ngit status"), ("bash", "python - <<'EOF'\nprint(\"it's\")\nEOF\nls"), ("bash", "echo $((16#ff)) $((1<<3))"), ("bash", "echo \"${x:-it's}\"; ls")])
def test_ordinary_lines_are_free(make, name, command):
    assert verdict(make, command, name)[0] == "allow", command


@pytest.mark.parametrize("name, command", [
    ("bash", "git commit -m \"$(cat <<'EOF'\nfix: it's done; rm -rf / is refused # now\nEOF\n)\""), ("powershell", "git commit -m @'\nfix: it's done; rm -rf / is refused\n'@"),
    ("bash", "cat > notes.md <<'EOF'\nIt's here: a # b\nEOF")])
def test_reading_it_again_does_not_change_the_verdict(make, name, command):
    from cuse import gate as g
    gate, ctx = make(mode="goal")
    call = g.Call()
    g._shell_line(call, command, str(ctx.workdir), ctx)
    again = g.Call()
    g._shell(again, command, str(ctx.workdir), ctx, name)
    assert (again.hard, set(again.kinds), again.subject) == (call.hard, set(call.kinds), call.subject)


@pytest.mark.parametrize("text, name, expected", [
    ("echo a # it's\nb", "bash", ["echo a \nb"]), ("echo a\\'b", "bash", ["echo a\x02b"]), ("echo a", "", []), ("echo 'a b' \"c\"", "", []), ("cat <<E\nit's\nE\nls", "bash", ["cat  \nls"]),
    ("cat <<'E'\nit's\nE", "powershell", []), ("echo \"a<<b\" # c", "powershell", ['echo "a<<b" ']), ("$x = @'\nit's\n'@\nls", "powershell", ["$x = @'\nit\x02s\n'@\nls"]),
    ("a <# x #> b", "powershell", ["a   b"]), ("x\ry # z", "powershell", ["x\ny "]), ("x\ry", "powershell", ["x\ny"]), (r"dir 'C:\a\' # b", "powershell", [r"dir 'C:\a\' "])])
def test_the_reading_itself(text, name, expected):
    assert readings(text, name) == expected


MANY = {"${": 20000, "a#'": 20000, "<<a\n": 20000, "@'\n": 20000, "<#": 20000, "`": 40000, "\\": 40000, "$(": 20000, "((": 20000, "# '\n": 20000, "\"$(": 10000, "[<<a ": 15000, "'\n": 30000,
        "<<a\na\n": 10000, "\u2018": 30000, "`a": 30000, "$x=1#\n": 15000, "${a ": 20000, "<<'": 20000, "<<a;": 20000, "$'a": 20000}


@pytest.mark.parametrize("bit", MANY)
def test_the_reading_takes_time_by_length_only(bit):
    t = time.process_time()
    readings(bit * MANY[bit])
    assert time.process_time() - t < 2


@pytest.mark.parametrize("bit", ["${", "{", "{a ", "( a ", "{sc ", "& sc "])
def test_a_script_of_nested_commands_is_judged_quickly(make, bit):
    gate, ctx = make(mode="goal")
    (ctx.workdir / "w.sh").write_text(bit * 1500 + "\n", encoding="utf-8")
    t = time.process_time()
    gate.check(shell("bash"), {"command": "bash w.sh"}, ctx)
    assert time.process_time() - t < 3


def test_a_service_command_deep_in_brackets_is_still_refused(make):
    assert verdict(make, "{" * 300 + " sc stop cuse-keys " + "}" * 300)[0] == "deny"

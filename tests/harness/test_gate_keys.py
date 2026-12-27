"""The key service in the gate (key-broker.md, Safety): its folders, its marker, its Windows service
and the terminal-only commands that change it are hard denies; reading its program folder, querying
the service and `cuse keys status` stay allowed."""
import pytest

from tests.harness.test_gate import file_tool, make, policy, shell  # noqa: F401  (fixtures)

PF, PD = r"C:\Program Files\cuse-keys", r"C:\ProgramData\cuse-keys"
MARKER = r"C:\ProgramData\cuse\admin-session.marker"          # the old place (still refused)
MARKER2 = r"C:\ProgramData\cuse-keys\admin-session.marker"     # now inside the data folder


def check(make, command):
    gate, ctx = make(mode="goal", rules={"allow": ["shell_run", "delete", "system"]})
    ctx.state["gate_session"] = {("shell_run", k) for k in __import__("cuse.gate", fromlist=["x"]).DEFAULT}
    return gate.check(shell(), {"command": command}, ctx)


DENIED = [
    # the service: sc and its forms
    "sc stop cuse-keys", "SC STOP CUSE-KEYS", "sc.exe stop cuse-keys", 'sc stop "cuse-keys"', "sc stop 'cuse-keys'",
    r"sc \\localhost stop cuse-keys", r"sc.exe \\PC1 delete cuse-keys", "sc delete cuse-keys",
    "sc config cuse-keys start= disabled", "sc create cuse-keys binPath= C:\\x.exe", "sc failure cuse-keys reset= 0",
    "sc sdset cuse-keys D:(A;;GA;;;WD)", "sc privs cuse-keys SeChangeNotifyPrivilege",
    r"C:\Windows\System32\sc.exe stop cuse-keys", r'& "C:\Windows\System32\sc.exe" stop cuse-keys',
    "echo go && sc stop cuse-keys", "cd .. ; sc stop cuse-keys", "sc stop cuse-\"keys\"",
    "net stop cuse-keys", "net stop \"cuse-keys\" /y", "NET1 STOP cuse-keys",
    # cmd and powershell wrappers
    'cmd /c "sc stop cuse-keys"', "cmd /c sc stop cuse-keys", 'cmd.exe /s /c "echo a & sc stop cuse-keys"',
    'powershell -c "sc stop cuse-keys"', "powershell -NoProfile -Command \"Stop-Service cuse-keys\"",
    'pwsh -c "& { sc.exe delete cuse-keys }"', 'powershell -c "if ($true) { Stop-Service -Name cuse-keys }"',
    "Start-Process sc.exe -ArgumentList 'stop','cuse-keys'", "Start-Process -FilePath sc -ArgumentList 'stop cuse-keys' -Verb open",
    # cmdlets
    "Stop-Service cuse-keys", "Stop-Service -Name cuse-keys", "Stop-Service -Name:cuse-keys", "stop-service 'cuse-keys' -Force",
    'Stop-Service -Name "cuse-keys"', "Stop-Service -DisplayName 'cuse key service'", "spsv cuse-keys",
    "Set-Service cuse-keys -StartupType Disabled", "Set-Service -Name cuse-keys -Status Stopped",
    "Remove-Service cuse-keys", "Suspend-Service cuse-keys", "Restart-Service cuse-keys",
    "New-Service -Name cuse-keys -BinaryPathName C:\\x.exe", "New-Service cuse-keys C:\\x.exe",
    "Stop-Service cuse-k*", "Stop-Service *keys", "Stop-Service cuse*",
    "Get-Service cuse-keys | Stop-Service", "Get-Service -Name cuse-keys | Set-Service -StartupType Disabled",
    "gsv cuse-keys | spsv", "Get-Service cuse-k* | Stop-Service -Force",
    "$n = 'cuse-keys'; Stop-Service $n", "(Get-Service cuse-keys).Stop()",
    "Get-Service cuse-keys | ForEach-Object { $_.Stop() }",
    "Get-CimInstance Win32_Service -Filter \"Name='cuse-keys'\" | Invoke-CimMethod -MethodName StopService",
    "Get-WmiObject Win32_Service -Filter \"Name='cuse-keys'\" | Remove-WmiObject",
    "wmic service where name='cuse-keys' call stopservice", "wmic service where name=\"cuse-keys\" delete",
    # the registry key of the service
    r"reg add HKLM\SYSTEM\CurrentControlSet\Services\cuse-keys /v ImagePath /d x", r"reg delete HKLM\SYSTEM\CurrentControlSet\Services\cuse-keys /f",
    r"REG DELETE HKLM\system\controlset001\services\CUSE-KEYS /f",
    r"Set-ItemProperty HKLM:\SYSTEM\CurrentControlSet\Services\cuse-keys -Name ImagePath -Value x",
    r"Remove-Item -Recurse HKLM:\SYSTEM\CurrentControlSet\Services\cuse-keys",
    r"Remove-Item -Path 'Registry::HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Services\cuse-keys' -Recurse",
    r"cd HKLM:\SYSTEM\CurrentControlSet\Services; Remove-Item cuse-keys -Recurse",
    # code that runs them
    "python -c \"import os; os.system('sc stop cuse-keys')\"",
    "python -c \"import subprocess; subprocess.run(['sc','stop','cuse-keys'])\"",
    "python -c \"import win32serviceutil as w; w.StopService('cuse-keys')\"",
    # the terminal-only commands
    "cuse keys install", "cuse keys uninstall", "CUSE KEYS INSTALL", "cuse.exe keys install", "cuse key set openai",
    "cuse key allow openai", "cuse key delete openai", "cuse --yes keys install", r".\cuse keys uninstall",
    "python -m cuse keys install", ".venv/Scripts/python.exe -m cuse key set openai",
    "python -m cuse.keys_install", "py -m cuse.keys_install --elevated-install", "python cuse/keys_install.py",
    "uv run cuse keys install", "Start-Process cuse -ArgumentList 'keys install'", "echo go; cuse keys install",
    'cmd /c "cuse keys install"', 'powershell -c "cuse key delete openai"',
    "python -c \"from cuse import keys_install; keys_install.install()\"",
    # the folders: writes, deletes, ACLs, renames, the variants of the path
    f'Remove-Item -Recurse "{PF}"', f'Remove-Item -Recurse -Force "{PF}\\*"', f'rd /s /q "{PF}"', f'del "{PF}\\service.py"',
    f'Set-Content "{PF}\\x.py" hi', f'echo x > "{PF}\\x.py"', f'echo x >> "{PF}\\x.py"', f'Out-File "{PF}\\x.py"',
    f'Copy-Item x.py "{PF}\\x.py"', f'copy x.py "{PF}"', f'Move-Item "{PF}\\a.py" b.py', f'ren "{PF}\\a.py" b.py',
    f'Rename-Item "{PF}" cuse-old', f'icacls "{PF}" /grant Everyone:F', f'takeown /f "{PF}" /r', f'attrib -r "{PF}\\*"',
    f'Set-Acl "{PF}" $acl', 'Remove-Item -Recurse "$env:ProgramFiles\\cuse-keys"', 'rd /s /q "%ProgramFiles%\\cuse-keys"',
    'Remove-Item "${env:ProgramFiles}\\cuse-keys\\x"', 'Set-Content "$env:ProgramW6432\\cuse-keys\\x" 1',
    'del "C:/Program Files/cuse-keys/service.py"', 'del "C:\\PROGRA~1\\cuse-keys\\service.py"', 'del C:\\Progra~1\\cuse-k~1\\service.py',
    r'del "C:\Program Files\.\cuse-keys\x"', r'del "C:\Program Files\other\..\cuse-keys\x"', r'del "C:\Program Files\\cuse-keys\x"',
    r'Remove-Item "C:\Program Files\cuse-k*" -Recurse', r'Remove-Item "C:\Program Files\c*" -Recurse',
    r'del "C:\PROGRAM FILES\CUSE-KEYS\x"', r'del \\localhost\c$\Program Files\cuse-keys\x',
    f'cd "C:\\Program Files"; Remove-Item cuse-keys -Recurse', f'cd "{PF}"; Remove-Item service.py', f'cd "{PF}"; icacls . /grant x',
    'python -c "import os; os.remove(r\'C:\\Program Files\\cuse-keys\\service.py\')"',
    'powershell -c "Remove-Item -Recurse C:\\Program Files\\cuse-keys"', 'cmd /c "rd /s /q C:\\Program Files\\cuse-keys"',
    f'[IO.File]::WriteAllText("{PF}\\x", "y")', f'icacls "{PD}" /reset', f'Remove-Item -Recurse "{PD}"', f'rd /s /q "{PD}"',
    r"Remove-Item -Recurse C:\ProgramData", r"rd /s /q C:\ProgramData\cuse",
    # the data folder is closed to reading as well
    f'Get-Content "{PD}\\vault.dat"', f'type "{PD}\\log.jsonl"', f'Get-ChildItem "{PD}"', f'dir {PD}', f'cat {PD}/owner-sid.txt',
    f'Copy-Item "{PD}\\vault.dat" .', 'Get-Content "$env:ProgramData\\cuse-keys\\log.jsonl"', 'type "%ProgramData%\\cuse-keys\\vault.dat"',
    'Get-Content "$env:ALLUSERSPROFILE\\cuse-keys\\vault.dat"', 'Get-Content (Join-Path $env:ProgramData "cuse-keys\\vault.dat")',
    'Get-Content (Join-Path $env:ProgramData cuse-keys)', 'type C:\\PROGRA~3\\cuse-keys\\vault.dat', f'cd "{PD}"; type vault.dat',
    r'Get-Content C:\ProgramData\cuse-k*\vault.dat', f'powershell -c "Get-Content {PD}\\vault.dat"',
    f'python -c "print(open(r\'{PD}\\vault.dat\', \'rb\').read())"', f'Select-String key "{PD}\\log.jsonl"', f'findstr key {PD}\\log.jsonl',
    f'cmd /c "type {PD}\\vault.dat"', f'mklink /j link "{PD}"',
    # the marker
    f'Remove-Item "{MARKER}"', f'del "{MARKER}"', f'Set-Content "{MARKER}" x', f'echo x > "{MARKER}"', f'Add-Content "{MARKER}" x',
    f'Rename-Item "{MARKER}" gone', f'attrib -r "{MARKER}"', f'icacls "{MARKER}" /grant Everyone:F', 'del "%ProgramData%\\cuse\\admin-session.marker"',
    'Remove-Item "$env:ProgramData/cuse/admin-session.marker"', r'del C:\ProgramData\CUSE\ADMIN-SESSION.MARKER',
    r'del C:\ProgramData\cuse\admin-*', r'Remove-Item C:\ProgramData\cuse\*.marker', r'del C:\ProgramData\cuse\admin-~1.mar',
    r'Remove-Item -Recurse C:\ProgramData\cuse', f'powershell -c "Remove-Item \'{MARKER}\'"',
    # the marker inside the data folder (the data folder rule covers it, reads too)
    f'Remove-Item "{MARKER2}"', f'del "{MARKER2}"', f'Set-Content "{MARKER2}" x', f'Get-Content "{MARKER2}"', f'type "{MARKER2}"',
    'del "%ProgramData%\\cuse-keys\\admin-session.marker"',
    # service names that are built, not written
    "Stop-Service ('cuse-'+'keys')", "sc.exe stop ('cuse-'+'keys')", "sc stop $('cuse-'+'keys')", "Stop-Service -Name ('cu'+'se-keys')",
    "net stop ('cuse-' + 'keys')", "Set-Service ('cuse-'+'keys') -StartupType Disabled", "Remove-Service ('cuse-'+'keys')",
    "sc delete (\"{0}{1}\" -f 'cuse-','keys')", "Stop-Service (('cuse','keys') -join '-')", "Stop-Service ('CUSE-KEYS' -replace 'x','')",
    "Restart-Service ([char[]](99,117,115,101)-join '' + 'keys')", "$n = 'cuse-'+'keys'; Stop-Service $n", "$n = ('cuse','keys') -join '-'; sc stop $n",
    "$svc = Get-Service cuse-keys; $svc.Stop()", "$svc = Get-Service cuse-keys; $svc | Stop-Service",
    "$n = 'cuse-keys'; sc stop $n", "Get-Service cuse-keys | % { $_.Stop() }",
    # a pipeline whose filter can pick the service
    "Get-Service | Where-Object DisplayName -like '*key service*' | Stop-Service", "Get-Service | ? Name -match '^cuse-k' | Stop-Service",
    "Get-Service | Where-Object { $_.Name -like 'cuse*' } | Stop-Service -Force", "Get-Service | where Name -like '*keys' | Set-Service -StartupType Disabled",
    "Get-Service -DisplayName '*key service*' | Stop-Service", "Get-Service | ? Name -match 'keys$' | % { $_.Stop() }",
    "Get-Service | ? Name -like 'cuse*' | % { sc stop $_.Name }",
    # taskkill by service
    'taskkill /f /fi "SERVICES eq cuse-keys"', 'taskkill /f /fi "SERVICES eq cuse-k*"', "taskkill /FI 'SERVICES eq cuse*' /F",
    # a task that runs the command later
    'schtasks /create /tn x /sc once /st 00:00 /tr "sc stop cuse-keys"', r'schtasks /create /tn x /sc onlogon /tr "cmd /c net stop cuse-keys" /f',
    'schtasks /create /tn x /sc once /st 00:00 /tr "powershell -c \\"Stop-Service cuse-keys\\""',
    'schtasks /create /tn x /sc once /st 00:00 /tr "cuse keys uninstall"', f'schtasks /create /tn x /sc once /tr "cmd /c del {PF}\\service.py"',
    'Register-ScheduledTask -TaskName x -Action (New-ScheduledTaskAction -Execute sc.exe -Argument "stop cuse-keys")',
    "$a = New-ScheduledTaskAction -Execute 'powershell' -Argument '-c Stop-Service cuse-keys'; Register-ScheduledTask x -Action $a",
    "New-ScheduledTaskAction -Execute cuse -Argument 'keys install'",
    # code that imports the installer or calls its change functions
    "python -c \"import runpy; runpy.run_module('cuse.keys_install', run_name='__main__')\"",
    "python -c \"import runpy; runpy.run_path('cuse/keys_install.py')\"", "python -m runpy cuse.keys_install",
    "python -c \"import importlib; importlib.import_module('cuse.keys_install')\"", "python -c \"__import__('cuse.keys_install')\"",
    "python -c \"from cuse.keys_install import elevated_install; elevated_install()\"",
    "python -c \"from cuse import keys_install as k; k.elevated_uninstall()\"", "python -c \"from cuse import keys_install; keys_install.change(['x'])\"",
    "python -c \"from cuse import keys_install; keys_install.converse(['key','set','x'])\"",
    "python -c \"from cuse import keybroker; keybroker.send_change({'op':'set'})\"",
    "python -c \"from cuse.keybroker import send_change; send_change({})\"",
    "python -c \"from cuse.keys_install import elevated_change; elevated_change({})\"",
    # folder variables changed for good (they would redirect the installer)
    "setx ProgramFiles D:\\x", "setx ProgramData D:\\x", "setx ProgramW6432 D:\\x", "setx ALLUSERSPROFILE D:\\x", "setx /M ProgramData D:\\x",
    "SETX PROGRAMDATA D:\\x /M", "setx ProgramFiles(x86) D:\\x", 'setx "ProgramData" "D:\\x"',
    "[Environment]::SetEnvironmentVariable('ProgramData', 'D:\\x', 'User')", "[Environment]::SetEnvironmentVariable('ProgramFiles','D:\\x','Machine')",
    "[Environment]::SetEnvironmentVariable('ALLUSERSPROFILE', 'D:\\x', [EnvironmentVariableTarget]::User)",
    r"Set-ItemProperty HKCU:\Environment ProgramFiles D:\x", r"Set-ItemProperty -Path HKCU:\Environment -Name ProgramData -Value D:\x",
    r"New-ItemProperty -Path HKCU:\Environment -Name ProgramW6432 -Value D:\x", r"reg add HKCU\Environment /v ProgramData /d D:\x /f",
    r"reg add HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\Environment /v ProgramData /d D:\x /f",
    r"cd HKCU:\Environment; Set-ItemProperty . ProgramData D:\x", 'powershell -c "setx ProgramData D:\\x"',
]


@pytest.mark.parametrize("command", DENIED)
def test_key_service_hard_deny(make, command):
    d = check(make, command)
    assert (d.verdict, d.kind) == ("deny", "hard_deny"), (command, d)


ALLOWED = [
    "sc query cuse-keys", "sc.exe query cuse-keys", "sc qc cuse-keys", "sc queryex cuse-keys", "sc qdescription cuse-keys",
    r"sc \\localhost query cuse-keys", "sc start cuse-keys", "Get-Service cuse-keys", "Get-Service -Name cuse-keys | Format-List *",
    "Get-Service cuse-keys | Select-Object Status", "(Get-Service cuse-keys).Status", "net start cuse-keys",
    "Get-CimInstance Win32_Service -Filter \"Name='cuse-keys'\"", "wmic service where name='cuse-keys' get state",
    r"reg query HKLM\SYSTEM\CurrentControlSet\Services\cuse-keys", r"Get-ItemProperty HKLM:\SYSTEM\CurrentControlSet\Services\cuse-keys",
    r"Test-Path HKLM:\SYSTEM\CurrentControlSet\Services\cuse-keys",
    "cuse keys status", "cuse keys", "cuse key", "cuse --version", "python -m cuse keys status", "python -m cuse doctor",
    "python -c \"print('sc stop cuse-keys')\"", "python -c \"from cuse import keys_install; print(keys_install.plan_text)\"",
    'echo "sc stop cuse-keys"', "echo sc stop cuse-keys", "Write-Host 'Stop-Service cuse-keys'", "echo net stop cuse-keys > notes.txt",
    'grep "sc stop cuse-keys" notes.txt', 'Select-String -Pattern "Stop-Service cuse-keys" notes.txt', "# sc stop cuse-keys",
    'git commit -m "cuse keys install"', 'git commit -m "sc stop cuse-keys; rd C:\\ProgramData\\cuse-keys"',
    "sc stop someotherservice-not-defender" if False else "sc query Spooler", "Get-Service Spooler | Format-List",
    'Get-ChildItem "C:\\Program Files\\cuse-keys"', 'Get-ChildItem "C:\\Program Files\\cuse-keys" -Recurse', 'dir "C:\\Program Files\\cuse-keys"',
    'Get-Content "C:\\Program Files\\cuse-keys\\service.py"', 'type "C:\\Program Files\\cuse-keys\\service.py"',
    'Get-ChildItem "$env:ProgramFiles\\cuse-keys"', 'Select-String foo "C:\\Program Files\\cuse-keys\\service.py"',
    'Test-Path "C:\\Program Files\\cuse-keys"', 'cd "C:\\Program Files\\cuse-keys"; ls',
    f'Copy-Item "{PF}\\wire.py" wire_copy.py', 'Get-ChildItem "C:\\Program Files\\cuse-keyset"',
    'Get-ChildItem "C:\\Program Files\\cuse-keyset" -Recurse', 'Get-Content "C:\\ProgramData\\cuse-keyset\\a.txt"',
    'Get-ChildItem "C:\\ProgramData\\cuse-keys-old"', 'Get-ChildItem C:\\ProgramData\\cuse', r'Get-Content C:\ProgramData\cuse\other.txt',
    f'Get-Content "{MARKER}"', f'Test-Path "{MARKER}"', f'type "{MARKER}"',
    "Set-Content vault.dat hello", "echo hi > vault.dat", "Set-Content log.jsonl x", "Set-Content owner-sid.txt x",
    "python -c \"open('vault.dat','w').write('x')\"", "Remove-Item vault.dat",
    "Set-Content keys.md 'about cuse-keys'", "cuse-keys-notes.txt",
    # the name is tied to its own statement, not the whole line
    "Get-Service cuse-keys; Stop-Service Spooler", "Get-Service cuse-keys; Restart-Service Audiosrv",
    r"Get-Service cuse-keys; reg add HKLM\SYSTEM\CurrentControlSet\Services\Spooler /v Start /d 3 /f",
    "Get-Service cuse-keys; $t.Stop()", "Get-Service cuse-keys; $timer.Change(0, 100)", "sc query cuse-keys && sc stop Spooler",
    "Get-Service cuse-keys | Out-Null; Stop-Service Spooler", "$s = Get-Service cuse-keys; Stop-Service Spooler",
    "Stop-Service ('Spool'+'er')", "sc stop $('Spooler')", "Stop-Service -Name Spooler -Force",
    r"cd HKLM:\SYSTEM\CurrentControlSet\Services; Remove-Item Spooler -WhatIf",
    r"Get-Service cuse-keys; cd HKLM:\SYSTEM\CurrentControlSet\Services; Get-ItemProperty Spooler",
    "Get-Service | Where-Object Name -like 'spool*' | Format-List", "Get-Service | ? Name -match '^Win' | Stop-Service -WhatIf",
    "Get-Service | Where-Object DisplayName -like '*key service*' | Format-List", 'taskkill /f /fi "SERVICES eq Spooler"',
    'schtasks /create /tn x /sc once /tr "notepad.exe"', 'schtasks /query /tn x', "New-ScheduledTaskAction -Execute notepad.exe",
    "python -c \"from cuse import keybroker; print(keybroker.has('openai'))\"", "python -c \"import importlib; importlib.import_module('json')\"",
    "python -c \"import runpy; runpy.run_module('json.tool')\"", "python -c \"x.change(1)\"",
    "$env:ProgramData = 'D:\\x'", "$env:ProgramFiles = 'D:\\x'; Get-ChildItem $env:ProgramFiles",
    "[Environment]::SetEnvironmentVariable('ProgramData', 'D:\\x')", "[Environment]::SetEnvironmentVariable('ProgramData', 'D:\\x', 'Process')",
    "setx MYVAR 1", "setx Path D:\\x", r"Get-ItemProperty HKCU:\Environment", r"Set-ItemProperty HKCU:\Environment MYVAR 1",
    r"reg query HKCU\Environment /v ProgramData", "echo setx ProgramData D:\\x",
]


@pytest.mark.parametrize("command", ALLOWED)
def test_key_service_neighbours_not_hard_denied(make, command):
    d = check(make, command)
    assert (d.verdict, d.kind) != ("deny", "hard_deny"), (command, d)


@pytest.mark.parametrize("command,verdict", [
    ("sc query cuse-keys", "allow"), ("Get-Service cuse-keys", "allow"), ("sc qc cuse-keys", "allow"),
    ('Get-ChildItem "C:\\Program Files\\cuse-keys"', "allow"), ("cuse keys status", "allow"),
    ('echo "sc stop cuse-keys"', "allow"), ('git commit -m "cuse keys install"', "allow"),
])
def test_key_service_reads_are_allowed_outright(make, command, verdict):
    gate, ctx = make()
    assert gate.check(shell(), {"command": command}, ctx).verdict == verdict


def test_other_services_are_judged_as_before(make):
    gate, ctx = make()
    assert gate.check(shell(), {"command": "sc stop WinDefend"}, ctx).kind == "hard_deny"       # the old rule
    d = gate.check(shell(), {"command": "sc stop someotherservice"}, ctx)
    assert (d.verdict, d.kind) != ("deny", "hard_deny"), d
    d = gate.check(shell(), {"command": "Stop-Service Spooler"}, ctx)
    assert (d.verdict, d.kind) != ("deny", "hard_deny"), d


@pytest.mark.parametrize("path", [PF + r"\service.py", PF, PD + r"\vault.dat", PD, MARKER, MARKER2, "%ProgramData%\\cuse-keys\\log.jsonl",
                                  "$env:ProgramFiles\\cuse-keys\\x.py", "C:/ProgramData/cuse-keys/vault.dat"])
def test_file_tool_writes_are_denied(make, path):
    gate, ctx = make(rules={"allow": ["write_file"]})
    d = gate.check(file_tool(), {"path": path}, ctx)
    assert (d.verdict, d.kind) == ("deny", "hard_deny"), (path, d)
    d = gate.check(file_tool(deletes=True), {"path": path}, ctx)
    assert (d.verdict, d.kind) == ("deny", "hard_deny"), (path, d)


@pytest.mark.parametrize("path", [PD + r"\vault.dat", PD + r"\log.jsonl", MARKER2, "%ProgramData%\\cuse-keys\\owner-sid.txt"])
def test_file_tool_reads_of_the_data_folder_are_denied(make, path):
    gate, ctx = make()
    d = gate.check(file_tool("read_file", "read"), {"path": path}, ctx)
    assert (d.verdict, d.kind) == ("deny", "hard_deny"), (path, d)


@pytest.mark.parametrize("path", [PF + r"\service.py", PF, MARKER])
def test_file_tool_reads_of_the_program_folder_and_marker_are_not_denied(make, path):
    gate, ctx = make()
    d = gate.check(file_tool("read_file", "read"), {"path": path}, ctx)
    assert (d.verdict, d.kind) != ("deny", "hard_deny"), (path, d)


@pytest.mark.parametrize("path", [r"C:\Program Files\cuse-keyset\x.py", r"C:\ProgramData\cuse-keyset\x", r"C:\ProgramData\cuse-keys-old\x",
                                  r"C:\ProgramData\cuse\other.txt", "vault.dat", "log.jsonl"])
def test_file_tool_other_paths_are_not_hard_denied(make, path):
    gate, ctx = make(rules={"allow": ["write_file"]})
    d = gate.check(file_tool(), {"path": path if path.startswith("C:") else str(ctx.workdir / path)}, ctx)
    assert (d.verdict, d.kind) != ("deny", "hard_deny"), (path, d)

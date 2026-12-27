"""Uninstalling the app takes away the Windows tasks cuse made, and no other (cuse/schedule.py makes them).

The two command lines are read from the installers' own files and run with stand-ins for the task
commands: no real task is looked at, and module loading is off, so none can be."""
import json
import os
import re
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
NSH = ROOT / "desktop/src-tauri/installer-hooks.nsh"
WXS = ROOT / "desktop/src-tauri/wix/uninstall-cleanup.wxs"
APP = r"C:\Program Files\cuse"

FAKES = ("Import-Module Microsoft.PowerShell.Utility, Microsoft.PowerShell.Management; $PSModuleAutoLoadingPreference = 'None'; "
         "function Get-ScheduledTask { param($TaskPath, $TaskName, $ErrorAction) "
         "(Get-Content -Raw 'LISTED' | ConvertFrom-Json) | Where-Object { $_.TaskPath -eq $TaskPath -and $_.TaskName -like $TaskName } } "
         "function Unregister-ScheduledTask { param($Confirm) process { 'gone ' + $_.TaskName } } ")


def nsis_line() -> str:
    text = NSH.read_text(encoding="utf-8")
    body = re.search(r"!macro CuseRemoveTasks\n(.*?)!macroend", text, re.S).group(1)
    line = re.search(r"nsExec::Exec `(.*)`", body).group(1)
    assert len(line.replace("$INSTDIR", "x" * 200)) < 1024          # NSIS cuts a longer string short
    return line.replace("$$", "\0").replace("$INSTDIR", APP).replace("$SYSDIR", r"C:\Windows\System32").replace("\0", "$")


def wix_line() -> str:
    actions = {e.get("Id"): e for e in ET.parse(WXS).iter() if e.tag.endswith("}CustomAction")}
    line = actions["CuseRemoveTasks"].get("ExeCommand")
    bare = re.sub(r"\[\\.\]", "", line)
    assert "{" not in bare and "}" not in bare                       # Windows Installer reads bare braces itself
    line = line.replace("[INSTALLDIR]", APP + "\\").replace("[SystemFolder]", "C:\\Windows\\System32\\")
    return re.sub(r"\[\\(.)\]", r"\1", line)


def task(name, exe=APP + r"\server\cuse-server.exe", args=None, path="\\"):
    return {"TaskName": name, "TaskPath": path,
            "Actions": [{"Execute": exe, "Arguments": args if args is not None else "run-scheduled " + name[5:]}]}


@pytest.mark.skipif(os.name != "nt", reason="Windows tasks")
@pytest.mark.parametrize("line", [nsis_line, wix_line])
def test_only_the_tasks_this_app_made_go(line, tmp_path):
    tasks = [
        task("cuse-0a1b2c", f'"{APP}\\server\\cuse-server.exe"'),                       # as Windows keeps schtasks' quotes
        task("cuse-ffffff"),
        task("cuse-111111", r'"C:\src\cuse\.venv\Scripts\pythonw.exe"', r"C:\src\cuse\cuse\start.py run-scheduled 111111"),  # a checkout's
        task("cuse-222222", r"C:\Users\x\cuse_cli\bin\cuse-server.exe"),                 # the pip copy's
        task("cuse-backup"),                                                             # a name cuse never makes
        task("cuse-333333", args="--something-else"),
        task("cuse-444444", path="\\Mine\\"),
        task("MyBackup"),
    ]
    listed = tmp_path / "tasks.json"
    listed.write_text(json.dumps(tasks), encoding="utf-8")
    head, command = line().split('-Command "', 1)
    fakes = FAKES.replace("LISTED", str(listed))
    r = subprocess.run(f'{head}-Command "{fakes}{command}', capture_output=True, text=True, timeout=60)
    assert r.stdout.split() == ["gone", "cuse-0a1b2c", "gone", "cuse-ffffff"], r.stderr


def test_a_newer_setup_keeps_the_browser_profile():
    """Issue 137: the setup's first choice, "Uninstall before installing", runs the old uninstaller in place
    without /UPDATE; the sign-ins in cuse's own browser (runs) went with it."""
    text = NSH.read_text(encoding="utf-8")
    after = re.search(r"!macro NSIS_HOOK_POSTUNINSTALL\n(.*?)!macroend", text, re.S).group(1)
    blocks = re.findall(r"^  \$\{If\}(.*?)^  \$\{EndIf\}", after, re.S | re.M)
    deleting = [b for b in blocks if "RMDir" in b]
    assert len(deleting) == 1 and text.count("cuse\\runs\"") == 1
    assert re.match(r" \$UpdateMode <> 1\n\s*\$\{AndIf\} \$EXEDIR != \$INSTDIR\n", deleting[0])
    runs = [e for e in ET.parse(WXS).iter() if e.tag.endswith("}Custom") and e.get("Action") == "CuseDeleteRuns"]
    assert [e.text for e in runs] == ['REMOVE="ALL" AND NOT UPGRADINGPRODUCTCODE']


def test_an_update_leaves_no_file_of_the_older_version():
    """0.3.0 over 0.2.2 left 169 files (Python 3.14, old packages' metadata), and the uninstaller did not know them. cuse is
    closed first: whoever says no to that keeps a whole app. Only a folder that holds cuse's server is cleared."""
    text = NSH.read_text(encoding="utf-8")
    before = re.search(r"!macro NSIS_HOOK_PREINSTALL\n(.*?)!macroend", text, re.S).group(1)
    code = [line.strip() for line in before.splitlines() if line.strip() and not line.strip().startswith(";")]
    assert code == ['!insertmacro CheckIfAppIsRunning "$INSTDIR\\${MAINBINARYNAME}.exe" "${PRODUCTNAME}"',
                    "!insertmacro CuseStopControl", '${If} ${FileExists} "$INSTDIR\\server\\cuse-server.exe"',
                    'RMDir /r "$INSTDIR\\server"', "${EndIf}"]


def test_an_update_keeps_the_tasks():
    text = NSH.read_text(encoding="utf-8")
    after = re.search(r"!macro NSIS_HOOK_POSTUNINSTALL\n(.*?)!macroend", text, re.S).group(1)
    # In place ($EXEDIR is $INSTDIR): a newer setup replaces this copy, and its tasks go on working.
    assert re.search(r"\$\{If\} \$UpdateMode <> 1\n\s*\$\{AndIf\} \$EXEDIR != \$INSTDIR\n\s*!insertmacro CuseRemoveTasks\n", after)
    assert text.count("!insertmacro CuseRemoveTasks") == 1
    runs = [e for e in ET.parse(WXS).iter() if e.tag.endswith("}Custom") and e.get("Action") == "CuseRemoveTasks"]
    assert [(e.get("After"), e.text) for e in runs] == [("InstallFinalize", 'REMOVE="ALL" AND NOT UPGRADINGPRODUCTCODE')]

"""cuse's own desktop (C2): apps open, are read and clicked there; real input is refused."""
import ctypes
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from cuse.config import Config

# A small form of real Win32 controls.
WINFORMS = r'''
param($out)
Add-Type -AssemblyName System.Windows.Forms
$state = @{clicks = 0; keys = ""}
function Save { ($state | ConvertTo-Json -Compress) | Set-Content -Path $out -Encoding ascii }
$f = New-Object Windows.Forms.Form; $f.Text = "cuse desktop spike"; $f.Width = 420; $f.Height = 220
$f.StartPosition = "Manual"; $f.Left = 60; $f.Top = 60
$b = New-Object Windows.Forms.Button; $b.Text = "Press me"; $b.Width = 200; $b.Height = 60; $b.Top = 20; $b.Left = 100
$b.Add_Click({ $state.clicks += 1; Save })
$t = New-Object Windows.Forms.TextBox; $t.Top = 110; $t.Left = 100; $t.Width = 200
$t.Add_KeyPress({ param($s, $e) $state.keys += [string]$e.KeyChar; Save })
$f.Controls.Add($b); $f.Controls.Add($t); $f.Add_Shown({ $t.Focus() | Out-Null })
Save; [Windows.Forms.Application]::Run($f)
'''


pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")


def test_a_store_app_is_refused_and_real_input_is_never_used():
    from cuse.tools import app, own_desktop
    proxy, real = own_desktop.start(app.Desktop)
    try:
        with pytest.raises(own_desktop.NoRealInput):
            proxy.launch({"how": "app", "id": "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"})
        win = NS(own_desktop=True)
        from agent.native.window import Window
        with pytest.raises(own_desktop.NoRealInput):
            with Window._borrowed(win):         # raises before any input is sent
                pass
    finally:
        own_desktop.stop()


def test_a_winforms_window_is_listed_read_and_clicked_off_screen():
    import ctypes.wintypes as w
    from cuse.tools import app
    work = Path(tempfile.mkdtemp(prefix="cuse-own-"))
    script, state = work / "fixture.ps1", work / "state.json"
    script.write_text(WINFORMS, encoding="utf-8")
    pt = w.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    before, began = (pt.x, pt.y), time.monotonic()
    assert app.use_own_desktop() == ""
    try:
        ps = str(Path(os.environ["SystemRoot"]) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")
        app.DESKTOP.launch({"how": "exe", "path": ps, "args": ["-NoProfile", "-ExecutionPolicy", "Bypass",
                                                               "-File", str(script), str(state)]})
        for _ in range(80):
            if state.exists():
                break
            time.sleep(0.25)
        time.sleep(1.5)
        ctx = NS(state={}, config=Config(root=work), workdir=work, cancel=threading.Event(), depth=0,
                 session=NS(dir=work, id="t"))
        assert "cuse desktop spike" in app.app_list({}, ctx).text
        r = app.app_read({"window": 1, "mode": "controls"}, ctx)
        assert r.ok and 'button "Press me"' in r.text
        assert app.app_click({"id": 1}, ctx).ok
        time.sleep(1)
        assert '"clicks":0' not in state.read_text()
    finally:
        app.leave_own_desktop()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    from agent import presence
    if presence.idle_seconds() >= time.monotonic() - began:    # the person did not touch the PC meanwhile
        assert before == (pt.x, pt.y)


def test_survey_and_a_real_save_dialog_off_screen():
    import re
    from cuse.tools import app
    work = Path(tempfile.mkdtemp(prefix="cuse-dlg-"))
    ready, target = work / "ready.txt", work / "out.txt"
    fixture = Path(__file__).parent / "fixtures" / "winforms_dialog.ps1"
    assert app.use_own_desktop() == ""
    try:
        ps = str(Path(os.environ["SystemRoot"]) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")
        app.DESKTOP.launch({"how": "exe", "path": ps, "args": ["-NoProfile", "-ExecutionPolicy", "Bypass",
                                                               "-File", str(fixture), str(ready)]})
        for _ in range(80):
            if ready.exists():
                break
            time.sleep(0.25)
        time.sleep(1.5)
        ctx = NS(state={}, config=Config(root=work), workdir=work, cancel=threading.Event(), depth=0,
                 session=NS(dir=work, id="t"))
        app.app_list({}, ctx)
        assert "File [Alt+f]: Save As..., Exit" in app.app_survey({"window": 1}, ctx).text
        r = app.app_read({"window": 1, "mode": "controls"}, ctx)
        sid = int(re.search(r'\[(\d+)\] button "Save as"', r.text).group(1))
        clicked = app.app_click({"id": sid}, ctx).text
        # Under a loaded full suite the dialog can open after the click's own wait: poll for it.
        for _ in range(40):
            if "Save As" in clicked:
                break
            time.sleep(0.25)
            clicked = app.app_list({}, ctx).text
        assert "Save As" in clicked
        time.sleep(1)
        assert app.app_file_dialog({"path": str(target)}, ctx).ok
        time.sleep(1.5)
        assert target.read_text().strip() == "saved"
    finally:
        app.leave_own_desktop()

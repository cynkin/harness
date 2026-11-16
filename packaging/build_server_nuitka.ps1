# Release build of the cuse app server: Nuitka compiles cuse/ and agent/ (and what they import)
# to native code, one folder, into dist\cuse-server-release. No .py, no .pyc, no docstrings.
# The UI inside is the minified one (packaging\minify_ui.ps1). Slow: ten to twenty minutes.
# The fast development build stays packaging\build_server.ps1 (PyInstaller).
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$py = Join-Path $root ".venv\Scripts\python.exe"
$work = Join-Path $root "build\nuitka"
$out = Join-Path $root "dist\cuse-server-release"

& $py -m pip install --quiet --disable-pip-version-check nuitka ordered-set zstandard
if ($LASTEXITCODE -ne 0) { throw "pip install nuitka failed" }

& $py -m nuitka --standalone --assume-yes-for-downloads --remove-output `
    "--output-dir=$work" --output-filename=cuse-server.exe `
    --windows-console-mode=disable `
    "--windows-icon-from-ico=$root\desktop\src-tauri\icons\icon.ico" `
    --python-flag=no_docstrings,no_asserts `
    --include-package=cuse --include-package=agent `
    --include-package=uiautomation --include-module=winocr --include-package=comtypes `
    --include-package-data=uiautomation `
    --nofollow-import-to=cuse.app.window --nofollow-import-to=agent.panel `
    --nofollow-import-to=cuse.app.ui `
    --nofollow-import-to=webview --nofollow-import-to=torch --nofollow-import-to=langgraph `
    --nofollow-import-to=pytest --nofollow-import-to=_pytest --nofollow-import-to=tkinter `
    --nofollow-import-to=matplotlib --nofollow-import-to=IPython --nofollow-import-to=legacy `
    --nofollow-import-to=tests --nofollow-import-to=*.tests `
    "--include-data-files=$root\cuse.toml=defaults/cuse.toml" `
    "--include-data-files=$root\policy.toml=defaults/policy.toml" `
    "--include-data-dir=$root\skills=defaults/skills" `
    "--include-data-files=$root\agent\web\*.js=agent/web/" `
    (Join-Path $PSScriptRoot "server_entry.py")
if ($LASTEXITCODE -ne 0) { throw "Nuitka failed" }

if (Test-Path $out) { Remove-Item -Recurse -Force $out }
Move-Item (Join-Path $work "server_entry.dist") $out

# The minified UI, where cuse/app/server.py looks for it (cuse/app/ui beside the binary).
& (Join-Path $PSScriptRoot "minify_ui.ps1") -OutDir (Join-Path $out "cuse\app\ui")

# Nothing that explains the design: no Python source or bytecode anywhere in the folder.
$left = Get-ChildItem -Recurse $out -Include *.py, *.pyc, *.pyo
if ($left) { $left | ForEach-Object { Write-Warning "removing $($_.FullName)" }; $left | Remove-Item -Force }
$size = (Get-ChildItem -Recurse $out | Measure-Object Length -Sum).Sum / 1MB
Write-Host ("server: {0}\cuse-server.exe  ({1:N1} MB folder)" -f $out, $size)

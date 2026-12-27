# Release build of the cuse app server: Nuitka compiles cuse/ and agent/ (and what they import)
# to native code, one folder, into dist\cuse-server-release. No .py, no .pyc, no docstrings.
# The UI inside is the minified one (packaging\minify_ui.ps1). Slow: ten to twenty minutes.
# The fast development build stays packaging\build_server.ps1 (PyInstaller).
#
# -Variant sitepkgs (default): only cuse/ and agent/ (and the standard library they use, as
# bytecode inside the exe) go through Nuitka; third-party libraries ship as .pyc in
# site-packages\ beside the exe (packaging\site_bundle.py), put on sys.path by server_entry.py.
# -Variant all: everything compiled into the exe, less the packages the harness never imports.
param([ValidateSet("sitepkgs", "all")] [string]$Variant = "sitepkgs", [switch]$Control, [switch]$Island)   # -Control, -Island: carry that program too
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$py = Join-Path $root ".venv\Scripts\python.exe"
$work = Join-Path $root "build\nuitka"
$out = Join-Path $root "dist\cuse-server-release"

& $py -m pip install --quiet --disable-pip-version-check nuitka ordered-set zstandard
if ($LASTEXITCODE -ne 0) { throw "pip install nuitka failed" }

# Never wanted: the window shells (pywebview), the optional laya/legacy extras and what only
# they pull in (torch, tokenizers, huggingface, numpy ...), test and notebook packages.
$never = "cuse.app.window", "cuse.app.ui", "agent.panel.window", "agent.panel.__main__", "agent.laya",
    "webview", "laya", "legacy", "torch", "langgraph", "langchain", "langchain_core", "transformers",
    "tokenizers", "huggingface_hub", "hf_xet", "safetensors", "numpy", "regex", "yaml", "zstandard",
    "pytest", "_pytest", "matplotlib", "IPython", "jupyter", "notebook", "tests", "*.tests"
$opts = @($never | ForEach-Object { "--nofollow-import-to=$_" })
if ($Variant -eq "sitepkgs") {
    $opts += & $py (Join-Path $PSScriptRoot "site_bundle.py") args
    if ($LASTEXITCODE -ne 0) { throw "site_bundle args failed" }
} else {
    $opts += "--include-package=uiautomation", "--include-module=winocr", "--include-package=comtypes",
        "--include-package-data=uiautomation"
}

& $py -m nuitka --standalone --assume-yes-for-downloads --remove-output `
    "--output-dir=$work" --output-filename=cuse-server.exe `
    "--report=$work\report-$Variant.xml" `
    --windows-console-mode=disable `
    "--windows-icon-from-ico=$root\desktop\src-tauri\icons\icon.ico" `
    --python-flag=no_docstrings,no_asserts `
    --no-deployment-flag=excluded-module-usage `
    --include-package=cuse --include-package=agent --include-package=cuse_keys `
    --include-package=nacl --include-package=argon2 `
    @opts `
    "--include-data-dir=$root\skills=defaults/skills" `
    "--noinclude-data-files=defaults/skills/_proposed/**" `
    "--include-data-dir=$root\plugins\defaults=plugins/defaults" `
    "--include-data-dir=$root\mobile=mobile" `
    "--include-data-files=$root\cuse\app\pick_folder.ps1=cuse/app/pick_folder.ps1" `
    "--include-data-files=$root\agent\web\*.js=agent/web/" `
    "--include-data-files=$root\cuse\sandbox\site\sitecustomize.py=cuse/sandbox/site/sitecustomize.py" `
    "--include-data-files=$root\cuse\sandbox\site\cuse_tools.py=cuse/sandbox/site/cuse_tools.py" `
    (Join-Path $PSScriptRoot "server_entry.py")
if ($LASTEXITCODE -ne 0) { throw "Nuitka failed" }

if (Test-Path $out) { Remove-Item -Recurse -Force $out }
New-Item -ItemType Directory -Force (Split-Path $out) | Out-Null      # a fresh clone has no dist folder
Move-Item (Join-Path $work "server_entry.dist") $out -ErrorAction Stop

# The minified UI, where cuse/app/server.py looks for it (cuse/app/ui beside the binary).
& (Join-Path $PSScriptRoot "minify_ui.ps1") -OutDir (Join-Path $out "cuse\app\ui")

# Nothing that explains the design: no Python source or bytecode of ours anywhere in the folder.
# Third-party bytecode in site-packages is expected (and its .py removed where a .pyc exists).
$site = Join-Path $out "site-packages"
$left = Get-ChildItem -Recurse $out -Include *.py, *.pyc, *.pyo | Where-Object { -not $_.FullName.StartsWith($site) }
if ($left) { $left | ForEach-Object { Write-Warning "removing $($_.FullName)" }; $left | Remove-Item -Force }
if ($Variant -eq "sitepkgs") {
    & $py (Join-Path $PSScriptRoot "site_bundle.py") copy $out
    if ($LASTEXITCODE -ne 0) { throw "site_bundle copy failed" }
}
Copy-Item (Join-Path $root "THIRD_PARTY_NOTICES.md"), (Join-Path $root "LICENSE") $out -ErrorAction Stop
# The control program, exactly the one cuse/control_pin.py names, only when asked for: cuse works without it.
if ($Control) {
    & $py (Join-Path $PSScriptRoot "control_bundle.py") put $out
    if ($LASTEXITCODE -ne 0) { throw "control_bundle failed" }
} elseif (Test-Path (Join-Path $out "control")) { throw "an earlier build left its control folder in ${out}: remove it, or build with -Control" }
if ($Island) { & (Join-Path $PSScriptRoot "build_island.ps1") -Server $out }
# cuse-cli.exe: the same program with the console subsystem, so a terminal's stdin, stdout, pipes
# and redirection reach it (the window-less cuse-server.exe has no console of its own). The
# desktop app's server must stay window-less and keep its piped stdout, so it is a separate copy.
& $py (Join-Path $PSScriptRoot "make_cli_exe.py") (Join-Path $out "cuse-server.exe") (Join-Path $out "cuse-cli.exe")
if ($LASTEXITCODE -ne 0) { throw "make_cli_exe failed" }
# The programs behind cuse's UAC prompts (desktop/confirm): one small program with the cuse icon,
# copied under each action's name (cuse.keys_install.CONFIRM), since an unsigned program is named
# in the prompt by its file name.
$cargo = (Get-Command cargo -ErrorAction SilentlyContinue).Source
if (-not $cargo) { $cargo = Join-Path $env:USERPROFILE ".cargo\bin\cargo.exe" }
$confirm = Join-Path $root "desktop\confirm"
Push-Location $confirm
try {
    & $cargo build --release --offline
    if ($LASTEXITCODE -ne 0) { & $cargo build --release }
    if ($LASTEXITCODE -ne 0) { throw "cuse-confirm failed to build" }
} finally { Pop-Location }
$names = & $py -c "from cuse.keys_install import CONFIRM; print('\n'.join(CONFIRM.values()))"
if ($LASTEXITCODE -ne 0 -or -not $names) { throw "could not read the confirm program names" }
foreach ($n in $names) {
    Copy-Item (Join-Path $confirm "target\release\cuse-confirm.exe") (Join-Path $out "$n.exe") -Force
}
$size = (Get-ChildItem -Recurse $out | Measure-Object Length -Sum).Sum / 1MB
Write-Host ("server: {0}\cuse-server.exe  ({1:N1} MB folder)" -f $out, $size)

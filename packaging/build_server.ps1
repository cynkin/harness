# Freeze the cuse app server (one folder) into dist\cuse-server. Run from anywhere.
param([switch]$Control, [switch]$Island)       # -Control, -Island: carry that program too
# native tools write notices to stderr; failures are checked by exit code
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$py = Join-Path $root ".venv\Scripts\python.exe"
& $py -m pip install --quiet --disable-pip-version-check pyinstaller
if ($LASTEXITCODE -ne 0) { throw "pip install pyinstaller failed" }
# Before freezing: nothing the server imports (also inside functions) may be excluded or missing.
& $py (Join-Path $PSScriptRoot "check_imports.py")
if ($LASTEXITCODE -ne 0) { throw "check_imports failed: see CHECK FAILED above" }
& $py -m PyInstaller --noconfirm --clean --log-level WARN `
    --distpath (Join-Path $root "dist") --workpath (Join-Path $root "build\pyinstaller") `
    (Join-Path $PSScriptRoot "cuse-server.spec")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
Copy-Item (Join-Path $root "THIRD_PARTY_NOTICES.md"), (Join-Path $root "LICENSE") (Join-Path $root "dist\cuse-server") -ErrorAction Stop
# The control program, exactly the one cuse/control_pin.py names, only when asked for: cuse works without it.
if ($Control) {
    & $py (Join-Path $PSScriptRoot "control_bundle.py") put (Join-Path $root "dist\cuse-server")
    if ($LASTEXITCODE -ne 0) { throw "control_bundle failed" }
} elseif (Test-Path (Join-Path (Join-Path $root "dist\cuse-server") "control")) { throw "an earlier build left its control folder in dist\cuse-server: remove it, or build with -Control" }
if ($Island) { & (Join-Path $PSScriptRoot "build_island.ps1") -Server (Join-Path $root "dist\cuse-server") }
# After: the built server imports every one of them (its hidden --selftest).
& $py (Join-Path $PSScriptRoot "check_imports.py") --frozen
if ($LASTEXITCODE -ne 0) { throw "the built server is missing a library: see CHECK FAILED above" }
Write-Host "server: $(Join-Path $root 'dist\cuse-server\cuse-server.exe')"

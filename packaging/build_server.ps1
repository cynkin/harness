# Freeze the cuse app server (one folder) into dist\cuse-server. Run from anywhere.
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
# After: the built server imports every one of them (its hidden --selftest).
& $py (Join-Path $PSScriptRoot "check_imports.py") --frozen
if ($LASTEXITCODE -ne 0) { throw "the built server is missing a library: see CHECK FAILED above" }
Write-Host "server: $(Join-Path $root 'dist\cuse-server\cuse-server.exe')"

# Build the cuse desktop app: freeze the server, then build the Tauri shell and both installers
# (NSIS .exe and WiX .msi). The version comes from pyproject.toml. Run from anywhere.
# Native tools write notices to stderr; failures are checked by exit code.
$ErrorActionPreference = "Continue"
$desktop = $PSScriptRoot
$root = Split-Path -Parent $desktop
$env:PATH = "$env:USERPROFILE\.cargo\bin;$env:PATH"

# 1. The server, one folder, into dist\cuse-server (bundled as the resource folder "server").
& (Join-Path $root "packaging\build_server.ps1")
if (-not (Test-Path (Join-Path $root "dist\cuse-server\cuse-server.exe"))) { throw "server build failed" }

# 2. The version, from pyproject.toml, passed to Tauri as a config overlay.
$version = (Select-String -Path (Join-Path $root "pyproject.toml") -Pattern '^version\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value
$overlay = Join-Path $desktop "src-tauri\target\version.json"
New-Item -ItemType Directory -Force (Split-Path $overlay) | Out-Null
Set-Content -Path $overlay -Value "{ `"version`": `"$version`" }" -Encoding ascii

# 3. The shell and the installers.
Set-Location $desktop
if (-not (Test-Path "node_modules\.bin\tauri.cmd")) { npm install --no-fund --no-audit }
npm run tauri build -- --config $overlay
if ($LASTEXITCODE -ne 0) { throw "tauri build failed" }

# 4. What was made.
$release = Join-Path $desktop "src-tauri\target\release"
$files = @(Get-Item (Join-Path $release "cuse.exe")) +
         @(Get-ChildItem (Join-Path $release "bundle\nsis\*.exe")) +
         @(Get-ChildItem (Join-Path $release "bundle\msi\*.msi"))
foreach ($f in $files) {
    $hash = (Get-FileHash $f.FullName -Algorithm SHA256).Hash.ToLower()
    "{0}  {1,8:N1} MB  {2}" -f $hash, ($f.Length / 1MB), $f.FullName
}

# Build the cuse desktop app: freeze the server, then build the Tauri shell and both installers
# (NSIS .exe and WiX .msi). The version comes from pyproject.toml. Run from anywhere.
#   build.ps1            PyInstaller server, source UI (fast; about a minute)
#   build.ps1 -Release   Nuitka-compiled server, minified UI (slow; ten to twenty minutes)
# Native tools write notices to stderr; failures are checked by exit code.
param([switch]$Release, [switch]$KeepServer, [switch]$Control, [switch]$Island)   # -Control, -Island: carry that program too; -KeepServer: reuse the server folder already built
$ErrorActionPreference = "Continue"
$desktop = $PSScriptRoot
$root = Split-Path -Parent $desktop
$env:PATH = "$env:USERPROFILE\.cargo\bin;$env:PATH"

# A release is the public edition (packaging/check_edition.py): the source is checked here, the built server below.
$py = Join-Path $root ".venv\Scripts\python.exe"
$edition = Join-Path $root "packaging\check_edition.py"
if ($Release) {
    & $py $edition
    if ($LASTEXITCODE -ne 0) { throw "not the public edition: see CHECK FAILED above" }
}

# 1. The server, one folder (bundled as the resource folder "server").
if ($Release) {
    if (-not $KeepServer) { & (Join-Path $root "packaging\build_server_nuitka.ps1") -Control:$Control -Island:$Island }
    $server = "dist/cuse-server-release"
} else {
    if (-not $KeepServer) { & (Join-Path $root "packaging\build_server.ps1") -Control:$Control -Island:$Island }
    $server = "dist/cuse-server"
}
if (-not (Test-Path (Join-Path $root "$server\cuse-server.exe"))) { throw "server build failed" }
if ($Release) {      # -KeepServer may have kept one built from the private source
    & $py $edition (Join-Path $root "$server\cuse-server.exe")
    if ($LASTEXITCODE -ne 0) { throw "the built server is not the public edition: see CHECK FAILED above" }
}

# 2. The version, from pyproject.toml, and the server folder, passed to Tauri as a config overlay
#    (a JSON merge patch: null drops the default resource entry).
$version = (Select-String -Path (Join-Path $root "pyproject.toml") -Pattern '^version\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value
# The server folder carries its version: the `cuse` command reads it to check for updates
# (cuse/update_notice.py); a wheel built from this folder keeps it.
Set-Content -Path (Join-Path $root "$server\VERSION") -Value $version -Encoding ascii -NoNewline
$overlay = Join-Path $desktop "src-tauri\target\version.json"
New-Item -ItemType Directory -Force (Split-Path $overlay) | Out-Null
$resources = if ($Release) { ", `"bundle`": { `"resources`": { `"../../dist/cuse-server/`": null, `"../../$server/`": `"server/`" } }" } else { "" }
Set-Content -Path $overlay -Value "{ `"version`": `"$version`"$resources }" -Encoding ascii

# 3. The shell and the installers. Old server files left in the copied resource folder would mix
#    with the new build, so it is cleared first.
$copied = Join-Path $desktop "src-tauri\target\release\server"
if (Test-Path $copied) { Remove-Item -Recurse -Force $copied }
Set-Location $desktop
if (-not (Test-Path "node_modules\.bin\tauri.cmd")) { npm install --no-fund --no-audit }
# The local CLI directly: npm 12 reads "--config" after "run tauri build --" as its own flag.
& (Join-Path $desktop "node_modules\.bin\tauri.cmd") build --config $overlay
if ($LASTEXITCODE -ne 0) { throw "tauri build failed" }

# 4. What was made.
$out = Join-Path $desktop "src-tauri\target\release"
$files = @(Get-Item (Join-Path $out "cuse.exe")) +
         @(Get-ChildItem (Join-Path $out "bundle\nsis\*.exe")) +
         @(Get-ChildItem (Join-Path $out "bundle\msi\*.msi"))
foreach ($f in $files) {
    $hash = (Get-FileHash $f.FullName -Algorithm SHA256).Hash.ToLower()
    "{0}  {1,8:N1} MB  {2}" -f $hash, ($f.Length / 1MB), $f.FullName
}

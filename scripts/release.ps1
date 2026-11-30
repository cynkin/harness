# Build a signed release and its latest.json for the updater (W14; docs/app-build.md).
#
#   $env:TAURI_SIGNING_PRIVATE_KEY = Get-Content "$env:USERPROFILE\.tauri\cuse.key" -Raw
#   $env:TAURI_SIGNING_PRIVATE_KEY_PASSWORD = "<yours>"
#   powershell -ExecutionPolicy Bypass -File scripts\release.ps1 -Notes "what changed" [-Upload]
#
# The private key is read from the environment only; this script never stores or prints it.
# -Upload puts the installer and then latest.json into the R2 bucket `cuse` under cuse/ with
# wrangler (it asks you to log in to Cloudflare the first time). Without -Upload the files wait
# in dist\release\ for you to upload by hand, the installer first and latest.json last.
# -Packages also builds and checks dist\cuse_cli-<version>-py3-none-win_amd64.whl and writes and
# validates the winget manifests in packaging\winget\<version>\ (upload the installer first: the
# manifests name its public URL). It never uploads the wheel.
param([string]$Notes = "", [switch]$Upload, [switch]$Packages, [switch]$Critical, [string]$MinVersion = "", [string]$Bucket = "cuse", [string]$Base = "https://updates.cynkin.in/cuse")
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
if (-not $env:TAURI_SIGNING_PRIVATE_KEY) { throw "Set TAURI_SIGNING_PRIVATE_KEY (and its password) first; see the top of this file." }

$conf = Get-Content (Join-Path $root "desktop\src-tauri\tauri.conf.json") -Raw | ConvertFrom-Json
# The build takes its version from pyproject.toml (desktop/build.ps1); so does this script.
$version = (Select-String -Path (Join-Path $root "pyproject.toml") -Pattern '^version\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value
if ($conf.plugins.updater.pubkey -like "PASTE*") { throw "Put the public key in tauri.conf.json first." }

& powershell -ExecutionPolicy Bypass -File (Join-Path $root "desktop\build.ps1") -Release
if ($LASTEXITCODE -ne 0) { throw "the build failed" }

$nsis = Join-Path $root "desktop\src-tauri\target\release\bundle\nsis"
$setup = Get-ChildItem $nsis -Filter "*_${version}_*-setup.exe" | Select-Object -First 1
if (-not $setup) { throw "no installer for $version in $nsis" }
$sig = "$($setup.FullName).sig"
if (-not (Test-Path $sig)) { throw "no signature next to the installer: was the key set?" }

$out = Join-Path $root "dist\release"
New-Item -ItemType Directory -Force $out | Out-Null
$name = $setup.Name -replace " ", "_"
Copy-Item $setup.FullName (Join-Path $out $name) -Force
$latest = [ordered]@{
    version = $version
    notes = $Notes
    pub_date = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
    critical = [bool]$Critical
    min_version = $MinVersion
    platforms = @{ "windows-x86_64" = @{ signature = (Get-Content $sig -Raw).Trim(); url = "$Base/$name" } }
}
$latest | ConvertTo-Json -Depth 5 | Set-Content (Join-Path $out "latest.json") -Encoding utf8
Write-Host "Ready in $out : $name and latest.json"

if ($Upload) {
    Push-Location (Join-Path $root "desktop")
    try {
        npx wrangler r2 object put "$Bucket/cuse/$name" --file (Join-Path $out $name) --remote
        if ($LASTEXITCODE -ne 0) { throw "the installer upload failed; latest.json was not changed" }
        npx wrangler r2 object put "$Bucket/cuse/latest.json" --file (Join-Path $out "latest.json") --content-type "application/json" --remote
        if ($LASTEXITCODE -ne 0) { throw "latest.json upload failed" }
    } finally { Pop-Location }
    Write-Host "Live: $Base/latest.json"
}

# -Packages (docs/designs/packages.md, docs/releasing.md): the pip/uv wheel and the winget manifests,
# from the server folder this release just built and the installer just copied to dist\release.
# Nothing is uploaded here: the owner runs `uv publish` and opens the winget pull request.
if ($Packages) {
    $py = Join-Path $root ".venv\Scripts\python.exe"
    & $py (Join-Path $root "packaging\build_wheel.py") --release (Join-Path $root "dist\cuse-server-release") --out (Join-Path $root "dist")
    if ($LASTEXITCODE -ne 0) { throw "building the wheel failed" }
    $wheel = Get-ChildItem (Join-Path $root "dist") -Filter "cuse_cli-${version}-*.whl" | Select-Object -First 1
    if (-not $wheel) { throw "no wheel for $version in dist" }
    & $py (Join-Path $root "packaging\check_wheel.py") $wheel.FullName
    if ($LASTEXITCODE -ne 0) { throw "the wheel check failed: see above (nothing to publish)" }
    & $py (Join-Path $root "packaging\winget\make_manifests.py") --installer (Join-Path $out $name) --url "$Base/$name" --version $version
    if ($LASTEXITCODE -ne 0) { throw "writing the winget manifests failed" }
    $manifests = Join-Path $root "packaging\winget\$version"
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        winget validate $manifests
        if ($LASTEXITCODE -ne 0) { throw "winget validate failed for $manifests" }
    } else { Write-Warning "winget is not installed here: run 'winget validate $manifests' on a PC that has it" }
    Write-Host "Packages ready (not uploaded): $($wheel.FullName) and $manifests"
    Write-Host "Next, by you: uv publish `"$($wheel.FullName)`" ; then the winget pull request (docs\releasing.md)"
}

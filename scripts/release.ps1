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
param([string]$Notes = "", [switch]$Upload, [switch]$Critical, [string]$MinVersion = "", [string]$Bucket = "cuse", [string]$Base = "https://updates.cynkin.in/cuse")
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

# The island (island/, docs/designs/island.md) into <Server>\island, where cuse/island.py looks for it.
# Self-contained: the person needs no .NET. Building it needs the .NET 10 SDK, on PATH or in ~\.dotnet.
param([Parameter(Mandatory)] [string]$Server)
$ErrorActionPreference = "Continue"
$source = Join-Path (Split-Path -Parent $PSScriptRoot) "island"
$dotnet = Join-Path $env:USERPROFILE ".dotnet\dotnet.exe"
if (-not (Test-Path $dotnet)) { $dotnet = (Get-Command dotnet -ErrorAction SilentlyContinue).Source }
if (-not $dotnet) { throw "the island needs the .NET 10 SDK: https://dotnet.microsoft.com/download" }
if (-not (Test-Path $Server)) { throw "no server folder at $Server" }

# A folder of its own under build\, so a publish never mixes with an older one or with bin\app.
$made = Join-Path (Split-Path -Parent $PSScriptRoot) "build\island"
if (Test-Path $made) { Remove-Item -Recurse -Force $made }
Push-Location $source
try {
    & $dotnet publish -c Release -o $made --nologo -v quiet
    if ($LASTEXITCODE -ne 0) { throw "dotnet publish failed for the island" }
} finally { Pop-Location }
if (-not (Test-Path (Join-Path $made "cuse-island.exe"))) { throw "the island was not built" }
Get-ChildItem $made -Filter *.pdb | Remove-Item -Force

$out = Join-Path $Server "island"
if (Test-Path $out) {
    if (-not (Test-Path (Join-Path $out "cuse-island.exe"))) { throw "$out is not an island folder: not touched" }
    Remove-Item -Recurse -Force $out
}
Copy-Item -Recurse $made $out
$size = (Get-ChildItem -Recurse $out | Measure-Object Length -Sum).Sum / 1MB
Write-Host ("island: {0}  ({1:N1} MB)" -f $out, $size)

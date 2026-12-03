# Minify the UI for a release: cuse/app/ui -> <OutDir> with one bundled, minified app.js, a
# minified app.css, and index.html with theme.js inlined. No source maps. The source in the repo
# stays unbundled (the dev server keeps serving it file by file).
# esbuild is one downloaded binary in packaging/tools (git-ignored), no Node project.
param([string]$OutDir = (Join-Path (Split-Path -Parent $PSScriptRoot) "build\ui-min"))
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
$ui = Join-Path $root "cuse\app\ui"
$tools = Join-Path $PSScriptRoot "tools"
$esbuild = Join-Path $tools "esbuild.exe"
$version = "0.24.2"

if (-not (Test-Path $esbuild)) {
    New-Item -ItemType Directory -Force $tools | Out-Null
    $tgz = Join-Path $tools "esbuild.tgz"
    $unpack = Join-Path $tools "unpack"
    Invoke-WebRequest "https://registry.npmjs.org/@esbuild/win32-x64/-/win32-x64-$version.tgz" -OutFile $tgz -UseBasicParsing
    New-Item -ItemType Directory -Force $unpack | Out-Null
    tar -xzf $tgz -C $unpack
    Move-Item (Join-Path $unpack "package\esbuild.exe") $esbuild
    Remove-Item -Recurse -Force $unpack, $tgz
}

if (Test-Path $OutDir) { Remove-Item -Recurse -Force $OutDir }
New-Item -ItemType Directory -Force $OutDir | Out-Null

& $esbuild (Join-Path $ui "app.js") --bundle --minify --format=esm --target=es2022 --legal-comments=none `
    "--outfile=$OutDir\app.js" --log-level=warning
if ($LASTEXITCODE -ne 0) { throw "esbuild app.js failed" }
& $esbuild (Join-Path $ui "app.css") --minify "--outfile=$OutDir\app.css" --log-level=warning
if ($LASTEXITCODE -ne 0) { throw "esbuild app.css failed" }
& $esbuild (Join-Path $ui "tokens.css") --minify "--outfile=$OutDir\tokens.css" --log-level=warning
if ($LASTEXITCODE -ne 0) { throw "esbuild tokens.css failed" }
$theme = (& $esbuild (Join-Path $ui "theme.js") --minify --log-level=warning) -join ""
if ($LASTEXITCODE -ne 0) { throw "esbuild theme.js failed" }

$html = Get-Content -Raw (Join-Path $ui "index.html")
$html = $html.Replace('<script src="theme.js"></script>', "<script>$theme</script>")
if ($html -notmatch '<script>') { throw "theme.js tag not found in index.html" }
Set-Content -Path (Join-Path $OutDir "index.html") -Value $html -Encoding utf8 -NoNewline
Get-ChildItem $OutDir | ForEach-Object { "{0,8:N0} B  {1}" -f $_.Length, $_.Name }

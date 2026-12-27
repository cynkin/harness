# Minify the UI for a release: cuse/app/ui -> <OutDir> with one bundled, minified app.js, a
# minified app.css, and index.html with theme.js inlined. No source maps. The source in the repo
# stays unbundled (the dev server keeps serving it file by file).
# esbuild is one downloaded binary in packaging/tools (git-ignored), no Node project.
# The old look (docs/designs/app-looks.md) is built the same way into <OutDir>/classic, from
# cuse/app/ui with the files of cuse/app/ui/classic laid over it.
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

function Build-Look([string]$From, [string]$To) {
    New-Item -ItemType Directory -Force $To | Out-Null
    & $esbuild (Join-Path $From "app.js") --bundle --minify --format=esm --target=es2022 --legal-comments=none `
        "--outfile=$To\app.js" --log-level=warning
    if ($LASTEXITCODE -ne 0) { throw "esbuild app.js failed ($From)" }
    foreach ($css in "app.css", "tokens.css", "look.css", "doc.css", "pdf.css") {
        & $esbuild (Join-Path $From $css) --minify "--outfile=$To\$css" --log-level=warning
        if ($LASTEXITCODE -ne 0) { throw "esbuild $css failed ($From)" }
    }
    $theme = (& $esbuild (Join-Path $From "theme.js") --minify --log-level=warning) -join ""
    if ($LASTEXITCODE -ne 0) { throw "esbuild theme.js failed ($From)" }

    # The fonts tokens.css loads (url(fonts/...)); without them the wordmark falls back to a serif.
    Copy-Item -Recurse (Join-Path $From "fonts") (Join-Path $To "fonts")

    $html = Get-Content -Raw -Encoding utf8 (Join-Path $From "index.html")
    $html = $html.Replace('<script src="theme.js"></script>', "<script>$theme</script>")
    if ($html -notmatch '<script>') { throw "theme.js tag not found in index.html ($From)" }
    Set-Content -Path (Join-Path $To "index.html") -Value $html -Encoding utf8 -NoNewline
}

Build-Look $ui $OutDir
# pdf.js (docs/designs/doc-viewer.md): loaded by its address when a PDF opens, so it is not in app.js.
# One copy: the server gives /classic/ the shared one.
New-Item -ItemType Directory -Force (Join-Path $OutDir "vendor") | Out-Null
Copy-Item -Recurse (Join-Path $ui "vendor\pdfjs") (Join-Path $OutDir "vendor\pdfjs") -ErrorAction Stop
$classic = Join-Path $ui "classic"
if (Test-Path $classic) {
    $laid = Join-Path ([IO.Path]::GetTempPath()) ("cuse-classic-" + [guid]::NewGuid().ToString("N"))
    try {
        New-Item -ItemType Directory $laid | Out-Null
        Get-ChildItem $ui | Where-Object { $_.Name -notin "classic", "dev" } | Copy-Item -Destination $laid -Recurse
        Get-ChildItem $classic | Copy-Item -Destination $laid -Recurse -Force
        Build-Look $laid (Join-Path $OutDir "classic")
    } finally { if (Test-Path $laid) { Remove-Item -Recurse -Force $laid } }
}
Get-ChildItem $OutDir -Recurse -File | ForEach-Object { "{0,8:N0} B  {1}" -f $_.Length, $_.FullName.Substring($OutDir.Length + 1) }

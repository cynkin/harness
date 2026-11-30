# Builds the phone app's debug APK (docs/designs/phone-app.md 6).
#   powershell -ExecutionPolicy Bypass -File phone\build-apk.ps1
# Needs: Node, the Android SDK in %LOCALAPPDATA%\Android\Sdk (or ANDROID_HOME), and a JDK 21
# (%LOCALAPPDATA%\cuse-build\jdk-21*, or JAVA_HOME when it is a 21). Output:
# phone\android\app\build\outputs\apk\debug\app-debug.apk
$ErrorActionPreference = "Stop"
$phone = $PSScriptRoot

if (-not $env:ANDROID_HOME) { $env:ANDROID_HOME = Join-Path $env:LOCALAPPDATA "Android\Sdk" }
if (-not (Test-Path (Join-Path $env:ANDROID_HOME "platforms"))) { throw "No Android SDK at $env:ANDROID_HOME" }
$jdk = Get-ChildItem (Join-Path $env:LOCALAPPDATA "cuse-build") -Directory -Filter "jdk-21*" -ErrorAction SilentlyContinue |
       Sort-Object Name -Descending | Select-Object -First 1
if ($jdk) { $env:JAVA_HOME = $jdk.FullName }
if (-not $env:JAVA_HOME) { throw "No JDK 21: put one in %LOCALAPPDATA%\cuse-build or set JAVA_HOME" }

$sdk = $env:ANDROID_HOME -replace '\\', '/'
[IO.File]::WriteAllText((Join-Path $phone "android\local.properties"), "sdk.dir=$sdk`n")

Push-Location $phone
try {
    if (-not (Test-Path "node_modules\@capacitor\cli")) { npm install --no-fund --no-audit; if ($LASTEXITCODE) { throw "npm install failed" } }
    node build-web.mjs; if ($LASTEXITCODE) { throw "web build failed" }
    npx cap sync android; if ($LASTEXITCODE) { throw "cap sync failed" }
    Push-Location android
    try { .\gradlew.bat assembleDebug --no-daemon -q; if ($LASTEXITCODE) { throw "gradle build failed" } }
    finally { Pop-Location }
} finally { Pop-Location }
$apk = Join-Path $phone "android\app\build\outputs\apk\debug\app-debug.apk"
Get-Item $apk | Select-Object FullName, Length, LastWriteTime

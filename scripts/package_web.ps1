$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$FrontendDir = Join-Path $RepoRoot "frontend"
$DistDir = Join-Path $RepoRoot "dist\social-dx-web"

$FlutterExe = if (Get-Command flutter -ErrorAction SilentlyContinue) { "flutter" } else { "C:\src\flutter\bin\flutter.bat" }
if (-not (Test-Path $FlutterExe) -and -not (Get-Command $FlutterExe -ErrorAction SilentlyContinue)) {
    Write-Error "Flutter SDK not found in PATH or C:\src\flutter\bin\flutter.bat."
}

Push-Location $FrontendDir
try {
    & $FlutterExe pub get
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    & $FlutterExe build web --release --no-pub
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
finally {
    Pop-Location
}

New-Item -ItemType Directory -Path $DistDir -Force | Out-Null
Copy-Item -Path (Join-Path $FrontendDir "build\web\*") -Destination $DistDir -Recurse -Force
Write-Host "Packaged Web static bundle ready at: $DistDir"

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$FrontendDir = Join-Path $RepoRoot "frontend"
$BackendDir = Join-Path $RepoRoot "backend"
$DistRoot = Join-Path $RepoRoot "dist"
$DistDir = Join-Path $DistRoot "nexfetch-windows"
$BackendDistDir = Join-Path $DistDir "backend"

$FlutterCmd = Get-Command flutter -ErrorAction SilentlyContinue
$FlutterExe = if ($FlutterCmd) { $FlutterCmd.Source } else { $null }
if (-not $FlutterExe) {
    if (Test-Path "C:\src\flutter\bin\flutter.bat") {
        $FlutterExe = "C:\src\flutter\bin\flutter.bat"
    }
    else {
        Write-Error "Flutter SDK not found in PATH or C:\src\flutter\bin\flutter.bat."
    }
}

Write-Host "Checking Windows desktop build prerequisites..."
$flutterDoctor = & $FlutterExe doctor -v 2>&1 | Out-String
if ($flutterDoctor -match "Visual Studio not installed") {
    Write-Error @"
Windows native packaging requires Visual Studio 2022 Build Tools with the 'Desktop development with C++' workload
and Windows Developer Mode enabled. Run scripts\install_windows_build_deps.ps1 in an Administrator PowerShell window.
"@
}

if (Test-Path $DistDir) {
    Remove-Item -Recurse -Force $DistDir
}
New-Item -ItemType Directory -Path $DistDir -Force | Out-Null

Write-Host "Building Flutter Windows Release..."
Push-Location $FrontendDir
try {
    & $FlutterExe pub get
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    & $FlutterExe gen-l10n
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    & $FlutterExe build windows --release
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
finally {
    Pop-Location
}

$ReleaseDir = Join-Path $FrontendDir "build\windows\x64\runner\Release"
Copy-Item -Path (Join-Path $ReleaseDir "*") -Destination $DistDir -Recurse -Force

Write-Host "Building standalone windowless backend sidecar (PyInstaller --onedir)..."
$PythonExe = Join-Path $BackendDir ".venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    Write-Error "Backend virtual environment not found at $PythonExe."
}

$PyInstallerTemp = Join-Path $DistRoot "_pyinstaller_out"
if (Test-Path $PyInstallerTemp) {
    Remove-Item -Recurse -Force $PyInstallerTemp
}
Push-Location (Join-Path $BackendDir "packaging")
try {
    & $PythonExe -m PyInstaller --clean --noconfirm --distpath $PyInstallerTemp socialdx_backend.spec
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
finally {
    Pop-Location
}

New-Item -ItemType Directory -Path $BackendDistDir -Force | Out-Null
Copy-Item -Path (Join-Path $PyInstallerTemp "social-dx-backend\*") -Destination $BackendDistDir -Recurse -Force
Remove-Item -Recurse -Force $PyInstallerTemp

Write-Host "Bundling FFmpeg and FFprobe..."
$FfmpegCmd = Get-Command ffmpeg -ErrorAction SilentlyContinue
$FfmpegPathDir = if ($FfmpegCmd) { Split-Path -Parent $FfmpegCmd.Source } else { $null }
$FfmpegSrcDir = $null
foreach ($candidate in @("C:\src\ffmpeg\bin", $FfmpegPathDir)) {
    if ($candidate -and (Test-Path (Join-Path $candidate "ffmpeg.exe")) -and (Test-Path (Join-Path $candidate "ffprobe.exe"))) {
        $FfmpegSrcDir = $candidate
        break
    }
}
if (-not $FfmpegSrcDir) {
    Write-Warning "FFmpeg/FFprobe binaries were not found; packaged app will run without adaptive merging/transcoding."
}
else {
    $FfmpegDest = Join-Path $BackendDistDir "ffmpeg"
    New-Item -ItemType Directory -Path $FfmpegDest -Force | Out-Null
    Copy-Item -Path (Join-Path $FfmpegSrcDir "ffmpeg.exe") -Destination $FfmpegDest -Force
    Copy-Item -Path (Join-Path $FfmpegSrcDir "ffprobe.exe") -Destination $FfmpegDest -Force
    Write-Host "Bundled FFmpeg from $FfmpegSrcDir -> $FfmpegDest"
}

Write-Host "Compiling Inno Setup installer..."
$IsccCandidates = @(
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
)
$IsccExe = $IsccCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
$IssPath = Join-Path $RepoRoot "installer\social_dx.iss"
if ($IsccExe -and (Test-Path $IssPath)) {
    & $IsccExe $IssPath
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    Write-Host "Installer created at: $(Join-Path $DistRoot 'NexFetch-Setup-1.0.0.exe')"
}
else {
    Write-Warning "Inno Setup (ISCC.exe) not found; skipping installer compilation."
}

Write-Host "Packaged Windows bundle ready at: $DistDir"

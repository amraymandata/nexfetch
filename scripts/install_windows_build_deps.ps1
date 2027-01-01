$ErrorActionPreference = "Stop"

Write-Host "Enabling Windows Developer Mode (symlink support for Flutter plugins)..."
$AppModelKey = "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock"
if (-not (Test-Path $AppModelKey)) {
    New-Item -Path $AppModelKey -Force | Out-Null
}
Set-ItemProperty -Path $AppModelKey -Name "AllowDevelopmentWithoutDevLicense" -Value 1 -Type DWord
Write-Host "Developer Mode registry flag set."

Write-Host "Installing Visual Studio 2022 Build Tools with C++ desktop workload..."
winget install --id Microsoft.VisualStudio.2022.BuildTools --exact `
    --accept-package-agreements --accept-source-agreements `
    --override "--wait --passive --norestart --add Microsoft.VisualStudio.Workload.VCTools --add Microsoft.VisualStudio.Component.VC.Tools.x86.x64 --add Microsoft.VisualStudio.Component.Windows11SDK.26100 --add Microsoft.VisualStudio.Component.VC.CMake.Project --includeRecommended"

if ($LASTEXITCODE -ne 0) {
    Write-Error "Visual Studio Build Tools install exited with code $LASTEXITCODE"
    exit $LASTEXITCODE
}

Write-Host "Visual Studio 2022 Build Tools and Developer Mode setup completed."

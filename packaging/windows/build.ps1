# Builds out\mcos-local-ai-VERSION-windows-setup.exe (GitHub Actions, windows-latest), or
# out\mcos-local-ai-VERSION-windows-arm64-setup.exe on a PC with an ARM processor (windows-11-arm):
# PyInstaller makes the program, Inno Setup its installer.
param([string]$Version = "0.0.0")
$ErrorActionPreference = "Stop"
$arm = [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture -eq "Arm64"
Set-Location (Resolve-Path "$PSScriptRoot\..\..")
python -m pip install --disable-pip-version-check pyinstaller pillow PyQt6 PyQt6-WebEngine cryptography numpy psutil pycdlib
if ($LASTEXITCODE -ne 0) { throw "pip failed" }
Set-Content -Path data\version -Value $Version -NoNewline

python -m PyInstaller --noconfirm --clean --distpath dist --workpath build-win packaging\windows\app.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
if ($env:MCOS_SIGN) { & $env:MCOS_SIGN "dist\MCOS AI" }

# Git (the small version that Git for Windows makes for other apps): for sending the AI's work to GitHub
$head = if ($env:GITHUB_TOKEN) { @{ Authorization = "Bearer $env:GITHUB_TOKEN" } } else { @{} }
$git = Invoke-RestMethod "https://api.github.com/repos/git-for-windows/git/releases/latest" -Headers $head -MaximumRetryCount 5 -RetryIntervalSec 10
$end = if ($arm) { "arm64" } else { "64-bit" }
$file = $git.assets | Where-Object { $_.name -match "^MinGit-[\d.]+-$end\.zip$" } | Select-Object -First 1
if (-not $file) { throw "Git for Windows has no MinGit for $end" }
$zip = Join-Path ([IO.Path]::GetTempPath()) $file.name
Invoke-WebRequest $file.browser_download_url -OutFile $zip -MaximumRetryCount 5 -RetryIntervalSec 10
if ("sha256:" + (Get-FileHash $zip).Hash.ToLower() -ne $file.digest) { throw "$($file.name) is damaged" }
Expand-Archive $zip "dist\MCOS AI\_internal\tools\git" -Force
& "dist\MCOS AI\_internal\tools\git\cmd\git.exe" --version
if ($LASTEXITCODE -ne 0) { throw "Git doesn't start" }
$iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
if (-not (Test-Path $iscc)) { choco install innosetup -y --no-progress }
$for = if ($arm) { "/DArm64" } else { "/DX64" }
$sign = if ($env:MCOS_ISCC) { @("/DSign", $env:MCOS_ISCC) } else { @() }
& $iscc @sign "/DAppVersion=$Version" $for packaging\windows\app.iss
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }
Get-ChildItem out

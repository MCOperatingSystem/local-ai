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
$iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
if (-not (Test-Path $iscc)) { choco install innosetup -y --no-progress }
$for = if ($arm) { "/DArm64" } else { "/DX64" }
& $iscc "/DAppVersion=$Version" $for packaging\windows\app.iss
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }
Get-ChildItem out

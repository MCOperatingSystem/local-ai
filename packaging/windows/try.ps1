# Installs the built installer, opens the app like a person would, and removes it again.
$ErrorActionPreference = "Stop"
# a real window: the tests before this run without one
$env:QT_QPA_PLATFORM = $env:QTWEBENGINE_CHROMIUM_FLAGS = $null
$setup = Get-ChildItem out\*-setup.exe | Select-Object -First 1
$p = Start-Process $setup.FullName "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /LOG=$env:RUNNER_TEMP\setup.log" -PassThru
# (-Wait would also wait for the bridge that the installer starts, which never ends)
$null = $p.Handle
if (-not $p.WaitForExit(600000)) { Get-Content "$env:RUNNER_TEMP\setup.log"; throw "the installer didn't end" }
if ($p.ExitCode -ne 0) { Get-Content "$env:RUNNER_TEMP\setup.log"; throw "the installer failed: $($p.ExitCode)" }
$app = "$env:LOCALAPPDATA\Programs\MCOS AI"
if (-not (Test-Path "$app\MCOS AI.exe")) { $app = "$env:ProgramFiles\MCOS AI" }
# the games' bridge answers right after installing
for ($i = 0; $i -lt 30; $i++) { try { $r = Invoke-RestMethod http://127.0.0.1:11450/v1/status; break } catch { Start-Sleep 1 } }
if (-not $r) { throw "the games' bridge doesn't answer" }
Write-Host "Bridge: $($r | ConvertTo-Json -Compress)"
$p = Start-Process "$app\MCOS AI.exe" -PassThru
$title = ""
for ($i = 0; $i -lt 60 -and -not $title; $i++) { Start-Sleep 1; $p.Refresh(); $title = $p.MainWindowTitle }
Start-Sleep 8
$p.Refresh()
# a look at it, in the log of pull requests (base64 of a .jpg)
if ($env:GITHUB_EVENT_NAME -eq "pull_request") {
  Add-Type -AssemblyName System.Windows.Forms, System.Drawing
  $b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
  $bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height
  [System.Drawing.Graphics]::FromImage($bmp).CopyFromScreen(0, 0, 0, 0, $bmp.Size)
  $bmp.Save("$env:RUNNER_TEMP\look.jpg", [System.Drawing.Imaging.ImageFormat]::Jpeg)
  "PICTURE " + [Convert]::ToBase64String([IO.File]::ReadAllBytes("$env:RUNNER_TEMP\look.jpg"))
}
if ($p.HasExited) { throw "the app closed by itself: $($p.ExitCode)" }
Write-Host "Window: $($p.MainWindowTitle)"
if ($p.MainWindowTitle -notlike "*MCOS AI*") { throw "the app's window didn't open" }
taskkill /F /T /PID $p.Id
Start-Sleep 2
$p = Start-Process "$app\unins000.exe" "/VERYSILENT /SUPPRESSMSGBOXES" -PassThru -Wait
if ($p.ExitCode -ne 0) { throw "removing it failed" }
Write-Host "Installed, opened and removed."
exit 0

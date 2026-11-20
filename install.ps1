<#
.SYNOPSIS
  Install Interview Explorer on this Windows computer.

.DESCRIPTION
  Double-click "Install Interview Explorer" in this folder to run it. It installs uv and Ollama
  when they are missing, sets up Python, adds shortcuts, then opens the app on its Setup page,
  where the models for this computer are chosen, downloaded and tested.

  With any option, the models are set up in this window instead, for scripted installs:

    powershell -ExecutionPolicy Bypass -File install.ps1 -Yes

  Running it again is safe. Finished steps and downloads are reused.

.PARAMETER DryRun
  Show what the setup would do. Nothing is installed, downloaded or changed.
.PARAMETER Yes
  Answer yes to every question.
.PARAMETER Reset
  Return every model to the recommendation for this hardware.
.PARAMETER AnswerModel
  Ollama model to use for answers, for example gemma4:26b.
.PARAMETER InConsole
  Set up the models in this window instead of the browser.
#>
param([switch]$DryRun, [switch]$Yes, [switch]$Reset, [string]$AnswerModel, [switch]$InConsole)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$env:PYTHONIOENCODING = "utf-8"
Set-Location -LiteralPath $PSScriptRoot
$scripted = $DryRun -or $Yes -or $Reset -or $AnswerModel -or $InConsole
$MinFreeGB = 10

function Step($text) { Write-Host ""; Write-Host "== $text" -ForegroundColor Cyan }
function Ask($question) {
  if ($Yes -or -not $scripted) { return $true }  # a double-click run asked once, at the start
  $answer = Read-Host "$question [Y/n]"
  return ($answer -eq "" -or $answer -match '^(y|yes|o|oui)$')
}
function Has($command) { return [bool](Get-Command $command -ErrorAction SilentlyContinue) }
function Download($url, $file) {
  if (Has curl.exe) { curl.exe -L --fail --progress-bar -o $file $url; if ($LASTEXITCODE -ne 0) { throw "download failed" } }
  else { $ProgressPreference = "SilentlyContinue"; Invoke-WebRequest $url -OutFile $file }
}

Write-Host "Interview Explorer setup" -ForegroundColor Cyan
if ($DryRun) { Write-Host "Dry run. Nothing will be installed, downloaded or changed." -ForegroundColor Yellow }
if (-not $scripted) {
  Write-Host ""
  Write-Host "This sets up Interview Explorer for your Windows account. When they are missing, it installs"
  Write-Host "uv (it manages Python) and Ollama (it runs the answer model), both free. Then it downloads"
  Write-Host "about 3 GB of Python packages, which takes 5 to 20 minutes. The models come next, in your browser."
  Write-Host ""
  Read-Host "Press Enter to start, or close this window to cancel" | Out-Null
}

# Files from a downloaded zip carry a mark that makes Windows warn before each script runs.
Get-ChildItem -LiteralPath $PSScriptRoot -File | Unblock-File -ErrorAction SilentlyContinue

Step "Checking free disk space"
$systemDrive = $env:SystemDrive.TrimEnd(":")
$freeGB = [math]::Round((Get-PSDrive -Name $systemDrive).Free / 1GB, 1)
Write-Host "$freeGB GB free on drive $($env:SystemDrive)"
if ($freeGB -lt $MinFreeGB -and -not $DryRun) {
  Write-Host "The setup needs at least $MinFreeGB GB free on drive $($env:SystemDrive), and the models 10 to 25 GB more." -ForegroundColor Yellow
  Write-Host "Free some space there (empty the Recycle Bin, remove large files you no longer need), then run the setup again."
  exit 1
}

Step "Checking tools"
$uvDir = Join-Path $env:USERPROFILE ".local\bin"
if (-not (Has uv) -and (Test-Path (Join-Path $uvDir "uv.exe"))) { $env:Path = "$uvDir;$env:Path" }
if (-not (Has uv)) {
  Write-Host "uv (the Python package manager) is not installed."
  if ($DryRun) { Write-Host "Would install uv from astral.sh." }
  elseif (Ask "Install uv now?") {
    Write-Host "Installing uv"
    powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
    $env:Path = "$uvDir;$env:Path"
    if (-not (Has uv)) { Write-Host "uv did not install. Check the internet connection and run the setup again."; exit 1 }
  }
  else { Write-Host "The setup needs uv. Stopping."; exit 1 }
}
if (Has uv) { Write-Host "uv        $(uv --version)" }

$ollamaDir = Join-Path $env:LOCALAPPDATA "Programs\Ollama"
if (-not (Has ollama) -and (Test-Path (Join-Path $ollamaDir "ollama.exe"))) { $env:Path = "$ollamaDir;$env:Path" }
if (-not (Has ollama)) {
  Write-Host "Ollama (it runs the answer model) is not installed."
  if ($DryRun) { Write-Host "Would install Ollama with winget, or with the installer from ollama.com." }
  elseif (Ask "Install Ollama now?") {
    Write-Host "Installing Ollama (about 1 GB)"
    $installed = $false
    if (Has winget) {
      winget install --id Ollama.Ollama -e --silent --accept-source-agreements --accept-package-agreements
      $installed = Test-Path (Join-Path $ollamaDir "ollama.exe")
    }
    if (-not $installed) {
      $setup = Join-Path $env:TEMP "OllamaSetup.exe"
      Download "https://ollama.com/download/OllamaSetup.exe" $setup
      Start-Process $setup -ArgumentList "/SILENT", "/NORESTART" -Wait
    }
    $env:Path = "$ollamaDir;$env:Path"
    if (-not (Has ollama)) { Write-Host "Ollama did not install. Install it from https://ollama.com/download and run this setup again."; exit 1 }
  }
  else { Write-Host "The setup needs Ollama. Stopping."; exit 1 }
}
if (Has ollama) { Write-Host "Ollama    $((ollama --version 2>$null) -join ' ')" }

# Ollama's model server keeps copies of recent prompts in memory, up to 8 GB, which can fill a 32 GB
# computer during long tasks. LLAMA_ARG_CACHE_RAM=0 turns the copies off for this account.
Step "Ollama memory setting"
$cacheVar = "LLAMA_ARG_CACHE_RAM"
$cacheValue = [Environment]::GetEnvironmentVariable($cacheVar, "User")
if ($null -ne $cacheValue) {
  Write-Host "$cacheVar is set to $cacheValue for this account."
}
elseif ($DryRun) {
  Write-Host "Would set $cacheVar=0 for this account, so Ollama keeps no copies of recent prompts in memory."
}
else {
  [Environment]::SetEnvironmentVariable($cacheVar, "0", "User")
  $cacheValue = "0"
  Write-Host "Set $cacheVar=0 for this account. Ollama keeps no copies of recent prompts in memory, which saves up to 8 GB."
  $running = @(Get-Process -Name "ollama app", "ollama" -ErrorAction SilentlyContinue)
  if ($running.Count) {
    Write-Host "Restarting Ollama so it uses the setting"
    $env:LLAMA_ARG_CACHE_RAM = $cacheValue
    $running | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
    $trayApp = Join-Path $ollamaDir "ollama app.exe"
    # Ollama's own folder as working directory, so the running Ollama keeps no hold on this folder.
    if (Test-Path $trayApp) { Start-Process -FilePath $trayApp -WorkingDirectory $ollamaDir }
  }
}
if ($null -ne $cacheValue) { $env:LLAMA_ARG_CACHE_RAM = $cacheValue }  # an Ollama started from here inherits it

Step "Setting up Python (the first run downloads about 3 GB, mostly PyTorch)"
if ($DryRun) { Write-Host "Would run: uv sync --no-dev" }
else {
  uv sync --no-dev
  if ($LASTEXITCODE -ne 0) { Write-Host "Python setup failed. Check the internet connection and run the setup again."; exit 1 }
}
if (-not (Test-Path "frontend\dist\index.html")) {
  Write-Host "The web interface (frontend\dist) is missing from this folder. Use the full release zip." -ForegroundColor Yellow
}

Step "Shortcuts"
$target = Join-Path $PSScriptRoot "Start Interview Explorer.bat"
$links = @(
  (Join-Path ([Environment]::GetFolderPath("Desktop")) "Interview Explorer.lnk"),
  (Join-Path ([Environment]::GetFolderPath("Programs")) "Interview Explorer.lnk")
)
foreach ($link in $links) {
  if ($DryRun) { Write-Host "Would create $link"; continue }
  $shell = New-Object -ComObject WScript.Shell
  $shortcut = $shell.CreateShortcut($link)
  $shortcut.TargetPath = $target
  $shortcut.WorkingDirectory = $PSScriptRoot
  $shortcut.Description = "Start Interview Explorer"
  $shortcut.Save()
  Write-Host "Created $link"
}

if ($scripted) {
  Step "Choosing models for this computer"
  $pyArgs = @()
  if ($DryRun) { $pyArgs += "--dry-run" }
  if ($Yes) { $pyArgs += "--yes" }
  if ($Reset) { $pyArgs += "--reset" }
  if ($AnswerModel) { $pyArgs += @("--answer-model", $AnswerModel) }
  if ($DryRun -and -not (Test-Path ".venv")) { Write-Host "The model plan appears once Python is set up." }
  else {
    uv run --no-dev python -m backend.install @pyArgs
    if ($LASTEXITCODE -ne 0 -and -not $DryRun) { exit $LASTEXITCODE }
  }
  Write-Host ""
  if ($DryRun) { Write-Host "Dry run finished." -ForegroundColor Green }
  else { Write-Host "Done. Double-click 'Interview Explorer' on the desktop to start the app." -ForegroundColor Green }
  exit 0
}

Step "Opening the app"
Start-Process -FilePath $target -WorkingDirectory $PSScriptRoot
Write-Host ""
Write-Host "The first part is done. A new window starts the app, and the browser opens on the Setup page," -ForegroundColor Green
Write-Host "where the models for this computer download. Keep that new window open while you use the app." -ForegroundColor Green
Write-Host "Next time, start the app with the Interview Explorer shortcut on the desktop or in the Start menu."
Start-Sleep -Seconds 8
exit 0

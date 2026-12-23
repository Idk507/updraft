# Start Updraft.
#   .\run.ps1                 It acts: terminal commands, files, apps, clicking and typing, and asks before
#                             anything that cannot be undone. Add -Watch to only suggest.
#   .\run.ps1 -Demo -Drive    opens the test app and lets Updraft click and type in it
#   .\run.ps1 -Drive          terminal commands, files, VS Code, web search in Chrome, and clicking in Notepad.
#                             It works in the folder %USERPROFILE%\UpdraftWorkspace and asks before risky steps.
# While it runs: hold Ctrl+Alt+U and speak, let go to send. Tap Ctrl+Alt+U to type. Closing the bar leaves it in the tray.
param([switch]$Watch, [switch]$Drive, [switch]$Demo, [string]$Task = "")
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    Write-Host "First run: installing..."
    Push-Location $root
    uv sync --all-packages
    Pop-Location
}
if (-not $env:NVIDIA_API_KEY) {
    $env:NVIDIA_API_KEY = [Environment]::GetEnvironmentVariable("NVIDIA_API_KEY", "User")
}
$arguments = @("-m", "updraft_host")
$arguments += @("--mode", $(if ($Watch) { "watch" } else { "drive" }))
if ($Demo) { $arguments += "--demo" }
if ($Task) { $arguments += @("--task", $Task) }
& $python @arguments

# Build Updraft for people who do not have Python.
#   .\packaging\build.ps1              dist\Updraft\Updraft.exe, and dist\UpdraftSetup.exe if Inno Setup 6 is installed
#   .\packaging\build.ps1 -NoInstaller  only the folder with the .exe
# Everything it downloads or writes stays in .\build and .\dist. It does not change the project's own environment.
param([switch]$NoInstaller)
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot
$build = Join-Path $root "build"
$dist = Join-Path $root "dist"
$venv = Join-Path $build "venv"
$python = Join-Path $venv "Scripts\python.exe"

function Assert-Ok([string]$what) {
    if ($LASTEXITCODE -ne 0) { throw "$what failed (exit code $LASTEXITCODE)" }
}

Push-Location $root
try {
    if (-not (Test-Path $python)) {
        uv venv $venv --python 3.12
        Assert-Ok "Creating the build environment"
    }
    uv pip install --python $python --reinstall-package updraft --reinstall-package updraft-host `
        --reinstall-package updraft-protocol ./shared ./host ./engine "pyinstaller>=6.10,<7"
    Assert-Ok "Installing into the build environment"

    $icon = Join-Path $build "updraft.ico"
    & $python (Join-Path $PSScriptRoot "make_icon.py") $icon
    Assert-Ok "Drawing the icon"

    $env:UPDRAFT_ICON = $icon
    & $python -m PyInstaller --noconfirm --log-level WARN --distpath $dist --workpath (Join-Path $build "pyinstaller") `
        (Join-Path $PSScriptRoot "updraft.spec")
    Assert-Ok "PyInstaller"
    Write-Host "Built $dist\Updraft\Updraft.exe"

    if ($NoInstaller) { return }
    $iscc = @(
        (Get-Command iscc -ErrorAction SilentlyContinue).Source,
        "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
        "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
        "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
    ) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
    if (-not $iscc) {
        Write-Host "Inno Setup 6 is not installed, so there is no UpdraftSetup.exe. To get it:"
        Write-Host "  winget install JRSoftware.InnoSetup"
        return
    }
    $version = (Select-String -Path (Join-Path $root "host\pyproject.toml") -Pattern '^version = "(.+)"').Matches[0].Groups[1].Value
    & $iscc /Q "/DVersion=$version" "/DIcon=$icon" (Join-Path $PSScriptRoot "updraft.iss")
    Assert-Ok "Inno Setup"
    Write-Host "Built $dist\UpdraftSetup.exe"
}
finally {
    Pop-Location
}

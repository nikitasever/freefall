#requires -Version 5.1
[CmdletBinding()]
param(
    [switch]$WithVoice
)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$venv = Join-Path $root ".venv"
$venvPython = Join-Path $venv "Scripts\python.exe"

function Test-PythonVersion([string]$command, [string[]]$prefix) {
    # Windows PowerShell 5.1 turns a native command's stderr into a terminating
    # error under `$ErrorActionPreference = "Stop"`, even behind `2>$null`, so a
    # probe for a runtime that is simply not installed aborted the whole script
    # instead of falling through to the next candidate. Swallow it and answer
    # from the exit code only.
    $ok = $false
    try {
        & $command @prefix -c "import sys; raise SystemExit(sys.version_info < (3, 11))" 2>$null | Out-Null
        $ok = ($LASTEXITCODE -eq 0)
    }
    catch {
        $ok = $false
    }
    return $ok
}

$pythonCommand = $null
$pythonPrefix = @()
$launcher = Get-Command py -ErrorAction SilentlyContinue
if ($launcher) {
    foreach ($version in @("3.13", "3.12", "3.11")) {
        $candidate = @("-$version")
        if (Test-PythonVersion $launcher.Source $candidate) {
            $pythonCommand = $launcher.Source
            $pythonPrefix = $candidate
            break
        }
    }
}
if (-not $pythonCommand) {
    $python = Get-Command python -ErrorAction SilentlyContinue
    if ($python -and (Test-PythonVersion $python.Source @())) {
        $pythonCommand = $python.Source
    }
}
if (-not $pythonCommand) {
    throw "Python 3.11 or newer is required. Install it from python.org and rerun scripts\install.ps1."
}

if (-not (Test-Path $venvPython)) {
    Write-Host "Creating the project environment..."
    & $pythonCommand @pythonPrefix -m venv $venv
    if ($LASTEXITCODE -ne 0) { throw "Could not create .venv." }
}

Push-Location $root
try {
    Write-Host "Installing the Python brain..."
    $extra = if ($WithVoice) { ".[voice]" } else { "." }
    & $venvPython -m pip install --disable-pip-version-check -e $extra
    if ($LASTEXITCODE -ne 0) { throw "Python dependency installation failed." }

    $cargo = Get-Command cargo -ErrorAction SilentlyContinue
    if (-not $cargo) {
        throw "Rust is required to build the native Windows client. Install rustup from https://rustup.rs/ and rerun."
    }
    # rustup's default Windows toolchain is x86_64-pc-windows-msvc and links with
    # link.exe. rustup cannot provide it: it comes with "Build Tools for Visual
    # Studio" (Desktop development with C++ and a Windows SDK). Say so here
    # rather than letting cargo fail minutes later with "linker `link.exe` not
    # found".
    if (-not (Get-Command link.exe -ErrorAction SilentlyContinue)) {
        Write-Warning ("link.exe was not found. The MSVC Rust target needs " +
            "'Build Tools for Visual Studio' (Desktop development with C++ plus a Windows SDK): " +
            "https://visualstudio.microsoft.com/visual-cpp-build-tools/ . " +
            "Without it the build below stops with: error: linker `link.exe` not found.")
    }
    Write-Host "Building the native Windows client..."
    & $cargo.Source build --locked --release --manifest-path (Join-Path $root "clients\Cargo.toml") -p freefall-windows
    if ($LASTEXITCODE -ne 0) { throw "The native Windows client build failed." }
}
finally {
    Pop-Location
}

Write-Host ""
Write-Host "Freefall is installed in this source checkout."
Write-Host "Brain:  $venv\Scripts\freefall.exe"
Write-Host "Client: $root\clients\target\release\freefall-windows.exe"
Write-Host "Desktop UI: $PSScriptRoot\freefall-windows.cmd"
if ($WithVoice) {
    Write-Host "Voice input: installed; run 'freefall doctor --check-microphone' to test the default device."
} else {
    Write-Host "Optional voice input: rerun with -WithVoice."
}
Write-Host "This builds from source; it does not install an MSI or sign binaries."

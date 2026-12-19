#requires -Version 5.1
param([switch]$Probe, [switch]$Check)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$env:PYTHONPATH = Join-Path $root "src"
$env:CARGO_TARGET_DIR = Join-Path $root "clients\target"
$brain = $root
if (!(Test-Path "$root\runtime\python.exe") -and !(Test-Path "$root\.venv\Scripts\python.exe")) {
    if ($env:FREEFALL_BRAIN) {
        $brain = $env:FREEFALL_BRAIN
    } elseif (Test-Path -LiteralPath "$root\.git" -PathType Leaf) {
        # Git worktrees can share the main checkout's interpreter.
        $gitdir = [IO.File]::ReadAllText("$root\.git").Trim()
        if ($gitdir -match '^gitdir: (.+)[/\\]\.git[/\\]worktrees[/\\][^/\\]+$') {
            $brain = $Matches[1]
        }
    }
}
if ($Probe) {
    & "$brain\runtime\python.exe" "$PSScriptRoot\check_notepad.py"
    exit $LASTEXITCODE
}
if (-not $env:FREEFALL_PROVIDER -and ($env:GEMINI_API_KEY -or $env:GOOGLE_API_KEY)) {
    $env:FREEFALL_PROVIDER = "gemini:gemini-3.5-flash-lite"
}
& "$PSScriptRoot\freefall-windows.ps1" -Root $root -BrainRoot $brain -Check:$Check

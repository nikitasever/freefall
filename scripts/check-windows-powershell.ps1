#requires -Version 5.1
$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$files = @(
    "scripts/check-windows-powershell.ps1",
    "scripts/install.ps1",
    "scripts/freefall-windows.ps1",
    "scripts/windows-native-fixture.ps1",
    "scripts/windows-native-smoke.ps1"
)

foreach ($file in $files) {
    $path = Join-Path $root $file
    $tokens = $null
    $errors = $null
    [System.Management.Automation.Language.Parser]::ParseFile(
        $path,
        [ref]$tokens,
        [ref]$errors
    ) | Out-Null
    if ($errors.Count -gt 0) {
        $errors | ForEach-Object { Write-Error "$file`: $_" }
    }
}

Write-Host "Windows PowerShell scripts parse cleanly."

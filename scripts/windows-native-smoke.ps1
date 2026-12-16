#requires -Version 5.1
[CmdletBinding()]
param(
    # $PSScriptRoot is empty inside a param() default in Windows PowerShell
    # 5.1, so the default client path is resolved in the body instead.
    [string]$ClientPath = ""
)

$ErrorActionPreference = "Stop"
if ([string]::IsNullOrWhiteSpace($ClientPath)) {
    $ClientPath = Join-Path $PSScriptRoot "..\clients\target\release\freefall-windows.exe"
}
$client = (Resolve-Path $ClientPath).Path
$fixture = Join-Path $PSScriptRoot "windows-native-fixture.ps1"
$powershell = Join-Path $env:WINDIR "System32\WindowsPowerShell\v1.0\powershell.exe"
$arguments = '-NoProfile -STA -ExecutionPolicy Bypass -File "' + $fixture + '"'
$fixtureProcess = Start-Process -FilePath $powershell -ArgumentList $arguments -PassThru

try {
    Start-Sleep -Seconds 2
    $elements = & $client elements "$($fixtureProcess.Id)"
    if ($LASTEXITCODE -ne 0) {
        throw "The native UI Automation diagnostic failed."
    }
    if (($elements -join "`n") -notmatch "Query" -or ($elements -join "`n") -notmatch "Search") {
        throw "The fixture query field or Search button was not exposed through UI Automation."
    }

    $capture = & $client capture-smoke
    if ($LASTEXITCODE -ne 0) {
        throw "The native Windows.Graphics.Capture diagnostic failed."
    }
    $capture
    Write-Host "Native Windows smoke test passed; no frame was saved or sent."
}
finally {
    if (-not $fixtureProcess.HasExited) {
        Stop-Process -Id $fixtureProcess.Id -Force
    }
}

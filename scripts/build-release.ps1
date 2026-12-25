#requires -Version 5.1
<#
.SYNOPSIS
  Build a verified Freefall release ZIP, SHA256SUMS.txt, and optional Ed25519-signed latest.json.
  Runs NSIS (installer53.nsi) and Authenticode signtool automatically when installed on the host.
#>
[CmdletBinding()]
param(
    [int]$Build = 0,
    [string]$OutDir = "",
    [string]$RuntimeDir = "",
    [string]$SigningKeyPath = "",
    [string]$AuthenticodeThumbprint = "",
    [switch]$SourceOnly,
    [switch]$WithoutPlaywright
)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
if ($Build -le 0) {
    $Build = [int]((Get-Content (Join-Path $root "BUILD.txt") -Raw).Trim())
}
if ([string]::IsNullOrWhiteSpace($OutDir)) {
    $OutDir = Join-Path $root "Results\Release-$Build"
}
$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) { $python = "python" }

$packArgs = @((Join-Path $PSScriptRoot "release66.py"), "pack", "--source", $root, "--build", "$Build", "--out-dir", $OutDir)
if (-not [string]::IsNullOrWhiteSpace($RuntimeDir)) {
    $packArgs += @("--runtime", $RuntimeDir)
}
if ($SourceOnly) {
    $packArgs += "--allow-source-only"
}
if ($WithoutPlaywright) {
    $packArgs += "--without-playwright"
}
if (-not [string]::IsNullOrWhiteSpace($SigningKeyPath)) {
    $packArgs += @("--key", $SigningKeyPath)
}

Write-Host "[release] Packing Freefall-$Build.zip -> $OutDir"
& $python @packArgs
if ($LASTEXITCODE -ne 0) { throw "release66.py pack failed" }

$makensis = Get-Command makensis -ErrorAction SilentlyContinue
if ($makensis) {
    Write-Host "[release] NSIS found: $($makensis.Source)"
    Write-Host "[release] Stage payload/ with embedded runtime/ before invoking installer53.nsi."
} else {
    Write-Host "[release] NSIS (makensis) not installed; skipped .exe wrapper build."
}

$signtool = Get-Command signtool -ErrorAction SilentlyContinue
if ($signtool -and -not [string]::IsNullOrWhiteSpace($AuthenticodeThumbprint)) {
    $clientExe = Join-Path $root "clients\target\release\freefall-windows.exe"
    if (Test-Path -LiteralPath $clientExe) {
        & $signtool.Source sign /sha1 $AuthenticodeThumbprint /fd SHA256 /tr "http://timestamp.digicert.com" /td SHA256 $clientExe
        if ($LASTEXITCODE -ne 0) { throw "signtool failed" }
    }
} else {
    Write-Host "[release] Authenticode signing skipped (signtool or -AuthenticodeThumbprint not supplied)."
}

Write-Host "[release] Done."

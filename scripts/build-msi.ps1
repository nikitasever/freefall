#requires -Version 5.1
<#
.SYNOPSIS
    Builds the Freefall Windows Installer (MSI) package with the WiX Toolset v3.

.DESCRIPTION
    Stages the native Windows client and its desktop launcher into a clean
    staging directory, compiles scripts\freefall-msi.wxs with candle.exe and
    links Freefall.msi with light.exe.

    Everything this script produces lives under parameters the caller controls
    (by default E:\dev\ff-dist\... and E:\dev\wix\bin); nothing is written to
    C:\Program Files, %LOCALAPPDATA% or %TEMP%.

    WiX Toolset v3 binaries (no installer needed) come from:
      https://github.com/wixtoolset/wix3/releases/download/wix314rtm/wix314-binaries.zip
    (fallback: wix311-binaries.zip from https://github.com/wixtoolset/wix3/releases)

    Windows PowerShell 5.1 turns a native command's stderr into a terminating
    NativeCommandError under `$ErrorActionPreference = "Stop"`, so every native
    invocation goes through Invoke-Native: it swallows that trap and answers
    from $LASTEXITCODE, exactly like scripts\install.ps1 does.

.EXAMPLE
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\build-msi.ps1

.EXAMPLE
    powershell.exe -File scripts\build-msi.ps1 -ProductVersion 0.2.0 -OutFile E:\dev\ff-dist\Freefall-0.2.0.msi
#>
[CmdletBinding()]
param(
    # $PSScriptRoot is empty inside a param() default in Windows PowerShell 5.1,
    # so relative paths are anchored to the script directory in the body below.
    [string]$RepoRoot = "..\",
    [string]$StagingDir = "E:\dev\ff-dist\staging",
    [string]$OutFile = "E:\dev\ff-dist\Freefall.msi",
    [string]$WixDir = "E:\dev\wix\bin",
    [string]$ProductVersion = "0.1.0",
    [string]$ClientExe = "",
    [string]$SignThumbprint = "",
    [string]$TempDir = "E:\dev\ff-dist\temp",
    [switch]$NoUi
)

$ErrorActionPreference = "Stop"

function Write-Step([string]$message) {
    Write-Host ""
    Write-Host ("==> " + $message) -ForegroundColor Cyan
}

function Fail([string]$message) {
    Write-Host ""
    Write-Host ("ERROR: " + $message) -ForegroundColor Red
    exit 1
}

function Invoke-Native {
    # Runs a native tool and returns its exit code plus combined output. The
    # try/catch exists because Windows PowerShell 5.1 promotes a native tool's
    # stderr to a terminating NativeCommandError when $ErrorActionPreference is
    # "Stop"; the exit code in $LASTEXITCODE is the only trustworthy verdict.
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [string]$Label = ""
    )
    $text = New-Object System.Text.StringBuilder
    $code = -1
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $lines = & $FilePath @Arguments 2>&1
        if ($null -ne $lines) {
            foreach ($line in @($lines)) {
                [void]$text.AppendLine([string]$line)
            }
        }
        $code = $LASTEXITCODE
    }
    catch {
        [void]$text.AppendLine($_.Exception.Message)
        $code = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $previous
    }
    if ($null -eq $code) { $code = -1 }
    if (-not [string]::IsNullOrWhiteSpace($Label)) {
        Write-Host ("    [{0}] exit code {1}" -f $Label, $code) -ForegroundColor DarkGray
    }
    return New-Object PSObject -Property @{ ExitCode = [int]$code; Output = $text.ToString() }
}

function Resolve-AbsolutePath {
    # Resolves a path that may be relative against a base directory and
    # normalizes it to a full path. Unlike Resolve-Path it tolerates a target
    # that does not exist yet.
    param(
        [string]$Path,
        [string]$BaseDir
    )
    if ([string]::IsNullOrWhiteSpace($Path)) { return "" }
    $candidate = $Path
    if (-not [System.IO.Path]::IsPathRooted($candidate)) {
        $candidate = Join-Path $BaseDir $candidate
    }
    return [System.IO.Path]::GetFullPath($candidate)
}

function Test-PathIsSafeToClear {
    # Refuses to recursively delete a drive root, the repository, the WiX
    # toolset or anything that contains them.
    param(
        [string]$FullPath,
        [string[]]$Protected
    )
    if ([string]::IsNullOrWhiteSpace($FullPath)) { return $false }
    $full = $FullPath.TrimEnd('\')
    if ($full -notmatch '^[A-Za-z]:\\') { return $false }
    $driveRoot = [System.IO.Path]::GetPathRoot($full).TrimEnd('\')
    if ($full -ieq $driveRoot) { return $false }
    foreach ($item in $Protected) {
        if ([string]::IsNullOrWhiteSpace($item)) { continue }
        $protectedPath = $item.TrimEnd('\')
        if ($full -ieq $protectedPath) { return $false }
        if ($protectedPath.StartsWith(($full + '\'), [System.StringComparison]::OrdinalIgnoreCase)) {
            return $false
        }
    }
    return $true
}

function Get-FileSha256([string]$Path) {
    $hash = Get-FileHash -LiteralPath $Path -Algorithm SHA256
    return $hash.Hash
}

# ---------------------------------------------------------------------------
# 0. Resolve every path up front so later steps only deal with full paths.
# ---------------------------------------------------------------------------
$scriptRoot = $PSScriptRoot
if ([string]::IsNullOrWhiteSpace($scriptRoot)) {
    $scriptRoot = (Get-Location).Path
}

$repoRootFull = Resolve-AbsolutePath -Path $RepoRoot -BaseDir $scriptRoot
if (-not (Test-Path -LiteralPath $repoRootFull -PathType Container)) {
    Fail ("Repository root not found: " + $repoRootFull)
}
$wxsPath = Join-Path $repoRootFull "scripts\freefall-msi.wxs"
if (-not (Test-Path -LiteralPath $wxsPath -PathType Leaf)) {
    Fail ("WiX source not found: " + $wxsPath)
}

$wixDirFull = Resolve-AbsolutePath -Path $WixDir -BaseDir (Get-Location).Path
$stagingFull = Resolve-AbsolutePath -Path $StagingDir -BaseDir (Get-Location).Path
$tempFull = Resolve-AbsolutePath -Path $TempDir -BaseDir (Get-Location).Path
$outFileFull = Resolve-AbsolutePath -Path $OutFile -BaseDir (Get-Location).Path

if ([string]::IsNullOrWhiteSpace($ClientExe)) {
    # A build with CARGO_TARGET_DIR elsewhere never writes into clients\target, so
    # that folder can silently hold yesterday's executable. Consider every known
    # output directory and package the newest build instead of guessing.
    $clientCandidates = @()
    if (-not [string]::IsNullOrWhiteSpace($env:CARGO_TARGET_DIR)) {
        $clientCandidates += (Join-Path $env:CARGO_TARGET_DIR "release\freefall-windows.exe")
    }
    $clientCandidates += (Join-Path $repoRootFull "clients\target\release\freefall-windows.exe")
    $existingClients = @($clientCandidates | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf })
    if ($existingClients.Count -eq 0) {
        $clientExeFull = $clientCandidates[0]
    }
    elseif ($existingClients.Count -eq 1) {
        $clientExeFull = $existingClients[0]
    }
    else {
        $newestClient = $existingClients |
            Sort-Object { (Get-Item -LiteralPath $_).LastWriteTimeUtc } -Descending |
            Select-Object -First 1
        Write-Host ("    note: " + $existingClients.Count + " candidate client builds were found; packaging the newest one.")
        foreach ($otherClient in $existingClients) {
            if ($otherClient -ne $newestClient) {
                Write-Host ("          ignored (older): " + $otherClient + "  " +
                    (Get-Item -LiteralPath $otherClient).LastWriteTime)
            }
        }
        $clientExeFull = $newestClient
    }
}
else {
    $clientExeFull = Resolve-AbsolutePath -Path $ClientExe -BaseDir (Get-Location).Path
}

Write-Host "Freefall MSI build"
Write-Host ("    Repository:     " + $repoRootFull)
Write-Host ("    WiX toolset:    " + $wixDirFull)
Write-Host ("    Client exe:     " + $clientExeFull)
Write-Host ("    Staging dir:    " + $stagingFull)
Write-Host ("    Temp dir:       " + $tempFull)
Write-Host ("    Output MSI:     " + $outFileFull)
Write-Host ("    ProductVersion: " + $ProductVersion)

# ---------------------------------------------------------------------------
# 1. WiX Toolset v3 (candle.exe + light.exe).
# ---------------------------------------------------------------------------
Write-Step "Validating the WiX Toolset"
$candle = Join-Path $wixDirFull "candle.exe"
$light = Join-Path $wixDirFull "light.exe"
$wixUiExtension = Join-Path $wixDirFull "WixUIExtension.dll"
$missingTools = @()
if (-not (Test-Path -LiteralPath $candle -PathType Leaf)) { $missingTools += $candle }
if (-not (Test-Path -LiteralPath $light -PathType Leaf)) { $missingTools += $light }
if ($missingTools.Count -gt 0) {
    Write-Host "The WiX Toolset v3 compiler and linker were not found:" -ForegroundColor Red
    foreach ($tool in $missingTools) { Write-Host ("    missing: " + $tool) -ForegroundColor Red }
    Write-Host ""
    Write-Host "Download the WiX v3 binaries zip (no installer) and extract it into that folder:"
    Write-Host "    https://github.com/wixtoolset/wix3/releases/download/wix314rtm/wix314-binaries.zip"
    Write-Host "(fallback for v3.11: https://github.com/wixtoolset/wix3/releases -> wix311-binaries.zip)"
    Write-Host ""
    Write-Host "Example (writes only to E:\dev\wix):"
    Write-Host "    New-Item -ItemType Directory -Force E:\dev\wix\download, E:\dev\wix\bin"
    Write-Host "    Invoke-WebRequest -Uri <url above> -OutFile E:\dev\wix\download\wix314-binaries.zip"
    Write-Host "    Expand-Archive E:\dev\wix\download\wix314-binaries.zip E:\dev\wix\bin"
    exit 1
}
Write-Host ("    candle: " + $candle)
Write-Host ("    light:  " + $light)

# ---------------------------------------------------------------------------
# 2. Native client executable: must exist and be a PE (MZ) image.
# ---------------------------------------------------------------------------
Write-Step "Validating the native client executable"
if (-not (Test-Path -LiteralPath $clientExeFull -PathType Leaf)) {
    Fail ("Client executable not found: " + $clientExeFull + [Environment]::NewLine +
        "Build it first, e.g.: cargo build --locked --release --manifest-path clients\Cargo.toml -p freefall-windows" + [Environment]::NewLine +
        "or point -ClientExe at an existing freefall-windows.exe.")
}
$stream = [System.IO.File]::OpenRead($clientExeFull)
try {
    $magic0 = $stream.ReadByte()
    $magic1 = $stream.ReadByte()
}
finally {
    $stream.Close()
}
if ($magic0 -ne 0x4D -or $magic1 -ne 0x5A) {
    Fail ("Client executable is not a valid PE file (missing the 'MZ' magic bytes): " + $clientExeFull)
}
$clientExeLength = (Get-Item -LiteralPath $clientExeFull).Length
Write-Host ("    OK: PE image, " + $clientExeLength + " bytes")

# An executable older than the Rust sources it was built from ships yesterday's
# code in today's package, so refuse to package it rather than warn.
$clientSourceRoot = Join-Path $repoRootFull "clients"
$clientSourceFiles = @()
if (Test-Path -LiteralPath $clientSourceRoot -PathType Container) {
    $clientSourceFiles = @(Get-ChildItem -LiteralPath $clientSourceRoot -Recurse -File `
            -Include "*.rs", "Cargo.toml", "Cargo.lock" -ErrorAction SilentlyContinue |
        Where-Object { $_.FullName -notmatch '\\target\\' })
}
if ($clientSourceFiles.Count -gt 0) {
    $newestSource = $clientSourceFiles | Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1
    $clientStampUtc = (Get-Item -LiteralPath $clientExeFull).LastWriteTimeUtc
    if ($newestSource.LastWriteTimeUtc -gt $clientStampUtc) {
        Fail ("The client executable is older than the Rust sources it has to contain:" + [Environment]::NewLine +
            "    executable : " + $clientExeFull + "  (" + (Get-Item -LiteralPath $clientExeFull).LastWriteTime + ")" + [Environment]::NewLine +
            "    newer file : " + $newestSource.FullName + "  (" + $newestSource.LastWriteTime + ")" + [Environment]::NewLine +
            "Rebuild the client first (cargo build --locked --release --manifest-path clients\Cargo.toml -p freefall-windows)" +
            [Environment]::NewLine + "or pass -ClientExe <fresh freefall-windows.exe>.")
    }
    Write-Host ("    OK: built " + (Get-Item -LiteralPath $clientExeFull).LastWriteTime +
        ", the newest Rust source is " + $newestSource.LastWriteTime)
}
else {
    Write-Host "    note: no Rust sources found under clients\, so the build age was not checked."
}

# ---------------------------------------------------------------------------
# 3. Payload sources.
# ---------------------------------------------------------------------------
Write-Step "Validating the payload"
$payload = @(
    @{ Name = "freefall-windows.exe"; Source = $clientExeFull },
    @{ Name = "freefall-windows.cmd"; Source = (Join-Path $repoRootFull "scripts\freefall-windows.cmd") },
    @{ Name = "freefall-windows.ps1"; Source = (Join-Path $repoRootFull "scripts\freefall-windows.ps1") },
    @{ Name = "windows-native-smoke.ps1"; Source = (Join-Path $repoRootFull "scripts\windows-native-smoke.ps1") },
    @{ Name = "windows-native-fixture.ps1"; Source = (Join-Path $repoRootFull "scripts\windows-native-fixture.ps1") },
    @{ Name = "README.md"; Source = (Join-Path $repoRootFull "README.md") }
)
foreach ($item in $payload) {
    if (-not (Test-Path -LiteralPath $item.Source -PathType Leaf)) {
        Fail ("Payload source not found: " + $item.Source)
    }
}
Write-Host ("    " + $payload.Count + " payload files located")

# ---------------------------------------------------------------------------
# 4. Clean staging directory and copy the payload into it.
# ---------------------------------------------------------------------------
Write-Step "Preparing the staging directory"
if (-not (Test-PathIsSafeToClear -FullPath $stagingFull -Protected @($repoRootFull, $wixDirFull))) {
    Fail ("Refusing to clear the staging directory " + $stagingFull +
        " (it is a drive root, or it contains the repository or the WiX toolset).")
}
if (Test-Path -LiteralPath $stagingFull) {
    Remove-Item -LiteralPath $stagingFull -Recurse -Force
}
New-Item -ItemType Directory -Path $stagingFull -Force | Out-Null
foreach ($item in $payload) {
    $destination = Join-Path $stagingFull $item.Name
    Copy-Item -LiteralPath $item.Source -Destination $destination -Force
    Write-Host ("    staged " + $item.Name)
}
# Empty logs folder so the launcher always has somewhere to write.
New-Item -ItemType Directory -Path (Join-Path $stagingFull "logs") -Force | Out-Null
$stagedClient = Join-Path $stagingFull "freefall-windows.exe"
$stagedClientSha256 = Get-FileSha256 -Path $stagedClient
Write-Host ("    staged client SHA256: " + $stagedClientSha256)

# ---------------------------------------------------------------------------
# 5. Optional code signing of the client executable (staged copy).
# ---------------------------------------------------------------------------
$signtoolCommand = $null
if (-not [string]::IsNullOrWhiteSpace($SignThumbprint)) {
    $signtoolCommand = Get-Command "signtool.exe" -ErrorAction SilentlyContinue
}
if (-not [string]::IsNullOrWhiteSpace($SignThumbprint)) {
    Write-Step "Signing the client executable"
    if ($null -eq $signtoolCommand) {
        Write-Warning ("signtool.exe is not on PATH, so nothing was signed. The package is UNSIGNED." +
            " Install the Windows SDK signing tools and rerun with -SignThumbprint <thumbprint> to sign it.")
    }
    else {
        $signExe = Invoke-Native -FilePath $signtoolCommand.Source -Label "signtool" -Arguments @(
            "sign", "/sha1", $SignThumbprint, "/fd", "SHA256", $stagedClient
        )
        if ($signExe.ExitCode -ne 0) {
            Fail ("signtool failed to sign the client executable (exit code " + $signExe.ExitCode + "):" +
                [Environment]::NewLine + $signExe.Output)
        }
        $stagedClientSha256 = Get-FileSha256 -Path $stagedClient
        Write-Host ("    signed; staged client SHA256: " + $stagedClientSha256)
    }
}

# ---------------------------------------------------------------------------
# 6. Compile with candle.exe.
# ---------------------------------------------------------------------------
Write-Step "Compiling the WiX source (candle.exe)"
if (-not (Test-Path -LiteralPath $tempFull)) {
    New-Item -ItemType Directory -Path $tempFull -Force | Out-Null
}
$wixObj = Join-Path $tempFull "freefall-msi.wixobj"
if (Test-Path -LiteralPath $wixObj) {
    Remove-Item -LiteralPath $wixObj -Force
}

$useUi = (-not $NoUi) -and (Test-Path -LiteralPath $wixUiExtension -PathType Leaf)
if (-not $useUi) {
    if ($NoUi) {
        Write-Host "    -NoUi given: building without the WixUI install-directory dialog."
    }
    else {
        Write-Warning ("WixUIExtension.dll was not found in " + $wixDirFull +
            "; building without any UI reference instead of failing.")
    }
}

function Invoke-Candle([bool]$withUi) {
    $arguments = New-Object System.Collections.ArrayList
    [void]$arguments.Add("-nologo")
    [void]$arguments.Add("-arch")
    [void]$arguments.Add("x64")
    [void]$arguments.Add(("-dStagingDir=" + $stagingFull))
    [void]$arguments.Add(("-dProductVersion=" + $ProductVersion))
    if ($withUi) { [void]$arguments.Add("-dWithUI=1") }
    [void]$arguments.Add("-out")
    [void]$arguments.Add($wixObj)
    [void]$arguments.Add($wxsPath)
    return Invoke-Native -FilePath $candle -Label "candle" -Arguments ($arguments.ToArray())
}

function Invoke-Light([string[]]$extensionArguments) {
    $arguments = New-Object System.Collections.ArrayList
    [void]$arguments.Add("-nologo")
    foreach ($item in $extensionArguments) { [void]$arguments.Add($item) }
    [void]$arguments.Add("-sice:ICE61")
    [void]$arguments.Add("-out")
    [void]$arguments.Add($outFileFull)
    [void]$arguments.Add($wixObj)
    return Invoke-Native -FilePath $light -Label "light" -Arguments ($arguments.ToArray())
}

$compile = Invoke-Candle $useUi
if ($compile.ExitCode -ne 0 -or -not (Test-Path -LiteralPath $wixObj)) {
    Fail ("candle.exe failed (exit code " + $compile.ExitCode + "):" + [Environment]::NewLine + $compile.Output)
}
if (-not [string]::IsNullOrWhiteSpace($compile.Output)) {
    Write-Host $compile.Output
}

# ---------------------------------------------------------------------------
# 7. Link with light.exe. If WixUIExtension is unavailable (or its UI cannot be
#    linked) the UI reference is dropped and the package is linked without it.
# ---------------------------------------------------------------------------
Write-Step "Linking the MSI (light.exe)"

$outDirectory = Split-Path -Parent $outFileFull
if (-not [string]::IsNullOrWhiteSpace($outDirectory) -and -not (Test-Path -LiteralPath $outDirectory)) {
    New-Item -ItemType Directory -Path $outDirectory -Force | Out-Null
}
if (Test-Path -LiteralPath $outFileFull) {
    Remove-Item -LiteralPath $outFileFull -Force
}

$link = $null
$extensionNotes = New-Object System.Collections.ArrayList
if ($useUi) {
    # Preferred: the documented bare extension name. Fallback: the explicit path
    # to the extension assembly next to light.exe.
    $extensionVariants = @(
        @("-ext", "WixUIExtension", "-cultures:en-us"),
        @("-ext", $wixUiExtension, "-cultures:en-us")
    )
    foreach ($variant in $extensionVariants) {
        $link = Invoke-Light -extensionArguments $variant
        [void]$extensionNotes.Add(("light " + ($variant -join " ") + " -> exit code " + $link.ExitCode))
        if ($link.ExitCode -eq 0 -and (Test-Path -LiteralPath $outFileFull)) { break }
    }
}

if (($null -eq $link) -or $link.ExitCode -ne 0 -or -not (Test-Path -LiteralPath $outFileFull)) {
    if ($useUi) {
        Write-Warning ("Linking with the WixUI extension did not succeed; dropping the UI reference and relinking." +
            [Environment]::NewLine + $(if ($null -ne $link) { $link.Output } else { "" }))
        $compile = Invoke-Candle $false
        if ($compile.ExitCode -ne 0 -or -not (Test-Path -LiteralPath $wixObj)) {
            Fail ("candle.exe failed on the UI-less retry (exit code " + $compile.ExitCode + "):" +
                [Environment]::NewLine + $compile.Output)
        }
        if (Test-Path -LiteralPath $outFileFull) {
            Remove-Item -LiteralPath $outFileFull -Force
        }
        $link = Invoke-Light -extensionArguments @()
    }
}

if (($null -eq $link) -or $link.ExitCode -ne 0 -or -not (Test-Path -LiteralPath $outFileFull)) {
    $detail = ""
    if ($null -ne $link) { $detail = $link.Output }
    Fail ("light.exe failed (exit code " + $(if ($null -ne $link) { $link.ExitCode } else { -1 }) + "):" +
        [Environment]::NewLine + $detail)
}
if (-not [string]::IsNullOrWhiteSpace($link.Output)) {
    Write-Host $link.Output
}
foreach ($note in $extensionNotes) {
    Write-Host ("    " + $note) -ForegroundColor DarkGray
}
if ($useUi) {
    Write-Host "    UI: WixUI_InstallDir (install-directory dialog)" -ForegroundColor DarkGray
}
else {
    Write-Host "    UI: none (WixUIExtension unavailable or disabled)" -ForegroundColor DarkGray
}

# ---------------------------------------------------------------------------
# 8. Optional code signing of the MSI.
# ---------------------------------------------------------------------------
if (-not [string]::IsNullOrWhiteSpace($SignThumbprint)) {
    Write-Step "Signing the MSI"
    if ($null -eq $signtoolCommand) {
        Write-Warning "signtool.exe is not on PATH. The MSI is UNSIGNED."
    }
    else {
        $signMsi = Invoke-Native -FilePath $signtoolCommand.Source -Label "signtool" -Arguments @(
            "sign", "/sha1", $SignThumbprint, "/fd", "SHA256", $outFileFull
        )
        if ($signMsi.ExitCode -ne 0) {
            Fail ("signtool failed to sign the MSI (exit code " + $signMsi.ExitCode + "):" +
                [Environment]::NewLine + $signMsi.Output)
        }
        Write-Host "    signed"
    }
}
else {
    Write-Host ""
    Write-Host "No -SignThumbprint supplied: the package is unsigned." -ForegroundColor Yellow
}

# ---------------------------------------------------------------------------
# 9. Report.
# ---------------------------------------------------------------------------
$msiItem = Get-Item -LiteralPath $outFileFull
$msiSha256 = Get-FileSha256 -Path $outFileFull
Write-Step "Build complete"
Write-Host ("    MSI:     " + $msiItem.FullName)
Write-Host ("    Size:    " + $msiItem.Length + " bytes")
Write-Host ("    SHA256:  " + $msiSha256)
Write-Host ("    Client:  " + $stagedClient + " (" + $stagedClientSha256 + ")")
exit 0

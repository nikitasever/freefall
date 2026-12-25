#requires -Version 5.1
$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$files = @(
    "scripts/check-windows-powershell.ps1",
    "scripts/install.ps1",
    "scripts/start-local.ps1",
    "scripts/onboarding-wizard.ps1",
    "scripts/build-release.ps1",
    "scripts/freefall-windows.ps1",
    "scripts/ui/ui-settings.ps1",
    "scripts/ui/ui-xaml.ps1",
    "scripts/ui/ui-i18n.ps1",
    "scripts/ui/ui-events.ps1",
    "scripts/windows-native-fixture.ps1",
    "scripts/windows-native-smoke.ps1"
)

foreach ($file in $files) {
    $path = Join-Path $root $file
    $tokens = $null
    $errors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile(
        $path,
        [ref]$tokens,
        [ref]$errors
    )
    if ($file -eq "scripts/freefall-windows.ps1") { $launcher = $ast }
    if ($errors.Count -gt 0) {
        $errors | ForEach-Object { Write-Error "$file`: $_" }
    }
}

Write-Host "Windows PowerShell scripts parse cleanly."

# Exercise the launcher without creating a WPF window or starting a client.
foreach ($name in @("Submit-Task", "Send-ClientCommand", "Start-LiveSession")) {
    $definition = $launcher.Find({
        param($node)
        $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name
    }, $true)
    . ([scriptblock]::Create($definition.Extent.Text))
}
function Ensure-InteractiveSession { return $ready }
function Stop-ClientProcess { $script:isLiveActive = $false }
function Clear-Rows52([string]$prefix) { $script:clearedPrefix = $prefix }
function Set-UiStatus {}
function Ui($key) { return $key }
function Add-FeedLine { $script:sent++ }

$PromptInput = @{ Text = "draft" }
$VoicePathBox = @{ Text = "clip.wav" }
$StopButton = @{ IsEnabled = $false }
$LiveToggle = @{ IsChecked = $true }
$script:activeJobs = @{}
$JobList = @{ Visibility = "Collapsed" }
$LiveProviderBox = @{ Text = "fake:fixture" }
$script:sent = 0
$script:clientProcess = @{ HasExited = $false }
$script:clientStdin = [System.IO.StringWriter]::new()
$ready = $false
Submit-Task @{ type = "text" } "draft"
if ($PromptInput.Text -ne "draft" -or $sent) { throw "Draft lost before consent" }

$ready = $true
$script:clientProcess.HasExited = $true
Submit-Task @{ type = "voice_file" } "clip.wav"
Start-LiveSession
if ($VoicePathBox.Text -ne "clip.wav" -or $sent -or $LiveToggle.IsChecked) {
    throw "Disconnected client accepted a task or started Live"
}

$script:clientProcess.HasExited = $false
Submit-Task @{ type = "text" } "draft"
if ($PromptInput.Text -or -not $VoicePathBox.Text -or $sent -ne 1) { throw "Wrong draft cleared" }
Submit-Task @{ type = "voice_file" } "clip.wav"
if ($VoicePathBox.Text -or $sent -ne 2) { throw "WAV not submitted" }
$script:clientStdin.Dispose()
Write-Host "Launcher submission checks passed."

# Auto voice and restart control, with an in-memory pipe and a stub synthesizer.
foreach ($name in @("Send-Isolated", "Silence-AutoVoice", "Speak-AutoStatus")) {
    $definition = $launcher.Find({
        param($node)
        $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name
    }, $true)
    . ([scriptblock]::Create($definition.Extent.Text))
}
function Update-BackgroundList {}
$ConsentCheck = $ModeBackground = $HeadsetMode = @{IsChecked=$true}
$script:router = @{Live=$true; VMOnly=$false; Provider="fake:demo"}
$script:poolWorker = @{Writer=[IO.StringWriter]::new(); Provider="fake:demo"; VMOnly=$false}
Send-Isolated @{type="restore"}
$cmd = $script:poolWorker.Writer.ToString() | ConvertFrom-Json
if ($cmd.type -ne "restore" -or $cmd.provider -ne "fake:demo" -or $cmd.openApps -ne $false) {
    throw "Recovery settings lost"
}
$script:poolWorker.Writer.Dispose()
$script:poolWorker.Writer = [IO.StringWriter]::new()
$script:poolWorker.VMOnly = $true
$script:router.VMOnly = $true
Send-Isolated @{type="restore"}
$cmd = $script:poolWorker.Writer.ToString() | ConvertFrom-Json
if (-not $cmd.vmOnly -or $cmd.openApps -or $cmd.type -ne "restore") { throw "VM isolation lost on restore" }
$script:poolWorker.Writer.Dispose()
$script:router.VMOnly = $false
$script:autoVoice = [pscustomobject]@{Voice=@{Culture=@{Name="en-US"}}; Pending=0}
$script:autoVoice | Add-Member ScriptMethod SpeakAsync { param($text) $this.Pending++ }
$script:autoVoice | Add-Member ScriptMethod SpeakAsyncCancelAll { $this.Pending=0 }
Speak-AutoStatus 3 "done"
if ($script:autoVoice.Pending -ne 1) { throw "Status notification missed" }
Silence-AutoVoice
$script:autoTalking = $true
Speak-AutoStatus 4 "failed"
if ($script:autoVoice.Pending) { throw "Speech was not interrupted" }
Write-Host "Auto recovery and interrupt checks passed."

$script:router.Direct = $true
$script:poolWorker = @{Writer=[IO.StringWriter]::new(); Direct=$true; VMOnly=$false}
Send-Isolated @{type="direct";text="Word: Hello; Excel A1: 42"}
$cmd = $script:poolWorker.Writer.ToString() | ConvertFrom-Json
if ($cmd.type -ne "direct" -or $cmd.text -ne "Word: Hello; Excel A1: 42") {
    throw "Office command changed during dispatch"
}
$script:poolWorker.Writer.Dispose()
$script:poolWorker = @{Writer=[IO.StringWriter]::new(); Direct=$false; VMOnly=$false}
Send-Isolated @{type="direct";text="Word: Hello"}
if ($script:poolWorker.Writer.ToString()) { throw "Office command escaped to a different worker" }
$script:poolWorker.Writer.Dispose()
Write-Host "Direct Office routing checks passed."

$bounded = $launcher.Find({
    param($n)
    $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq "Add-BoundedLine"
}, $true)
. ([scriptblock]::Create($bounded.Extent.Text))
$box = [pscustomobject]@{ Text = "" }
$box | Add-Member ScriptMethod AppendText { param($text) $this.Text += $text }
foreach ($limit in @(32768,65536)) {
    $box.Text = ""
    $line = "x" * 512
    for ($i=0; $i -lt 10000; $i++) {
        Add-BoundedLine $box "$line$i" $limit
        if ($box.Text.Length -gt $limit) { throw "History exceeded budget" }
    }
    if (-not $box.Text.EndsWith("9999")) { throw "Latest message lost" }
    Add-BoundedLine $box ("a" * 500000 + "last") $limit
    if ($box.Text.Length -gt $limit -or -not $box.Text.EndsWith("last")) { throw "Long line failed" }
    Write-Host "History budget $limit passed (10000 messages and oversized line)"
}

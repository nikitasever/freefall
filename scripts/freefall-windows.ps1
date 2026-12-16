#requires -Version 5.1
[CmdletBinding()]
param(
    # $PSScriptRoot is empty inside a param() default in Windows PowerShell
    # 5.1, so the checkout root is resolved in the body instead.
    [string]$Root = ""
)

$ErrorActionPreference = "Stop"
if ([string]::IsNullOrWhiteSpace($Root)) {
    $Root = Split-Path -Parent $PSScriptRoot
}
$Root = (Resolve-Path $Root).Path
$pythonExe = Join-Path $Root "runtime\python.exe"
if (-not (Test-Path $pythonExe)) {
    $pythonExe = Join-Path $Root ".venv\Scripts\python.exe"
}
$clientExe = Join-Path $Root "clients\target\release\freefall-windows.exe"

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$script:brainProcess = $null
$script:clientProcess = $null
$script:recordProcess = $null
$script:recordTarget = $null
$script:outputQueue = [System.Collections.Concurrent.ConcurrentQueue[string]]::new()

function ConvertTo-ProcessArgument([string]$Value) {
    $builder = [System.Text.StringBuilder]::new()
    [void]$builder.Append('"')
    $slashes = 0
    foreach ($character in $Value.ToCharArray()) {
        if ($character -eq '\') {
            $slashes++
            continue
        }
        if ($character -eq '"') {
            [void]$builder.Append(('\' * (2 * $slashes + 1)))
            [void]$builder.Append('"')
            $slashes = 0
            continue
        }
        if ($slashes -gt 0) {
            [void]$builder.Append(('\' * $slashes))
            $slashes = 0
        }
        [void]$builder.Append($character)
    }
    if ($slashes -gt 0) {
        [void]$builder.Append(('\' * (2 * $slashes)))
    }
    [void]$builder.Append('"')
    return $builder.ToString()
}

function Start-LoggedProcess([string]$Executable, [string[]]$Arguments, [string]$Label) {
    $start = [System.Diagnostics.ProcessStartInfo]::new()
    $start.FileName = $Executable
    $start.Arguments = (($Arguments | ForEach-Object { ConvertTo-ProcessArgument $_ }) -join ' ')
    $start.WorkingDirectory = $Root
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true

    $process = [System.Diagnostics.Process]::new()
    $process.StartInfo = $start
    $process.add_OutputDataReceived({
        param($sender, $eventArgs)
        if ($null -ne $eventArgs.Data) {
            $script:outputQueue.Enqueue("[$Label] $($eventArgs.Data)")
        }
    }.GetNewClosure())
    $process.add_ErrorDataReceived({
        param($sender, $eventArgs)
        if ($null -ne $eventArgs.Data) {
            $script:outputQueue.Enqueue("[$Label] $($eventArgs.Data)")
        }
    }.GetNewClosure())
    if (-not $process.Start()) {
        throw "Could not start $Label."
    }
    $process.BeginOutputReadLine()
    $process.BeginErrorReadLine()
    return $process
}

function Stop-ManagedProcesses {
    foreach ($name in @("recordProcess", "clientProcess", "brainProcess")) {
        $process = Get-Variable -Name $name -Scope Script -ValueOnly
        if ($null -ne $process) {
            try {
                if (-not $process.HasExited) {
                    $process.Kill()
                    [void]$process.WaitForExit(3000)
                }
            }
            catch {
                $script:outputQueue.Enqueue("[app] Could not stop process: $($_.Exception.Message)")
            }
            $process.Dispose()
            Set-Variable -Name $name -Scope Script -Value $null
        }
    }
}

$form = [System.Windows.Forms.Form]::new()
$form.Text = "Freefall for Windows"
$form.StartPosition = "CenterScreen"
$form.Size = [System.Drawing.Size]::new(720, 650)
$form.MinimumSize = [System.Drawing.Size]::new(650, 560)

$layout = [System.Windows.Forms.TableLayoutPanel]::new()
$layout.Dock = "Fill"
$layout.Padding = [System.Windows.Forms.Padding]::new(12)
$layout.ColumnCount = 2
$layout.RowCount = 13
[void]$layout.ColumnStyles.Add([System.Windows.Forms.ColumnStyle]::new([System.Windows.Forms.SizeType]::Percent, 27))
[void]$layout.ColumnStyles.Add([System.Windows.Forms.ColumnStyle]::new([System.Windows.Forms.SizeType]::Percent, 73))
foreach ($height in @(34, 34, 34, 34, 34, 34, 34, 34, 78, 42, 30, 30)) {
    [void]$layout.RowStyles.Add([System.Windows.Forms.RowStyle]::new([System.Windows.Forms.SizeType]::Absolute, $height))
}
[void]$layout.RowStyles.Add([System.Windows.Forms.RowStyle]::new([System.Windows.Forms.SizeType]::Percent, 100))
$form.Controls.Add($layout)

function Add-Label([string]$Text, [int]$Row) {
    $label = [System.Windows.Forms.Label]::new()
    $label.Text = $Text
    $label.Dock = "Fill"
    $label.TextAlign = "MiddleLeft"
    $layout.Controls.Add($label, 0, $Row)
}

function Add-TextBox([string]$Text, [int]$Row) {
    $box = [System.Windows.Forms.TextBox]::new()
    $box.Text = $Text
    $box.Dock = "Fill"
    $layout.Controls.Add($box, 1, $Row)
    return $box
}

Add-Label "Task" 0
$taskBox = Add-TextBox "" 0
Add-Label "Voice (WAV or microphone)" 1
$voiceRow = [System.Windows.Forms.FlowLayoutPanel]::new()
$voiceRow.Dock = "Fill"
$voiceRow.WrapContents = $false
$voiceBox = [System.Windows.Forms.TextBox]::new()
$voiceBox.Width = 256
$browseButton = [System.Windows.Forms.Button]::new()
$browseButton.Text = "Browse..."
$browseButton.Width = 76
$recordSeconds = [System.Windows.Forms.NumericUpDown]::new()
$recordSeconds.Minimum = 1
$recordSeconds.Maximum = 120
$recordSeconds.Value = 8
$recordSeconds.Width = 44
$recordSeconds.TextAlign = "Right"
$recordButton = [System.Windows.Forms.Button]::new()
$recordButton.Text = "Record"
$recordButton.Width = 70
$voiceRow.Controls.Add($voiceBox)
$voiceRow.Controls.Add($browseButton)
$voiceRow.Controls.Add($recordSeconds)
$voiceRow.Controls.Add($recordButton)
$layout.Controls.Add($voiceRow, 1, 1)
$browseButton.Add_Click({
    $dialog = [System.Windows.Forms.OpenFileDialog]::new()
    $dialog.Filter = "WAV audio (*.wav)|*.wav|All files (*.*)|*.*"
    if ($dialog.ShowDialog($form) -eq [System.Windows.Forms.DialogResult]::OK) {
        $voiceBox.Text = $dialog.FileName
    }
    $dialog.Dispose()
}.GetNewClosure())
Add-Label "Target app (for Background)" 2
$targetBox = Add-TextBox "" 2
Add-Label "Display ID" 3
$displayBox = Add-TextBox "1" 3
Add-Label "Mode" 4
$modeBox = [System.Windows.Forms.ComboBox]::new()
$modeBox.DropDownStyle = "DropDownList"
[void]$modeBox.Items.Add("Dry run")
[void]$modeBox.Items.Add("Background")
$modeBox.SelectedIndex = 0
$modeBox.Dock = "Fill"
$layout.Controls.Add($modeBox, 1, 4)
Add-Label "Provider" 5
$providerBox = Add-TextBox "fake:demo" 5
Add-Label "Safety checker" 6
$deciderBox = Add-TextBox "local" 6
Add-Label "Speech transcription" 7
$sttBox = Add-TextBox "openai:gpt-4o-mini-transcribe" 7
Add-Label "Disclosure" 8
$disclosure = [System.Windows.Forms.Label]::new()
$disclosure.Text = "The selected model receives screen frames and task text; voice audio is sent to the configured transcription provider. Microphone recording stays on this PC until you start a task. Dry run injects no input. Background uses target-scoped UI Automation; Esc twice stops the session."
$disclosure.Dock = "Fill"
$disclosure.AutoSize = $false
$layout.Controls.Add($disclosure, 1, 8)

$consent = [System.Windows.Forms.CheckBox]::new()
$consent.Text = "I understand screen frames/task go to the model provider and selected voice audio goes to the transcription provider."
$consent.Dock = "Fill"
$layout.Controls.Add($consent, 0, 9)
$layout.SetColumnSpan($consent, 2)

$buttons = [System.Windows.Forms.FlowLayoutPanel]::new()
$buttons.Dock = "Fill"
$startButton = [System.Windows.Forms.Button]::new()
$startButton.Text = "Start task"
$startButton.Width = 110
$stopButton = [System.Windows.Forms.Button]::new()
$stopButton.Text = "Stop"
$stopButton.Width = 90
$stopButton.Enabled = $false
$buttons.Controls.Add($startButton)
$buttons.Controls.Add($stopButton)
$layout.Controls.Add($buttons, 1, 10)

$status = [System.Windows.Forms.Label]::new()
$status.Text = "Ready. Set provider API keys in this PowerShell environment before starting."
$status.Dock = "Fill"
$layout.Controls.Add($status, 0, 11)
$layout.SetColumnSpan($status, 2)

$logBox = [System.Windows.Forms.TextBox]::new()
$logBox.Multiline = $true
$logBox.ReadOnly = $true
$logBox.ScrollBars = "Vertical"
$logBox.Dock = "Fill"
$layout.Controls.Add($logBox, 0, 12)
$layout.SetColumnSpan($logBox, 2)

$timer = [System.Windows.Forms.Timer]::new()
$timer.Interval = 100
$timer.Add_Tick({
    $line = $null
    while ($script:outputQueue.TryDequeue([ref]$line)) {
        $logBox.AppendText($line + [Environment]::NewLine)
        $line = $null
    }
    if ($null -ne $script:recordProcess -and $script:recordProcess.HasExited) {
        $exitCode = $script:recordProcess.ExitCode
        $script:recordProcess.Dispose()
        $script:recordProcess = $null
        if ($exitCode -eq 0 -and (Test-Path $script:recordTarget)) {
            $voiceBox.Text = $script:recordTarget
            $status.Text = "Recording ready: $($script:recordTarget)"
        }
        else {
            $status.Text = "Recording failed; see the output below."
        }
        $recordButton.Enabled = $true
        $browseButton.Enabled = $true
        $startButton.Enabled = ($null -eq $script:clientProcess)
    }
    if ($null -ne $script:brainProcess -and $script:brainProcess.HasExited -and $null -ne $script:clientProcess) {
        $script:outputQueue.Enqueue("[app] Brain stopped; stopping the client.")
        Stop-ManagedProcesses
        $status.Text = "Stopped because the brain exited."
        $startButton.Enabled = $true
        $stopButton.Enabled = $false
    }
    elseif ($null -ne $script:clientProcess -and $script:clientProcess.HasExited) {
        $exitCode = $script:clientProcess.ExitCode
        $script:outputQueue.Enqueue("[app] Client exited with code $exitCode.")
        Stop-ManagedProcesses
        $status.Text = if ($exitCode -eq 0) { "Task finished." } else { "Task failed; see output." }
        $startButton.Enabled = $true
        $stopButton.Enabled = $false
    }
}.GetNewClosure())

$recordButton.Add_Click({
    if (-not (Test-Path $clientExe)) {
        [System.Windows.Forms.MessageBox]::Show("Build the native client first. See README.md.", "Freefall") | Out-Null
        return
    }
    $seconds = [int]$recordSeconds.Value
    $directory = Join-Path ([System.IO.Path]::GetTempPath()) "freefall-recordings"
    [void][System.IO.Directory]::CreateDirectory($directory)
    $script:recordTarget = Join-Path $directory ("mic-{0}.wav" -f (Get-Date -Format "yyyyMMdd-HHmmss"))
    try {
        $script:recordProcess = Start-LoggedProcess $clientExe @("record", $script:recordTarget, "$seconds") "record"
    }
    catch {
        $script:outputQueue.Enqueue("[app] $($_.Exception.Message)")
        $status.Text = "Could not start recording."
        return
    }
    $recordButton.Enabled = $false
    $browseButton.Enabled = $false
    $startButton.Enabled = $false
    $status.Text = "Recording $seconds s from the default microphone..."
}.GetNewClosure())

$startButton.Add_Click({
    if (-not $consent.Checked) {
        [System.Windows.Forms.MessageBox]::Show("Confirm the disclosure before starting.", "Freefall") | Out-Null
        return
    }
    $hasTaskText = -not [string]::IsNullOrWhiteSpace($taskBox.Text)
    $hasVoiceFile = -not [string]::IsNullOrWhiteSpace($voiceBox.Text)
    if ($hasTaskText -eq $hasVoiceFile) {
        [System.Windows.Forms.MessageBox]::Show("Enter task text or choose one voice WAV file, but not both.", "Freefall") | Out-Null
        return
    }
    if ([string]::IsNullOrWhiteSpace($providerBox.Text) -or [string]::IsNullOrWhiteSpace($deciderBox.Text) -or [string]::IsNullOrWhiteSpace($sttBox.Text)) {
        [System.Windows.Forms.MessageBox]::Show("Enter a model provider, safety checker, and speech transcription provider.", "Freefall") | Out-Null
        return
    }
    if ($modeBox.SelectedIndex -eq 1 -and [string]::IsNullOrWhiteSpace($targetBox.Text)) {
        [System.Windows.Forms.MessageBox]::Show("Background mode requires a target app name or executable.", "Freefall") | Out-Null
        return
    }
    $displayId = 0
    if (-not [int]::TryParse($displayBox.Text, [ref]$displayId) -or $displayId -lt 1) {
        [System.Windows.Forms.MessageBox]::Show("Display ID must be a positive number.", "Freefall") | Out-Null
        return
    }
    if (-not (Test-Path $pythonExe) -or -not (Test-Path $clientExe)) {
        [System.Windows.Forms.MessageBox]::Show("Install the brain and build the native client first. See README.md.", "Freefall") | Out-Null
        return
    }

    $port = 8765
    $brainArguments = @("-m", "freefall.cli", "serve", "--host", "127.0.0.1", "--port", "$port",
        "--provider", $providerBox.Text.Trim(), "--decider", $deciderBox.Text.Trim(),
        "--stt", $sttBox.Text.Trim())
    try {
        $script:brainProcess = Start-LoggedProcess $pythonExe $brainArguments "brain"
        $ready = $false
        for ($attempt = 0; $attempt -lt 50; $attempt++) {
            if ($script:brainProcess.HasExited) {
                throw "Brain exited during startup. Check the provider and safety checker settings."
            }
            $tcp = [System.Net.Sockets.TcpClient]::new()
            try {
                $tcp.Connect("127.0.0.1", $port)
                $ready = $true
                break
            }
            catch {
                Start-Sleep -Milliseconds 100
            }
            finally {
                $tcp.Dispose()
            }
        }
        if (-not $ready) {
            throw "Brain did not listen on 127.0.0.1:$port. Is another process using the port?"
        }

        $mode = if ($modeBox.SelectedIndex -eq 1) { "background" } else { "dry-run" }
        $clientArguments = @("--brain", "ws://127.0.0.1:$port/v1/session",
            "--mode", $mode, "--seconds", "3600", "--display", "$displayId")
        if ($hasTaskText) {
            $clientArguments += @("--text", $taskBox.Text.Trim())
        }
        else {
            if (-not (Test-Path $voiceBox.Text.Trim())) {
                throw "The selected voice WAV file does not exist."
            }
            $clientArguments += @("--voice-file", $voiceBox.Text.Trim())
        }
        if (-not [string]::IsNullOrWhiteSpace($targetBox.Text)) {
            $clientArguments += @("--private", $targetBox.Text.Trim())
        }
        $script:clientProcess = Start-LoggedProcess $clientExe $clientArguments "client"
        $startButton.Enabled = $false
        $stopButton.Enabled = $true
        $status.Text = "Running in $mode mode. Press Stop or Esc twice to stop."
        $consent.Checked = $false
    }
    catch {
        $script:outputQueue.Enqueue("[app] $($_.Exception.Message)")
        Stop-ManagedProcesses
        $status.Text = "Could not start the task."
    }
}.GetNewClosure())

$stopButton.Add_Click({
    Stop-ManagedProcesses
    $startButton.Enabled = $true
    $stopButton.Enabled = $false
    $status.Text = "Stopped."
}.GetNewClosure())

$form.Add_FormClosing({
    $timer.Stop()
    Stop-ManagedProcesses
})
$timer.Start()
[void]$form.ShowDialog()

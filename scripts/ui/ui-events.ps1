# UI event handlers, system tray icon, onboarding trigger, and window lifecycle hooks.
# Dot-sourced by scripts/freefall-windows.ps1 after controls and helpers are initialized.

$CompactBtn.Add_Click({ Set-CompactMode $true })
$ExpandBar.Add_Click({ Show-Popover })
$Grip.Add_MouseLeftButtonDown({ $window.DragMove() })
function Open-Tasks27 {
    if ($ModeDrive.IsChecked -and -not $ConsentCheck.IsChecked) {
        Set-CompactMode $false
        $ConsentCheck.BringIntoView()
        return
    }
    if ($BodyScroll.Visibility -eq "Visible") { return }
    Set-Orbit27 $false
    $Detail27.Visibility = "Visible"
    $JobList.Visibility = "Collapsed"
    $center52=$window.Left+$window.Width/2
    Update-TaskStack26
    if ([DateTime]::UtcNow -lt $script:asking27) {
        $LiveCaption.Text = $script:preview27
        $LiveCaption.ToolTip = $script:preview27
        $LiveCaption.Visibility = "Visible"
        $script:captionUntil = $script:asking27
    }
    $area27 = Get-Area52
    $window.Width = [Math]::Min(448.0,$area27.Width)
    $window.Left = Get-Left52 $center52 $window.Width $area27.Left $area27.Width
    if ($ModeBackground.IsChecked) { Update-BackgroundList }
}
$Orb27.Add_MouseLeftButtonUp({ Show-Popover })
$Status27.Add_MouseLeftButtonUp({ Open-Tasks27 })
$Grip.ToolTip = "Дважды нажмите, чтобы свернуть задачи"
$Grip.Add_PreviewMouseLeftButtonDown({ if ($_.ClickCount -eq 2) { $_.Handled = $true; Set-CompactMode $true } })
$Halt27.Add_Click({ $MiniStop.RaiseEvent([System.Windows.RoutedEventArgs]::new([System.Windows.Controls.Primitives.ButtonBase]::ClickEvent)) })
$QuickMic.Add_Click({ Switch-Microphone })
$HeadsetMode.Add_Click({
    if (-not $HeadsetMode.IsChecked) { Silence-AutoVoice }
    if ($script:router) { return }
    if ($script:isLiveActive -and -not (Send-ClientCommand @{ type = "live_headset"; enabled = [bool]$HeadsetMode.IsChecked })) {
        $HeadsetMode.IsChecked = -not $HeadsetMode.IsChecked
        Add-FeedLine "Headphone setting was not applied."
    }
})
$LiveSound.Add_Click({
    $QuickAudio.RaiseEvent([System.Windows.RoutedEventArgs]::new([System.Windows.Controls.Primitives.ButtonBase]::ClickEvent))
    $LiveSound.IsChecked = -not $script:quietLive
})
$QuickAudio.Add_Click({
    $quiet = -not $script:quietLive
    if ($script:isLiveActive -and -not $script:router -and -not (Send-ClientCommand @{ type = "live_output_mute"; muted = $quiet })) { return }
    if ($quiet) { Silence-AutoVoice }
    $script:quietLive = $quiet
    $LiveSound.IsChecked = -not $quiet
    $QuickAudio.Content = if ($quiet) { [string][char]0xE74F } else { [string][char]0xE767 }
    $LiveCaption.Visibility = "Collapsed"
    $QuickAudio.ToolTip = if ($quiet) { Ui "Enable spoken replies" } else { Ui "Mute spoken replies, keep captions" }
})
$QuickSend.Add_Click({
    if (-not $ConsentCheck.IsChecked) { Set-CompactMode $false; $ConsentCheck.BringIntoView(); return }
    $SendButton.RaiseEvent([System.Windows.RoutedEventArgs]::new([System.Windows.Controls.Primitives.ButtonBase]::ClickEvent))
})
$QuickText.Add_TextChanged({
    $hasText = $QuickText.Text.Length -gt 0
    $QuickHint.Visibility = if ($hasText) { "Collapsed" } else { "Visible" }
    $QuickSend.Visibility = if ($QuickText.Text.Trim().Length -gt 0) { "Visible" } else { "Collapsed" }
})
$QuickText.Add_KeyDown({
    param($sender, $e)
    if ($e.Key -eq "Enter" -and $QuickText.Text.Trim()) {
        $e.Handled = $true
        $QuickSend.RaiseEvent([System.Windows.RoutedEventArgs]::new([System.Windows.Controls.Primitives.ButtonBase]::ClickEvent))
    }
})
$DryRunSettingCheck = $window.FindName("DryRunSettingCheck")
if ($DryRunSettingCheck) {
    $DryRunSettingCheck.Add_Checked({ $ModeDryRun.IsChecked = $true })
    $DryRunSettingCheck.Add_Unchecked({ if ($ModeDryRun.IsChecked) { $ModeDrive.IsChecked = $true } })
}
$window.Add_PreviewKeyDown({
    param($sender, $e)
    if ($e.Key -eq "D" -and [System.Windows.Input.Keyboard]::Modifiers -eq "Control" -and -not $e.IsRepeat) {
        $e.Handled = $true
        Switch-Microphone
    }
})
$MiniStop.Add_Click({
    $StopButton.RaiseEvent([System.Windows.RoutedEventArgs]::new([System.Windows.Controls.Primitives.ButtonBase]::ClickEvent))
    Set-CompactMode $false
})
foreach ($button in @($HideTrayBtn, $QuitBtn, $MinimizeBar)) {
    $button.Add_Click({ $window.WindowState = "Minimized" })
}

$RefreshWindowsBtn.Add_Click({
    if ($TargetCombo.SelectedItem -eq $script:directLabel) { Add-FeedLine $script:directHelp; return }
    Populate-Windows
})
$StopTarget.Add_Click({
    if ($script:poolWorker) {
        $number = 0
        if ([int]::TryParse($CancelId.Text,[ref]$number)) { Send-Isolated @{type="cancel";number=$number} }
        else { Add-FeedLine "Enter the task number beside Stop one." }
        return
    }
    if ($script:router) { Stop-Auto; return }
    $chosen = if ($TargetCombo.Text -eq $script:bgDrawing) { "png" } else { $script:bgTargets[$TargetCombo.Text] }
    if ($chosen -and $chosen -eq $script:bgLive) { $LiveToggle.IsChecked = $false }
    elseif ($chosen -and $script:bgJobs[$chosen]) {
        Remove-BackgroundJob $chosen
        Add-FeedLine "Stopped selected target and its queue."
    }
    Update-BackgroundList
})
$ConsentCheck.Add_Unchecked({
    if ($LiveToggle.IsChecked) { $LiveToggle.IsChecked = $false }
    Stop-ManagedProcesses
    $StopButton.IsEnabled = $false
    Set-UiStatus "Stopped" "#A4A9B5" "Sharing off" "Screen and microphone capture stopped."
})
foreach ($rb in @($ModeDryRun, $ModeBackground, $ModeDrive, $ModeGuide)) {
    $rb.Add_Checked({
        if ($LiveToggle.IsChecked) { $LiveToggle.IsChecked = $false }
        if ($script:bgJobs.Count -or $script:router -or $script:poolWorker) { Stop-BackgroundJobs }
        Refresh-ModeInfo
        if ($script:isLiveActive) {
            $script:isLiveActive = $false
            [void](Send-ClientCommand @{ type = "live_stop" })
            Stop-ClientProcess
            Set-UiStatus "Ready" "#A4A9B5" "Mode changed" "Microphone remains off. Enable Live to reconnect."
        }
        elseif ($null -ne $script:clientProcess) {
            Stop-ClientProcess
            $StopButton.IsEnabled = $false
            Set-UiStatus "Ready" "#357CF4" "Mode: $(Get-SelectedMode)" "Send a command to start in $(Get-SelectedMode) mode."
        }
    })
}
$ProviderBox.Add_LostFocus({ Refresh-ModeInfo })
$LiveProviderBox.Add_LostFocus({ Refresh-ModeInfo })

$BrowseVoiceBtn.Add_Click({
    $dialog = [System.Windows.Forms.OpenFileDialog]::new()
    $dialog.Filter = "WAV audio (*.wav)|*.wav|All files (*.*)|*.*"
    if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {
        $VoicePathBox.Text = $dialog.FileName
    }
    $dialog.Dispose()
})

foreach ($button in $UnifiedTools.Children) {
    $button.Add_Click({
        if (-not $ModeBackground.IsChecked -or $TargetCombo.SelectedItem -ne $script:unifiedLabel) { return }
        $savedPrompt = $PromptInput.Text
        try {
            $cmdText = [string]$this.Tag
            Submit-Task @{type="text"; text=$cmdText} $cmdText
        } finally { $PromptInput.Text = $savedPrompt }
    })
}
$SendButton.Add_Click({
    $text = $PromptInput.Text.Trim()
    $wav = $VoicePathBox.Text.Trim()
    if (-not [string]::IsNullOrWhiteSpace($text)) {
        Submit-Task @{ type = "text"; text = $text } $text
        return
    }
    if (-not [string]::IsNullOrWhiteSpace($wav)) {
        if (-not (Test-Path -LiteralPath $wav)) {
            Set-UiStatus "Missing file" "#F06464" "Audio missing" "Selected WAV file does not exist."
            return
        }
        Submit-Task @{ type = "voice_file"; path = $wav } "WAV: $(Split-Path -Leaf $wav)"
        return
    }
    Set-UiStatus "Ready" "#357CF4" "Enter a command" "Type a task or click Mic to speak."
})

$MicButton.Add_Click({
    if ($script:isLiveActive) { Switch-Microphone; return }
    $secs = 8
    if (-not [int]::TryParse($RecordSecondsBox.Text.Trim(), [ref]$secs)) { $secs = 8 }
    if ($secs -lt 1) { $secs = 1 }
    if ($secs -gt 120) { $secs = 120 }
    Submit-Task @{ type = "voice_record"; seconds = $secs } "[Voice clip ${secs}s]"
})

$StopButton.Add_Click({
    Stop-BackgroundJobs
    if ($LiveToggle.IsChecked) {
        $LiveToggle.IsChecked = $false
    }
    if (Send-ClientCommand @{ type = "stop" }) {
        Set-UiStatus "Stopping" "#F2B44D" "Stopping task" "Sending cancel signal..."
    }
    else {
        Stop-ManagedProcesses
        Set-UiStatus "Stopped" "#979FAF" "Stopped" "Ready for next task."
        $StopButton.IsEnabled = $false
    }
})

$LiveToggle.Add_Checked({ Start-LiveSession })

$LiveToggle.Add_Unchecked({
    if ($script:router.Live) { Stop-Auto; return }
    $script:activeJobs.Clear(); Clear-Rows52 "d"
    $JobList.Visibility = "Collapsed"
    if ($script:isLiveActive) {
        $script:isLiveActive = $false
        if (-not (Send-ClientCommand @{ type = "live_stop" })) {
            Stop-ClientProcess
            $StopButton.IsEnabled = $false
        }
        Set-UiStatus "Ready" "#357CF4" "Live stopped" "Type a task or enable Live voice."
    }
    if ($script:bgLive) { Stop-ClientProcess; Update-BackgroundList }
    Update-MicState $false
})

# System Tray Icon
$trayIcon = [System.Windows.Forms.NotifyIcon]::new()
$trayIcon.Icon = New-TrayIcon
$trayIcon.Text = "Freefall (Ctrl+Shift+Space)"
$trayIcon.Visible = $true

$trayMenu = [System.Windows.Forms.ContextMenuStrip]::new()
$menuShow = $trayMenu.Items.Add("Show / Hide (Ctrl+Shift+Space)")
$menuStop = $trayMenu.Items.Add("Stop Current Task")
[void]$trayMenu.Items.Add("-")
$menuQuit = $trayMenu.Items.Add("Quit Freefall")
$trayIcon.ContextMenuStrip = $trayMenu
function Set-TrayLanguage {
    $menuShow.Text = Ui "Show / Hide (Ctrl+Shift+Space)"
    $menuStop.Text = Ui "Stop Current Task"
    $menuQuit.Text = Ui "Quit Freefall"
}
Set-TrayLanguage
$LanguageBtn.Add_Click({
    $script:ru = -not $script:ru
    Set-PanelLanguage
    Set-TrayLanguage
    Update-ApiKeyBadges
    Refresh-ModeInfo
    Update-MicState $script:micMuted
    $QuickAudio.ToolTip = if ($script:quietLive) { Ui "Enable spoken replies" } else { Ui "Mute spoken replies, keep captions" }
    if ($script:lastStatus) {
        $argsStatus = $script:lastStatus
        Set-UiStatus @argsStatus
    }
    try {
        [void][IO.Directory]::CreateDirectory((Split-Path $script:uiFile))
        [IO.File]::WriteAllText($script:uiFile, $(if ($script:ru) { "ru" } else { "en" }))
    } catch { Add-FeedLine "Language preference could not be saved." }
})

$trayIcon.Add_MouseClick({
    param($sender, $e)
    if ($e.Button -eq [System.Windows.Forms.MouseButtons]::Left) {
        Toggle-Popover
    }
})
$menuShow.Add_Click({ Toggle-Popover })
$menuStop.Add_Click({
    Stop-BackgroundJobs
    if (Send-ClientCommand @{ type = "stop" }) {
        Set-UiStatus "Stopped" "#F2B44D" "Stopped" "Interrupted from tray."
    }
})
$menuQuit.Add_Click({ $window.Close() })

$window.Add_SourceInitialized({
    $helper = [System.Windows.Interop.WindowInteropHelper]::new($window)
    $script:windowHandle = $helper.Handle
    [FreefallNative.Compact27]::Attach($helper.Handle)
    if ($env:FREEFALL_DIRECT_START -ne "1") {
        $script:hotkeyRegistered = [FreefallNative.HotkeyBridge]::Attach($script:windowHandle, $script:hotkeyId)
    }
})

$window.Add_Loaded({
    $workArea = Get-Area52
    $window.MaxHeight = [Math]::Max(120.0, $workArea.Height - 24.0)
    if ($env:FREEFALL_DRIVE_START -eq "1") { $ModeDrive.IsChecked = $true }
    Set-CompactMode $true
    Update-MicState $false
})
# WPF can write the original HWND dimensions back during initial layout.
$script:firstRender36 = $true
$script:wizScriptPath = Join-Path $Root "scripts\onboarding-wizard.ps1"
$SetupWizardBtn = $window.FindName("SetupWizardBtn")
function Invoke-OnboardingWizard([switch]$Force) {
    if (-not (Test-Path -LiteralPath $script:wizScriptPath)) { return }
    . $script:wizScriptPath
    if (-not $Force -and -not (Test-OnboardingNeeded)) { return }
    $provName = if ($ProviderBox -and $ProviderBox.Text) { $ProviderBox.Text.Trim() } else { "gemini:gemini-3.5-flash-lite" }
    $res = Show-FreefallOnboarding -Russian ([bool]$script:ru) -InitialConsent ($ConsentCheck.IsChecked -eq $true) -ProviderName $provName
    if (-not $res) { return }
    if ($res.russian -ne $script:ru) {
        $script:ru = [bool]$res.russian
        Set-PanelLanguage
    }
    if ($res.completed) {
        $ConsentCheck.IsChecked = [bool]$res.screen_allowed
        if ($res.action -eq "guide") {
            $ModeGuide.IsChecked = $true
            Set-CompactMode $false
            $PromptInput.Text = if ($script:ru) { "что на экране?" } else { "what is on screen?" }
        } elseif ($res.action -eq "grid") {
            $ModeDryRun.IsChecked = $true
            Set-CompactMode $false
            $PromptInput.Text = if ($script:ru) { "раздели на 4 окна" } else { "tile windows 2x2" }
        }
    }
}
if ($SetupWizardBtn) {
    $SetupWizardBtn.Add_Click({ Invoke-OnboardingWizard -Force })
}

$window.Add_ContentRendered({
    if (-not $script:firstRender36) { return }
    $script:firstRender36 = $false
    if (-not $Check -and $env:FREEFALL_SKIP_ONBOARDING -ne "1") {
        Invoke-OnboardingWizard
    }
    if ($env:FREEFALL_DRIVE_START -eq "1" -and -not $ConsentCheck.IsChecked) {
        Set-CompactMode $false
        $ConsentCheck.BringIntoView()
    } else {
        Set-CompactMode $script:fold27
    }
})

$window.Add_SizeChanged({
    $workArea = Get-Area52
    $window.MaxHeight = [Math]::Max(120.0, $workArea.Height - 24.0)
    $maxBottom = $workArea.Bottom - 12
    if (($window.Top + $window.ActualHeight) -gt $maxBottom) {
        $window.Top = [Math]::Max($workArea.Top + 12, $maxBottom - $window.ActualHeight)
    }
    if ($window.Top -lt ($workArea.Top + 4)) {
        $window.Top = $workArea.Top + 12
    }
})

# Run the panel without opening a window, using a disposable language preference.
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$env:FREEFALL_UNIFIED_START = '1'
$env:FREEFALL_DIRECT_START = '1'
$source = [IO.File]::ReadAllText("$PSScriptRoot\freefall-windows.ps1")
$source = $source.Replace('$trayIcon.Visible = $true','$trayIcon.Visible = $false').Replace('$timer.Start()', '')
$check = @'
$script:uiFile = [IO.Path]::GetTempFileName()
try {
    $script:ru = $true
    Set-PanelLanguage
    Refresh-ModeInfo
    Set-CompactMode $true
    if (-not $window.Topmost -or $window.Width -gt 360 -or $QuickHint.Text -ne 'Введите команду') { throw 'compact mode' }
    if ($Orbit27.Visibility -ne 'Visible' -or $Detail27.Visibility -ne 'Collapsed') { throw 'compact indicator' }
    if ($script:frames34.Count -ne 64 -or $Bloom34.Source.PixelWidth -ne 96) { throw 'indicator texture' }
    Set-Card34 's70001' 'Preview 70001' $script:frames34[0]
    Set-Card34 's70002' 'Preview 70002' $script:frames34[1]
    Set-Card34 's70001' 'Refreshed' $script:frames34[2]
    if ($Cards34.Children.Count -ne 2) { throw 'preview reuse' }
    Set-Card34 's70001' '' $null
    Set-Card34 's70002' '' $null
    if ($Shelf34.Visibility -ne 'Collapsed') { throw 'preview cleanup' }
    $script:isolatedJobs = @{1="mspaint";2="notepad"}
    $script:taskStates26 = @{1="running";2="paused"}
    $script:lastTask36 = 2
    Update-Orbit27
    if ($Status27.Text -ne "#1 · Рисую" -or $Count27.Text -ne "· 2") { throw "active task $($Status27.Text)" }
    $script:ru=$false
    $script:isolatedJobs.Remove(1)
    Update-Orbit27
    if ($Status27.Text -ne "Paused") { throw "paused task" }
    $script:isolatedJobs.Clear()
    $script:taskStates26.Clear()
    $script:ru=$true
    Update-Orbit27
    if ($Status27.ToolTip) { throw "stale task" }
    $script:activeJobs["41"] = [pscustomobject]@{title="Рисую снеговика";state="active"}
    $script:activeJobs["42"] = [pscustomobject]@{title="Блокнот";state="queued";queue_position=1}
    $script:currentDrive36="41"
    Update-Orbit27
    if ($Status27.Text -ne "Рисую снеговика" -or $Count27.Text -ne "· 2") { throw "Drive status" }
    $script:activeJobs.Remove("41")
    Update-Orbit27
    if ($Status27.Text -ne "В очереди") { throw "Drive queue" }
    $script:activeJobs.Clear()
    Open-Tasks27
    if ($Detail27.Visibility -ne 'Visible' -or $LiveBar.Height -lt 30) { throw 'task panel' }
    Set-CompactMode $true
    $click = [System.Windows.Controls.Primitives.ButtonBase]::ClickEvent
    $QuickMic.RaiseEvent([System.Windows.RoutedEventArgs]::new($click))
    if ($LiveBar.Visibility -eq 'Visible' -or $LiveToggle.IsChecked) { throw 'consent gate' }
    $PromptInput.Text = 'Черновик'
    foreach ($lang in @('en','ru')) {
        $LanguageBtn.RaiseEvent([System.Windows.RoutedEventArgs]::new($click))
        if ([IO.File]::ReadAllText($script:uiFile) -ne $lang) { throw 'persistence' }
        $expected = if ($lang -eq 'ru') { 'В фоне' } else { 'Background' }
        if ($ModeBackground.Content -ne $expected) { throw 'language' }
        if ($TargetCombo.Text -ne $script:unifiedLabel -or $PromptInput.Text -ne 'Черновик') { throw 'routing or draft' }
        if ($ConsentCheck.IsChecked -or $LiveToggle.IsChecked) { throw 'unexpected capture' }
    }
    Write-Output 'Compact mode, consent and language checks passed.'
} finally {
    $trayIcon.Dispose()
    [IO.File]::Delete($script:uiFile)
}
'@
if (-not $source.Contains('[void]$window.ShowDialog()')) { throw 'Unexpected launcher' }
$test = $source.Substring(0,$source.LastIndexOf('if ($env:FREEFALL_UNIFIED_START -eq "1") {')) + $check
$test = $test.Replace('$PSScriptRoot', '(Join-Path $Root "scripts")')
& ([scriptblock]::Create($test)) -Root $Root

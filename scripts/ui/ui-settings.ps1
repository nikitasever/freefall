# Provider/audio defaults, API key badges, local model discovery, and mode helpers.
# Dot-sourced by scripts/freefall-windows.ps1.

function Has-GeminiKey {
    return (-not [string]::IsNullOrWhiteSpace($env:GEMINI_API_KEY)) -or (-not [string]::IsNullOrWhiteSpace($env:GOOGLE_API_KEY))
}

function Get-DefaultProvider {
    if (-not [string]::IsNullOrWhiteSpace($env:FREEFALL_PROVIDER)) { return $env:FREEFALL_PROVIDER }
    if (-not [string]::IsNullOrWhiteSpace($env:OPENROUTER_API_KEY)) { return "openrouter:google/gemini-3.1-flash-lite" }
    if (Has-GeminiKey) { return "gemini:gemini-3.5-flash-lite" }
    if (-not [string]::IsNullOrWhiteSpace($env:OPENAI_API_KEY)) { return "openai:gpt-5.4-mini" }
    return "fake:demo"
}

function Get-DefaultDecider {
    if (-not [string]::IsNullOrWhiteSpace($env:FREEFALL_DECIDER)) { return $env:FREEFALL_DECIDER }
    if (Has-GeminiKey) { return "google:gemini-decision-2" }
    if (-not [string]::IsNullOrWhiteSpace($env:OPENAI_API_KEY)) { return "openai:gpt-6-luna" }
    return "local"
}

function Get-DefaultStt {
    if (-not [string]::IsNullOrWhiteSpace($env:FREEFALL_STT)) { return $env:FREEFALL_STT }
    if (-not [string]::IsNullOrWhiteSpace($env:OPENAI_API_KEY)) { return "openai:gpt-4o-mini-transcribe" }
    if (Has-GeminiKey) { return "gemini:gemini-3.5-flash-lite" }
    return "openai:gpt-4o-mini-transcribe"
}

function Test-CloudTtsReady([string]$Spec) {
    $raw = if ([string]::IsNullOrWhiteSpace($Spec)) { "auto" } else { $Spec.Trim().ToLowerInvariant() }
    if ($raw -in @("", "local", "off", "none", "disabled")) { return $false }
    if ($raw -eq "auto") {
        return (Has-GeminiKey) -or (-not [string]::IsNullOrWhiteSpace($env:OPENAI_API_KEY))
    }
    if ($raw.StartsWith("gemini") -or $raw.StartsWith("google")) { return (Has-GeminiKey) }
    if ($raw.StartsWith("openai") -or $raw.StartsWith("chatgpt")) { return (-not [string]::IsNullOrWhiteSpace($env:OPENAI_API_KEY)) }
    return $false
}

function Initialize-LocalModelScan {
    $script:Scan35=$window.FindName("Scan35")
    $script:ScanNote35=$window.FindName("ScanNote35")
    $script:localModels35=@()
    $script:probe35=$null
    $script:Scan35.Add_Click({
        if ($script:probe35) { return }
        try {
            $info35=[Diagnostics.ProcessStartInfo]::new()
            $info35.FileName=$pythonExe
            $info35.WorkingDirectory=$Root
            $info35.Arguments="-I -X utf8 -m freefall.local35"
            $info35.UseShellExecute=$false
            $info35.RedirectStandardOutput=$true
            $info35.CreateNoWindow=$true
            $script:probe35=[Diagnostics.Process]::Start($info35)
            $script:read35=$script:probe35.StandardOutput.ReadToEndAsync()
            $script:Scan35.IsEnabled=$false
            $script:ScanNote35.Text="Поиск…"
        } catch { $script:ScanNote35.Text="Ошибка запуска" }
    })
}

function Poll-Models35 {
    if (!$script:probe35 -or !$script:probe35.HasExited -or !$script:read35.IsCompleted) { return }
    try {
        if ($script:probe35.ExitCode -ne 0) { throw "probe" }
        $saved35=$ProviderBox.Text
        foreach ($spec35 in $script:localModels35) { $ProviderBox.Items.Remove($spec35) }
        $script:localModels35=@()
        foreach ($spec35 in ($script:read35.Result | ConvertFrom-Json)) {
            if ($spec35 -cmatch '^(ollama|lmstudio|vllm|llamacpp):[a-zA-Z0-9_./:+@-]{1,96}$') {
                [void]$ProviderBox.Items.Add($spec35)
                $script:localModels35+=$spec35
            }
        }
        $ProviderBox.Text=$saved35
        $script:ScanNote35.Text="Найдено · $($script:localModels35.Count)"
        if ($script:localModels35.Count) { $ProviderBox.IsDropDownOpen=$true }
    } catch { $script:ScanNote35.Text="Ошибка поиска" }
    finally {
        $script:probe35.Dispose()
        $script:probe35=$null
        $script:Scan35.IsEnabled=$true
    }
}

function Update-ApiKeyBadges {
    $map = @(
        @{ Present = (-not [string]::IsNullOrWhiteSpace($env:OPENROUTER_API_KEY)); Border = $BadgeOpenRouter; Label = $BadgeOpenRouterText; Text = "OPENROUTER" },
        @{ Present = (-not [string]::IsNullOrWhiteSpace($env:OPENAI_API_KEY)); Border = $BadgeOpenAI; Label = $BadgeOpenAIText; Text = "OPENAI" },
        @{ Present = (Has-GeminiKey); Border = $BadgeGemini; Label = $BadgeGeminiText; Text = "GEMINI" }
    )
    foreach ($entry in $map) {
        if ($entry.Present) {
            $entry.Border.Background = [System.Windows.Media.BrushConverter]::new().ConvertFromString("#1D382C")
            $entry.Label.Foreground = [System.Windows.Media.BrushConverter]::new().ConvertFromString("#3FD08B")
            $entry.Label.Text = "$($entry.Text) · $(Ui Set)"
        }
        else {
            $entry.Border.Background = [System.Windows.Media.BrushConverter]::new().ConvertFromString("#242731")
            $entry.Label.Foreground = [System.Windows.Media.BrushConverter]::new().ConvertFromString("#979FAF")
            $entry.Label.Text = "$($entry.Text) · $(Ui None)"
        }
    }
}

function Get-SelectedMode {
    if ($ModeBackground.IsChecked) { return "background" }
    if ($ModeDrive.IsChecked) { return "drive" }
    if ($ModeGuide.IsChecked) { return "guide" }
    return "dry-run"
}

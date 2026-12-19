param([switch]$Online)
$ErrorActionPreference = 'Stop'
$failed = $false
try {
    Add-Type -AssemblyName System.Speech
    $voice = New-Object System.Speech.Synthesis.SpeechSynthesizer
    $ru = $voice.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.Name -eq 'ru-RU' } | Select-Object -First 1
    if ($ru) { $voice.SelectVoice($ru.VoiceInfo.Name) }
    else { Write-Warning 'No Russian SAPI voice found' }
    $voice.SetOutputToNull()
    $timer = [Diagnostics.Stopwatch]::StartNew()
    $voice.Speak('Проверка голоса')
    Write-Output "SAPI OK ($($voice.Voice.Culture.Name)), silent synthesis $($timer.ElapsedMilliseconds) ms"
} catch {
    Write-Output 'SAPI failed. Check Windows speech voices.'
    $failed = $true
} finally {
    if ($voice) { $voice.Dispose() }
}
$opts = @()
if ($Online) { $opts += '--online' }
& "$PSScriptRoot\..\.venv\Scripts\python.exe" "$PSScriptRoot\diagnose22.py" @opts
if ($failed -or $LASTEXITCODE) { exit 1 }

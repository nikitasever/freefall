#requires -Version 5.1
[CmdletBinding()]
param(
    # $PSScriptRoot is empty inside a param() default in Windows PowerShell
    # 5.1, so the checkout root is resolved in the body instead.
    [string]$Root = "",
    # Where the Python brain lives. An installed copy (the MSI) ships only the
    # native client and this launcher, so point this at the checkout you ran
    # scripts\install.ps1 in. Defaults to $Root, then to $env:FREEFALL_BRAIN.
    [string]$BrainRoot = "",
    # Resolve the brain and client, print what was found and exit without
    # showing the window. For support and for installer smoke tests.
    [switch]$Check
)

$ErrorActionPreference = "Stop"
if ([string]::IsNullOrWhiteSpace($Root)) {
    $Root = Split-Path -Parent $PSScriptRoot
}
$Root = (Resolve-Path $Root).Path

# The brain and the client are found independently: the MSI installs the client
# beside this script and has no Python, while a source checkout has both under
# $Root. Either layout must work, and the error must say which one is missing.
function Find-Existing([string[]]$Candidates) {
    foreach ($candidate in $Candidates) {
        if (-not [string]::IsNullOrWhiteSpace($candidate) -and (Test-Path -LiteralPath $candidate)) {
            return (Resolve-Path -LiteralPath $candidate).Path
        }
    }
    return $null
}

if ([string]::IsNullOrWhiteSpace($BrainRoot)) { $BrainRoot = $env:FREEFALL_BRAIN }
if ([string]::IsNullOrWhiteSpace($BrainRoot)) { $BrainRoot = $Root }
$BrainRoot = Find-Existing @($BrainRoot)

$pythonExe = Find-Existing @(
    $(if ($BrainRoot) { Join-Path $BrainRoot "runtime\python.exe" }),
    $(if ($BrainRoot) { Join-Path $BrainRoot ".venv\Scripts\python.exe" }),
    (Join-Path $Root "runtime\python.exe"),
    (Join-Path $Root ".venv\Scripts\python.exe")
)
$clientExe = Find-Existing @(
    $(if (-not [string]::IsNullOrWhiteSpace($env:CARGO_TARGET_DIR)) { Join-Path $env:CARGO_TARGET_DIR "release\freefall-windows.exe" }),
    (Join-Path $Root "clients\target\release\freefall-windows.exe"),
    (Join-Path $Root "freefall-windows.exe"),
    (Join-Path $PSScriptRoot "freefall-windows.exe")
)

if ($Check) {
    Write-Output "Root      : $Root"
    Write-Output "BrainRoot : $(if ($BrainRoot) { $BrainRoot } else { '(not found)' })"
    Write-Output "python    : $(if ($pythonExe) { $pythonExe } else { '(not found)' })"
    Write-Output "client    : $(if ($clientExe) { $clientExe } else { '(not found)' })"
    if ($null -eq $pythonExe) {
        Write-Output "result    : NOT READY"
        exit 1
    }
    Write-Output "result    : ready (local background mode)"
    exit 0
}

if ([System.Threading.Thread]::CurrentThread.ApartmentState -ne [System.Threading.ApartmentState]::STA) {
    $relaunchArgs = @("-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File", $PSCommandPath, "-Root", $Root)
    if ($BrainRoot) { $relaunchArgs += @("-BrainRoot", $BrainRoot) }
    Start-Process powershell.exe -ArgumentList ($relaunchArgs | ForEach-Object { if ($_ -match '\s') { "`"$_`"" } else { $_ } }) | Out-Null
    exit 0
}

Add-Type -AssemblyName PresentationFramework
Add-Type -AssemblyName PresentationCore
Add-Type -AssemblyName WindowsBase
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

if (-not ([System.Management.Automation.PSTypeName]'FreefallNative.Win32').Type) {
    $refAssemblies = @(
        [System.Diagnostics.Process].Assembly.Location,
        [System.Windows.Interop.HwndSource].Assembly.Location,
        [System.Windows.Threading.Dispatcher].Assembly.Location
    )
    Add-Type -ReferencedAssemblies $refAssemblies -TypeDefinition @"
using System;
using System.Collections.Concurrent;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Interop;

namespace FreefallNative {
    public static class Win32 {
        [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
        [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
        public const int WM_HOTKEY = 0x0312;
        public const uint MOD_CONTROL = 0x0002;
        public const uint MOD_SHIFT = 0x0004;
        public const uint MOD_NOREPEAT = 0x4000;
        public const uint VK_SPACE = 0x20;

        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool RegisterHotKey(IntPtr hWnd, int id, uint fsModifiers, uint vk);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern bool UnregisterHotKey(IntPtr hWnd, int id);

        [DllImport("user32.dll")]
        public static extern bool DestroyIcon(IntPtr hIcon);

        [DllImport("user32.dll")]
        public static extern bool SetForegroundWindow(IntPtr hWnd);
    }

    public static class ProcessBridge {
        public static Process Start(
            string executable,
            string arguments,
            string workingDirectory,
            string label,
            bool withStdin,
            bool parseJsonStdout,
            ConcurrentQueue<string> logQueue,
            ConcurrentQueue<string> eventQueue
        ) {
            var start = new ProcessStartInfo {
                FileName = executable,
                Arguments = arguments,
                WorkingDirectory = workingDirectory,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                RedirectStandardInput = withStdin,
                StandardOutputEncoding = new UTF8Encoding(false),
                StandardErrorEncoding = new UTF8Encoding(false),
            };
            var process = new Process { StartInfo = start };
            process.OutputDataReceived += (sender, e) => {
                if (e.Data == null) return;
                if (parseJsonStdout && e.Data.TrimStart().StartsWith("{")) {
                    eventQueue.Enqueue(e.Data);
                } else {
                    logQueue.Enqueue("[" + label + "] " + e.Data);
                }
            };
            process.ErrorDataReceived += (sender, e) => {
                if (e.Data == null) return;
                logQueue.Enqueue("[" + label + "] " + e.Data);
            };
            if (!process.Start()) {
                throw new InvalidOperationException("Could not start " + label + ".");
            }
            process.BeginOutputReadLine();
            process.BeginErrorReadLine();
            return process;
        }
    }

    public static class Compact27 {
        public static bool Folded;
        private static HwndSourceHook handler;
        public static void Attach(IntPtr handle) {
            var source = HwndSource.FromHwnd(handle);
            if (source == null) return;
            handler = (IntPtr h, int message, IntPtr wp, IntPtr lp, ref bool handled) => {
                if (Folded && message == 0x0021) {
                    handled = true;
                    return new IntPtr(3);
                }
                return IntPtr.Zero;
            };
            source.AddHook(handler);
        }
    }

    public static class HotkeyBridge {
        private static int _hotkeyId;
        private static int _pending;
        private static HwndSourceHook _hook;

        public static bool Attach(IntPtr hwnd, int id) {
            var source = HwndSource.FromHwnd(hwnd);
            if (source == null) return false;
            _hotkeyId = id;
            _hook = (IntPtr h, int msg, IntPtr wParam, IntPtr lParam, ref bool handled) => {
                if (msg == Win32.WM_HOTKEY && wParam.ToInt32() == _hotkeyId) {
                    Interlocked.Exchange(ref _pending, 1);
                    handled = true;
                }
                return IntPtr.Zero;
            };
            source.AddHook(_hook);
            uint mods = Win32.MOD_CONTROL | Win32.MOD_SHIFT | Win32.MOD_NOREPEAT;
            return Win32.RegisterHotKey(hwnd, id, mods, Win32.VK_SPACE);
        }

        public static bool Consume() {
            return Interlocked.Exchange(ref _pending, 0) == 1;
        }
    }
}
"@
}

$script:brainProcess = $null
$script:clientProcess = $null
$script:clientStdin = $null
$script:brainPort = 8765
$script:sessionSignature = $null
$script:outputQueue = [System.Collections.Concurrent.ConcurrentQueue[string]]::new()
$script:eventQueue = [System.Collections.Concurrent.ConcurrentQueue[string]]::new()
$script:pendingAction = $null
$script:isTaskActive = $false
$script:isLiveActive = $false
$script:isConsentAccepted = $false
$script:hotkeyId = 9412
$script:hotkeyRegistered = $false
$script:windowHandle = [IntPtr]::Zero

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

function Start-LoggedProcess(
    [string]$Executable,
    [string[]]$Arguments,
    [string]$Label,
    [bool]$WithStdin = $false,
    [bool]$ParseJsonStdout = $false
) {
    $argString = (($Arguments | ForEach-Object { ConvertTo-ProcessArgument $_ }) -join ' ')
    return [FreefallNative.ProcessBridge]::Start(
        $Executable,
        $argString,
        $Root,
        $Label,
        $WithStdin,
        $ParseJsonStdout,
        $script:outputQueue,
        $script:eventQueue
    )
}

function Stop-ClientProcess {
    $script:bgLive = ""
    if ($null -ne $script:clientStdin) {
        try {
            $script:clientStdin.WriteLine('{"type":"quit"}')
            $script:clientStdin.Dispose()
        }
        catch {
            # Ignore pipe closed during shutdown.
        }
        $script:clientStdin = $null
    }
    if ($null -ne $script:clientProcess) {
        try {
            if (-not $script:clientProcess.HasExited) {
                [void]$script:clientProcess.WaitForExit(1200)
            }
            if (-not $script:clientProcess.HasExited) {
                $script:clientProcess.Kill()
                [void]$script:clientProcess.WaitForExit(2000)
            }
        }
        catch {
            $script:outputQueue.Enqueue("[app] Could not stop client: $($_.Exception.Message)")
        }
        $script:clientProcess.Dispose()
        $script:clientProcess = $null
    }
    $script:sessionSignature = $null
    $script:isTaskActive = $false
    $script:isLiveActive = $false
}

function Stop-ManagedProcesses {
    Stop-BackgroundJobs
    Stop-ClientProcess
    if ($null -ne $script:brainProcess) {
        try {
            if (-not $script:brainProcess.HasExited) {
                $script:brainProcess.Kill()
                [void]$script:brainProcess.WaitForExit(3000)
            }
        }
        catch {
            $script:outputQueue.Enqueue("[app] Could not stop brain: $($_.Exception.Message)")
        }
        $script:brainProcess.Dispose()
        $script:brainProcess = $null
    }
}

function Find-LoopbackPort([int]$Preferred = 8765) {
    foreach ($candidate in @($Preferred)) {
        $probe = [System.Net.Sockets.TcpClient]::new()
        try {
            $probe.Connect("127.0.0.1", $candidate)
        }
        catch {
            return $candidate
        }
        finally {
            $probe.Dispose()
        }
    }
    $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
    try {
        $listener.Start()
        return ([System.Net.IPEndPoint]$listener.LocalEndpoint).Port
    }
    finally {
        $listener.Stop()
    }
}

function New-TrayIcon {
    $bmp = [System.Drawing.Bitmap]::new(32, 32)
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $g.Clear([System.Drawing.Color]::Transparent)
    $coral = [System.Drawing.Color]::FromArgb(255, 255, 98, 51)
    $bgBrush = [System.Drawing.SolidBrush]::new($coral)
    $g.FillEllipse($bgBrush, 2, 2, 28, 28)
    $whiteBrush = [System.Drawing.SolidBrush]::new([System.Drawing.Color]::White)
    $wing = [System.Drawing.Point[]]@(
        [System.Drawing.Point]::new(16, 7),
        [System.Drawing.Point]::new(24, 19),
        [System.Drawing.Point]::new(16, 16),
        [System.Drawing.Point]::new(8, 19)
    )
    $g.FillPolygon($whiteBrush, $wing)
    $g.Dispose()
    $bgBrush.Dispose()
    $whiteBrush.Dispose()
    $hIcon = $bmp.GetHicon()
    $icon = [System.Drawing.Icon]::FromHandle($hIcon)
    $cloned = [System.Drawing.Icon]$icon.Clone()
    [void][FreefallNative.Win32]::DestroyIcon($hIcon)
    $icon.Dispose()
    $bmp.Dispose()
    return $cloned
}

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

# Parallel clients have individual pipes, event queues and process bindings.
$script:bgJobs = @{}
$script:bgTargets = @{}
$script:bgLive = ""
$script:bgDrawing = "Drawing to PNG"
$script:bgSeq = 0

$script:autoLabel = "Auto - voice and text"
$script:router = $null

$script:unifiedLabel = "Unified - voice + text"
$script:unifiedHelp = "The model receives conversation history, tasks and file previews. Visual tasks share window frames and controls until stopped or finished. Audio goes to speech recognition. Search uses DuckDuckGo."
$script:poolLabel = "Auto - isolated"
$script:directLabel = "Direct - Office"
$script:directHelp = "One open file per app. Append / empty cells / empty titles. Word: Hello; Excel B2: 42; PowerPoint 1: Plan"

function Update-DirectMode {
    $direct = ($TargetCombo.SelectedItem -in @($script:directLabel,$script:unifiedLabel)) -or $script:poolWorker.Direct -or $script:poolWorker.Unified
    if ($script:windowHandle -ne [IntPtr]::Zero -and $script:windowHandle) {
        if ($direct -and $script:hotkeyRegistered) {
            if ([FreefallNative.Win32]::UnregisterHotKey($script:windowHandle, $script:hotkeyId)) {
                $script:hotkeyRegistered = $false
                $script:hotkeySuspended = $true
            }
        } elseif (-not $direct -and $script:hotkeySuspended) {
            $script:hotkeyRegistered = [FreefallNative.Win32]::RegisterHotKey($script:windowHandle, $script:hotkeyId, 0x4006, 0x20)
            $script:hotkeySuspended = -not $script:hotkeyRegistered
        }
    }
    if ($TargetCombo) { $TargetCombo.ToolTip = $DisclosureSummary.Text }
}
$script:vmLabel = "Auto - VM only"
$script:poolWorker = $null
$script:lastTask36 = $null
$script:isolatedJobs = @{}
$script:taskStates26 = @{}

function Stop-Isolated {
    $pool = $script:poolWorker
    $script:poolWorker = $null
    $script:isolatedJobs.Clear()
    $script:taskStates26.Clear()
    Clear-Rows52 "u"
    if ($Cards34) { $Cards34.Children.Clear(); $script:cardsById34.Clear(); $Shelf34.Visibility="Collapsed" }
    if ($TaskScroll26) { $TaskScroll26.Visibility = "Collapsed" }
    if ($ScenePreview) { $ScenePreview.Visibility="Collapsed"; $ScenePreview.Source=$null }
    if ($WindowPreview) { $WindowPreview.Source=$null; $WindowPreview.Visibility="Collapsed" }
    Update-DirectMode
    if ($OpenApps) { $OpenApps.IsEnabled = $true }
    if (-not $pool) { return }
    if (-not $script:preserveQueue) {
        try { $pool.Writer.WriteLine('{"type":"stop"}') } catch {}
    }
    try { $pool.Writer.Dispose() } catch {}
    try {
        if (-not $pool.Process.WaitForExit(2000)) { $pool.Process.Kill() }
    } catch { Add-FeedLine "Check background worker shutdown." }
    $pool.Process.Dispose()
}

function Send-Isolated($Command,$route355=$script:router) {
    if (-not $ConsentCheck.IsChecked -or -not $ModeBackground.IsChecked) { return }
    if ($Command.type -eq "cancel" -and -not $script:isolatedJobs.ContainsKey([int]$Command.number)) {
        Add-FeedLine "No active job with that number."
        return
    }
    try {
        if ($Command.type -eq "unified") {
            if (-not $route355.Unified -or ($script:poolWorker -and (-not $script:poolWorker.Unified -or $script:poolWorker.Provider -ne $route355.Provider))) {
                Add-FeedLine "Press Stop before changing sessions."
                return
            }
            $script:talkEpoch++
            $script:asking27 = [DateTime]::MinValue
            Silence-AutoVoice
            $Command = @{type="unified"; text=$Command.text; provider=$route355.Provider; epoch=$script:talkEpoch}
        }
        if ($Command.type -ne "cancel" -and
            (([bool]$route355.Direct -ne ($Command.type -eq "direct")) -or
             ($script:poolWorker -and [bool]$script:poolWorker.Direct -ne [bool]$route355.Direct))) {
            Add-FeedLine "Wrong worker. Press Stop before switching modes."
            return
        }
        if ($Command.type -in @("retry","revise")) {
            if (-not $script:poolWorker -or $script:poolWorker.VMOnly -or $route355.VMOnly -or
                $script:poolWorker.Provider -ne $route355.Provider) {
                Add-FeedLine "Use the same active isolated session and provider."
                return
            }
        }
        if (-not $script:poolWorker) {
            $events = [Collections.Concurrent.ConcurrentQueue[string]]::new()
            $worker = if ($route355.Unified) { "scripts\unified_worker.py" } elseif ($route355.Direct) { "scripts\direct_worker.py" } else { "scripts\isolated_worker.py" }
            $line = '-X utf8 ' + (ConvertTo-ProcessArgument (Join-Path $Root $worker))
            $proc = [FreefallNative.ProcessBridge]::Start($pythonExe,$line,$Root,"pool",$true,$true,$script:outputQueue,$events)
            $script:poolWorker = @{Process=$proc; Events=$events; Unified=[bool]$route355.Unified; Direct=[bool]$route355.Direct; Provider=$route355.Provider; VMOnly=$route355.VMOnly; OpenApps=([bool]$OpenApps.IsChecked -and -not $route355.VMOnly)}
            if ($OpenApps) { $OpenApps.IsEnabled = $false }
            $script:poolWorker.Writer = [IO.StreamWriter]::new($proc.StandardInput.BaseStream,[Text.UTF8Encoding]::new($false))
            $script:poolWorker.Writer.AutoFlush = $true
        }
        if ($Command.type -in @("restore","discard")) {
            if ($script:poolWorker.VMOnly -ne $route355.VMOnly -or $script:poolWorker.Provider -ne $route355.Provider) {
                Add-FeedLine "Select the original mode and provider."
                return
            }
            $Command = @{type=$Command.type; provider=$route355.Provider; vmOnly=$route355.VMOnly; openApps=$false}
        }
        if ($Command.type -eq "batch") {
            if ($script:poolWorker.Provider -ne $route355.Provider) {
                Add-FeedLine "Press Stop before changing providers."
                return
            }
            $Command = @{type="batch"; jobs=@($Command.jobs); provider=$route355.Provider; openApps=$script:poolWorker.OpenApps; vmOnly=$script:poolWorker.VMOnly}
        }
        $script:poolWorker.Writer.WriteLine(($Command | ConvertTo-Json -Depth 9 -Compress))
    } catch {
        Add-FeedLine "Worker unavailable. Check Python and background dependencies."
        Stop-Isolated
    }
    Update-BackgroundList
}

function Poll-Isolated {
    $pool = $script:poolWorker
    if (-not $pool) { return }
    if (-not $ConsentCheck.IsChecked -or -not $ModeBackground.IsChecked) { Stop-Isolated; return }
    $raw = $null
    $changed = $false
    while ($pool.Events.TryDequeue([ref]$raw)) {
        try { $ev = $raw | ConvertFrom-Json } catch { continue }
        if ($ev.type -in @("scene32","thumb34")) {
            if ($ev.type -eq "thumb34" -and !$ev.path) { Set-Card34 "s$($ev.number)" "" $null; continue }
            if (!$ev.path) { $ScenePreview.Visibility="Collapsed"; $ScenePreview.Source=$null }
            elseif ($ev.path -cmatch '^Results/scene-[a-f0-9]{12}/live\.png$') {
                try {
                    $stream=[IO.MemoryStream]::new([IO.File]::ReadAllBytes((Join-Path $Root $ev.path)))
                    try {
                        $bitmap=[Windows.Media.Imaging.BitmapImage]::new()
                        $bitmap.BeginInit()
                        $bitmap.CacheOption=[Windows.Media.Imaging.BitmapCacheOption]::OnLoad
                        if ($ev.type -eq "thumb34") { $bitmap.DecodePixelWidth=192 }
                        $bitmap.StreamSource=$stream
                        $bitmap.EndInit()
                        $bitmap.Freeze()
                        Set-Card34 "s$($ev.number)" "Холст $($ev.number)" $bitmap
                        if ($ev.type -eq "thumb34") { continue }
                        $ScenePreview.Source=$bitmap
                        $ScenePreview.Visibility="Visible"
                        $ScenePreview.ToolTip="Холст $($ev.number) · $($ev.path)"
                    } finally { $stream.Dispose() }
                } catch { Add-FeedLine "Ошибка просмотра холста" }
            }
            continue
        }
        if ($ev.type -eq "reply") {
            if ($ev.epoch -eq $script:talkEpoch -and -not $script:autoTalking) {
                if ($env:FREEFALL_TIMINGS -eq "1" -and $null -ne $ev.first_ms) {
                    Add-FeedLine "Модель до первой части ответа · $($ev.first_ms) мс"
                }
                Add-FeedLine $ev.message
                Show-Reply27 $ev.message
                if ($LiveBar.Visibility -eq "Visible" -and $script:isLiveActive) {
                    $LiveCaption.Text = $ev.message
                    $LiveCaption.Visibility = "Visible"
                    $script:captionUntil = [DateTime]::UtcNow.AddSeconds(6)
                }
                Speak-AutoStatus 0 "reply" $ev.message
            }
            continue
        }
        if ($ev.type -in @("error","notice")) {
            Add-FeedLine $ev.message
            if ($ev.message -match "Подтверждаю") {
                $script:asking27 = [DateTime]::UtcNow.AddSeconds(60)
                $script:preview27 = $ev.message
            }
            if ($ev.type -eq "error" -or $ev.message -match "Уточни|Укажите|Выберите|[?]|Подтверждаю|Готово|Остановлено|Пауза|Найдено") { Show-Reply27 $ev.message }
            if ($pool.Unified -and $ev.message -match "^(Проект · (Готово|Остановлено|Обновляю)|Активных задач нет|Нет активной задачи|Нет однозначной|Уточните|Укажите номер|Нет подходящей|Уточнение принято)") { Speak-AutoStatus 0 "reply" $ev.message }
            continue
        }
        if ($ev.type -eq "preview52") { Set-Files52 "u$($ev.number)" $ev.message; continue }
        if ($ev.type -ne "progress") { continue }
        $changed = $true
        if ($ev.state -in @("failed","done")) { Show-Reply27 $ev.message }
        $id = [int]$ev.number
        if ($pool.Unified -and $ev.app -like "*/watch" -and $ev.message -match '^(Results/[a-z]+-[a-f0-9]{12}/[0-9]{2}\.png)') {
            try {
                $file = Join-Path $Root $Matches[1]
                $image = [Windows.Media.Imaging.BitmapImage]::new()
                $image.BeginInit()
                $image.CacheOption = [Windows.Media.Imaging.BitmapCacheOption]::OnLoad
                $image.DecodePixelWidth = 380
                $image.UriSource = [Uri]::new($file)
                $image.EndInit()
                $image.Freeze()
                Set-Card34 "w$id" "Окно $id" $image
                $WindowPreview.Source = $image
                $WindowPreview.Visibility = "Visible"
            } catch { Add-FeedLine "Preview unavailable. See Results." }
        }
        if ($ev.message -match '^@6[56] ' -and $script:fold27) {
            $Status27.ToolTip=Format-Step65 $ev.message $script:ru
            $script:hint65=$Status27.ToolTip
            $script:until65=[DateTime]::UtcNow.AddMilliseconds(600)
        }
        $ev.message=Format-Step65 $ev.message $script:ru
        $app65=Format-Step65 $ev.app $script:ru
        $row = "#$id   $app65   $(Ui $ev.state)"
        if ($ev.state -in @("queued","running","paused","waiting")) { if ($ev.state -eq "running") { $script:lastTask36 = $id }; $script:isolatedJobs[$id] = $row; $script:taskStates26[$id] = $ev.state }
        else { Set-Card34 "w$id" "" $null; $script:isolatedJobs.Remove($id); $script:taskStates26.Remove($id) }
        Set-Row52 "u$id" "#$id   $($ev.app)" $ev.state $ev.message
        Add-FeedLine "$row  $($ev.message)"
        Speak-AutoStatus $id $ev.state
    }
    if ($pool.Process.HasExited) { Add-FeedLine "Worker closed."; Stop-Isolated; $changed = $true }
    if ($changed) { Update-BackgroundList }
}

$script:talkEpoch = 0
$script:autoVoice = $null
$script:autoTalking = $false
function Silence-AutoVoice {
    if ($script:autoVoice) {
        try { $script:autoVoice.SpeakAsyncCancelAll() } catch {}
    }
}

function Interrupt-Conversation {
    $script:talkEpoch++
    Silence-AutoVoice
    if ($script:poolWorker.Unified) {
        try { $script:poolWorker.Writer.WriteLine('{"type":"interrupt"}') } catch {}
    }
}

function Speak-AutoStatus($Number, $State, $Reply = "") {
    if ($script:quietLive -or -not $script:router.Live -or $script:router.VMOnly -or -not $HeadsetMode.IsChecked -or $script:autoTalking) { return }
    if ($State -notin @("done","failed","reply")) { return }
    try {
        if (-not $script:autoVoice) {
            Add-Type -AssemblyName System.Speech
            $script:autoVoice = New-Object System.Speech.Synthesis.SpeechSynthesizer
            $ru = $script:autoVoice.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.Name -eq "ru-RU" } | Select-Object -First 1
            if ($ru) { $script:autoVoice.SelectVoice($ru.VoiceInfo.Name) }
        }
        $russian = $script:autoVoice.Voice.Culture.Name -eq "ru-RU"
        $status = if ($State -eq "reply") { $Reply } elseif ($State -eq "done") {
            if ($russian) { "Задача $Number выполнена." } else { "Task $Number completed." }
        } else {
            if ($russian) { "Ошибка в задаче $Number." } else { "Task $Number failed." }
        }
        if ($script:router.Unified -and $script:poolWorker) {
            try { $script:poolWorker.Writer.WriteLine((@{type="spoken64";text=$status} | ConvertTo-Json -Compress)) } catch {}
        }
        [void]$script:autoVoice.SpeakAsync($status)
    } catch { Add-FeedLine "Local speech unavailable." }
}

function Stop-Auto {
    if ($script:router.Unified -and $script:router.Live) { Interrupt-Conversation } else { Silence-AutoVoice }
    $script:autoTalking = $false
    $job = $script:router
    if (-not $job) { return }
    $script:router = $null
    try { if (-not $job.Process.HasExited) { $job.Process.Kill() } } catch { Add-FeedLine "Could not stop Auto." }
    $job.Process.Dispose()
    $TargetCombo.IsEnabled = $true
    $RefreshWindowsBtn.IsEnabled = $true
    if ($job.Live) {
        $script:isLiveActive = $false
        $LiveToggle.IsChecked = $false
        Update-MicState $false
    }
    Update-BackgroundList
    Set-UiStatus "Background" "#A4A9B5" "Auto off" "See the activity feed for results."
}

function Start-Auto($Request) {
    $live = $Request.type -eq "live"
    $Request.unified = $TargetCombo.Text -eq $script:unifiedLabel
    if ($Request.unified -and $script:router.Unified -and $script:router.Live -and $Request.type -eq "text") {
        $PromptInput.Text = ""
        if ($Request.text.Trim() -match '^(стоп|останови всё|останови все|stop|stop all)[.!?]*$') { Stop-BackgroundJobs; return }
        Send-Isolated @{type="unified"; text=$Request.text}
        return
    }
    if ($script:router -or $script:bgLive -or @($script:bgJobs.Values | Where-Object Recording).Count) {
        Add-FeedLine "Finish recording or switch off Live before starting another Auto input."
        if ($live) { $LiveToggle.IsChecked = $false }
        return
    }
    $Request.vmOnly = $TargetCombo.Text -eq $script:vmLabel
    $Request.direct = $TargetCombo.Text -eq $script:directLabel
    $Request.privatePool = $Request.unified -or $Request.direct -or $Request.vmOnly -or $TargetCombo.Text -eq $script:poolLabel
    if ($Request.direct -or $Request.unified) {
        Update-DirectMode
        if ($script:hotkeyRegistered -or $script:clientProcess) {
            Add-FeedLine "Stop the native session and release the hotkey first."
            if ($live) { $LiveToggle.IsChecked = $false }
            return
        }
    }
    if ($script:poolWorker -and ([bool]$script:poolWorker.Unified -ne $Request.unified -or $script:poolWorker.VMOnly -ne $Request.vmOnly -or [bool]$script:poolWorker.Direct -ne $Request.direct)) {
        Add-FeedLine "Press Stop before changing background mode."
        if ($live) { $LiveToggle.IsChecked = $false }
        return
    }
    if ($Request.privatePool -and (-not $ConsentCheck.IsChecked -or -not $pythonExe -or $script:bgJobs.Count)) {
        if (-not $ConsentCheck.IsChecked) {
            Set-CompactMode $false
            $ConsentCheck.BringIntoView()
            Add-FeedLine $(if ($script:ru) { "Для голосового режима разрешите захват экрана и голоса." } else { "Allow screen and voice capture first." })
        } elseif (-not $pythonExe) {
            Add-FeedLine $(if ($script:ru) { "Не найден Python. Проверьте установку Freefall." } else { "Python missing. Check Freefall installation." })
        } else {
            Add-FeedLine $(if ($script:ru) { "Сначала завершите активные задания в окнах." } else { "Finish active window jobs first." })
        }
        if ($live) { $LiveToggle.IsChecked = $false }
        return
    }
    if (-not $Request.privatePool -and -not (Ensure-InteractiveSession -BrainOnly)) {
        if ($live) { $LiveToggle.IsChecked = $false }
        return
    }
    if (-not $Request.privatePool) { Populate-Windows }
    $Request.targets = @(foreach ($label in $script:bgTargets.Keys) {
        @{app=($label -replace '  \[\d+\]$',''); key=$script:bgTargets[$label]}
    })
    if ($Request.privatePool) { $Request.targets = @() }
    $Request.provider = $ProviderBox.Text.Trim()
    $Request.stt = $SttBox.Text.Trim()
    if ($Request.unified -and $Request.type -eq "text") {
        $typed355 = $Request.text.Trim()
        if ($typed355 -match '^(?:(?:фрифолл?|фри фолл?|freefall)[, :—]+)?(стоп|останови всё|останови все|stop|stop all)[.!?]*$') { Stop-BackgroundJobs; return }
        if (!$typed355 -or $typed355.Length -gt 4000) { Add-FeedLine "Уточните команду · до 4000 знаков"; return }
        if ($script:poolWorker -and $script:poolWorker.Provider -ne $Request.provider) { Add-FeedLine "Сначала остановите сессию"; return }
        $PromptInput.Text=""
        Send-Isolated @{type="unified"; text=$typed355} $Request
        return
    }
    $events = [Collections.Concurrent.ConcurrentQueue[string]]::new()
    $line = '-X utf8 ' + (ConvertTo-ProcessArgument (Join-Path $Root "scripts\voice_auto.py"))
    $proc = $null
    try {
        $proc = [FreefallNative.ProcessBridge]::Start($pythonExe,$line,$Root,"auto",$true,$true,$script:outputQueue,$events)
        $writer = [IO.StreamWriter]::new($proc.StandardInput.BaseStream,[Text.UTF8Encoding]::new($false))
        $writer.WriteLine(($Request | ConvertTo-Json -Depth 5 -Compress))
        $writer.Dispose()
    } catch {
        if ($proc) { try { $proc.Kill() } catch {}; $proc.Dispose() }
        Add-FeedLine "Cannot start Auto. Check Python."
        if ($live) { $LiveToggle.IsChecked = $false }
        return
    }
    $script:router = @{Process=$proc; Events=$events; Live=$live; Unified=$Request.unified; Direct=$Request.direct; VMOnly=$Request.vmOnly; Provider=$Request.provider; Display=$DisplayBox.Text.Trim(); State="Starting"}
    if ($live -and $Request.unified -and !$script:poolWorker -and $env:FREEFALL_SPEED -eq "turbo") {
        Send-Isolated @{type="warm355"}
    }
    $TargetCombo.IsEnabled = $false
    $RefreshWindowsBtn.IsEnabled = $false
    if ($Request.type -eq "text") { $PromptInput.Text = "" }
    if ($Request.type -eq "voice_file") { $VoicePathBox.Text = "" }
    if ($live) { $script:isLiveActive = $true; Set-CompactMode $true; Update-MicState $false }
    $detail = if ($Request.unified) { $script:unifiedHelp } elseif ($Request.direct) { $script:directHelp } elseif ($Request.vmOnly) { "VM queue: /restore or /discard. Supported outputs copied to Results." } elseif ($Request.privatePool) { "Local results in Results. No VM required." } else { "Up to three open targets." }
    Set-UiStatus "Auto" "#3FD08B" "Background" $detail
    Update-BackgroundList
}

function Submit-AutoPlan($Jobs) {
    if (-not $script:router -or -not $ConsentCheck.IsChecked -or -not $ModeBackground.IsChecked) { return }
    $counts = @{}
    foreach ($k in $script:bgJobs.Keys) { $counts[$k] = 1 + $script:bgJobs[$k].Pending.Count }
    $items = @()
    foreach ($part in $Jobs) {
        $key = [string]$part.key
        $drawing = $key -eq "png"
        $label = if ($drawing) { $script:bgDrawing } else {
            $script:bgTargets.Keys | Where-Object { $script:bgTargets[$_] -eq $key } | Select-Object -First 1
        }
        if (-not $label -or [string]::IsNullOrWhiteSpace($part.text)) { Add-FeedLine "Invalid target. Restart Auto."; return }
        $counts[$key] = 1 + [int]$counts[$key]
        if ($counts.Count -gt 3 -or $counts[$key] -gt 9) { Add-FeedLine "Targets busy. Group not started."; return }
        $payload = if ($drawing) { @{text=$part.text; provider=$script:router.Provider} } else { @{type="text";text=$part.text} }
        $script:bgSeq++
        $items += [pscustomobject]@{ Number=$script:bgSeq; Key=$key; Label=$label; Drawing=$drawing
            Payload=$payload; Display=$script:router.Display }
    }
    foreach ($item in $items) {
        $running = $script:bgJobs[$item.Key]
        if ($running) { $running.Pending.Enqueue($item) }
        elseif (-not (Start-BackgroundJob $item ([Collections.Queue]::new()))) { return }
        Add-FeedLine "#$($item.Number) $($item.Label) - $($item.Payload.text)"
    }
    Update-BackgroundList
}

function Poll-Auto {
    $job = $script:router
    if (-not $job) { return }
    if (-not $ConsentCheck.IsChecked -or -not $ModeBackground.IsChecked) { Stop-Auto; return }
    $exited = $job.Process.HasExited
    if ($exited) { $job.Process.WaitForExit() }
    $raw = $null
    while ($job.Events.TryDequeue([ref]$raw)) {
        try { $ev = $raw | ConvertFrom-Json } catch { continue }
        switch ($ev.type) {
            "listening" { $job.State = "Listening"; Update-BackgroundList }
            "processing" { $job.State = "Processing"; Update-BackgroundList }
            "meter52" {
                $script:peak52=[double]$ev.level
                $script:lastPeak52=[DateTime]::UtcNow
                if (!$script:micMuted) { $Wave.RenderTransform.ScaleY=0.35+$script:peak52/100.0 }
            }
            "aec65" { Add-FeedLine $(if ($script:ru) { "Эхоподавление включено" } else { "Echo cancellation active" }) }
            "barge65" { if (!$script:micMuted) { Interrupt-Conversation; $Reply27.IsOpen=$false } }
            "speech_start" { $script:autoTalking = $true; Interrupt-Conversation; $Reply27.IsOpen = $false; $Wave.RenderTransform.ScaleY = 1; $LiveCaption.Visibility = "Collapsed" }
            "timing" { if ($env:FREEFALL_TIMINGS -eq "1") { Add-FeedLine "STT · $($ev.ms) мс" } }
            "fragment" { Add-FeedLine $ev.message }
            "partial355" { if ($script:autoTalking) { $Status27.ToolTip=$ev.text } }
            "speech_end" { $Status27.ToolTip=$null; $script:autoTalking = $false; $Wave.RenderTransform.ScaleY = 0.45 }
            "heard" { Add-FeedLine "$(Ui You) · $($ev.text)" }
            "plan" { Submit-AutoPlan $ev.jobs }
            "restore" { Send-Isolated $ev }
            "discard" { Send-Isolated $ev }
            "unified" { Send-Isolated $ev }
            "direct" { Send-Isolated $ev }
            "batch" { Send-Isolated $ev }
            "cancel" { Send-Isolated $ev }
            "revise" { Send-Isolated $ev }
            "retry" { Send-Isolated $ev }
            "error" { Set-CompactMode $false; Add-FeedLine $ev.message }
            "stop" { Stop-BackgroundJobs; Add-FeedLine "Stopped all background tasks."; return }
        }
    }
    if ($exited) {
        if ($job.Process.ExitCode -ne 0) { Add-FeedLine "Auto exited. Check Settings and session log." }
        Stop-Auto
    }
}

function Read-WindowTargets {
    $script:bgTargets.Clear()
    if (-not $clientExe) { return }
    try { $lines = & $clientExe windows 2>$null } catch { return }
    foreach ($line in $lines) {
        if ($line -match '^\s*(\d+)\s+(\d+)\s+(.+?\.exe)\s+yes\s+') {
            $number = $matches[1]
            $stamp = $matches[2]
            $app = $matches[3].Trim()
            if ($app -eq "freefall-windows.exe" -or $number -eq "$PID" -or $stamp -eq "0") { continue }
            $script:bgTargets["$app  [$number]"] = "$number@$stamp"
        }
    }
}

# The UI timer owns all state. No global keyboard or mouse hooks.
$script:rows52=@{}
$script:views52=@{}
$script:next52=[datetime]::MinValue
$script:peak52=0.0
$script:lastPeak52=[datetime]::MinValue
function Get-Left52([double]$center,[double]$width,[double]$left,[double]$span) {
    if ([double]::IsNaN($center)) { $center=$left+$span/2 }
    return [math]::Max($left,[math]::Min(($left+$span-$width),($center-$width/2)))
}
function Get-Area52 {
    try {
        $src=[Windows.PresentationSource]::FromVisual($window)
        if ($src -and $src.Handle -ne [IntPtr]::Zero) {
            $r=[System.Windows.Forms.Screen]::FromHandle($src.Handle).WorkingArea
            $m=$src.CompositionTarget.TransformFromDevice
            return [Windows.Rect]::new(($r.X*$m.M11),($r.Y*$m.M22),($r.Width*$m.M11),($r.Height*$m.M22))
        }
    } catch {}
    return [System.Windows.SystemParameters]::WorkArea
}
function Set-Row52($key,$label,$state,$message) {
    if ($state -notin @("active","queued","running","paused","waiting")) {
        $script:rows52.Remove($key)
        return
    }
    if (!$script:rows52.ContainsKey($key)) {
        $script:rows52[$key]=@{Since=[Diagnostics.Stopwatch]::StartNew(); Log=@(); Files=@(); State=""; Label=""}
    }
    $r=$script:rows52[$key]
    $r.Label=$label
    $r.State=$state
    if ($message -cmatch '^(?:PNG проверен|PNG verified) · (Results/Studio-[a-f0-9]{12}\.png)$') { $r.Files=@($Matches[1]) }
    $line=("$message" -replace '\s+',' ').Trim()
    if (!$line) { $line=$state }
    if ($line.Length -gt 180) { $line=$line.Substring(0,177)+"…" }
    if (!$r.Log.Count -or $r.Log[-1] -ne $line) { $r.Log=@(($r.Log + $line) | Select-Object -Last 4) }
}
function Set-Files52($key,$message) {
    if (!$script:rows52.ContainsKey($key) -or $message -cnotmatch '^(Background-[a-f0-9]{12}) (draw|watch|scan|learn|play)$') { return }
    $dir52=$Matches[1]
    $names52=if ($Matches[2] -eq "draw") { @("vector-live.png","raster-live.png") } else { "live.png" }
    $script:rows52[$key].Files=@(foreach ($file52 in $names52) { "Results/$dir52/$file52" })
}
function Clear-Rows52([string]$prefix) {
    foreach ($k in @($script:rows52.Keys)) { if ($k.StartsWith($prefix)) { $script:rows52.Remove($k) } }
    foreach ($k in @($script:views52.Keys)) {
        if ($k.StartsWith($prefix)) {
            $TaskStack26.Children.Remove($script:views52[$k].Frame)
            $script:views52.Remove($k)
        }
    }
}
function Get-Actions52($key,$state,$label,$unified) {
    if ($key -cmatch '^d[0-9]+$') {
        if ($state -eq "queued") { "cancel"; "next" }
    } elseif ($key -cmatch '^u[0-9]+$') {
        "cancel"
        $n=[int]$key.Substring(1)
        if ($unified -and ($n -lt 10000 -or $n -ge 60001 -or $label -match "mspaint")) {
            if ($state -eq "paused") { "resume" } else { "pause" }
        }
        if ($unified -and $n -lt 10000 -and $label -match '\b(notes|document|spreadsheet|pdf|png)\b' -and $state -in @("queued","running")) { "edit" }
    }
}
function Invoke-Action52($key,$verb,$record) {
    if (!$script:rows52.ContainsKey($key) -or ![object]::ReferenceEquals($record,$script:rows52[$key])) { return }
    $unified=[bool]$script:poolWorker.Unified
    if ($verb -notin @(Get-Actions52 $key $record.State $record.Label $unified)) { return }
    $id52=$key.Substring(1)
    if ($key.StartsWith("d")) {
        if ($script:isLiveActive -and $script:activeJobs.ContainsKey($id52) -and $ConsentCheck.IsChecked -and $ModeDrive.IsChecked) {
            if (!(Send-ClientCommand @{type="text";text="/$verb $id52"})) { Add-FeedLine "Live · команда не принята" }
        }
        return
    }
    if (!$script:isolatedJobs.ContainsKey([int]$id52)) { return }
    if ($verb -eq "cancel") { Send-Isolated @{type="cancel";number=[int]$id52}; return }
    if (!$ConsentCheck.IsChecked -or !$ModeBackground.IsChecked -or !$unified) { return }
    if ($verb -eq "edit") {
        if ($QuickText.Text.Trim()) { Add-FeedLine "Сначала завершите ввод команды."; return }
        $PromptInput.Text="В задаче $id52 "
        return
    }
    $word=if ($verb -eq "pause") { "Приостанови" } else { "Продолжи" }
    try {
        $msg=@{type="unified";text="$word задачу $id52";provider=$script:poolWorker.Provider;epoch=$script:talkEpoch}
        $script:poolWorker.Writer.WriteLine(($msg | ConvertTo-Json -Compress))
    } catch { Add-FeedLine "Проверьте фоновую сессию." }
}
function New-View52($key) {
    $outer=[Windows.Controls.Border]::new()
    $outer.Background="#1D2938"; $outer.CornerRadius="12"; $outer.Padding="10,8"; $outer.Margin="1,2,3,4"
    $row=[Windows.Controls.DockPanel]::new()
    $outer.Child=$row
    $tools=[Windows.Controls.StackPanel]::new()
    $tools.Orientation="Horizontal"
    $tools.VerticalAlignment="Center"
    [Windows.Controls.DockPanel]::SetDock($tools,"Right")
    [void]$row.Children.Add($tools)
    $tiles=@()
    foreach ($i in 0,1) {
        $pic=[Windows.Controls.Image]::new()
        $pic.Width=55; $pic.Height=44; $pic.Margin="0,0,6,0"; $pic.Stretch="Uniform"; $pic.Visibility="Collapsed"
        $tiles+=$pic
        [void]$row.Children.Add($pic)
    }
    $text=[Windows.Controls.StackPanel]::new()
    $labels=@()
    foreach ($size in 12,12,10) {
        $l=[Windows.Controls.TextBlock]::new()
        $l.FontSize=$size; $l.TextTrimming="CharacterEllipsis"; $l.Foreground="#D9E7F5"
        [void]$text.Children.Add($l)
        $labels+=$l
    }
    $labels[0].FontWeight="SemiBold"; $labels[2].Foreground="#8FC4FF"
    [void]$row.Children.Add($text)
    [void]$TaskStack26.Children.Add($outer)
    return @{Frame=$outer;Tools=$tools;Labels=$labels;Tiles=$tiles;Stamp=@{};Actions="";Record=$script:rows52[$key]}
}
function Read-Preview52($v,$i,$path52) {
    try {
        $file=[IO.FileInfo]::new((Join-Path $Root $path52))
        if (!$file.Exists -or $file.Length -gt 4194304 -or $file.LastWriteTimeUtc.Ticks -eq $v.Stamp[$i]) { return }
        $stream=[IO.File]::Open($file.FullName,"Open","Read",([IO.FileShare]::ReadWrite -bor [IO.FileShare]::Delete))
        try {
            $img=[Windows.Media.Imaging.BitmapImage]::new()
            $img.BeginInit()
            $img.CacheOption="OnLoad"
            $img.DecodePixelWidth=160
            $img.StreamSource=$stream
            $img.EndInit()
            $img.Freeze()
        } finally { $stream.Dispose() }
        $v.Tiles[$i].Source=$img
        $v.Tiles[$i].Visibility="Visible"
        $v.Stamp[$i]=$file.LastWriteTimeUtc.Ticks
    } catch { return }
}
function Update-TaskStack26 {
    if (!$TaskStack26) { return }
    foreach ($k in @($script:views52.Keys)) {
        if (![object]::ReferenceEquals($script:rows52[$k],$script:views52[$k].Record)) {
            $TaskStack26.Children.Remove($script:views52[$k].Frame)
            $script:views52.Remove($k)
        }
    }
    $TaskScroll26.Visibility=if ($script:rows52.Count) { "Visible" } else { "Collapsed" }
    if (!$Detail27.IsVisible -or !$script:rows52.Count) { return }
    foreach ($k in @($script:rows52.Keys | Sort-Object { $script:rows52[$_].Since.ElapsedTicks } -Descending)) {
        $r=$script:rows52[$k]
        if (!$script:views52.ContainsKey($k)) { $script:views52[$k]=New-View52 $k }
        $v=$script:views52[$k]
        $v.Labels[0].Text=Format-Step65 $r.Label $script:ru
        $v.Frame.BorderBrush=Get-Accent65 $k
        $v.Frame.BorderThickness="3,0,0,0"
        $v.Labels[1].Text=Format-Step65 $r.Log[-1] $script:ru
        $v.Labels[2].Text="$(Ui $r.State)  ·  "+$r.Since.Elapsed.ToString("hh\:mm\:ss")
        $v.Labels[2].Foreground=if ($r.State -in @("running","active")) { "#6DE2BF" } else { "#F9C477" }
        $v.Frame.ToolTip=$v.Labels[0].Text+"$([Environment]::NewLine)"+(($r.Log | ForEach-Object {Format-Step65 $_ $script:ru}) -join [Environment]::NewLine)
        $actions=@(Get-Actions52 $k $r.State $r.Label $script:poolWorker.Unified)
        if ($v.Actions -ne ($actions -join ",")) {
            $v.Actions=$actions -join ","
            $v.Tools.Children.Clear()
            foreach ($verb in $actions) {
                $b=[Windows.Controls.Button]::new()
                $b.Tag=@{Key=$k;Verb=$verb;Record=$r}
                $b.Content=@{cancel="×";pause="Ⅱ";resume="▶";edit="✎";next="↑"}[$verb]
                $tips=if ($script:ru) { @{cancel="Отменить";pause="Пауза";resume="Продолжить";edit="Подготовить правку";next="Выполнить следующей"} } else { @{cancel="Cancel";pause="Pause";resume="Resume";edit="Draft revision";next="Run next"} }
                $b.ToolTip=$tips[$verb]+" #"+$k.Substring(1)
                [Windows.Automation.AutomationProperties]::SetName($b,$b.ToolTip)
                $b.Width=28; $b.MinWidth=0; $b.Height=28; $b.Margin="2,0"; $b.Padding="0"; $b.Focusable=$false
                $b.Add_Click({ Invoke-Action52 $this.Tag.Key $this.Tag.Verb $this.Tag.Record })
                [void]$v.Tools.Children.Add($b)
            }
        }
        for ($i=0;$i -lt $r.Files.Count;$i++) { Read-Preview52 $v $i $r.Files[$i] }
        $oldKey="w"+$k.Substring(1)
        if ($k.StartsWith("u") -and $script:cardsById34.ContainsKey($oldKey)) {
            $v.Tiles[0].Source=$script:cardsById34[$oldKey].Picture.Source
            $v.Tiles[0].Visibility="Visible"
        }
    }
}
function Format-Step65([string]$line,[bool]$russian) {
    if ($line -match '^@66 word (\d+) (\d+) (visible|address)$') {
        $p=$Matches[1];$n=$Matches[2];$state=$Matches[3]
        $txt=if ($russian) { "Абзац $p · позиция $n" } else { "Paragraph $p · position $n" }
        if ($state -eq "address") { $txt+=$(if ($russian) {" · без указателя"} else {" · address only"}) }
        return $txt
    }
    if ($line -match '^@66 excel ([A-Z]+[0-9]+:[A-Z]+[0-9]+) (visible|address)$') {
        $range=$Matches[1];$state=$Matches[2]
        $txt=if ($russian) { "Записано · $range" } else { "Written · $range" }
        if ($state -eq "address") { $txt+=$(if ($russian) {" · без указателя"} else {" · address only"}) }
        return $txt
    }
    if (!$russian) {
        $line=$line -replace '^Проверено записей · (\d+). Документ оставлен открытым без сохранения.$','Verified entries · $1. Document left open and unsaved.' -replace '^Подготовка ·','Preparing ·' -replace '^Продолжаю$','Resuming' -replace 'Передано ·','Sent ·' -replace 'передано исполнителю','sent to worker' -replace 'Приближение палитрой Paint','Paint palette approximation' -replace 'холст проверен','canvas verified' -replace 'Проверено прокруток','Verified scrolls' -replace 'Слушаю продолжение.','Waiting for the rest of the sentence.' -replace 'Задач нет','No tasks' -replace 'Проверяю сохранённый шаг.','Checking saved step.' -replace 'Содержимое изменилось. Продолжение отменено.','Content changed. Resume cancelled.' -replace 'Нет сохранённого шага.','No saved checkpoint.' -replace 'Документ изменён','Document changed' -replace 'Другое окно. Восстановление отменено.','Different window. Resume cancelled.' -replace 'Фокус или окно изменены.','Focus or window changed.' -replace 'Строка занята.','Row is not empty.' -replace 'Изменился документ.','The document changed.' -replace 'Проверено$','Verified' -replace 'Не подтверждено','Not verified' -replace 'Отменено','Cancelled'
    }
    if ($line -match '^@65 (word|excel|paint|up|down) (.+)$') {
        $action=$Matches[1]; $detail=$Matches[2]
        $words=if ($russian) { @{word="Вставка абзаца";excel="Запись строки";paint="Рисование";up="Прокрутка вверх";down="Прокрутка вниз"} }
               else { @{word="Insert paragraph";excel="Write row";paint="Draw";up="Scroll up";down="Scroll down"} }
        return "→ $($words[$action]) · $detail"
    }
    if ($russian) { return $line }
    return ($line -replace '^Проверено ·','Verified ·' -replace '^Прокрутка ·','Scroll ·' -replace '^Композиция ·','Layers ·' -replace '^Проверка задания$','Checking task' -replace '^Пауза$','Paused' -replace '^Продолжаю$','Resuming' -replace '^PNG проверен','PNG verified' -replace 'Студия ','Studio ' -replace 'Браузер','Browser' -replace 'проход ','pass ' -replace 'штрихов цвета','strokes' -replace 'Локальная коррекция','Local repair')
}
function Get-Accent65([string]$key) {
    $id=0
    if ($key -match '(\d+)$') { $id=[long]$Matches[1] }
    $colors=@("#49dcff","#ffb33a","#76ef9a","#fb87cf","#bb9eff","#ff8766","#4fe6cc","#e5ec75")
    return $colors[$id % $colors.Count]
}
function Update-Ribbon65 {
    if (!$script:fold27 -or !$window.IsVisible) { return }
    $keys=@($script:rows52.Keys | Sort-Object)
    $Orb27.ToolTip=if ($script:ru) { "Задачи · правая кнопка меняет тему" } else { "Tasks · right-click for theme" }
    $Halt27.ToolTip=if ($script:ru) { "Остановить все задачи" } else { "Stop all tasks" }
    $signature="$script:ru/"+($keys -join ",")+"/"+(($keys | ForEach-Object {$script:rows52[$_].State}) -join ",")
    if ($signature -eq $script:ribbonVersion65) { return }
    $script:ribbonVersion65=$signature
    $Ribbon65.Children.Clear()
    $Ribbon65.Visibility=if ($keys.Count) { "Visible" } else { "Collapsed" }
    foreach ($key in @($keys | Select-Object -First 4)) {
        $r=$script:rows52[$key]
        $chip=[Windows.Controls.Border]::new()
        $chip.Background="#F0131C2A"; $chip.CornerRadius="7"; $chip.Padding="5,2"; $chip.Margin="1"
        $chip.MaxWidth=49
        $tag=[Windows.Controls.TextBlock]::new()
        $tag.FontSize=10; $tag.FontWeight="SemiBold"; $tag.Foreground=Get-Accent65 $key
        $tag.TextTrimming="CharacterEllipsis"
        $symbol=if ($r.State -eq "paused") { "Ⅱ" } elseif ($r.State -in @("queued","waiting")) { "◷" } else { "●" }
        $tag.Text="$symbol "+($key -replace '^[ud]','#')
        $chip.Child=$tag
        $chip.ToolTip=(Format-Step65 $r.Label $script:ru)+" · "+(Ui $r.State)
        $chip.Add_MouseLeftButtonUp({Open-Tasks27})
        [void]$Ribbon65.Children.Add($chip)
    }
}

function Update-Pulse52 {
    $now=[datetime]::UtcNow
    if (($now-$script:lastPeak52).TotalMilliseconds -gt 280) { $script:peak52=0.0 }
    $signal=if ($script:micMuted) { 0.0 } else { [Math]::Min(1.0, [Math]::Max(0.0, $script:peak52 / 100.0)) }
    if ($script:fold27 -and $window.IsVisible) {
        $Pulse52.Visibility=if ($signal -gt 0.04 -or ($script:autoTalking -and !$script:micMuted)) { "Visible" } else { "Collapsed" }
        if ($Pulse52.IsVisible) {
            $Status27.MaxWidth=95
            $i=0
            foreach ($bar in $Pulse52.Children) {
                $m=if ([Windows.SystemParameters]::ClientAreaAnimation) { 0.65+0.35*[math]::Sin($script:clock34.Elapsed.TotalSeconds*16+$i*1.6) } else { 0.75 }
                $bar.Height=3.0+([math]::Sqrt($signal)*14*$m)
                $bar.Opacity=0.55+0.45*$m
                $i++
            }
        } else { $Status27.MaxWidth=132 }
    }
    if ($now -ge $script:next52) {
        $script:next52=$now.AddMilliseconds(180)
        Update-Ribbon65
        if ($Detail27.IsVisible -and $window.WindowState -ne "Minimized") { Update-TaskStack26 }
    }
}

function Update-BackgroundList {
    $rows = @()
    if ($script:router) { $rows += "$(Ui Auto)   $(Ui $script:router.State)" }
    foreach ($n in ($script:isolatedJobs.Keys | Sort-Object)) { $rows += $script:isolatedJobs[$n] }
    if ($script:poolWorker -and -not $script:isolatedJobs.Count) { $rows += $(if ($script:poolWorker.Unified) { Ui "Unified session" } elseif ($script:poolWorker.Direct) { "Direct Office ready" } else { "Isolated worker ready" }) }
    if ($script:bgLive) { $rows += "Live   $script:bgLiveLabel" }
    foreach ($j in ($script:bgJobs.Values | Sort-Object Number)) {
        $more = if ($j.Pending.Count) { "   +$($j.Pending.Count)" } else { "" }
        $rows += "#$($j.Number)   $($j.Label)   $($j.State)$more"
    }
    if ($CancelId) { $CancelId.Visibility = if ($script:poolWorker) { "Visible" } else { "Collapsed" } }
    if ($ModeBackground.IsChecked -and $LiveBar.Visibility -eq "Visible") {
        Update-TaskStack26
        $jobs = @($rows | Where-Object { $_ -like "#*" -and $_ -notin $script:isolatedJobs.Values })
        $JobList.Text = $jobs -join [Environment]::NewLine
        $JobList.Visibility = if ($jobs.Count) { "Visible" } else { "Collapsed" }
    }
    $BgList.Text = $rows -join [Environment]::NewLine
    $BgList.Visibility = if ($rows.Count) { "Visible" } else { "Collapsed" }
    if ($rows.Count) { $StopButton.IsEnabled = $true }
    elseif ($ModeBackground.IsChecked) { $StopButton.IsEnabled = $false }
}

function Remove-BackgroundJob([string]$Key) {
    $j = $script:bgJobs[$Key]
    if (-not $j) { return }
    try {
        if (-not $j.Process.HasExited) { $j.Process.Kill() }
    } catch { $script:outputQueue.Enqueue("[background] Could not stop $($j.Label)") }
    try { $j.Writer.Dispose() } catch {}
    $j.Process.Dispose()
    $script:bgJobs.Remove($Key)
}

function Stop-BackgroundJobs {
    Stop-Auto
    Stop-Isolated
    foreach ($key in @($script:bgJobs.Keys)) { Remove-BackgroundJob $key }
    Update-BackgroundList
}

function Start-BackgroundJob($Item, $Pending) {
    $key = $Item.Key
    $events = [System.Collections.Concurrent.ConcurrentQueue[string]]::new()
    $program = $clientExe
    $parameters = @("--brain","ws://127.0.0.1:$($script:brainPort)/v1/session",
        "--mode","background","--private",$key,"--display",$Item.Display,
        "--confirm","deny","--no-companion","--no-local-tts","--interactive")
    if ($Item.Drawing) {
        $program = $pythonExe
        $parameters = @("-X","utf8",(Join-Path $Root "scripts\draw_background.py"))
    }
    $line = (($parameters | ForEach-Object { ConvertTo-ProcessArgument $_ }) -join " ")
    $child = $null
    try {
        $child = [FreefallNative.ProcessBridge]::Start($program,$line,$Root,"bg-$($Item.Number)",$true,$true,$script:outputQueue,$events)
        $writer = [IO.StreamWriter]::new($child.StandardInput.BaseStream,[Text.UTF8Encoding]::new($false))
        $writer.AutoFlush = $true
        $writer.WriteLine(($Item.Payload | ConvertTo-Json -Compress))
        $script:bgJobs[$key] = [pscustomobject]@{
            Number=$Item.Number; Label=$Item.Label; State="Starting"; Process=$child
            Writer=$writer; Events=$events; Pending=$Pending; TaskId=$null
            Started=[DateTime]::UtcNow; Drawing=$Item.Drawing; Recording=($Item.Payload.type -eq "voice_record")
        }
        return $true
    } catch {
        if ($null -ne $child) { try { $child.Kill() } catch {}; $child.Dispose() }
        Add-FeedLine "Could not start $($Item.Label). Check the client and Python installation."
        return $false
    }
}

function Submit-BackgroundJob($Payload, [string]$Description) {
    $label = $TargetCombo.Text.Trim()
    $drawing = $label -eq $script:bgDrawing
    $key = if ($drawing) { "png" } else { $script:bgTargets[$label] }
    if (-not $key) { Add-FeedLine "Select an open application or Drawing to PNG."; return }
    if ($drawing -and $Payload.type -ne "text") { Add-FeedLine "Use a text prompt for PNG."; return }
    if ($Payload.type -eq "voice_record" -and ($script:isLiveActive -or $script:bgJobs[$key] -or
            @($script:bgJobs.Values | Where-Object Recording).Count)) {
        Add-FeedLine "Microphone busy. Use text or finish the recording first."
        return
    }
    if ($script:bgLive -and $script:bgLive -eq $key) {
        Add-FeedLine "This application is already linked to Live."
        return
    }
    $running = $script:bgJobs[$key]
    if (-not $running -and ($script:bgJobs.Count + [int][bool]$script:bgLive) -ge 3) {
        Add-FeedLine "Three targets are busy. Wait or stop one target."
        return
    }
    if ($running -and $running.Pending.Count -ge 8) { Add-FeedLine "Target queue full."; return }
    if (-not (Ensure-InteractiveSession -BrainOnly)) { return }
    if ($drawing) { $Payload = @{ text=$Payload.text; provider=$ProviderBox.Text.Trim() } }
    $script:bgSeq++
    $item = [pscustomobject]@{ Number=$script:bgSeq; Key=$key; Label=$label; Drawing=$drawing
        Payload=$Payload; Display=$DisplayBox.Text.Trim() }
    if ($running) {
        $running.Pending.Enqueue($item)
    } elseif (-not (Start-BackgroundJob $item ([Collections.Queue]::new()))) { return }
    if ($drawing -or $Payload.type -eq "text") { $PromptInput.Text = "" }
    if ($Payload.type -eq "voice_file") { $VoicePathBox.Text = "" }
    Add-FeedLine "#$($item.Number) $label - $Description"
    Set-UiStatus "Background" "#3FD08B" "Parallel tasks" "Choose another target to run another task."
    Update-BackgroundList
}

function Poll-BackgroundJobs {
    if (-not $script:bgJobs.Count) { return }
    foreach ($key in @($script:bgJobs.Keys)) {
        $j = $script:bgJobs[$key]
        $outcome = ""
        $ok = $false
        $raw = $null
        $exited = $j.Process.HasExited
        if ($exited) { $j.Process.WaitForExit() }
        while ($j.Events.TryDequeue([ref]$raw)) {
            try { $e = $raw | ConvertFrom-Json } catch { continue }
            switch ($e.type) {
                "ready" { $j.State = "Working" }
                "say" {
                    $j | Add-Member -Force NoteProperty LastAnswer $e.text
                    Add-FeedLine "#$($j.Number) $($e.text)"
                }
                "drawing" {
                    if ($j.Drawing -and $e.file -match '^Freefall-[a-f0-9]{32}\.png$') {
                        $outcome = "Saved in Drawings\$($e.file)"
                        $ok = $true
                    }
                }
                "task" {
                    if ($null -eq $j.TaskId) { $j.TaskId = $e.task_id }
                    if ($e.task_id -eq $j.TaskId -and $e.state -in @("done","stopped")) {
                        $ok = $e.state -eq "done"
                        $outcome = $e.state
                        if ($ok -and $e.notes -and @($e.notes)[-1] -match '^\[answer\] ([\s\S]+)$') {
                            $answer = $Matches[1]
                            $outcome = if ($script:ru) { "Ответ" } else { "Answer" }
                            if ($answer -ne $j.LastAnswer) { $outcome += " - $answer" }
                        } elseif ($e.notes) { $outcome += " - $(@($e.notes)[0])" }
                    }
                }
                "error" { $outcome = "Stopped - $($e.message)" }
                "stopped" { Stop-BackgroundJobs; Add-FeedLine "Background tasks stopped."; return }
            }
            if ($outcome) { break }
        }
        if (-not $outcome -and $exited) { $outcome = "Client closed. Refresh the target list." }
        if (-not $outcome -and ([DateTime]::UtcNow - $j.Started).TotalMinutes -gt 10) { $outcome = "Time limit reached" }
        if ($outcome) {
            Add-FeedLine "#$($j.Number) $($j.Label) - $outcome"
            Remove-BackgroundJob $key
            if ($ok -and $j.Pending.Count -and $ConsentCheck.IsChecked) {
                $next = $j.Pending.Dequeue()
                [void](Start-BackgroundJob $next $j.Pending)
            } elseif ($j.Pending.Count) { Add-FeedLine "Skipped remaining requests for this target." }
        }
    }
    Update-BackgroundList
    if (-not $script:bgJobs.Count -and -not $script:bgLive -and -not $script:router -and -not $script:poolWorker) {
        $StopButton.IsEnabled = $false
        Set-UiStatus "Ready" "#A4A9B5" "Background idle" "See the activity feed for results."
    }
}

$xaml = @'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        x:Name="FreefallWindow" FontFamily="Segoe UI" Foreground="#F6FAFF" UseLayoutRounding="True" TextOptions.TextFormattingMode="Display"
        Title="Freefall v66 (6601)"
        Width="224"
        ShowActivated="False"
        SizeToContent="Height"
        MaxHeight="820"
        WindowStyle="None"
        AllowsTransparency="True"
        Background="Transparent"
        Topmost="True"
        ShowInTaskbar="True"
        ResizeMode="NoResize">
    <Window.Resources>
        <BooleanToVisibilityConverter x:Key="FlagVisibility"/>
        <SolidColorBrush x:Key="SurfaceBrush" Color="#17191F"/>
        <SolidColorBrush x:Key="SunkenBrush" Color="#14161B"/>
        <SolidColorBrush x:Key="ElevatedBrush" Color="#262933"/>
        <SolidColorBrush x:Key="HairlineBrush" Color="#303542"/>
        <SolidColorBrush x:Key="AccentBrush" Color="#357CF4"/>
        <SolidColorBrush x:Key="AccentSoftBrush" Color="#2EFF6233"/>
        <SolidColorBrush x:Key="TextPrimaryBrush" Color="#F3F4F7"/>
        <SolidColorBrush x:Key="TextSecondaryBrush" Color="#A4A9B5"/>
        <SolidColorBrush x:Key="TextMutedBrush" Color="#979FAF"/>

        <Style TargetType="TextBlock">
            <Setter Property="Foreground" Value="#F3F4F7"/>
            <Setter Property="FontFamily" Value="Segoe UI"/>
        </Style>

        <Style x:Key="IconBtnStyle" TargetType="Button">
            <Setter Property="Background" Value="Transparent"/>
            <Setter Property="Foreground" Value="#A4A9B5"/>
            <Setter Property="BorderThickness" Value="0"/>
            <Setter Property="Width" Value="28"/>
            <Setter Property="Height" Value="28"/>
            <Setter Property="FontSize" Value="13"/>
            <Setter Property="Cursor" Value="Hand"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="Button">
                        <Border x:Name="Bd" Background="{TemplateBinding Background}" CornerRadius="7">
                            <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Setter TargetName="Bd" Property="Background" Value="#2A2E3A"/>
                                <Setter Property="Foreground" Value="#F3F4F7"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <Style x:Key="ModePillStyle" TargetType="RadioButton">
            <Setter Property="Foreground" Value="#A4A9B5"/>
            <Setter Property="FontSize" Value="12"/>
            <Setter Property="FontWeight" Value="SemiBold"/>
            <Setter Property="Cursor" Value="Hand"/>
            <Setter Property="Padding" Value="10,6"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="RadioButton">
                        <Border x:Name="PillBd" Background="Transparent" CornerRadius="15" Padding="{TemplateBinding Padding}">
                            <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Setter TargetName="PillBd" Property="Background" Value="#252934"/>
                                <Setter Property="Foreground" Value="#F3F4F7"/>
                            </Trigger>
                            <Trigger Property="IsChecked" Value="True">
                                <Setter TargetName="PillBd" Property="Background" Value="#27547B"/>
                                <Setter Property="Foreground" Value="#FFFFFF"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <Style x:Key="CoralActionBtn" TargetType="Button">
            <Setter Property="Background" Value="#357CF4"/>
            <Setter Property="Foreground" Value="#FFFFFF"/>
            <Setter Property="BorderThickness" Value="0"/>
            <Setter Property="FontSize" Value="12.5"/>
            <Setter Property="FontWeight" Value="SemiBold"/>
            <Setter Property="Cursor" Value="Hand"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="Button">
                        <Border x:Name="BtnBd" Background="{TemplateBinding Background}" CornerRadius="9" Padding="{TemplateBinding Padding}">
                            <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Setter TargetName="BtnBd" Property="Background" Value="#FF774D"/>
                            </Trigger>
                            <Trigger Property="IsEnabled" Value="False">
                                <Setter TargetName="BtnBd" Property="Background" Value="#343844"/>
                                <Setter Property="Foreground" Value="#979FAF"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <Style x:Key="SubtleBtn" TargetType="Button">
            <Setter Property="Background" Value="#262933"/>
            <Setter Property="Foreground" Value="#F3F4F7"/>
            <Setter Property="BorderThickness" Value="1"/>
            <Setter Property="BorderBrush" Value="#333847"/>
            <Setter Property="FontSize" Value="12"/>
            <Setter Property="Cursor" Value="Hand"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="Button">
                        <Border x:Name="SubBd" Background="{TemplateBinding Background}" BorderBrush="{TemplateBinding BorderBrush}" BorderThickness="{TemplateBinding BorderThickness}" CornerRadius="8" Padding="{TemplateBinding Padding}">
                            <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Setter TargetName="SubBd" Property="Background" Value="#313542"/>
                            </Trigger>
                            <Trigger Property="IsEnabled" Value="False">
                                <Setter TargetName="SubBd" Property="Opacity" Value="0.45"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <Style x:Key="DarkTextBoxStyle" TargetType="TextBox">
            <Setter Property="Background" Value="#14161B"/>
            <Setter Property="Foreground" Value="#F3F4F7"/>
            <Setter Property="CaretBrush" Value="#357CF4"/>
            <Setter Property="BorderBrush" Value="#303542"/>
            <Setter Property="BorderThickness" Value="1"/>
            <Setter Property="Padding" Value="9,5"/>
            <Setter Property="FontSize" Value="12"/>
            <Setter Property="VerticalContentAlignment" Value="Center"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="TextBox">
                        <Border Background="{TemplateBinding Background}" BorderBrush="{TemplateBinding BorderBrush}" BorderThickness="{TemplateBinding BorderThickness}" CornerRadius="8">
                            <ScrollViewer x:Name="PART_ContentHost" Margin="1"/>
                        </Border>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <Style x:Key="DarkCheckBoxStyle" TargetType="CheckBox">
            <Setter Property="Foreground" Value="#F3F4F7"/>
            <Setter Property="Cursor" Value="Hand"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="CheckBox">
                        <StackPanel Orientation="Horizontal" VerticalAlignment="Center">
                            <Border x:Name="BoxBd" Width="16" Height="16" CornerRadius="4" Background="#14161B" BorderBrush="#464D60" BorderThickness="1.2" VerticalAlignment="Center">
                                <Path x:Name="CheckMark" Data="M 3,8 L 6.5,11.5 L 13,4.5" Stroke="#FFFFFF" StrokeThickness="2" Visibility="Collapsed" StrokeStartLineCap="Round" StrokeEndLineCap="Round" StrokeLineJoin="Round"/>
                            </Border>
                            <ContentPresenter Margin="8,0,0,0" VerticalAlignment="Center"/>
                        </StackPanel>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsChecked" Value="True">
                                <Setter TargetName="BoxBd" Property="Background" Value="#357CF4"/>
                                <Setter TargetName="BoxBd" Property="BorderBrush" Value="#357CF4"/>
                                <Setter TargetName="CheckMark" Property="Visibility" Value="Visible"/>
                            </Trigger>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Setter TargetName="BoxBd" Property="BorderBrush" Value="#FF774D"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <Style x:Key="LiveSwitchStyle" TargetType="CheckBox">
            <Setter Property="Cursor" Value="Hand"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="CheckBox">
                        <Border x:Name="Track" Width="34" Height="18" CornerRadius="9" Background="#2A2E3B" BorderBrush="#3C4252" BorderThickness="1">
                            <Border x:Name="Knob" Width="12" Height="12" CornerRadius="6" Background="#A4A9B5" HorizontalAlignment="Left" Margin="2,0,2,0"/>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsChecked" Value="True">
                                <Setter TargetName="Track" Property="Background" Value="#3FD08B"/>
                                <Setter TargetName="Track" Property="BorderBrush" Value="#3FD08B"/>
                                <Setter TargetName="Knob" Property="Background" Value="#FFFFFF"/>
                                <Setter TargetName="Knob" Property="HorizontalAlignment" Value="Right"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <Style x:Key="DarkComboBoxStyle" TargetType="ComboBox">
            <Setter Property="Background" Value="#14161B"/>
            <Setter Property="Foreground" Value="#F3F4F7"/>
            <Setter Property="BorderBrush" Value="#303542"/>
            <Setter Property="BorderThickness" Value="1"/>
            <Setter Property="FontSize" Value="12"/>
            <Setter Property="SnapsToDevicePixels" Value="True"/>
            <Setter Property="ItemContainerStyle">
                <Setter.Value>
                    <Style TargetType="ComboBoxItem">
                        <Setter Property="Background" Value="#191C24"/>
                        <Setter Property="Foreground" Value="#F3F4F7"/>
                        <Setter Property="Padding" Value="8,5"/>
                        <Style.Triggers>
                            <Trigger Property="IsHighlighted" Value="True">
                                <Setter Property="Background" Value="#2A2E3B"/>
                                <Setter Property="Foreground" Value="#FFFFFF"/>
                            </Trigger>
                            <Trigger Property="IsSelected" Value="True">
                                <Setter Property="Background" Value="#357CF4"/>
                                <Setter Property="Foreground" Value="#FFFFFF"/>
                            </Trigger>
                        </Style.Triggers>
                    </Style>
                </Setter.Value>
            </Setter>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="ComboBox">
                        <Grid>
                            <Border x:Name="MainBd" Background="#14161B" BorderBrush="#303542" BorderThickness="1" CornerRadius="8">
                                <Grid>
                                    <Grid.ColumnDefinitions>
                                        <ColumnDefinition Width="*"/>
                                        <ColumnDefinition Width="26"/>
                                    </Grid.ColumnDefinitions>
                                    <TextBox x:Name="PART_EditableTextBox" Background="Transparent" Foreground="#F3F4F7" CaretBrush="#357CF4"
                                             BorderThickness="0" Padding="8,4" FontSize="12" VerticalContentAlignment="Center"
                                             Text="{Binding Text, RelativeSource={RelativeSource TemplatedParent}, Mode=TwoWay, UpdateSourceTrigger=PropertyChanged}"/>
                                    <ContentPresenter x:Name="ChosenItem" Margin="9,0,0,0" VerticalAlignment="Center" Visibility="Collapsed" Content="{TemplateBinding SelectedItem}" ContentTemplate="{TemplateBinding ItemTemplate}"/>
                                    <ToggleButton x:Name="DropButton" Grid.Column="1" Background="Transparent" BorderThickness="0" ClickMode="Press" Focusable="False"
                                                  IsChecked="{Binding IsDropDownOpen, RelativeSource={RelativeSource TemplatedParent}, Mode=TwoWay}">
                                        <ToggleButton.Template>
                                            <ControlTemplate TargetType="ToggleButton">
                                                <Border Background="Transparent">
                                                    <Path Data="M 0,0 L 4,4 L 8,0" Stroke="#A4A9B5" StrokeThickness="1.5" HorizontalAlignment="Center" VerticalAlignment="Center"/>
                                                </Border>
                                            </ControlTemplate>
                                        </ToggleButton.Template>
                                    </ToggleButton>
                                </Grid>
                            </Border>
                            <Popup IsOpen="{TemplateBinding IsDropDownOpen}" Placement="Bottom" AllowsTransparency="True" Focusable="False" PopupAnimation="Slide">
                                <Border MinWidth="{TemplateBinding ActualWidth}" MaxHeight="200" Margin="0,3,0,0" Background="#191C24" BorderBrush="#364352" BorderThickness="1" CornerRadius="8">
                                    <ScrollViewer Margin="2">
                                        <ItemsPresenter/>
                                    </ScrollViewer>
                                </Border>
                            </Popup>
                        </Grid>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsEditable" Value="False">
                                <Setter TargetName="PART_EditableTextBox" Property="Visibility" Value="Collapsed"/>
                                <Setter TargetName="ChosenItem" Property="Visibility" Value="Visible"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>
    </Window.Resources>

    <Border x:Name="ShellBorder" Margin="8" Background="#FA111821" BorderBrush="#364352" BorderThickness="1" CornerRadius="14">
        <Border.Effect>
            <DropShadowEffect Color="#000000" BlurRadius="16" ShadowDepth="3" Opacity="0.55"/>
        </Border.Effect>
        <Grid x:Name="ShellGrid" Margin="14,12,14,14">
            <Grid.RowDefinitions>
                <RowDefinition Height="Auto"/>
                <RowDefinition Height="*"/>
            </Grid.RowDefinitions>
            <StackPanel x:Name="Orbit27" Visibility="Collapsed" HorizontalAlignment="Center">
                <Grid Width="46" Height="43" Background="Transparent" x:Name="Orb27" Cursor="Hand" ToolTip="Freefall · задачи   /   Правая кнопка · смена темы">
                    <Border x:Name="Aura54" Width="42" Height="40" Background="#4474CEFF" CornerRadius="19" IsHitTestVisible="False"/>
                    <Image x:Name="Bloom34" Width="44" Height="44" RenderOptions.BitmapScalingMode="HighQuality" RenderTransformOrigin="0.5,0.5">
                        <Image.RenderTransform><ScaleTransform ScaleX="1" ScaleY="1"/></Image.RenderTransform>
                    </Image>
                </Grid>
                <Border x:Name="Capsule34" Background="#E5EAF5FF" BorderBrush="#CBFFFFFF" BorderThickness="1" CornerRadius="16" Padding="10,3,4,3" HorizontalAlignment="Center" Margin="0,-3,0,2">
                    <StackPanel Orientation="Horizontal">
                        <StackPanel x:Name="Pulse52" Orientation="Horizontal" Visibility="Collapsed" Height="18" Margin="0,0,4,0" IsHitTestVisible="False">
                            <Border Width="3" Height="4" Margin="1,0" VerticalAlignment="Center" CornerRadius="1.5" Background="#2997D9"/>
                            <Border Width="3" Height="4" Margin="1,0" VerticalAlignment="Center" CornerRadius="1.5" Background="#2997D9"/>
                            <Border Width="3" Height="4" Margin="1,0" VerticalAlignment="Center" CornerRadius="1.5" Background="#2997D9"/>
                            <Border Width="3" Height="4" Margin="1,0" VerticalAlignment="Center" CornerRadius="1.5" Background="#2997D9"/>
                            <Border Width="3" Height="4" Margin="1,0" VerticalAlignment="Center" CornerRadius="1.5" Background="#2997D9"/>
                        </StackPanel>
                        <TextBlock x:Name="Status27" Text="Готов" FontSize="12" FontWeight="SemiBold" Foreground="#0E2034" MaxWidth="132" TextTrimming="CharacterEllipsis" VerticalAlignment="Center" Cursor="Hand"/>
                        <TextBlock x:Name="Count27" FontSize="11" Foreground="#155CA5" VerticalAlignment="Center" Margin="5,0,3,0"/>
                        <Button x:Name="Halt27" Width="20" Height="20" Padding="0" Cursor="Hand" Focusable="False" ToolTip="Остановить все задачи" Visibility="{Binding IsEnabled,ElementName=StopButton,Converter={StaticResource FlagVisibility}}">
                            <Button.Template>
                                <ControlTemplate TargetType="Button">
                                    <Border x:Name="StopDisc" Background="#0C101A" CornerRadius="10">
                                        <Border Width="8" Height="8" CornerRadius="1.5" Background="White"/>
                                    </Border>
                                    <ControlTemplate.Triggers>
                                        <Trigger Property="IsMouseOver" Value="True"><Setter TargetName="StopDisc" Property="Background" Value="#C12C43"/></Trigger>
                                    </ControlTemplate.Triggers>
                                </ControlTemplate>
                            </Button.Template>
                        </Button>
                    </StackPanel>
                </Border>
                <StackPanel x:Name="Ribbon65" Visibility="Collapsed" Orientation="Horizontal" HorizontalAlignment="Center" Margin="0,1,0,1"/>
                <Popup x:Name="Reply27" PlacementTarget="{Binding ElementName=Orbit27}" Placement="Bottom" VerticalOffset="11" AllowsTransparency="True" StaysOpen="True" Focusable="False" IsHitTestVisible="False">
                    <Border x:Name="Toast34" Background="#F9090A0D" BorderBrush="#38FFFFFF" BorderThickness="1" CornerRadius="19" Padding="16,8" MaxWidth="390">
                        <Border.RenderTransform><TranslateTransform Y="0"/></Border.RenderTransform>
                        <TextBlock x:Name="ReplyText27" Foreground="White" TextWrapping="Wrap" FontSize="14" MaxHeight="110" TextTrimming="CharacterEllipsis"/>
                    </Border>
                </Popup>
            </StackPanel>
            <Grid x:Name="LiveBar" Visibility="Collapsed" Height="36">
                <Grid.ColumnDefinitions>
                    <ColumnDefinition Width="Auto"/>
                    <ColumnDefinition Width="*"/>
                    <ColumnDefinition Width="Auto"/>
                </Grid.ColumnDefinitions>
                <Border x:Name="Grip" Padding="8,0,9,0" Background="Transparent" Cursor="SizeAll" ToolTip="Freefall">
                    <Path x:Name="Wave" Stroke="#6CB8FF" StrokeThickness="2.5" StrokeStartLineCap="Round" StrokeEndLineCap="Round"
                          VerticalAlignment="Center" RenderTransformOrigin="0.5,0.5" Data="M1 7 L1 12 M6 4 L6 15 M11 1 L11 18 M16 5 L16 14 M21 8 L21 11">
                        <Path.RenderTransform><ScaleTransform ScaleY="0.45"/></Path.RenderTransform>
                    </Path>
                </Border>
                <Grid Grid.Column="1" Margin="2,0,6,0">
                    <TextBox x:Name="QuickText" MaxLength="4000" Text="{Binding Text,ElementName=PromptInput,Mode=TwoWay,UpdateSourceTrigger=PropertyChanged}"
                             Background="Transparent" Foreground="White" CaretBrush="White" BorderThickness="0" FontSize="13"
                             VerticalContentAlignment="Center" AutomationProperties.Name="Freefall command"/>
                    <TextBlock x:Name="QuickHint" FontSize="13" FontWeight="SemiBold" Text="{DynamicResource UiSpeakortype}" IsHitTestVisible="False" VerticalAlignment="Center"
                               Foreground="#D3D7E1" TextTrimming="CharacterEllipsis" Margin="2,0,0,0"/>
                </Grid>
                <StackPanel Grid.Column="2" Orientation="Horizontal" VerticalAlignment="Center">
                    <Button x:Name="QuickSend" Visibility="Collapsed" Style="{StaticResource IconBtnStyle}" ToolTip="{DynamicResource UiSendEnter}" Content="&#x2191;" Foreground="White"/>
                    <Button x:Name="QuickMic" Style="{StaticResource IconBtnStyle}" ToolTip="{DynamicResource UiMicrophoneCtrlD}" Foreground="#6CB8FF" FontFamily="Segoe MDL2 Assets" Content="&#xE720;"/>
                    <Button x:Name="QuickAudio" Style="{StaticResource IconBtnStyle}" ToolTip="{DynamicResource UiMutespokenreplieskeepcaptions}" FontFamily="Segoe MDL2 Assets" Content="&#xE767;"/>
                    <Button x:Name="MiniStop" Visibility="{Binding IsEnabled,ElementName=StopButton,Converter={StaticResource FlagVisibility}}" Style="{StaticResource IconBtnStyle}" ToolTip="{DynamicResource UiStopEsctwice}">
                        <Border Background="#FF735B" Width="13" Height="13" CornerRadius="3"/>
                    </Button>
                    <Button x:Name="ExpandBar" Style="{StaticResource IconBtnStyle}" ToolTip="{DynamicResource UiShowconversationandsettings}" Content="&#xE70D;" FontFamily="Segoe MDL2 Assets"/>
                    <Button x:Name="MinimizeBar" Style="{StaticResource IconBtnStyle}" ToolTip="{DynamicResource UiMinimizetotaskbarLivestaysconnected}" Content="&#x2014;"/>
                </StackPanel>
            </Grid>
            <StackPanel Grid.Row="1" x:Name="Detail27" Visibility="Collapsed">
            <ScrollViewer x:Name="Shelf34" HorizontalScrollBarVisibility="Auto" VerticalScrollBarVisibility="Disabled" Visibility="Collapsed" Margin="3,4,3,8">
                <StackPanel x:Name="Cards34" Orientation="Horizontal"/>
            </ScrollViewer>
            <ScrollViewer x:Name="TaskScroll26" VerticalScrollBarVisibility="Auto" MaxHeight="254" Visibility="Collapsed" Margin="4,2,4,4">
                <StackPanel x:Name="TaskStack26"/>
            </ScrollViewer>
            <TextBlock x:Name="JobList" Visibility="Collapsed" Margin="13,0,13,8" LineHeight="19" FontSize="12"
                       Foreground="#91C8FF" TextTrimming="CharacterEllipsis" MaxHeight="76"/>
            <TextBlock x:Name="LiveCaption" Visibility="Collapsed" TextWrapping="Wrap" TextTrimming="CharacterEllipsis"
                       Margin="13,0,13,10" Foreground="#F3F4F7" MaxHeight="76" LineHeight="19" FontSize="13"/>
            </StackPanel>
            <!-- Header (draggable, always pinned) -->
            <Grid x:Name="HeaderDragArea" Grid.Row="0" Background="Transparent" Cursor="SizeAll" Margin="0,0,0,10">
                <Grid.ColumnDefinitions>
                    <ColumnDefinition Width="Auto"/>
                    <ColumnDefinition Width="*"/>
                    <ColumnDefinition Width="Auto"/>
                </Grid.ColumnDefinitions>
                <StackPanel Orientation="Horizontal" VerticalAlignment="Center">
                    <Image Width="32" Height="32" Margin="0,0,8,0" Source="{Binding Source,ElementName=Bloom34}" RenderOptions.BitmapScalingMode="HighQuality"/>
                    <TextBlock Text="Freefall" FontSize="17" FontWeight="SemiBold" VerticalAlignment="Center"/>
                    <Border x:Name="StatusPill" Background="#222F3E" CornerRadius="12" Padding="9,4" Margin="9,0,0,0" VerticalAlignment="Center">
                        <StackPanel Orientation="Horizontal"><Ellipse x:Name="StatusDot" Width="6" Height="6" Fill="#65BDFF" Margin="0,0,6,0"/><TextBlock MaxWidth="100" TextTrimming="CharacterEllipsis" x:Name="StatusPillText" Text="{DynamicResource UiReady}" FontSize="11.5" FontWeight="SemiBold" Foreground="#A4A9B5"/></StackPanel>
                    </Border>
                </StackPanel>
                <StackPanel Grid.Column="2" Orientation="Horizontal">
                    <Button x:Name="LanguageBtn" Style="{StaticResource SubtleBtn}" Padding="9,0" Height="26" Content="EN" ToolTip="Русский / English" Margin="0,0,6,0"/>
                    <Button x:Name="CompactBtn" Style="{StaticResource IconBtnStyle}" ToolTip="{DynamicResource UiCollapseexpand}" Content="&#xE70E;" FontFamily="Segoe MDL2 Assets"/>
                    <Button x:Name="SettingsToggle" Style="{StaticResource IconBtnStyle}" ToolTip="{DynamicResource UiSettingslogs}" AutomationProperties.Name="SettingsToggle">
                        <TextBlock x:Name="SettingsGlyph36" FontFamily="Segoe MDL2 Assets" Text="&#xE713;" FontSize="15"/>
                    </Button>
                    <Button x:Name="HideTrayBtn" Style="{StaticResource IconBtnStyle}" ToolTip="{DynamicResource UiMinimizetotaskbarCtrlShiftSpace}" AutomationProperties.Name="HideTrayBtn" Margin="2,0,0,0">
                        <TextBlock Text="&#x2014;" FontSize="12"/>
                    </Button>
                    <Button x:Name="QuitBtn" Visibility="Collapsed" Style="{StaticResource IconBtnStyle}" ToolTip="{DynamicResource UiMinimizequitfromthetray}" AutomationProperties.Name="QuitBtn" Margin="2,0,0,0">
                        <TextBlock Text="&#x2715;" FontSize="12"/>
                    </Button>
                </StackPanel>
            </Grid>

            <ScrollViewer x:Name="BodyScroll" Grid.Row="1" VerticalScrollBarVisibility="Auto" HorizontalScrollBarVisibility="Disabled">
            <StackPanel>

            <StackPanel x:Name="Session36">
            <!-- 4-Mode Segmented Selector -->
            <Border Background="#0C121B" BorderBrush="#293544" BorderThickness="1" CornerRadius="18" Padding="3" Margin="0,0,0,10">
                <Grid>
                    <Grid.ColumnDefinitions>
                        <ColumnDefinition Width="*"/>
                        <ColumnDefinition Width="*"/>
                        <ColumnDefinition Width="*"/>
                        <ColumnDefinition Width="*"/>
                    </Grid.ColumnDefinitions>
                    <RadioButton x:Name="ModeDryRun" GroupName="RunMode" Content="{DynamicResource UiDryrun}" Style="{StaticResource ModePillStyle}"/>
                    <RadioButton x:Name="ModeBackground" Grid.Column="1" GroupName="RunMode" Content="{DynamicResource UiBackground}" Style="{StaticResource ModePillStyle}" IsChecked="True"/>
                    <RadioButton x:Name="ModeDrive" Grid.Column="2" GroupName="RunMode" Content="{DynamicResource UiDrive}" Style="{StaticResource ModePillStyle}"/>
                    <RadioButton x:Name="ModeGuide" Grid.Column="3" GroupName="RunMode" Content="{DynamicResource UiGuide}" Style="{StaticResource ModePillStyle}"/>
                </Grid>
            </Border>

            <!-- Disclosure banner -->
            <Border x:Name="DisclosureCard" Background="#182838" BorderBrush="#2D475E" BorderThickness="1" CornerRadius="16" Padding="13,10" Margin="0,0,0,10">
                <StackPanel>
                    <TextBlock x:Name="DisclosureSummary" TextWrapping="Wrap" FontSize="11.5" Foreground="#A4A9B5" LineHeight="16"
                               Text="Screen frames and prompts go to the selected model. Dry run injects nothing; Guide draws overlays only; Drive asks before pointer/key input."/>
                    <CheckBox x:Name="ConsentCheck" Margin="0,6,0,0" Style="{StaticResource DarkCheckBoxStyle}" FontSize="12" AutomationProperties.Name="ConsentCheck">
                        <TextBlock Text="{DynamicResource UiIunderstandandallowscreenvoicecapture}" TextWrapping="Wrap" Foreground="#F3F4F7" FontSize="12"/>
                    </CheckBox>
                </StackPanel>
            </Border>

            <Grid Margin="4,2,4,13">
                <Grid.ColumnDefinitions>
                    <ColumnDefinition Width="*"/>
                    <ColumnDefinition Width="Auto"/>
                </Grid.ColumnDefinitions>
                <StackPanel Orientation="Horizontal" VerticalAlignment="Center">
                    <CheckBox x:Name="LiveSound" Style="{StaticResource DarkCheckBoxStyle}" Content="{DynamicResource UiVoicereplies}" IsChecked="True" Foreground="#C3CAD4" VerticalAlignment="Center"/>
                    <ProgressBar x:Name="MicLevel" AutomationProperties.Name="Mic level" ToolTip="{DynamicResource UiMicrophonelevel}" Maximum="100" Width="62" Height="6" Margin="10,0" Foreground="#3FD08B" Background="#2D313D" BorderThickness="0"/>
                    <TextBlock Text="{DynamicResource UiEsc2stop}" FontSize="11.5" Foreground="#A4A9B5" VerticalAlignment="Center" ToolTip="{DynamicResource UiCtrlShiftSpacetoggleCtrlDmic}"/>
                </StackPanel>
                <StackPanel Grid.Column="1" Orientation="Horizontal" VerticalAlignment="Center">
                    <TextBlock Text="{DynamicResource UiLivevoice}" FontSize="11.5" Foreground="#A4A9B5" VerticalAlignment="Center" Margin="0,0,7,0"/>
                    <CheckBox x:Name="LiveToggle" AutomationProperties.Name="LiveToggle" Style="{StaticResource LiveSwitchStyle}" VerticalAlignment="Center"/>
                </StackPanel>
            </Grid>

            <!-- Ask Bar -->
            <Border Background="#0B1017" BorderBrush="#415972" BorderThickness="1" CornerRadius="23" Padding="6" Margin="0,0,0,10">
                <Grid>
                    <Grid.ColumnDefinitions>
                        <ColumnDefinition Width="Auto"/>
                        <ColumnDefinition Width="*"/>
                        <ColumnDefinition Width="Auto"/>
                        <ColumnDefinition Width="Auto"/>
                    </Grid.ColumnDefinitions>
                    <Button x:Name="MicButton" Width="34" Padding="0" Height="34" ToolTip="{DynamicResource UiSpeakcommandmicrophone}" AutomationProperties.Name="MicButton" Style="{StaticResource SubtleBtn}">
                        <TextBlock x:Name="MicBtnGlyph" Text="&#xE720;" FontFamily="Segoe MDL2 Assets" FontSize="16" FontWeight="SemiBold"/>
                    </Button>
                    <Grid Grid.Column="1" Margin="6,0">
                        <TextBox x:Name="PromptInput" MaxLength="4000" AutomationProperties.Name="PromptInput"
                                 Background="Transparent" Foreground="#F3F4F7" CaretBrush="#357CF4"
                                 BorderThickness="0" FontSize="13" VerticalContentAlignment="Center"
                                 AcceptsReturn="False" TextWrapping="NoWrap"/>
                        <TextBlock x:Name="PromptPlaceholder" Text="{DynamicResource UiAskFreefalltodosomething}"
                                   Foreground="#979FAF" FontSize="13" VerticalAlignment="Center"
                                   IsHitTestVisible="False" Margin="2,0,0,0"/>
                    </Grid>
                    <Button x:Name="StopButton" Visibility="{Binding IsEnabled,RelativeSource={RelativeSource Self},Converter={StaticResource FlagVisibility}}" Grid.Column="2" Width="48" Height="34" Margin="0,0,6,0"
                            ToolTip="{DynamicResource UiStopnowEsctwice}" AutomationProperties.Name="StopButton"
                            Style="{StaticResource SubtleBtn}" IsEnabled="False">
                        <TextBlock Text="{DynamicResource UiStop}" FontSize="11" FontWeight="SemiBold" Foreground="#F06464"/>
                    </Button>
                    <Button x:Name="SendButton" Grid.Column="3" Height="34" Width="34" ToolTip="{DynamicResource UiSend}"
                            AutomationProperties.Name="SendButton" Style="{StaticResource CoralActionBtn}">
                        <TextBlock Text="&#xE74A;" FontFamily="Segoe MDL2 Assets" FontSize="15" FontWeight="SemiBold" Foreground="#FFFFFF"/>
                    </Button>
                </Grid>
            </Border>

            <!-- Target App row (shown or emphasized for Background / optional scope) -->
            <Grid x:Name="TargetRow" Margin="0,0,0,10" Visibility="Collapsed">
                <Grid.ColumnDefinitions>
                    <ColumnDefinition Width="Auto"/>
                    <ColumnDefinition Width="*"/>
                    <ColumnDefinition Width="Auto"/>
                </Grid.ColumnDefinitions>
                <TextBlock Text="{DynamicResource UiTarget}" FontSize="12" Foreground="#A4A9B5" VerticalAlignment="Center" Margin="2,0,8,0"/>
                <ComboBox x:Name="TargetCombo" Grid.Column="1" IsEditable="False" Height="30" Style="{StaticResource DarkComboBoxStyle}">
                    <ComboBox.ItemTemplate>
                        <DataTemplate>
                            <TextBlock TextTrimming="CharacterEllipsis" FontSize="12">
                                <TextBlock.Style>
                                    <Style TargetType="TextBlock">
                                        <Setter Property="Text" Value="{Binding}"/>
                                        <Style.Triggers>
                                            <DataTrigger Binding="{Binding}" Value="Unified - voice + text"><Setter Property="Text" Value="{DynamicResource UiUnifiedvoicetext}"/></DataTrigger>
                                            <DataTrigger Binding="{Binding}" Value="Auto - isolated"><Setter Property="Text" Value="{DynamicResource UiAutoisolated}"/></DataTrigger>
                                            <DataTrigger Binding="{Binding}" Value="Direct - Office"><Setter Property="Text" Value="{DynamicResource UiDirectOffice}"/></DataTrigger>
                                            <DataTrigger Binding="{Binding}" Value="Auto - VM only"><Setter Property="Text" Value="{DynamicResource UiAutoVMonly}"/></DataTrigger>
                                            <DataTrigger Binding="{Binding}" Value="Auto - voice and text"><Setter Property="Text" Value="{DynamicResource UiAutovoiceandtext}"/></DataTrigger>
                                            <DataTrigger Binding="{Binding}" Value="Drawing to PNG"><Setter Property="Text" Value="{DynamicResource UiDrawingtoPNG}"/></DataTrigger>
                                        </Style.Triggers>
                                    </Style>
                                </TextBlock.Style>
                            </TextBlock>
                        </DataTemplate>
                    </ComboBox.ItemTemplate>
                </ComboBox>
                <StackPanel Grid.Column="2" Orientation="Horizontal">
                    <Button x:Name="RefreshWindowsBtn" Content="{DynamicResource UiRefresh}" Padding="6,0" Height="30" Margin="5,0,0,0" Style="{StaticResource SubtleBtn}"/>
                    <TextBox x:Name="CancelId" ToolTip="{DynamicResource UiIsolatedtasknumber}" Width="32" MaxLength="5" Margin="4,0,0,0" VerticalContentAlignment="Center" Visibility="Collapsed"/>
                    <Button x:Name="StopTarget" Content="{DynamicResource UiStopone}" ToolTip="{DynamicResource UiStoptheselectedtargetanditsqueue}" Padding="6,0" Height="30" Margin="5,0,0,0" Style="{StaticResource SubtleBtn}"/>
                </StackPanel>
            </Grid>
            <Expander x:Name="ToolDrawer" Foreground="#C0C9D9" FontSize="12" Header="{DynamicResource UiToolsandtasks}" Margin="0,0,0,10" Visibility="Collapsed">
            <WrapPanel x:Name="UnifiedTools" Margin="0,8,0,0">
                <Button Content="{DynamicResource UiWindows}" Tag="/windows" ToolTip="{DynamicResource UiListopenwindows}" Style="{StaticResource SubtleBtn}" Height="27" Padding="9,0" Margin="0,0,5,4"/>
                <Button Content="{DynamicResource UiLaunch}" Tag="/apps" ToolTip="{DynamicResource UiLaunchbackgroundapps}" Style="{StaticResource SubtleBtn}" Height="27" Padding="9,0" Margin="0,0,5,4"/>
                <Button Content="{DynamicResource UiTalk}" Tag="/talk" ToolTip="{DynamicResource UiTalktothemodelEnableheadphonesforspokenreplies}" Style="{StaticResource SubtleBtn}" Height="27" Padding="9,0" Margin="0,0,5,4"/>
                <Button Content="{DynamicResource UiCommands}" Tag="/tasks" ToolTip="{DynamicResource UiBacktotasks}" Style="{StaticResource SubtleBtn}" Height="27" Padding="9,0" Margin="0,0,5,4"/>
                <Button Content="{DynamicResource UiSteps}" Tag="/steps" ToolTip="{DynamicResource UiRunstepsinonewindow}" Style="{StaticResource SubtleBtn}" Height="27" Padding="9,0" Margin="0,0,5,4"/>
                <Button Content="{DynamicResource UiPlanner}" Tag="/goal" ToolTip="{DynamicResource UiReviewaplan}" Style="{StaticResource SubtleBtn}" Height="27" Padding="9,0" Margin="0,0,5,4"/>
                <Button Content="{DynamicResource UiAgent}" Tag="/agent" ToolTip="{DynamicResource UiWorkinWindowsapps}" Style="{StaticResource SubtleBtn}" Height="27" Padding="9,0" Margin="0,0,5,4"/>
                <Button Content="Проект / Project" Tag="/project" ToolTip="Рисунок и презентация без управления экраном" Style="{StaticResource SubtleBtn}" Height="27" Padding="9,0" Margin="0,0,5,4"/>
                <Button Content="Холсты / Canvas" Tag="/canvas31" ToolTip="Команды нового холста, деталей и восстановления" Style="{StaticResource SubtleBtn}" Height="27" Padding="9,0" Margin="0,0,5,4"/>
                <Button Content="Живой холст" Tag="/scene" ToolTip="Правки голосом · примеры команд" Style="{StaticResource SubtleBtn}" Height="27" Padding="9,0" Margin="0,0,5,4"/>
                <Button Content="Память" Tag="Покажи память" ToolTip="Мои цепочки, фразы и шаблоны" Style="{StaticResource SubtleBtn}" Height="27" Padding="9,0" Margin="0,0,5,4"/>
                <Button Content="Обучение · помощь" Tag="/memory33" ToolTip="Правки голосом · примеры команд" Style="{StaticResource SubtleBtn}" Height="27" Padding="9,0" Margin="0,0,5,4"/>
                <Button Content="Фоном / Parallel" Tag="/parallel" ToolTip="Выбор окна по названию, Paint, SVG и OpenRaster" Style="{StaticResource SubtleBtn}" Height="27" Padding="9,0" Margin="0,0,5,4"/>
                <Button Content="{DynamicResource UiVision}" Tag="/visual" ToolTip="{DynamicResource UiClickanddragvisually}" Style="{StaticResource SubtleBtn}" Height="27" Padding="9,0" Margin="0,0,5,4"/>
                <Button Content="{DynamicResource UiControls}" Tag="Покажи элементы" ToolTip="{DynamicResource UiInspectwindowcontrols}" Style="{StaticResource SubtleBtn}" Height="27" Padding="9,0" Margin="0,0,5,4"/>
                <Button Content="{DynamicResource UiWorkflows}" Tag="/skills" ToolTip="{DynamicResource UiSavedplansandworkflows}" Style="{StaticResource SubtleBtn}" Height="27" Padding="9,0" Margin="0,0,5,4"/>
                <Button Content="{DynamicResource UiMemory}" Tag="/memory" ToolTip="{DynamicResource UiSavedpreferences}" Style="{StaticResource SubtleBtn}" Height="27" Padding="9,0" Margin="0,0,5,4"/>
                <Button Content="{DynamicResource UiFast}" Tag="Запомни режим быстрый" ToolTip="{DynamicResource UiShortpauseshigherusage}" Style="{StaticResource SubtleBtn}" Height="27" Padding="9,0" Margin="0,0,5,4"/>
                <Button Content="{DynamicResource UiNormal}" Tag="Запомни режим обычный" ToolTip="{DynamicResource UiStandardpausesandplanning}" Style="{StaticResource SubtleBtn}" Height="27" Padding="9,0" Margin="0,0,5,4"/>
                <Button Content="{DynamicResource UiEconomy}" Tag="Запомни режим экономный" ToolTip="{DynamicResource UiReduceanalysisandrequestfrequency}" Style="{StaticResource SubtleBtn}" Height="27" Padding="9,0" Margin="0,0,5,4"/>
                <Button Content="{DynamicResource UiTasks}" Tag="Что сейчас делаешь" ToolTip="{DynamicResource UiShowcurrenttasks}" Style="{StaticResource SubtleBtn}" Height="27" Padding="9,0" Margin="0,0,5,4"/>
            </WrapPanel>
            </Expander>
            <Image x:Name="ScenePreview" Height="218" Stretch="Uniform" Visibility="Collapsed"/>
            <Image x:Name="WindowPreview" Height="128" Stretch="Uniform" Visibility="Collapsed" ToolTip="{DynamicResource UiLatestlocalwindowframeStopclearspreviewPNGfilesremaininResults}"/>
            <TextBlock x:Name="BgList" Margin="3,0,3,8" Visibility="Collapsed" Foreground="#91C8FF" FontSize="12" LineHeight="18" TextTrimming="CharacterEllipsis"/>

            <!-- Live Companion Status + Agent Speech / Action Feed -->
            <Border Background="#0D131B" BorderBrush="#253140" BorderThickness="1" CornerRadius="16" Padding="13,10">
                <StackPanel>
                    <Grid Margin="0,0,0,4">
                        <Grid.ColumnDefinitions>
                            <ColumnDefinition Width="*"/>
                            <ColumnDefinition Width="Auto"/>
                        </Grid.ColumnDefinitions>
                        <TextBlock MaxWidth="218" TextTrimming="CharacterEllipsis" HorizontalAlignment="Left" x:Name="NowHeaderText" Text="{DynamicResource UiIdle}" FontSize="12" FontWeight="SemiBold" Foreground="#A4A9B5"/>
                        <TextBlock x:Name="ModeInfoText" Grid.Column="1" Text="openrouter / dry-run" FontSize="11.5" Foreground="#979FAF"/>
                    </Grid>
                    <TextBlock x:Name="NowDetailText" Text="{DynamicResource UiTypeataskpressMicorenableLivevoice}"
                               FontSize="12.5" Foreground="#F3F4F7" TextWrapping="Wrap"/>
                    <ScrollViewer x:Name="FeedScroll" MaxHeight="220" VerticalScrollBarVisibility="Auto" Margin="0,6,0,0" Visibility="Collapsed">
                        <TextBox x:Name="FeedBox" IsUndoEnabled="False" IsReadOnly="True" Background="Transparent" BorderThickness="0"
                                 Foreground="#D6DCE6" FontSize="13" TextWrapping="Wrap" VerticalScrollBarVisibility="Disabled"/>
                    </ScrollViewer>
                </StackPanel>
            </Border>

            </StackPanel>
            <!-- Collapsible Settings & Raw Log Drawer -->
            <Border x:Name="SettingsDrawer" Visibility="Collapsed" Background="#121B26" BorderBrush="#29394A" BorderThickness="1" CornerRadius="17" Padding="14" Margin="0,2,0,0">
                <StackPanel>
                    <TextBlock Text="{DynamicResource UiModelAudioSettings}" FontSize="12.5" FontWeight="SemiBold" Foreground="#F3F4F7" Margin="0,0,0,7"/>
                    <Grid Margin="0,0,0,6">
                        <Grid.ColumnDefinitions><ColumnDefinition Width="96"/><ColumnDefinition Width="*"/></Grid.ColumnDefinitions>
                        <TextBlock x:Name="SpeedLabel36" Text="Скорость" FontSize="12" Foreground="#A4A9B5" VerticalAlignment="Center"/>
                        <ComboBox x:Name="Speed355" Grid.Column="1" Height="28" Style="{StaticResource DarkComboBoxStyle}" ToolTip="Для смены режима остановите текущую сессию"/>
                    </Grid>
                    <Grid Margin="0,0,0,5">
                        <Grid.ColumnDefinitions>
                            <ColumnDefinition Width="96"/>
                            <ColumnDefinition Width="*"/>
                        </Grid.ColumnDefinitions>
                        <TextBlock Text="{DynamicResource UiProvider}" FontSize="12" Foreground="#A4A9B5" VerticalAlignment="Center"/>
                        <ComboBox x:Name="ProviderBox" Grid.Column="1" IsEditable="True" Height="28" Style="{StaticResource DarkComboBoxStyle}"/>
                    </Grid>
                    <StackPanel Orientation="Horizontal" Margin="96,0,0,6">
                        <Button x:Name="Scan35" Content="Найти локальные модели" Style="{StaticResource SubtleBtn}" Height="27" Padding="9,0" ToolTip="Ollama · LM Studio · vLLM"/>
                        <Button x:Name="SetupWizardBtn" Content="Мастер" Style="{StaticResource SubtleBtn}" Height="27" Padding="9,0" Margin="6,0,0,0" ToolTip="Открыть мастер первичной настройки"/>
                        <TextBlock x:Name="ScanNote35" VerticalAlignment="Center" Margin="8,0,0,0" FontSize="11" Foreground="#99D9FF"/>
                    </StackPanel>
                    <Grid Margin="0,0,0,5">
                        <Grid.ColumnDefinitions>
                            <ColumnDefinition Width="96"/>
                            <ColumnDefinition Width="*"/>
                        </Grid.ColumnDefinitions>
                        <TextBlock Text="{DynamicResource UiSafetychecker}" FontSize="12" Foreground="#A4A9B5" VerticalAlignment="Center"/>
                        <ComboBox x:Name="DeciderBox" Grid.Column="1" IsEditable="True" Height="28" Style="{StaticResource DarkComboBoxStyle}"/>
                    </Grid>
                    <Grid Margin="0,0,0,5">
                        <Grid.ColumnDefinitions>
                            <ColumnDefinition Width="96"/>
                            <ColumnDefinition Width="*"/>
                        </Grid.ColumnDefinitions>
                        <TextBlock Text="{DynamicResource UiVoiceTTS}" FontSize="12" Foreground="#A4A9B5" VerticalAlignment="Center"/>
                        <ComboBox x:Name="TtsBox" Grid.Column="1" IsEditable="True" Height="28" Style="{StaticResource DarkComboBoxStyle}"/>
                    </Grid>
                    <Grid Margin="0,0,0,5">
                        <Grid.ColumnDefinitions>
                            <ColumnDefinition Width="96"/>
                            <ColumnDefinition Width="*"/>
                        </Grid.ColumnDefinitions>
                        <TextBlock x:Name="Recognition36" Text="Распознавание" FontSize="12" Foreground="#A4A9B5" VerticalAlignment="Center"/>
                        <ComboBox Grid.Column="1" x:Name="SttBox" IsEditable="True" Height="28" Style="{StaticResource DarkComboBoxStyle}"/>
                    </Grid>
                    <Grid Margin="0,0,0,12">
                        <Grid.ColumnDefinitions><ColumnDefinition Width="96"/><ColumnDefinition Width="*"/></Grid.ColumnDefinitions>
                        <TextBlock Text="Live" FontSize="12" Foreground="#A4A9B5" VerticalAlignment="Center"/>
                        <TextBox x:Name="LiveProviderBox" Grid.Column="1" Style="{StaticResource DarkTextBoxStyle}"/>
                    </Grid>
                    <CheckBox x:Name="OpenApps" Style="{StaticResource DarkCheckBoxStyle}" FontSize="11.5" Margin="0,1,0,7" Foreground="#C3CAD4" Content="{DynamicResource UiOpenresultsminimizedmaytakefocus}" IsChecked="False" ToolTip="{DynamicResource UiAutoisolatedrequestminimizedlaunchinNotepadWordExcelorPaintSomeappsmayactivatePressStopbeforechanging}"/>
                    <CheckBox x:Name="HeadsetMode" Style="{StaticResource DarkCheckBoxStyle}" FontSize="11.5" Margin="0,1,0,7" Foreground="#C3CAD4" Content="{DynamicResource UiHeadphonestalkduringreplies}" IsChecked="False" ToolTip="{DynamicResource UiUseonlywithheadphonesSpeakerscanfeedtheassistantsvoicebackintothemicrophone}"/>
                    <Grid Margin="0,0,0,5">
                        <Grid.ColumnDefinitions>
                            <ColumnDefinition Width="96"/>
                            <ColumnDefinition Width="*"/>
                        </Grid.ColumnDefinitions>
                        <TextBlock Text="{DynamicResource UiDisplayRecs}" FontSize="12" Foreground="#A4A9B5" VerticalAlignment="Center"/>
                        <Grid Grid.Column="1">
                            <Grid.ColumnDefinitions>
                                <ColumnDefinition Width="Auto"/>
                                <ColumnDefinition Width="*"/>
                                <ColumnDefinition Width="10"/>
                                <ColumnDefinition Width="Auto"/>
                                <ColumnDefinition Width="*"/>
                            </Grid.ColumnDefinitions>
                            <TextBlock x:Name="DisplayLabel" Text="Дисплей" FontSize="11.5" Foreground="#8B93A3" VerticalAlignment="Center" Margin="0,0,5,0"/>
                            <TextBox x:Name="DisplayBox" Grid.Column="1" Style="{StaticResource DarkTextBoxStyle}"/>
                            <TextBlock x:Name="RecSecLabel" Grid.Column="3" Text="Сек." FontSize="11.5" Foreground="#8B93A3" VerticalAlignment="Center" Margin="0,0,5,0"/>
                            <TextBox x:Name="RecordSecondsBox" Grid.Column="4" Style="{StaticResource DarkTextBoxStyle}"/>
                        </Grid>
                    </Grid>
                    <Grid Margin="0,0,0,7">
                        <Grid.ColumnDefinitions>
                            <ColumnDefinition Width="96"/>
                            <ColumnDefinition Width="*"/>
                            <ColumnDefinition Width="Auto"/>
                        </Grid.ColumnDefinitions>
                        <TextBlock Text="{DynamicResource UiVoiceWAV}" FontSize="12" Foreground="#A4A9B5" VerticalAlignment="Center"/>
                        <TextBox x:Name="VoicePathBox" Grid.Column="1" Style="{StaticResource DarkTextBoxStyle}"/>
                        <Button x:Name="BrowseVoiceBtn" Grid.Column="2" Content="{DynamicResource UiBrowse}" Padding="9,0" Height="28" Margin="6,0,0,0" Style="{StaticResource SubtleBtn}"/>
                    </Grid>

                    <!-- Environment Key Status Badges (names only, never values) -->
                    <StackPanel Orientation="Horizontal" Margin="0,0,0,7">
                        <Border x:Name="BadgeOpenRouter" Background="#242731" CornerRadius="6" Padding="7,3" Margin="0,0,6,0">
                            <TextBlock x:Name="BadgeOpenRouterText" Text="OPENROUTER" FontSize="11" Foreground="#979FAF"/>
                        </Border>
                        <Border x:Name="BadgeOpenAI" Background="#242731" CornerRadius="6" Padding="7,3" Margin="0,0,6,0">
                            <TextBlock x:Name="BadgeOpenAIText" Text="OPENAI" FontSize="11" Foreground="#979FAF"/>
                        </Border>
                        <Border x:Name="BadgeGemini" Background="#242731" CornerRadius="6" Padding="7,3">
                            <TextBlock x:Name="BadgeGeminiText" Text="GEMINI" FontSize="11" Foreground="#979FAF"/>
                        </Border>
                    </StackPanel>

                    <TextBlock Text="{DynamicResource UiSessionlog}" FontSize="11.5" Foreground="#979FAF" Margin="0,0,0,4"/>
                    <TextBox x:Name="RawLogBox" IsUndoEnabled="False" Height="66" IsReadOnly="True" Background="#121419" Foreground="#A4A9B5"
                             BorderBrush="#2C303C" BorderThickness="1" FontFamily="Consolas" FontSize="11"
                             TextWrapping="Wrap" VerticalScrollBarVisibility="Auto"/>
                </StackPanel>
            </Border>
        </StackPanel>
        </ScrollViewer>
        </Grid>
    </Border>
</Window>
'@

$reader = [System.Xml.XmlReader]::Create([System.IO.StringReader]::new($xaml))
$window = [System.Windows.Markup.XamlReader]::Load($reader)

$ToolDrawer = $window.FindName("ToolDrawer")
$LanguageBtn = $window.FindName("LanguageBtn")
$UnifiedTools = $window.FindName("UnifiedTools")
$ScenePreview = $window.FindName("ScenePreview")
$WindowPreview = $window.FindName("WindowPreview")
$StatusDot = $window.FindName("StatusDot")
$StatusPillText = $window.FindName("StatusPillText")
$HeaderDragArea = $window.FindName("HeaderDragArea")
$BodyScroll = $window.FindName("BodyScroll")
$CompactBtn = $window.FindName("CompactBtn")
$MiniStop = $window.FindName("MiniStop")
foreach ($control in @("ShellBorder","ShellGrid","LiveBar","QuickText","QuickHint","QuickSend","QuickMic","ExpandBar","MinimizeBar","Grip","Wave")) {
    Set-Variable -Name $control -Value $window.FindName($control)
}
$script:uiFile = Join-Path $env:LOCALAPPDATA 'Freefall\language.txt'
$script:ru = $true
if (Test-Path -LiteralPath $script:uiFile) {
    $script:ru = ([string](Get-Content -LiteralPath $script:uiFile -Raw -ErrorAction SilentlyContinue)).Trim() -ne 'en'
}
$script:words = [ordered]@{
    'Set' = 'есть'
    'None' = 'нет'
    'You' = 'Вы'
    'Ready' = 'Готово'
    'Target needed' = 'Нужна цель'
    'Background target' = 'Выберите окно'
    'Choose a target window (e.g. notepad.exe) for Background mode.' = 'Выберите окно для работы в фоне.'
    'Invalid Display ID' = 'Неверный номер экрана'
    'Display ID must be a positive integer.' = 'Укажите номер экрана от 1.'
    'Task not sent' = 'Задача не отправлена'
    'Client unavailable. Try again.' = 'Клиент недоступен. Повторите попытку.'
    'Starting...' = 'Запуск…'
    'Starting brain' = 'Запуск сервера'
    'Live not started' = 'Разговор не начат'
    'Not installed' = 'Не установлено'
    'Missing binaries' = 'Не найден клиент'
    'Check python brain and freefall-windows.exe paths.' = 'Проверьте пути к Python и freefall-windows.exe.'
    'Interrupted from tray.' = 'Остановлено из меню в трее.'
    'Stopped all background tasks.' = 'Фоновые задачи остановлены.'
    'Auto exited. Check Settings and session log.' = 'Сеанс прерван. Проверьте настройки и журнал.'
    'Press Stop before changing background mode.' = 'Перед сменой режима нажмите «Стоп».'
    'Stop background tasks before changing providers.' = 'Остановите фоновые задачи перед сменой модели.'
    'Press Stop to leave isolated mode.' = 'Для выхода из этого режима нажмите «Стоп».'
    'Cannot start Auto. Check Python.' = 'Не удалось запустить фоновый режим. Проверьте Python.'
    'Stop the native session and release the hotkey first.' = 'Сначала остановите активный сеанс.'
    'Local speech unavailable.' = 'Озвучка Windows недоступна.'
    'Voice replies' = 'Озвучка'
    'Idle' = 'Ожидание'
    'Language' = 'Язык'
    'Type a task, press Mic, or enable Live voice.' = 'Введите команду или включите голосовой режим.'
    'Type a command...' = 'Введите команду'
    'Speak or type...' = 'Говорите или пишите'
    'Listening...' = 'Слушаю…'
    'Muted - type here' = 'Микрофон выключен'
    'Working...' = 'Выполняю…'
    'Send (Enter)' = 'Отправить (Enter)'
    'Microphone (Ctrl+D)' = 'Микрофон (Ctrl+D)'
    'Mute spoken replies, keep captions' = 'Выключить озвучку и оставить субтитры'
    'Enable spoken replies' = 'Включить озвучку'
    'Stop (Esc twice)' = 'Остановить (дважды Esc)'
    'Show conversation and settings' = 'Показать разговор и настройки'
    'Minimize to taskbar (Live stays connected)' = 'Свернуть без отключения сеанса'
    'Collapse / expand' = 'Свернуть в панель'
    'Settings & logs' = 'Настройки и журнал'
    'Minimize to taskbar (Ctrl+Shift+Space)' = 'Свернуть на панель задач'
    'Minimize (quit from the tray)' = 'Свернуть (выход через меню в трее)'
    'I understand and allow screen/voice capture' = 'Разрешаю захват экрана и голоса'
    'Speak command (microphone)' = 'Продиктовать команду'
    'Mic' = 'Микр.'
    'Mute' = 'Выкл.'
    'On' = 'Вкл.'
    'Ask Freefall to do something...' = 'Что сделать?'
    'Stop now (Esc twice)' = 'Остановить (дважды Esc)'
    'Stop' = 'Стоп'
    'Send' = 'Отправить'
    'Microphone level' = 'Уровень микрофона'
    'Esc×2 stop' = 'Стоп · Esc × 2'
    'Ctrl+Shift+Space toggle / Ctrl+D mic' = 'Ctrl+D — микрофон'
    'Live voice' = 'Разговор'
    'Dry run' = 'Проба'
    'Background' = 'В фоне'
    'Drive' = 'Управление'
    'Guide' = 'Подсказки'
    'Target' = 'Цель'
    'Refresh' = 'Обновить'
    'Isolated task number' = 'Номер задачи'
    'Stop one' = 'Остановить'
    'Stop the selected target and its queue' = 'Остановить выбранную задачу и её очередь'
    'Tools and tasks' = 'Инструменты и задачи'
    'Model & Audio Settings' = 'Модели и звук'
    'Provider' = 'Модель'
    'Safety checker' = 'Проверка'
    'Voice TTS' = 'Озвучка'
    'STT / Live' = 'Речь / Live'
    'Open results minimized (may take focus)' = 'Открывать свёрнутыми (возможна смена фокуса)'
    'Headphones - talk during replies' = 'Наушники · перебивать ответы голосом'
    'Use only with headphones. Speakers can feed the assistant''s voice back into the microphone.' = 'Только в наушниках. Микрофон может уловить голос из динамиков.'
    'Auto - isolated: request minimized launch in Notepad, Word, Excel or Paint. Some apps may activate. Press Stop before changing.' = 'Открывать результаты в свёрнутом окне, если приложение поддерживает это. Перед изменением нажмите «Стоп».'
    'Display / Rec s' = 'Экран / запись'
    'Display' = 'Дисплей'
    'Rec s' = 'Сек.'
    'Task ended without verification' = 'Задача завершилась без подтверждения'
    'Task exceeded its time limit' = 'Превышено время ожидания задачи'
    'Task failed' = 'Ошибка выполнения задачи'
    'Action blocked' = 'Действие заблокировано'
    'Working' = 'Работаю'
    'Voice WAV' = 'Запись WAV'
    'Browse' = 'Обзор'
    'Session log' = 'Журнал сеанса'
    'Windows' = 'Окна'
    'Launch' = 'Автозапуск'
    'Talk' = 'Разговор'
    'Commands' = 'К задачам'
    'Steps' = 'Шаги'
    'Planner' = 'Планировщик'
    'Agent' = 'Агент'
    'Vision' = 'Зрение'
    'Controls' = 'Элементы'
    'Workflows' = 'Сценарии'
    'Memory' = 'Память'
    'Fast' = 'Быстро'
    'Normal' = 'Обычно'
    'Economy' = 'Экономно'
    'Tasks' = 'Задачи'
    'Start microphone (Ctrl+D)' = 'Включить микрофон (Ctrl+D)'
    'Mute (Ctrl+D)' = 'Выключить микрофон (Ctrl+D)'
    'Record voice clip' = 'Записать голосовую команду'
    'Starting' = 'Запуск'
    'Starting Live' = 'Запуск разговора'
    'Waiting for the microphone and Live provider.' = 'Подключаю микрофон и модель.'
    'Connected' = 'Подключено'
    'Session ready' = 'Сеанс готов'
    'Listening' = 'Слушаю'
    'Speak now...' = 'Говорите…'
    'Thinking' = 'Думаю'
    'Inspecting screen & planning next step...' = 'Изучаю экран и выбираю действие.'
    'Completed' = 'Выполнено'
    'Done' = 'Готово'
    'Stopped' = 'Остановлено'
    'Ready for next instruction.' = 'Жду следующую команду.'
    'Muted' = 'Без звука'
    'Microphone off' = 'Микрофон выключен'
    'Live screen sharing continues. Type to continue.' = 'Экран по-прежнему передаётся. Введите команду.'
    'Live' = 'В эфире'
    'Live session' = 'Голосовой сеанс'
    'Voice and screen active.' = 'Микрофон и экран включены.'
    'Voice & screen stream active.' = 'Микрофон и экран включены.'
    'Live error' = 'Ошибка связи'
    'Live stopped' = 'Сеанс завершён'
    'Type a task or enable Live voice.' = 'Введите команду или включите разговор.'
    'Paused' = 'Пауза'
    'Stopped by user.' = 'Остановлено пользователем.'
    'Error' = 'Ошибка'
    'Disconnected' = 'Нет связи'
    'Brain stopped' = 'Сервер остановлен'
    'Exited' = 'Выход'
    'Session closed' = 'Сеанс завершён'
    'Session closed cleanly.' = 'Сеанс завершён.'
    'Consent needed' = 'Нужно разрешение'
    'Action needed' = 'Нужно разрешение'
    'Please check the disclosure box above before starting.' = 'Для запуска подтвердите разрешение на захват экрана и голоса.'
    'Mode changed' = 'Режим изменён'
    'Microphone remains off. Enable Live to reconnect.' = 'Микрофон выключен. Для подключения включите разговор.'
    'Auto' = 'Авто'
    'Auto off' = 'Голосовой ввод выключен'
    'See the activity feed for results.' = 'Результаты доступны в истории.'
    'Background idle' = 'Нет активных задач'
    'Parallel tasks' = 'Параллельные задачи'
    'Choose another target to run another task.' = 'Выберите другую цель для следующей задачи.'
    'Enter a command' = 'Введите команду'
    'Type a task or click Mic to speak.' = 'Введите команду или нажмите на микрофон.'
    'Stopping' = 'Остановка'
    'Stopping task' = 'Останавливаю задачу'
    'Sending cancel signal...' = 'Отправляю запрос на отмену…'
    'Ready for next task.' = 'Жду новую задачу.'
    'Sharing off' = 'Доступ отключён'
    'Screen and microphone capture stopped.' = 'Захват экрана и микрофона остановлен.'
    'Connecting' = 'Подключение'
    'Session starting' = 'Начинаю сеанс'
    'Processing' = 'Обработка'
    'Unified session' = 'Голос и текст'
    'Config error' = 'Ошибка настроек'
    'Missing settings' = 'Заполните настройки'
    'Enter Provider, Safety checker, and STT in Settings.' = 'Укажите модель, проверку и распознавание в настройках.'
    'Check consent, Python and stop existing window jobs first.' = 'Проверьте разрешение, Python и остановите активные задачи в окнах.'
    'Unified - voice + text' = 'Голос и текст'
    'Auto - isolated' = 'Отдельные задачи'
    'Direct - Office' = 'Работа в Office'
    'Auto - VM only' = 'Виртуальная машина'
    'Auto - voice and text' = 'Автовыбор цели'
    'Drawing to PNG' = 'Рисунок в PNG'
    'Show / Hide (Ctrl+Shift+Space)' = 'Показать или скрыть'
    'Stop Current Task' = 'Остановить задачу'
    'Quit Freefall' = 'Выйти из Freefall'
    'Select a background target' = 'Выберите цель для работы в фоне'
    'Talk to the model. Enable headphones for spoken replies.' = 'Разговор с моделью. Включите наушники для озвучки.'
    'Back to tasks' = 'Вернуться к поручениям'
    'Show current tasks' = 'Показать активные задачи'
    'Latest local window frame. Stop clears preview. PNG files remain in Results.' = 'Последний кадр окна. Стоп скроет его. Файлы PNG останутся в Results.'
    'running' = 'в работе'
    'queued' = 'в очереди'
    'waiting' = 'ожидание'
    'failed' = 'ошибка'
    'dry-run' = 'Проба'
    'List open windows' = 'Показать локальный список окон. Выберите голосом: «Выбери окно два».'
    'Launch background apps' = 'Как запускать фоновые приложения'
    'Run steps in one window' = 'Несколько шагов в одном окне'
    'Review a plan' = 'Как поручить цель и проверить план'
    'Work in Windows apps' = 'Цель в приложениях Windows'
    'Click and drag visually' = 'Визуальное управление, клик и перетаскивание'
    'Inspect window controls' = 'Запросить список доступных элементов выбранного окна'
    'Saved plans and workflows' = 'Планы, маршруты и сохранённые сценарии'
    'Saved preferences' = 'Показать сохранённые настройки и замены'
    'Short pauses, higher usage' = 'Короткие паузы речи после перезапуска Live. Более частый анализ может увеличить расходы.'
    'Standard pauses and planning' = 'Стандартный интервал анализа и многошаговая подготовка'
    'Reduce analysis and request frequency' = 'Реже анализировать окна и пропускать подготовительные запросы к модели при создании файлов'
}
function Ui([string]$key) {
    if ($script:ru) {
        if ($key -match '^Mode: (.*)$') { return "Режим · $(Ui $Matches[1])" }
        if ($key -like 'Send a command to start in *') { return "Введите команду для запуска." }
        if ($key -like 'Connecting companion in *') { return "Подключаю клиент…" }
        if ($key -like 'Warm session in *') { return "Сеанс готов к работе." }
        if ($script:words.Contains($key)) { return $script:words[$key] }
        if ($key -eq $script:unifiedHelp) { return 'Разговор и фоновые задачи. Откройте «Инструменты и задачи» для выбора команды.' }
        if ($key -eq $script:directHelp) { return 'Работа в открытых документах Office.' }
    }
    return $key
}
function Set-PanelLanguage {
    foreach ($key in $script:words.Keys) {
        $resource = "Ui" + ($key -replace "[^A-Za-z0-9]", "")
        $window.Resources[$resource] = (Ui $key)
    }
    $window.FindName("Halt27").ToolTip = if ($script:ru) { "Остановить все задачи" } else { "Stop all tasks" }
    $window.FindName("Orb27").ToolTip = if ($script:ru) { "Открыть меню · правая кнопка меняет тему" } else { "Menu · right-click for theme" }
    $window.FindName("Recognition36").Text = if ($script:ru) { "Распознавание" } else { "Recognition" }
    $window.FindName("SpeedLabel36").Text = if ($script:ru) { "Скорость" } else { "Speed" }
    $window.FindName("DisplayLabel").Text = Ui "Display"
    $window.FindName("RecSecLabel").Text = Ui "Rec s"
    $scanBtn = $window.FindName("Scan35")
    if ($scanBtn) { $scanBtn.Content = if ($script:ru) { "Найти локальные модели" } else { "Scan local models" } }
    $setupBtn = $window.FindName("SetupWizardBtn")
    if ($setupBtn) {
        $setupBtn.Content = if ($script:ru) { "Мастер" } else { "Setup guide" }
        $setupBtn.ToolTip = if ($script:ru) { "Открыть мастер первичной настройки" } else { "Open first-run setup guide" }
    }
    $LanguageBtn.Content = if ($script:ru) { 'EN' } else { 'RU' }
}
Set-PanelLanguage
$script:micMuted = $false
$QuickAudio = $window.FindName("QuickAudio")
$HeadsetMode = $window.FindName("HeadsetMode")
$LiveSound = $window.FindName("LiveSound")
$MicLevel = $window.FindName("MicLevel")
$LiveCaption = $window.FindName("LiveCaption")
foreach ($id27 in @("Bloom34","Capsule34","Toast34","Shelf34","Cards34","Orbit27","Orb27","Status27","Count27","Halt27","Reply27","ReplyText27","Detail27")) {
    Set-Variable -Name $id27 -Value $window.FindName($id27) -Scope Script
}
$script:frames34 = @()
$script:cardsById34 = @{}
$script:idle34 = [DateTime]::UtcNow
$script:night34 = $false
$script:clock34 = [Diagnostics.Stopwatch]::StartNew()
$script:phase34 = 0.0
$script:last34 = 0.0
$atlas34 = [Windows.Media.Imaging.BitmapImage]::new()
$atlas34.BeginInit()
$atlas34.CacheOption = [Windows.Media.Imaging.BitmapCacheOption]::OnLoad
$atlas34.UriSource = [Uri]::new((Join-Path $Root "assets\orbit34.png"))
$atlas34.EndInit()
$atlas34.Freeze()
for ($i34=0; $i34 -lt 64; $i34++) {
    $rect34 = [Windows.Int32Rect]::new(($i34 % 8)*96,([int][Math]::Floor($i34/8))*96,96,96)
    $img34 = [Windows.Media.Imaging.CroppedBitmap]::new($atlas34,$rect34)
    $img34.Freeze()
    $script:frames34 += $img34
}
$Bloom34.Source = $script:frames34[0]
$Orb27.Add_MouseRightButtonUp({
    $script:night34 = -not $script:night34
    $Capsule34.Background = if ($script:night34) { "#E51B202A" } else { "#E5EAF5FF" }
    $Capsule34.BorderBrush = if ($script:night34) { "#70FFFFFF" } else { "#CBFFFFFF" }
    $Status27.Foreground = if ($script:night34) { "White" } else { "#0E2034" }
    $Count27.Foreground = if ($script:night34) { "#85DAFF" } else { "#155CA5" }
})
function Update-Bloom34 {
    if (-not $script:fold27 -or -not $window.IsVisible -or $window.WindowState -eq "Minimized") { return }
    $now = [DateTime]::UtcNow
    $busy = $script:isolatedJobs.Count -or $script:activeJobs.Count -or $script:autoTalking -or $script:isLiveActive -or $StopButton.IsEnabled -or $Reply27.IsOpen -or ($now -lt $script:asking27)
    if ($busy -or $Orbit27.IsMouseOver) { $script:idle34=$now }
    $rest = ($now - $script:idle34).TotalSeconds -gt 6
    $Capsule34.Visibility = if ($rest) { "Collapsed" } else { "Visible" }
    $Orb27.Opacity = if ($rest) { 0.65 } else { 1.0 }
    $t = $script:clock34.Elapsed.TotalSeconds
    $dt = [Math]::Min(0.1,($t-$script:last34))
    $script:last34=$t
    $a54=$window.FindName("Aura54")
    if ($a54) {
        $p54=if ($busy -and [Windows.SystemParameters]::ClientAreaAnimation) { (1+[Math]::Sin(4*$t))/2 } else { 0 }
        $a54.CornerRadius=[Windows.CornerRadius]::new([double](19-8*$p54))
        $a54.Background=[Windows.Media.SolidColorBrush]::new([Windows.Media.Color]::FromArgb(100,[byte](65+100*$p54),[byte](200-80*$p54),255))
    }
    $rate = if ($rest) { 0 } elseif ($script:autoTalking) { 26 } elseif ($busy) { 18 } else { 9 }
    if (-not [Windows.SystemParameters]::ClientAreaAnimation) { $rate=0 }
    $script:phase34=($script:phase34+$dt*$rate)%64
    $Bloom34.Source=$script:frames34[[int][Math]::Floor($script:phase34)]
    $scale = if ($rest) { 0.69 } elseif ($rate) { 0.97+0.035*[Math]::Sin($script:phase34*0.19635) } else { 1.0 }
    $Bloom34.RenderTransform.ScaleX=$scale
    $Bloom34.RenderTransform.ScaleY=$scale
}
function Set-Card34([string]$key,[string]$label,$bitmap) {
    if (!$bitmap) {
        if ($script:cardsById34.ContainsKey($key)) {
            $Cards34.Children.Remove($script:cardsById34[$key].Frame)
            $script:cardsById34.Remove($key)
        }
    } else {
        if (!$script:cardsById34.ContainsKey($key)) {
            if ($script:cardsById34.Count -ge 10) { return }
            $frame=[Windows.Controls.Border]::new()
            $frame.CornerRadius="11"
            $frame.Padding="5"
            $frame.Margin="0,0,6,0"
            $frame.Background="#292F3D"
            $box=[Windows.Controls.StackPanel]::new()
            $pic=[Windows.Controls.Image]::new()
            $pic.Width=96
            $pic.Height=63
            $pic.Stretch="Uniform"
            $caption=[Windows.Controls.TextBlock]::new()
            $caption.FontSize=11
            $caption.TextAlignment="Center"
            $caption.Margin="0,4,0,1"
            $caption.Foreground="#C6E4FF"
            [void]$box.Children.Add($pic)
            [void]$box.Children.Add($caption)
            $frame.Child=$box
            [void]$Cards34.Children.Add($frame)
            $script:cardsById34[$key]=@{Frame=$frame; Picture=$pic; Caption=$caption}
        }
        $script:cardsById34[$key].Picture.Source=$bitmap
        $script:cardsById34[$key].Caption.Text=$label
    }
    $Shelf34.Visibility=if ($script:cardsById34.Count) { "Visible" } else { "Collapsed" }
}
$script:fold27 = $false
$script:until27 = [DateTime]::MinValue
$script:asking27 = [DateTime]::MinValue
function Show-Reply27([string]$message27) {
    if (!$script:ru -and $message27 -match "^(Проверено записей|Другое окно|Содержимое изменилось|Фокус или окно)") { $message27=Format-Step65 $message27 $false }
    if (-not $script:fold27 -or -not $window.IsVisible -or $window.WindowState -eq "Minimized") { return }
    if ($message27.Length -gt 300) { $message27 = $message27.Substring(0,296) + "…" }
    if ($message27 -match "Traceback|HRESULT|0x[0-9A-F]{6,}|Exception|File .+line [0-9]") { $message27="Подробности в журнале" }
    $ask54=$message27 -match "Уточни|Укажите|Выберите|Подтверждаю|[?]"
    $Toast34.Background=if ($ask54) { [Windows.Media.Brushes]::DarkSlateBlue } else { [Windows.Media.Brushes]::MidnightBlue }
    if ($ask54) { $message27="◆  "+$message27 }
    $ReplyText27.Text = $message27
    $Reply27.IsOpen = $true
    if ([Windows.SystemParameters]::ClientAreaAnimation) {
        $ease34=[Windows.Media.Animation.QuadraticEase]::new()
        $ease34.EasingMode="EaseOut"
        $dur34=[Windows.Duration]::new([TimeSpan]::FromMilliseconds(210))
        $lift34=[Windows.Media.Animation.DoubleAnimation]::new(8.0,0.0,$dur34)
        $lift34.EasingFunction=$ease34
        $Toast34.RenderTransform.BeginAnimation([Windows.Media.TranslateTransform]::YProperty,$lift34)
        $Toast34.BeginAnimation([Windows.UIElement]::OpacityProperty,[Windows.Media.Animation.DoubleAnimation]::new(0.0,1.0,$dur34))
    }
    $script:until27 = [DateTime]::UtcNow.AddSeconds(7)
}
function Update-Orbit27 {
    $now27 = [DateTime]::UtcNow
    if ($Reply27.IsOpen -and ($now27 -gt $script:until27 -or $window.WindowState -eq "Minimized")) { $Reply27.IsOpen = $false }
    if (-not $script:fold27) { return }
    $jobs = $script:isolatedJobs
    $total36 = $jobs.Count + $script:activeJobs.Count
    $Count27.Text = if ($total36 -gt 1) { "· " + $total36 } else { "" }
    $ru36 = $script:ru
    if (-not $script:autoTalking) { $Status27.ToolTip = $null }
    $Status27.Text = if ($script:hint65 -and !$script:autoTalking -and $now27 -lt $script:until65) { $script:hint65 }
        elseif ($script:autoTalking) { if ($ru36) { "Слушаю" } else { "Listening" } }
        elseif ($now27 -lt $script:asking27) { if ($ru36) { "Жду подтверждения" } else { "Confirm action" } }
        elseif ($script:activeJobs.Count) {
            $Status27.ToolTip = $JobList.Text
            $task36 = $script:activeJobs[$script:currentDrive36]
            if ($null -eq $task36) { $task36 = @($script:activeJobs.Values | Sort-Object queue_position,task_id)[0] }
            if ($task36.queue_paused) { if ($ru36) { "Пауза" } else { "Paused" } }
            elseif ($task36.state -eq "queued") { if ($ru36) { "В очереди" } else { "Queued" } }
            elseif ($task36.title) { $task36.title -replace '[\r\n]+',' ' }
            else { if ($ru36) { "Выполняю" } else { "Working" } }
        }
        elseif ($jobs.Count) {
            $id27 = $script:lastTask36
            if ($null -eq $id27 -or -not $jobs.ContainsKey($id27) -or $script:taskStates26[$id27] -ne "running") {
                $id27 = @($jobs.Keys | Sort-Object @{Expression={@("running","waiting","queued","paused").IndexOf($script:taskStates26[$_])}}, @{Expression={$_}})[0]
                $script:lastTask36 = $id27
            }
            $label27 = $jobs[$id27]
            $Status27.ToolTip = $jobs.Values -join [Environment]::NewLine
            $prefix = if ($jobs.Count -gt 1) { "#$id27 · " } else { "" }
            $caption = switch ($script:taskStates26[$id27]) {
                "paused" { if ($ru36) { "Пауза" } else { "Paused" } }
                "queued" { if ($ru36) { "В очереди" } else { "Queued" } }
                "waiting" { if ($ru36) { "Ожидаю" } else { "Waiting" } }
                default {
                    if ($label27 -match "mspaint|рисунок|Krita") { if ($ru36) { "Рисую" } else { "Drawing" } }
                    elseif ($label27 -match "презентация|PowerPoint") { if ($ru36) { "Готовлю слайды" } else { "Creating slides" } }
                    elseif ($label27 -match "notepad|заметка") { if ($ru36) { "Пишу заметку" } else { "Taking notes" } }
                    elseif ($label27 -match "Chrome|Firefox|msedge") { if ($ru36) { "В браузере" } else { "Browsing" } }
                    else { if ($ru36) { "Выполняю" } else { "Working" } }
                }
            }
            if ($label27 -match "^(Edge · окно [0-9]+|Рисунок|Урок|Цветной дом|Серия)" -and $script:taskStates26[$id27] -eq "running") { $caption=$Matches[1] }
            $row55=$script:rows52["u$id27"]
            if ($row55 -and $row55.Log.Count -and $row55.Log[-1] -match "^(Рисунок · [0-9]+%|(?:Урок|Интерфейс|Маршрут|План|Проверено) · [0-9]+/[0-9]+|Подтверждено [0-9]+)") { $caption=$Matches[1] }
            "$prefix$caption"
        }
        elseif ($script:isLiveActive -and -not $script:micMuted) { if ($ru36) { "Слушаю" } else { "Listening" } }
        elseif ($script:cardsById34.Count) { if ($ru36) { "Миниатюры · $($script:cardsById34.Count)" } else { "Previews · $($script:cardsById34.Count)" } }
        elseif ($script:router -or $script:activeJobs.Count) { if ($ru36) { "Работаю" } else { "Working" } }
        else { if ($ru36) { "Готов" } else { "Ready" } }
}
function Set-Orbit27([bool]$fold) {
    $script:idle34=[DateTime]::UtcNow
    $script:fold27 = $fold
    [FreefallNative.Compact27]::Folded = $fold
    $Reply27.IsOpen = $false
    $Orbit27.Visibility = if ($fold) { "Visible" } else { "Collapsed" }
    $Detail27.Visibility = "Collapsed"
    $LiveBar.ClipToBounds = $true
    $LiveBar.Height = if ($fold) { 0 } else { 36 }
    $ShellBorder.Background = if ($fold) { $null } else { "#FA111821" }
    $ShellBorder.BorderBrush = if ($fold) { $null } else { "#364352" }
}
$Ribbon65 = $window.FindName("Ribbon65")
$Pulse52 = $window.FindName("Pulse52")
$TaskStack26 = $window.FindName("TaskStack26")
$TaskScroll26 = $window.FindName("TaskScroll26")
$JobList = $window.FindName("JobList")
$script:activeJobs = @{}
$script:currentDrive36 = ""
$script:captionUntil = [DateTime]::MinValue
$script:quietLive = $false
$SettingsToggle = $window.FindName("SettingsToggle")
$HideTrayBtn = $window.FindName("HideTrayBtn")
$QuitBtn = $window.FindName("QuitBtn")
$DisclosureCard = $window.FindName("DisclosureCard")
$DisclosureSummary = $window.FindName("DisclosureSummary")
$ConsentCheck = $window.FindName("ConsentCheck")
$MicButton = $window.FindName("MicButton")
$MicBtnGlyph = $window.FindName("MicBtnGlyph")
$PromptInput = $window.FindName("PromptInput")
$PromptPlaceholder = $window.FindName("PromptPlaceholder")
$StopButton = $window.FindName("StopButton")
$SendButton = $window.FindName("SendButton")
$LiveToggle = $window.FindName("LiveToggle")
$ModeDryRun = $window.FindName("ModeDryRun")
$ModeBackground = $window.FindName("ModeBackground")
$ModeDrive = $window.FindName("ModeDrive")
$ModeGuide = $window.FindName("ModeGuide")
$TargetRow = $window.FindName("TargetRow")
$TargetCombo = $window.FindName("TargetCombo")
$OpenApps = $window.FindName("OpenApps")
$CancelId = $window.FindName("CancelId")
$BgList = $window.FindName("BgList")
$StopTarget = $window.FindName("StopTarget")
$RefreshWindowsBtn = $window.FindName("RefreshWindowsBtn")
$NowHeaderText = $window.FindName("NowHeaderText")
$ModeInfoText = $window.FindName("ModeInfoText")
$NowDetailText = $window.FindName("NowDetailText")
$FeedScroll = $window.FindName("FeedScroll")
$FeedBox = $window.FindName("FeedBox")
$SettingsDrawer = $window.FindName("SettingsDrawer")
$ProviderBox = $window.FindName("ProviderBox")
$DeciderBox = $window.FindName("DeciderBox")
$TtsBox = $window.FindName("TtsBox")
$SttBox = $window.FindName("SttBox")
$LiveProviderBox = $window.FindName("LiveProviderBox")
$DisplayBox = $window.FindName("DisplayBox")
$RecordSecondsBox = $window.FindName("RecordSecondsBox")
$VoicePathBox = $window.FindName("VoicePathBox")
$BrowseVoiceBtn = $window.FindName("BrowseVoiceBtn")
$BadgeOpenRouter = $window.FindName("BadgeOpenRouter")
$BadgeOpenRouterText = $window.FindName("BadgeOpenRouterText")
$BadgeOpenAI = $window.FindName("BadgeOpenAI")
$BadgeOpenAIText = $window.FindName("BadgeOpenAIText")
$BadgeGemini = $window.FindName("BadgeGemini")
$BadgeGeminiText = $window.FindName("BadgeGeminiText")
$RawLogBox = $window.FindName("RawLogBox")

foreach ($item in @("openrouter:google/gemini-3.1-flash-lite", "gemini:gemini-3.5-flash-lite", "openai:gpt-5.4-mini", "fake:demo")) {
    [void]$ProviderBox.Items.Add($item)
}
$ProviderBox.Text = Get-DefaultProvider
$Speed355=$window.FindName("Speed355")
foreach ($speed in @("Economy","Balanced","Turbo")) { [void]$Speed355.Items.Add($speed) }
$Speed355.SelectedIndex=switch ($env:FREEFALL_SPEED) { "economy" { 0 } "balanced" { 1 } default { 2 } }
$env:FREEFALL_SPEED=$Speed355.SelectedItem.ToString().ToLowerInvariant()
$Speed355.Add_SelectionChanged({
    $env:FREEFALL_SPEED=$Speed355.SelectedItem.ToString().ToLowerInvariant()
})
$Scan35=$window.FindName("Scan35")
$ScanNote35=$window.FindName("ScanNote35")
$script:localModels35=@()
$script:probe35=$null
$Scan35.Add_Click({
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
        $Scan35.IsEnabled=$false
        $ScanNote35.Text="Поиск…"
    } catch { $ScanNote35.Text="Ошибка запуска" }
})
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
        $ScanNote35.Text="Найдено · $($script:localModels35.Count)"
        if ($script:localModels35.Count) { $ProviderBox.IsDropDownOpen=$true }
    } catch { $ScanNote35.Text="Ошибка поиска" }
    finally {
        $script:probe35.Dispose()
        $script:probe35=$null
        $Scan35.IsEnabled=$true
    }
}
# Local calculator works without a native client, VM or API key.
$ModeBackground.IsChecked = $true

foreach ($item in @("google:gemini-decision-2", "local", "openai:gpt-6-luna")) {
    [void]$DeciderBox.Items.Add($item)
}
$DeciderBox.Text = Get-DefaultDecider

foreach ($item in @("auto", "gemini:gemini-3.8-flash-lite-tts:Kore", "gemini:gemini-3.8-flash-lite-tts:Puck", "gemini:gemini-3.8-flash-lite-tts:Aoede", "gemini:gemini-3.8-flash-lite-tts:Charon", "openai:gpt-4o-mini-tts:coral", "openai:gpt-4o-mini-tts:marin", "local")) {
    [void]$TtsBox.Items.Add($item)
}
$TtsBox.Text = if ($env:FREEFALL_TTS) { $env:FREEFALL_TTS } else { "auto" }

$sttItems = @("gemini:gemini-3.5-flash-lite", "openai:gpt-4o-mini-transcribe")
if (Test-Path -LiteralPath (Join-Path $BrainRoot "runtime\Lib\site-packages\vosk")) {
    $sttItems += "vosk:local"
}
foreach ($item in $sttItems) {
    [void]$SttBox.Items.Add($item)
}
$SttBox.Text = Get-DefaultStt
$LiveProviderBox.Text = if ($env:FREEFALL_LIVE_PROVIDER) { $env:FREEFALL_LIVE_PROVIDER } else { "gemini-live:gemini-4-live" }
$DisplayBox.Text = "1"
$RecordSecondsBox.Text = "8"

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
Update-ApiKeyBadges

function Get-SelectedMode {
    if ($ModeBackground.IsChecked) { return "background" }
    if ($ModeDrive.IsChecked) { return "drive" }
    if ($ModeGuide.IsChecked) { return "guide" }
    return "dry-run"
}

function Set-UiStatus([string]$Pill, [string]$ColorHex, [string]$Header, [string]$Detail) {
    $script:lastStatus = @($Pill,$ColorHex,$Header,$Detail)
    $StatusPillText.Text = Ui $Pill
    $StatusDot.Fill = [System.Windows.Media.BrushConverter]::new().ConvertFromString($ColorHex)
    if ($Header) { $NowHeaderText.Text = Ui $Header }
    if ($Detail) { $NowDetailText.Text = Ui $Detail }
}

function Add-BoundedLine($Box, [string]$Line, [int]$Limit) {
    $tail = [int]($Limit * 0.75)
    if ($Line.Length -gt $tail) { $Line = $Line.Substring($Line.Length - $tail) }
    $size = $Box.Text.Length
    if ($size + $Line.Length + 2 -gt $Limit) {
        $keep = [Math]::Max(0, $tail - $Line.Length - 2)
        $Box.Text = $Box.Text.Substring($size - $keep)
    }
    if ($Box.Text.Length) { $Line = [Environment]::NewLine + $Line }
    $Box.AppendText($Line)
}

function Add-FeedLine([string]$Line) {
    if (!$script:ru -and $Line -match "^(Подготовка ·|Слушаю продолжение|Проверяю сохранённый шаг|Нет сохранённого шага|Задач нет|Другое окно|Содержимое изменилось|Фокус или окно)") { $Line=Format-Step65 $Line $false }
    if ([string]::IsNullOrWhiteSpace($Line)) { return }
    $FeedScroll.Visibility = [System.Windows.Visibility]::Visible
    Add-BoundedLine $FeedBox (Ui $Line) 65536
    $FeedScroll.ScrollToEnd()
}

function Refresh-ModeInfo {
    $mode = Get-SelectedMode
    if ($UnifiedTools) {
        $ToolDrawer.Visibility = if ($mode -eq "background" -and $TargetCombo.SelectedItem -eq $script:unifiedLabel) { "Visible" } else { "Collapsed" }
    }
    $prov = $ProviderBox.Text.Trim()
    if ($prov -match '^([^:]+):') { $provShort = $matches[1] } else { $provShort = $prov }
    $ModeInfoText.Text = "$provShort  ·  $(Ui $mode)"
    $DisclosureSummary.Text = if ($script:ru) { "Кадры экрана и запросы передаются в $prov. Проба — без ввода, подсказки — поверх экрана. Управление запрашивает разрешение на мышь и клавиатуру." } else { "Frames and prompts go to $prov. Dry run sends no input. Guide shows overlays. Drive asks before mouse or keyboard input." }
    if ($mode -eq "drive") {
        $liveName36 = ($LiveProviderBox.Text -split ":",2)[0]
        if ($liveName36 -eq "gemini-live") { $liveName36 = "Gemini Live" }
        $DisclosureSummary.Text = if ($script:ru) { "Запросы и кадры получает $provShort. В разговоре звук и экран передаются в $liveName36. Для рискованных действий требуется подтверждение." } else { "$provShort receives prompts and frames. $liveName36 receives audio and screen during Live. Risky actions require confirmation." }
    }
    if ($mode -eq "background") {
        $DisclosureSummary.Text = if ($TargetCombo.SelectedItem -eq $script:unifiedLabel) { $script:unifiedHelp } elseif ($TargetCombo.SelectedItem -eq $script:directLabel) { $script:directHelp } else { "Auto - isolated needs no VM. $provShort gets tasks and result previews. Search uses DuckDuckGo. STT gets audio. Optional VM mode imports guest outputs." }
        if ($script:ru) {
            $DisclosureSummary.Text = if ($TargetCombo.SelectedItem -eq $script:unifiedLabel) {
                "Модель $provShort получает диалог, задания и предпросмотр файлов. Для визуальных задач передаются кадры и элементы выбранного окна до завершения или остановки. Распознавание получает аудио. Поиск — DuckDuckGo."
            } elseif ($TargetCombo.SelectedItem -eq $script:directLabel) {
                "Один открытый файл на приложение. Доступны добавление текста и заполнение пустых ячеек. Аудио передаётся на распознавание."
            } else { "Модель $provShort получает задачи и предпросмотр результатов. Аудио передаётся на распознавание. Поиск — DuckDuckGo." }
        }
        $TargetCombo.ToolTip = $DisclosureSummary.Text
        $TargetRow.Visibility = [System.Windows.Visibility]::Visible
    }
    else {
        $TargetRow.Visibility = [System.Windows.Visibility]::Collapsed
    }
}

function Populate-Windows {
    $old = $TargetCombo.Text
    $binding = $script:bgTargets[$old]
    $TargetCombo.Items.Clear()
    if ($env:FREEFALL_DIRECT_START -ne "1" -or $old) { Read-WindowTargets }
    [void]$TargetCombo.Items.Add($script:poolLabel)
    [void]$TargetCombo.Items.Add($script:unifiedLabel)
    [void]$TargetCombo.Items.Add($script:directLabel)
    [void]$TargetCombo.Items.Add($script:vmLabel)
    [void]$TargetCombo.Items.Add($script:autoLabel)
    foreach ($name in ($script:bgTargets.Keys | Sort-Object)) { [void]$TargetCombo.Items.Add($name) }
    [void]$TargetCombo.Items.Add($script:bgDrawing)
    if ($old -eq $script:unifiedLabel -or $old -eq $script:directLabel -or $old -eq $script:vmLabel -or $old -eq $script:poolLabel -or $old -eq $script:autoLabel -or $old -eq $script:bgDrawing -or ($binding -and $binding -eq $script:bgTargets[$old])) {
        $TargetCombo.SelectedItem = $old
    } else { $TargetCombo.SelectedIndex = 0 }
}

Populate-Windows
if ($env:FREEFALL_DIRECT_START -eq "1") {
    $TargetCombo.SelectedItem = if ($env:FREEFALL_UNIFIED_START -eq "1") { $script:unifiedLabel } else { $script:directLabel }
    $window.ShowActivated = $false
    Update-DirectMode
}
$TargetCombo.Add_SelectionChanged({
    Update-DirectMode
    Refresh-ModeInfo
})
Refresh-ModeInfo

function Set-CompactMode([bool]$Compact) {
    $center52=if ($script:placed52) { $window.Left+$window.Width/2 } else { [double]::NaN }
    $SettingsDrawer.Visibility = "Collapsed"
    Set-Orbit27 $Compact
    $LiveCaption.Visibility = "Collapsed"
    $TaskScroll26.Visibility = "Collapsed"
    $JobList.Visibility = if ($Compact -and $script:activeJobs.Count) { "Visible" } else { "Collapsed" }
    $work = Get-Area52
    $window.Topmost = $true
    if ($Compact) {
        $BodyScroll.Visibility = "Collapsed"
        $HeaderDragArea.Visibility = "Collapsed"
        $LiveBar.Visibility = "Visible"
        $ShellGrid.Margin = "7,5"
        $ShellBorder.CornerRadius = "25"
        $window.Width = 224
        $center52=$work.Left+$work.Width/2
        Update-MicState $script:micMuted
    }
    else {
        $BodyScroll.Visibility = "Visible"
        $LiveBar.Visibility = "Collapsed"
        $HeaderDragArea.Visibility = "Visible"
        $ShellGrid.Margin = "16,13,16,16"
        $ShellBorder.CornerRadius = "26"
        $window.Width = [Math]::Min(488,$work.Width)
    }
    $window.Left = Get-Left52 $center52 $window.Width $work.Left $work.Width
    if ($Compact -or !$script:placed52) {
        $window.Top=$work.Top+8
        $script:placed52=$true
    } else {
        $window.Top=[Math]::Max($work.Top,[Math]::Min(($work.Bottom-80.0),$window.Top))
    }
    if ($Compact -and $ModeBackground.IsChecked) { Update-BackgroundList }
}

function Update-MicState([bool]$muted) {
    $MicLevel.Value = 0
    $Wave.RenderTransform.ScaleY = 0.45
    $script:micMuted = $muted
    $listening = $script:isLiveActive -and -not $muted
    $brush = if ($listening) { "#65BCFF" } else { "#A4A9B5" }
    $QuickMic.Foreground = [System.Windows.Media.BrushConverter]::new().ConvertFromString($brush)
    $Wave.Stroke = if ($listening) { "#74C8FF" } else { "#649FFF" }
    $QuickMic.Content = if ($muted) { [string][char]0xEC54 } else { [string][char]0xE720 }
    $QuickMic.Background = if ($listening) { "#193A61" } else { "Transparent" }
    $QuickHint.Foreground = if ($listening) { "#83C5FF" } else { "#D3D7E1" }
    $QuickMic.ToolTip = if ($listening) { "Mute (Ctrl+D)" } else { "Start microphone (Ctrl+D)" }
    $MicBtnGlyph.Text = $QuickMic.Content
    $MicButton.ToolTip = if ($script:isLiveActive) { $QuickMic.ToolTip } else { "Record voice clip" }
    $QuickHint.Text = if ($listening) { Ui "Listening..." } elseif ($script:isLiveActive) { Ui "Muted - type here" } else { Ui "Type a command..." }
    $QuickMic.ToolTip = Ui $QuickMic.ToolTip
    $MicButton.ToolTip = Ui $MicButton.ToolTip
    $window.Title = "Freefall v66 (6601)"
}

function Switch-Microphone {
    if ($script:router) { Stop-Auto; return }
    if (-not $script:isLiveActive) {
        if (-not $ConsentCheck.IsChecked) { Set-CompactMode $false; $ConsentCheck.BringIntoView(); return }
        $LiveToggle.IsChecked = $true
    }
    elseif (-not (Send-ClientCommand @{ type = "live_mute"; muted = (-not $script:micMuted) })) {
        Stop-ClientProcess
        $LiveToggle.IsChecked = $false
        Update-MicState $false
        Set-CompactMode $false
    }
}

function Show-Popover {
    Set-CompactMode $false
    if ($window.Visibility -ne [System.Windows.Visibility]::Visible) {
        $window.Show()
    }
    if ($window.WindowState -eq [System.Windows.WindowState]::Minimized) {
        $window.WindowState = [System.Windows.WindowState]::Normal
    }
    if ($TargetCombo.SelectedItem -eq $script:unifiedLabel -or $script:poolWorker.Unified) { return }
    $window.Activate() | Out-Null
    if ($script:windowHandle -ne [IntPtr]::Zero) {
        [void][FreefallNative.Win32]::SetForegroundWindow($script:windowHandle)
    }
    [void]$PromptInput.Focus()
}

function Toggle-Popover {
    if ($window.IsVisible -and $window.WindowState -ne "Minimized") {
        $window.WindowState = "Minimized"
    }
    else {
        Show-Popover
    }
}

function Send-ClientCommand([hashtable]$Payload) {
    if ($null -eq $script:clientStdin -or $null -eq $script:clientProcess -or $script:clientProcess.HasExited) {
        return $false
    }
    $json = ($Payload | ConvertTo-Json -Compress)
    try {
        $script:clientStdin.WriteLine($json)
    }
    catch {
        $script:outputQueue.Enqueue("[app] Client input failed: $($_.Exception.Message)")
        return $false
    }
    return $true
}

function Ensure-InteractiveSession([switch]$BrainOnly) {
    if (-not $ConsentCheck.IsChecked) {
        $DisclosureCard.BorderBrush = [System.Windows.Media.BrushConverter]::new().ConvertFromString("#357CF4")
        Set-UiStatus "Consent needed" "#F2B44D" "Action needed" "Please check the disclosure box above before starting."
        return $false
    }
    $DisclosureCard.BorderBrush = [System.Windows.Media.BrushConverter]::new().ConvertFromString("#364352")

    $provider = $ProviderBox.Text.Trim()
    $decider = $DeciderBox.Text.Trim()
    $ttsSpec = if ([string]::IsNullOrWhiteSpace($TtsBox.Text)) { "auto" } else { $TtsBox.Text.Trim() }
    $stt = $SttBox.Text.Trim()
    $liveProv = $LiveProviderBox.Text.Trim()
    $mode = Get-SelectedMode
    $target = $TargetCombo.Text.Trim()
    if ($mode -eq "background") {
        $target = if ($target -eq $script:autoLabel -and $BrainOnly) { "auto" } elseif ($target -eq $script:bgDrawing -and $BrainOnly) { "png" } else { $script:bgTargets[$target] }
    }

    if ([string]::IsNullOrWhiteSpace($provider) -or [string]::IsNullOrWhiteSpace($decider) -or [string]::IsNullOrWhiteSpace($stt)) {
        Set-UiStatus "Config error" "#F06464" "Missing settings" "Enter Provider, Safety checker, and STT in Settings."
        $SettingsDrawer.Visibility = [System.Windows.Visibility]::Visible
        return $false
    }
    if ($mode -eq "background" -and [string]::IsNullOrWhiteSpace($target)) {
        Set-UiStatus "Target needed" "#F2B44D" "Background target" "Choose a target window (e.g. notepad.exe) for Background mode."
        $TargetRow.Visibility = [System.Windows.Visibility]::Visible
        [void]$TargetCombo.Focus()
        return $false
    }
    $displayId = 0
    if (-not [int]::TryParse($DisplayBox.Text.Trim(), [ref]$displayId) -or $displayId -lt 1) {
        Set-UiStatus "Config error" "#F06464" "Invalid Display ID" "Display ID must be a positive integer."
        $SettingsDrawer.Visibility = [System.Windows.Visibility]::Visible
        return $false
    }
    if ($null -eq $pythonExe -or $null -eq $clientExe) {
        Set-UiStatus "Not installed" "#F06464" "Missing binaries" "Check python brain and freefall-windows.exe paths."
        return $false
    }

    $useCloudTts = Test-CloudTtsReady $ttsSpec
    $brainSig = "$provider|$decider|$stt|$ttsSpec"
    $clientSig = "$brainSig|$mode|$target|$displayId|$liveProv|$useCloudTts"

    if ($null -ne $script:brainProcess -and -not $script:brainProcess.HasExited -and $script:brainSignature -ne $brainSig) {
        if ($script:bgJobs.Count -or $script:bgLive) {
            Add-FeedLine "Stop background tasks before changing providers."
            return $false
        }
        Stop-ManagedProcesses
    }

    if ($null -eq $script:brainProcess -or $script:brainProcess.HasExited) {
        Stop-ClientProcess
        $script:brainPort = Find-LoopbackPort 8765
        $brainArgs = @(
            "-m", "freefall.cli", "serve", "--host", "127.0.0.1", "--port", "$($script:brainPort)",
            "--provider", $provider, "--decider", $decider, "--stt", $stt, "--tts", $ttsSpec
        )
        Set-UiStatus "Starting..." "#F2B44D" "Starting brain" "Launching local Freefall server on port $($script:brainPort)..."
        $script:brainProcess = Start-LoggedProcess $pythonExe $brainArgs "brain" $false $false
        $script:brainSignature = $brainSig
        $ready = $false
        for ($attempt = 0; $attempt -lt 60; $attempt++) {
            if ($script:brainProcess.HasExited) {
                Stop-ManagedProcesses
                Set-UiStatus "Brain error" "#F06464" "Brain exited" "Brain failed to start. Check Provider and API keys in Settings."
                return $false
            }
            $tcp = [System.Net.Sockets.TcpClient]::new()
            try {
                if ($tcp.ConnectAsync("127.0.0.1", $script:brainPort).Wait(100) -and $tcp.Connected) {
                    $ready = $true
                    break
                }
            }
            catch {
                Start-Sleep -Milliseconds 100
            }
            finally {
                $tcp.Dispose()
            }
        }
        if (-not $ready) {
            Stop-ManagedProcesses
            Set-UiStatus "Timeout" "#F06464" "Brain timeout" "Brain did not listen on 127.0.0.1:$($script:brainPort)."
            return $false
        }
    }

    if ($BrainOnly) { return $true }
    if ($null -ne $script:clientProcess -and -not $script:clientProcess.HasExited -and $script:sessionSignature -ne $clientSig) {
        Stop-ClientProcess
    }

    if ($null -eq $script:clientProcess -or $script:clientProcess.HasExited) {
        $clientArgs = @(
            "--brain", "ws://127.0.0.1:$($script:brainPort)/v1/session",
            "--mode", $mode,
            "--display", "$displayId",
            "--no-companion",
            "--interactive"
        )
        if ($mode -eq "drive") {
            $clientArgs += @("--confirm", "interactive")
        }
        if ($useCloudTts) {
            $clientArgs += @("--no-local-tts")
        }
        if (-not [string]::IsNullOrWhiteSpace($liveProv)) {
            $clientArgs += @("--live-provider", $liveProv)
        }
        if ($mode -eq "background" -and -not [string]::IsNullOrWhiteSpace($target)) {
            $clientArgs += @("--private", $target)
        }
        $script:clientProcess = Start-LoggedProcess $clientExe $clientArgs "client" $true $true
        $script:clientStdin = [System.IO.StreamWriter]::new(
            $script:clientProcess.StandardInput.BaseStream,
            [System.Text.UTF8Encoding]::new($false)
        )
        $script:clientStdin.AutoFlush = $true
        $script:sessionSignature = $clientSig
        $StopButton.IsEnabled = $true
        Set-UiStatus "Connecting" "#F2B44D" "Session starting" "Connecting companion in $mode mode..."
        return $true
    }
    return $true
}

function Submit-Task([hashtable]$CommandPayload, [string]$DisplayText) {
    if ($ModeBackground.IsChecked) {
        $chosen = $script:bgTargets[$TargetCombo.Text.Trim()]
        if ($script:poolWorker -and $TargetCombo.Text -notin @($script:poolLabel,$script:directLabel,$script:unifiedLabel,$script:vmLabel)) {
            Add-FeedLine "Press Stop to leave isolated mode."
            if (-not $script:router) { $LiveToggle.IsChecked = $false }
            return
        }
        if ($TargetCombo.Text -in @($script:autoLabel,$script:poolLabel,$script:directLabel,$script:unifiedLabel,$script:vmLabel)) { Start-Auto $CommandPayload; return }
        if (-not $script:bgLive -or $script:bgLive -ne $chosen) {
            Submit-BackgroundJob $CommandPayload $DisplayText
            return
        }
    }
    if (-not (Ensure-InteractiveSession)) {
        if ($null -ne $BodyScroll) { Set-CompactMode $false }
        return
    }
    if ($CommandPayload.type -eq "text" -and $script:lastSent36 -eq $DisplayText -and
        ([DateTime]::UtcNow - $script:lastSentAt36).TotalMilliseconds -lt 900) { return }
    if (-not (Send-ClientCommand $CommandPayload)) {
        Stop-ClientProcess
        $StopButton.IsEnabled = $false
        Set-UiStatus "Disconnected" "#F06464" "Task not sent" "Client unavailable. Try again."
        return
    }
    if ($CommandPayload.type -eq "text") {
        $script:lastSent36 = $DisplayText
        $script:lastSentAt36 = [DateTime]::UtcNow
        $PromptInput.Text = ""
    }
    if ($CommandPayload.type -eq "voice_file") { $VoicePathBox.Text = "" }
    if ($ModeDrive.IsChecked -and $LiveBar.Visibility -ne "Visible") {
        Set-CompactMode $true
        $QuickHint.Text = Ui "Working..."
    }
    $StopButton.IsEnabled = $true
    Add-FeedLine ("$(Ui You) · $DisplayText")
}

function Start-LiveSession {
    if ($ModeBackground.IsChecked) {
        if ($script:poolWorker -and $TargetCombo.Text -notin @($script:poolLabel,$script:directLabel,$script:unifiedLabel,$script:vmLabel)) {
            Add-FeedLine "Press Stop to leave isolated mode."
            if (-not $script:router) { $LiveToggle.IsChecked = $false }
            return
        }
        if ($TargetCombo.Text -in @($script:autoLabel,$script:poolLabel,$script:directLabel,$script:unifiedLabel,$script:vmLabel)) { Start-Auto @{type="live"}; return }
        $chosen = $script:bgTargets[$TargetCombo.Text.Trim()]
        if (-not $chosen -or $script:bgJobs[$chosen] -or $script:bgJobs.Count -ge 3 -or
                @($script:bgJobs.Values | Where-Object Recording).Count) {
            Add-FeedLine "Live needs a free application and microphone. Select a target first."
            $LiveToggle.IsChecked = $false
            return
        }
    }
    $script:activeJobs.Clear(); Clear-Rows52 "d"
    $JobList.Visibility = "Collapsed"
    if (-not (Ensure-InteractiveSession)) {
        $LiveToggle.IsChecked = $false
        return
    }
    if (-not (Send-ClientCommand @{ type = "live_headset"; enabled = [bool]$HeadsetMode.IsChecked }) -or
        -not (Send-ClientCommand @{ type = "live_output_mute"; muted = [bool]$script:quietLive }) -or
        -not (Send-ClientCommand @{ type = "live_start"; provider = $LiveProviderBox.Text.Trim() })) {
        Stop-ClientProcess
        $LiveToggle.IsChecked = $false
        $StopButton.IsEnabled = $false
        Set-UiStatus "Disconnected" "#F06464" "Live not started" "Client unavailable. Try again."
        return
    }
    $script:isLiveActive = $true
    if ($ModeBackground.IsChecked) {
        $script:bgLive = $chosen
        $script:bgLiveLabel = $TargetCombo.Text.Trim()
        Update-BackgroundList
    }
    $StopButton.IsEnabled = $true
    Set-UiStatus "Starting" "#F2B44D" "Starting Live" "Waiting for the microphone and Live provider."
}

$HeaderDragArea.Add_MouseLeftButtonDown({
    param($sender, $e)
    if ($e.ButtonState -eq [System.Windows.Input.MouseButtonState]::Pressed) {
        $window.DragMove()
    }
})

$PromptInput.Add_TextChanged({
    $QuickSend.Visibility = if ($PromptInput.Text.Trim()) { "Visible" } else { "Collapsed" }
    $QuickHint.Visibility = if ($PromptInput.Text) { "Collapsed" } else { "Visible" }
    $PromptPlaceholder.Visibility = if ([string]::IsNullOrEmpty($PromptInput.Text)) {
        [System.Windows.Visibility]::Visible
    } else {
        [System.Windows.Visibility]::Collapsed
    }
})

$PromptInput.Add_KeyDown({
    param($sender, $e)
    if ($e.Key -eq [System.Windows.Input.Key]::Enter) {
        $e.Handled = $true
        $SendButton.RaiseEvent([System.Windows.RoutedEventArgs]::new([System.Windows.Controls.Primitives.ButtonBase]::ClickEvent))
    }
})

$SettingsDrawer.Add_IsVisibleChanged({
    $opening36 = $SettingsDrawer.Visibility -eq "Visible"
    $window.FindName("Session36").Visibility = if ($opening36) { "Collapsed" } else { "Visible" }
    $SettingsToggle.ToolTip = if ($opening36) { if ($script:ru) { "Назад" } else { "Back" } } else { Ui "Settings & logs" }
    $window.FindName("SettingsGlyph36").Text = if ($opening36) { [char]0xE72B } else { [char]0xE713 }
    $BodyScroll.ScrollToTop()
})
$SettingsToggle.Add_Click({
    if ($SettingsDrawer.Visibility -eq [System.Windows.Visibility]::Visible) {
        $SettingsDrawer.Visibility = [System.Windows.Visibility]::Collapsed
    }
    else {
        Update-ApiKeyBadges
        $SettingsDrawer.Visibility = [System.Windows.Visibility]::Visible
        $BodyScroll.ScrollToTop()
    }
})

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
$QuickText.Add_KeyDown({
    param($sender, $e)
    if ($e.Key -eq "Enter" -and $QuickText.Text.Trim()) {
        $e.Handled = $true
        $QuickSend.RaiseEvent([System.Windows.RoutedEventArgs]::new([System.Windows.Controls.Primitives.ButtonBase]::ClickEvent))
    }
})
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

$timer = [System.Windows.Threading.DispatcherTimer]::new()
# Optional local timing trace for a single Live test. No speech, titles or frames.
$script:traceUntil = [DateTime]::UtcNow.AddMinutes(10)
$script:traceQueue = $env:FREEFALL_TRACE_QUEUE -eq "1"
$script:traceConnected = $false
$timer.Interval = [TimeSpan]::FromMilliseconds(33)
$script:lastFront36 = [IntPtr]::Zero
$timer.Add_Tick({
    $front36 = [FreefallNative.Win32]::GetForegroundWindow()
    if ($front36 -ne $script:lastFront36) {
        $script:lastFront36 = $front36
        if ($ModeDrive.IsChecked -and !$script:fold27 -and $front36 -ne [IntPtr]::Zero) {
            [uint32]$owner36 = 0
            [void][FreefallNative.Win32]::GetWindowThreadProcessId($front36, [ref]$owner36)
            if ((Get-Process -Id $owner36 -ErrorAction SilentlyContinue).ProcessName -eq "mspaint") {
                Set-CompactMode $true
            }
        }
    }
    $isActive355=($null -ne $script:poolWorker -or $null -ne $script:router -or $script:isLiveActive -or $script:bgJobs.Count -gt 0)
    $Speed355.IsEnabled= -not $isActive355
    $ms355=if (!$isActive355) { 33 } elseif ($env:FREEFALL_SPEED -eq "turbo") { 16 } elseif ($env:FREEFALL_SPEED -eq "economy") { 50 } else { 33 }
    if ($timer.Interval.TotalMilliseconds -ne $ms355) { $timer.Interval=[TimeSpan]::FromMilliseconds($ms355) }
    Poll-Auto
    Poll-Isolated
    Update-Orbit27
    Update-Pulse52
    Update-Bloom34
    Poll-Models35
    Poll-BackgroundJobs
    if ($LiveCaption.Visibility -eq "Visible" -and ([DateTime]::UtcNow -gt $script:captionUntil)) {
        $LiveCaption.Visibility = "Collapsed"
    }
    if ([FreefallNative.HotkeyBridge]::Consume() -and $script:hotkeyRegistered) {
        Toggle-Popover
    }

    $rawLine = $null
    while ($script:outputQueue.TryDequeue([ref]$rawLine)) {
        Add-BoundedLine $RawLogBox $rawLine 32768
        $RawLogBox.ScrollToEnd()
    }

    $jsonLine = $null
    while ($script:eventQueue.TryDequeue([ref]$jsonLine)) {
        try {
            $ev = $jsonLine | ConvertFrom-Json
            if ($script:traceQueue -and [DateTime]::UtcNow -lt $script:traceUntil) {
                $entry = switch ($ev.type) {
                    "live_state" { "live $($ev.on)" }
                    "task" { "task $($ev.task_id) $($ev.state)" }
                    "result" { "result $($ev.cmd_id) $($ev.ok)" }
                    "error" { "error $($ev.code)" }
                    "transcript" { if ($ev.final) { "utterance $($ev.role)" } }
                    "label" { if ($ev.label -match '^Paint [0-9]+/[0-9]+$') { $ev.label } }
                }
                if ($entry) {
                    try {
                        [IO.File]::AppendAllText((Join-Path $Root "queue-test.log"), ([DateTime]::Now.ToString("HH:mm:ss.fff") + " $entry" + [Environment]::NewLine))
                    } catch { $script:traceQueue = $false }
                }
                if ($ev.type -eq "live_state") {
                    if ($ev.on) { $script:traceConnected = $true }
                    elseif ($script:traceConnected) { $script:traceQueue = $false }
                }
            }
            switch ($ev.type) {
                "ready" {
                    Set-UiStatus "Connected" "#3FD08B" "Session ready" "Warm session in $($ev.mode) mode."
                }
                "state" {
                    if ($ev.state -eq "listening") {
                        Set-UiStatus "Listening" "#357CF4" "Listening..." "Speak now..."
                    }
                    elseif ($ev.state -eq "thinking") {
                        $script:isTaskActive = $true
                        Set-UiStatus "Thinking" "#357CF4" "Working..." "Inspecting screen & planning next step..."
                    }
                }
                "label" {
                    if (-not [string]::IsNullOrWhiteSpace($ev.label)) {
                        $NowDetailText.Text = Ui $ev.label
                        if ($ev.label -like "Paint *") { $QuickHint.Text = $ev.label }
                    }
                }
                "say" {
                    if (-not [string]::IsNullOrWhiteSpace($ev.text)) {
                        $NowDetailText.Text = $ev.text
                        Add-FeedLine ("Freefall: $($ev.text)")
                    }
                }
                "transcript" {
                    if (-not [string]::IsNullOrWhiteSpace($ev.text)) {
                        $who = if ($ev.role -eq "user") { "You" } else { "Freefall" }
                        $NowDetailText.Text = $ev.text
                        if ($ev.role -eq "agent" -and $script:quietLive -and $LiveBar.IsVisible) {
                            $LiveCaption.Text = $ev.text
                            $LiveCaption.ToolTip = $ev.text
                            $LiveCaption.Visibility = "Visible"
                            $script:captionUntil = [DateTime]::UtcNow.AddSeconds(8)
                        } else {
                            $LiveCaption.Visibility = "Collapsed"
                            $QuickHint.Text = $ev.text
                            $QuickHint.ToolTip = $ev.text
                        }
                        if ($ev.final -eq $true) {
                            if ($ev.role -eq "agent" -and $script:fold27 -and -not $script:activeJobs.Count) { Show-Reply27 $ev.text }
                            Add-FeedLine ("${who}: $($ev.text)")
                        }
                    }
                }
                "task" {
                    if ($ev.state -eq "done" -and $ev.notes) {
                        foreach ($result36 in $ev.notes) {
                            if ($result36 -match 'Results/([a-z]+-[a-f0-9]+[.](?:pptx|docx|xlsx|pdf|txt))' -and $script:lastFile36 -ne $Matches[1]) {
                                $script:lastFile36 = $Matches[1]
                                $path36 = Join-Path $Root ("Results\" + $script:lastFile36)
                                if (Test-Path -LiteralPath $path36) {
                                    Add-FeedLine $path36
                                    $QuickHint.Text = $script:lastFile36
                                    $QuickHint.ToolTip = $path36
                                }
                            }
                        }
                    }
                    $windowJob = $ev.title -match '^Окно [0-9]+ · прокрутка$'
                    if (($script:isLiveActive -or $windowJob) -and $null -ne $ev.task_id) {
                        $key = [string]$ev.task_id
                        if ($ev.state -in @("active","running") -or ($ev.state -eq "queued" -and $ev.queue_position)) {
                            $script:activeJobs[$key] = $ev
                            $desc52=if ($ev.queue_paused) { "Live · $(Ui paused)" } elseif ($ev.state -eq "queued") { "Live · #$($ev.queue_position)" } else { "Live" }
                            if ($windowJob) { $desc52 = $ev.title }
                            Set-Row52 "d$key" "#$key   $desc52" $ev.state $ev.title
                            if ($ev.state -ne "queued") { $script:currentDrive36 = $key }
                        } else {
                            $script:activeJobs.Remove($key)
                            Set-Row52 "d$key" "" "done" ""
                        }
                        $rows = foreach ($job in ($script:activeJobs.Values | Sort-Object { [int]$_.queue_position }, task_id)) {
                            $prefix = if ($job.queue_paused) { if ($script:ru) { "Пауза" } else { "Paused" } } elseif ($job.state -eq "queued") { if ($script:ru) { "Далее $($job.queue_position)" } else { "Next $($job.queue_position)" } } else { if ($script:ru) { "Сейчас" } else { "Now" } }
                            "$prefix  #$($job.task_id)  $($job.title -replace '[\r\n]+',' ')"
                        }
                        $JobList.Text = $rows -join [Environment]::NewLine
                        $JobList.ToolTip = $JobList.Text + "`n/queue   /pause   /resume   /next 3   /cancel 3"
                        $JobList.Visibility = "Collapsed"
                        if ($script:activeJobs.Count) { $NowDetailText.Text = $JobList.Text }
                        if ($windowJob -and !$script:isLiveActive) {
                            $script:isTaskActive = ($script:activeJobs.Count -gt 0)
                            $StopButton.IsEnabled = $script:isTaskActive
                            if (!$script:isTaskActive) {
                                $QuickHint.Text = if ($script:ru) { "Проверка окон завершена" } else { "Window checks finished" }
                            }
                        }
                        continue
                    }
                    if ($ev.state -eq "done") {
                        $finalLabel = Ui "Done"
                        $finalTitle = Ui "Completed"
                        if ($ev.notes -and @($ev.notes)[-1] -match '^\[answer\] ([\s\S]+)$') {
                            $finalLabel = $finalTitle = if ($script:ru) { "Ответ" } else { "Answer" }
                            $NowDetailText.Text = $Matches[1]
                        } elseif ($ev.notes -and @($ev.notes)[-1] -match '^\[simulation\] ') {
                            $finalLabel = if ($script:ru) { "Симуляция" } else { "Simulated" }
                            $finalTitle = if ($script:ru) { "Симуляция без ввода" } else { "Simulated without input" }
                        }
                        $QuickHint.Text = $finalLabel
                        $script:isTaskActive = $false
                        $doneDetail = if ($NowDetailText.Text -in @("Thinking", "Listening", "Working", "Inspecting screen & planning next step...", (Ui "Thinking"), (Ui "Listening"), (Ui "Working"), (Ui "Inspecting screen & planning next step..."))) {
                            $(if ($ev.title) { $ev.title } else { Ui "Task complete." })
                        } else { $null }
                        Set-UiStatus $finalLabel "#3FD08B" $finalTitle $doneDetail
                    }
                    elseif ($ev.state -eq "stopped") {
                        $script:isTaskActive = $false
                        Set-UiStatus "Stopped" "#F2B44D" "Stopped" "Ready for next instruction."
                    }
                    elseif (-not [string]::IsNullOrWhiteSpace($ev.title)) {
                        $NowHeaderText.Text = $ev.title
                    }
                }
                "result" {
                    if (-not $ev.ok -and -not [string]::IsNullOrWhiteSpace($ev.error)) {
                        Add-FeedLine ("Action blocked: $($ev.error)")
                    }
                }
                "ink" {
                    Add-FeedLine ("Ink: $($ev.shape)")
                }
                "mic_level" {
                    if ($script:isLiveActive -and -not $script:micMuted) {
                        $script:peak52=[double]$ev.level
                        $script:lastPeak52=[DateTime]::UtcNow
                        $MicLevel.Value = [double]$ev.level
                        $level = [double]$ev.level / 100.0
                        $Wave.RenderTransform.ScaleY = 0.35 + $level
                    }
                }
                "mic_state" {
                    Update-MicState ([bool]$ev.muted)
                    if ($ev.muted) {
                        Set-UiStatus "Muted" "#F2B44D" "Microphone off" "Live screen sharing continues. Type to continue."
                    } else {
                        Set-UiStatus "Live" "#3FD08B" "Live session" "Voice and screen active."
                    }
                }
                "live_state" {
                    if ($ev.on) {
                        if (-not $LiveToggle.IsChecked) { continue }
                        Set-UiStatus "Live" "#3FD08B" "Live session" "Voice & screen stream active."
                        Set-CompactMode $true
                        Update-MicState $false
                    }
                    else {
                        $script:isLiveActive = $false
                        if ($LiveToggle.IsChecked) { $LiveToggle.IsChecked = $false }
                        if (-not [string]::IsNullOrWhiteSpace($ev.error)) {
                            Set-CompactMode $false
                            Set-UiStatus "Live error" "#F06464" "Live stopped" $ev.error
                            Add-FeedLine ("Live error: $($ev.error)")
                        }
                    }
                }
                "stopped" {
                    Stop-BackgroundJobs
                    $script:activeJobs.Clear(); Clear-Rows52 "d"
                    $JobList.Visibility = "Collapsed"
                    $script:isTaskActive = $false
                    $script:isLiveActive = $false
                    if ($LiveToggle.IsChecked) { $LiveToggle.IsChecked = $false }
                    Set-UiStatus "Paused" "#F2B44D" "Paused" "Stopped by user."
                }
                "error" {
                    Set-CompactMode $false
                    if ($ev.code -in @("mic_stream", "live_start", "live_audio")) {
                        $script:isLiveActive = $false
                        $LiveToggle.IsChecked = $false
                    }
                    $errMsg = [string]$ev.message
                    if ($script:ru) {
                        if ($errMsg -match '^Task ended without verification(?:\s*\((.*)\))?$') {
                            $errMsg = if ($Matches[1]) { "$(Ui 'Task ended without verification') ($($Matches[1]))" } else { Ui 'Task ended without verification' }
                        } elseif ($errMsg -match '^Task failed(?:\s*\((.*)\))?$') {
                            $errMsg = if ($Matches[1]) { "$(Ui 'Task failed') ($($Matches[1]))" } else { Ui 'Task failed' }
                        } else {
                            $errMsg = Ui $errMsg
                        }
                    }
                    Add-BoundedLine $RawLogBox "[error] $($ev.code): $($ev.message)" 32768
                    $RawLogBox.ScrollToEnd()
                    Set-UiStatus "Error" "#F06464" "Error" $errMsg
                    Add-FeedLine ("$(Ui 'Error'): $errMsg")
                }
            }
        }
        catch {
            Add-BoundedLine $RawLogBox "[event] $jsonLine" 32768
        }
    }

    if ($null -ne $script:brainProcess -and $script:brainProcess.HasExited -and $null -ne $script:clientProcess) {
        Stop-ManagedProcesses
        $LiveToggle.IsChecked = $false
        $StopButton.IsEnabled = $false
        Set-UiStatus "Disconnected" "#F06464" "Brain stopped" "The local Python brain exited."
    }
    elseif ($null -ne $script:clientProcess -and $script:clientProcess.HasExited) {
        $code = $script:clientProcess.ExitCode
        Stop-ClientProcess
        $LiveToggle.IsChecked = $false
        $StopButton.IsEnabled = $false
        if ($code -ne 0) {
            Set-UiStatus "Exited" "#F06464" "Session closed" "Client exited with code $code. See Settings -> Session log."
        }
        else {
            Set-UiStatus "Ready" "#A4A9B5" "Idle" "Session closed cleanly."
        }
    }
})
$timer.Start()

$window.Add_Closed({
    $script:preserveQueue = $true
    $timer.Stop()
    if ($script:autoVoice) { Silence-AutoVoice; $script:autoVoice.Dispose(); $script:autoVoice = $null }
    if ($script:hotkeyRegistered -and $script:windowHandle -ne [IntPtr]::Zero) {
        [void][FreefallNative.Win32]::UnregisterHotKey($script:windowHandle, $script:hotkeyId)
    }
    $trayIcon.Visible = $false
    $trayIcon.Dispose()
    Stop-ManagedProcesses
})

if ($env:FREEFALL_UNIFIED_START -eq "1") {
    $panelFrame27 = [System.Windows.Threading.DispatcherFrame]::new()
    $window.Add_Closed({ $panelFrame27.Continue = $false })
    $window.Show()
    [System.Windows.Threading.Dispatcher]::PushFrame($panelFrame27)
} else {
    [void]$window.ShowDialog()
}

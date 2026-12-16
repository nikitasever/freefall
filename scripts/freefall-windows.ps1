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
    if ($null -eq $pythonExe -or $null -eq $clientExe) {
        Write-Output "result    : NOT READY"
        exit 1
    }
    Write-Output "result    : ready"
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

function Get-VisibleWindowTargets {
    if ($null -eq $clientExe) { return @() }
    try {
        $lines = & $clientExe windows 2>$null
        $names = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)
        foreach ($line in $lines) {
            if ($line -match '^\s*\d+\s+\d+\s+(\S+\.exe)\s+(yes|no)\s+') {
                if ($matches[1] -ne "freefall-windows.exe") {
                    [void]$names.Add($matches[1])
                }
            }
            elseif ($line -match '^\s*\d+\s+(\S+\.exe)\s*(.*)$') {
                [void]$names.Add($matches[1])
            }
        }
        return ($names | Sort-Object)
    }
    catch {
        return @()
    }
}

$xaml = @'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        x:Name="FreefallWindow"
        Title="Freefall"
        Width="432"
        SizeToContent="Height"
        MaxHeight="820"
        WindowStyle="None"
        AllowsTransparency="True"
        Background="Transparent"
        Topmost="True"
        ShowInTaskbar="True"
        ResizeMode="NoResize">
    <Window.Resources>
        <SolidColorBrush x:Key="SurfaceBrush" Color="#1D1F26"/>
        <SolidColorBrush x:Key="SunkenBrush" Color="#14161B"/>
        <SolidColorBrush x:Key="ElevatedBrush" Color="#262933"/>
        <SolidColorBrush x:Key="HairlineBrush" Color="#303542"/>
        <SolidColorBrush x:Key="AccentBrush" Color="#FF6233"/>
        <SolidColorBrush x:Key="AccentSoftBrush" Color="#2EFF6233"/>
        <SolidColorBrush x:Key="TextPrimaryBrush" Color="#F3F4F7"/>
        <SolidColorBrush x:Key="TextSecondaryBrush" Color="#A4A9B5"/>
        <SolidColorBrush x:Key="TextMutedBrush" Color="#6D7380"/>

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
                        <Border x:Name="PillBd" Background="Transparent" CornerRadius="8" Padding="{TemplateBinding Padding}">
                            <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Setter TargetName="PillBd" Property="Background" Value="#252934"/>
                                <Setter Property="Foreground" Value="#F3F4F7"/>
                            </Trigger>
                            <Trigger Property="IsChecked" Value="True">
                                <Setter TargetName="PillBd" Property="Background" Value="#FF6233"/>
                                <Setter Property="Foreground" Value="#FFFFFF"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <Style x:Key="CoralActionBtn" TargetType="Button">
            <Setter Property="Background" Value="#FF6233"/>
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
                                <Setter Property="Foreground" Value="#6D7380"/>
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
            <Setter Property="CaretBrush" Value="#FF6233"/>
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
                                <Setter TargetName="BoxBd" Property="Background" Value="#FF6233"/>
                                <Setter TargetName="BoxBd" Property="BorderBrush" Value="#FF6233"/>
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
                                <Setter Property="Background" Value="#FF6233"/>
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
                                    <TextBox x:Name="PART_EditableTextBox" Background="Transparent" Foreground="#F3F4F7" CaretBrush="#FF6233"
                                             BorderThickness="0" Padding="8,4" FontSize="12" VerticalContentAlignment="Center"
                                             Text="{Binding Text, RelativeSource={RelativeSource TemplatedParent}, Mode=TwoWay, UpdateSourceTrigger=PropertyChanged}"/>
                                    <ToggleButton Grid.Column="1" Background="Transparent" BorderThickness="0" ClickMode="Press" Focusable="False"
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
                                <Border MinWidth="{TemplateBinding ActualWidth}" MaxHeight="200" Margin="0,3,0,0" Background="#191C24" BorderBrush="#333846" BorderThickness="1" CornerRadius="8">
                                    <ScrollViewer Margin="2">
                                        <ItemsPresenter/>
                                    </ScrollViewer>
                                </Border>
                            </Popup>
                        </Grid>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>
    </Window.Resources>

    <Border Margin="8" Background="#1D1F26" BorderBrush="#333846" BorderThickness="1" CornerRadius="14">
        <Border.Effect>
            <DropShadowEffect Color="#000000" BlurRadius="16" ShadowDepth="3" Opacity="0.55"/>
        </Border.Effect>
        <Grid Margin="14,12,14,14">
            <Grid.RowDefinitions>
                <RowDefinition Height="Auto"/>
                <RowDefinition Height="*"/>
            </Grid.RowDefinitions>
            <!-- Header (draggable, always pinned) -->
            <Grid x:Name="HeaderDragArea" Grid.Row="0" Background="Transparent" Cursor="SizeAll" Margin="0,0,0,10">
                <Grid.ColumnDefinitions>
                    <ColumnDefinition Width="Auto"/>
                    <ColumnDefinition Width="*"/>
                    <ColumnDefinition Width="Auto"/>
                </Grid.ColumnDefinitions>
                <StackPanel Orientation="Horizontal" VerticalAlignment="Center">
                    <Ellipse x:Name="StatusDot" Width="10" Height="10" Fill="#FF6233" Margin="0,0,8,0"/>
                    <TextBlock Text="Freefall" FontSize="15" FontWeight="Bold" VerticalAlignment="Center"/>
                    <Border x:Name="StatusPill" Background="#262933" CornerRadius="6" Padding="7,2" Margin="9,0,0,0" VerticalAlignment="Center">
                        <TextBlock x:Name="StatusPillText" Text="Ready" FontSize="11.5" FontWeight="SemiBold" Foreground="#A4A9B5"/>
                    </Border>
                </StackPanel>
                <StackPanel Grid.Column="2" Orientation="Horizontal">
                    <Button x:Name="SettingsToggle" Style="{StaticResource IconBtnStyle}" ToolTip="Settings &amp; logs" AutomationProperties.Name="SettingsToggle">
                        <TextBlock Text="&#x2699;" FontSize="14"/>
                    </Button>
                    <Button x:Name="HideTrayBtn" Style="{StaticResource IconBtnStyle}" ToolTip="Hide to tray (Ctrl+Shift+Space)" AutomationProperties.Name="HideTrayBtn" Margin="2,0,0,0">
                        <TextBlock Text="&#x2014;" FontSize="12"/>
                    </Button>
                    <Button x:Name="QuitBtn" Style="{StaticResource IconBtnStyle}" ToolTip="Quit Freefall" AutomationProperties.Name="QuitBtn" Margin="2,0,0,0">
                        <TextBlock Text="&#x2715;" FontSize="12"/>
                    </Button>
                </StackPanel>
            </Grid>

            <ScrollViewer x:Name="BodyScroll" Grid.Row="1" VerticalScrollBarVisibility="Auto" HorizontalScrollBarVisibility="Disabled">
            <StackPanel>

            <!-- Disclosure banner -->
            <Border x:Name="DisclosureCard" Background="#16181E" BorderBrush="#333846" BorderThickness="1" CornerRadius="10" Padding="10,8" Margin="0,0,0,10">
                <StackPanel>
                    <TextBlock x:Name="DisclosureSummary" TextWrapping="Wrap" FontSize="11.5" Foreground="#A4A9B5" LineHeight="16"
                               Text="Screen frames and prompts go to the selected model. Dry run injects nothing; Guide draws overlays only; Drive asks before pointer/key input."/>
                    <CheckBox x:Name="ConsentCheck" Margin="0,6,0,0" Style="{StaticResource DarkCheckBoxStyle}" FontSize="12" AutomationProperties.Name="ConsentCheck">
                        <TextBlock Text="I understand and allow screen/voice capture" TextWrapping="Wrap" Foreground="#F3F4F7" FontSize="12"/>
                    </CheckBox>
                </StackPanel>
            </Border>

            <!-- Ask Bar -->
            <Border Background="#14161B" BorderBrush="#343947" BorderThickness="1" CornerRadius="12" Padding="6">
                <Grid>
                    <Grid.ColumnDefinitions>
                        <ColumnDefinition Width="Auto"/>
                        <ColumnDefinition Width="*"/>
                        <ColumnDefinition Width="Auto"/>
                        <ColumnDefinition Width="Auto"/>
                    </Grid.ColumnDefinitions>
                    <Button x:Name="MicButton" Width="34" Height="34" ToolTip="Speak command (microphone)" AutomationProperties.Name="MicButton" Style="{StaticResource SubtleBtn}">
                        <TextBlock x:Name="MicBtnGlyph" Text="Mic" FontSize="11" FontWeight="SemiBold"/>
                    </Button>
                    <Grid Grid.Column="1" Margin="6,0">
                        <TextBox x:Name="PromptInput" AutomationProperties.Name="PromptInput"
                                 Background="Transparent" Foreground="#F3F4F7" CaretBrush="#FF6233"
                                 BorderThickness="0" FontSize="13" VerticalContentAlignment="Center"
                                 AcceptsReturn="False" TextWrapping="NoWrap"/>
                        <TextBlock x:Name="PromptPlaceholder" Text="Ask Freefall to do something..."
                                   Foreground="#6D7380" FontSize="13" VerticalAlignment="Center"
                                   IsHitTestVisible="False" Margin="2,0,0,0"/>
                    </Grid>
                    <Button x:Name="StopButton" Grid.Column="2" Width="34" Height="34" Margin="0,0,6,0"
                            ToolTip="Stop now (Esc twice)" AutomationProperties.Name="StopButton"
                            Style="{StaticResource SubtleBtn}" IsEnabled="False">
                        <TextBlock Text="Stop" FontSize="11" FontWeight="SemiBold" Foreground="#F06464"/>
                    </Button>
                    <Button x:Name="SendButton" Grid.Column="3" Height="34" Padding="13,0"
                            AutomationProperties.Name="SendButton" Style="{StaticResource CoralActionBtn}">
                        <TextBlock Text="Send" FontSize="12.5" FontWeight="SemiBold" Foreground="#FFFFFF"/>
                    </Button>
                </Grid>
            </Border>

            <Grid Margin="2,5,2,10">
                <Grid.ColumnDefinitions>
                    <ColumnDefinition Width="*"/>
                    <ColumnDefinition Width="Auto"/>
                </Grid.ColumnDefinitions>
                <TextBlock Text="Ctrl+Shift+Space toggle  &#183;  Esc&#215;2 stop" FontSize="11.5" Foreground="#6D7380" VerticalAlignment="Center"/>
                <StackPanel Grid.Column="1" Orientation="Horizontal" VerticalAlignment="Center">
                    <TextBlock Text="Live voice" FontSize="11.5" Foreground="#A4A9B5" VerticalAlignment="Center" Margin="0,0,7,0"/>
                    <CheckBox x:Name="LiveToggle" AutomationProperties.Name="LiveToggle" Style="{StaticResource LiveSwitchStyle}" VerticalAlignment="Center"/>
                </StackPanel>
            </Grid>

            <!-- 4-Mode Segmented Selector -->
            <Border Background="#14161B" BorderBrush="#2D313D" BorderThickness="1" CornerRadius="10" Padding="3" Margin="0,0,0,10">
                <Grid>
                    <Grid.ColumnDefinitions>
                        <ColumnDefinition Width="*"/>
                        <ColumnDefinition Width="*"/>
                        <ColumnDefinition Width="*"/>
                        <ColumnDefinition Width="*"/>
                    </Grid.ColumnDefinitions>
                    <RadioButton x:Name="ModeDryRun" GroupName="RunMode" Content="Dry run" Style="{StaticResource ModePillStyle}"/>
                    <RadioButton x:Name="ModeBackground" Grid.Column="1" GroupName="RunMode" Content="Background" Style="{StaticResource ModePillStyle}"/>
                    <RadioButton x:Name="ModeDrive" Grid.Column="2" GroupName="RunMode" Content="Drive" Style="{StaticResource ModePillStyle}" IsChecked="True"/>
                    <RadioButton x:Name="ModeGuide" Grid.Column="3" GroupName="RunMode" Content="Guide" Style="{StaticResource ModePillStyle}"/>
                </Grid>
            </Border>

            <!-- Target App row (shown or emphasized for Background / optional scope) -->
            <Grid x:Name="TargetRow" Margin="0,0,0,10" Visibility="Collapsed">
                <Grid.ColumnDefinitions>
                    <ColumnDefinition Width="Auto"/>
                    <ColumnDefinition Width="*"/>
                    <ColumnDefinition Width="Auto"/>
                </Grid.ColumnDefinitions>
                <TextBlock Text="Target window" FontSize="12" Foreground="#A4A9B5" VerticalAlignment="Center" Margin="2,0,8,0"/>
                <ComboBox x:Name="TargetCombo" Grid.Column="1" IsEditable="True" Height="30" Style="{StaticResource DarkComboBoxStyle}"/>
                <Button x:Name="RefreshWindowsBtn" Grid.Column="2" Content="Refresh" Padding="9,0" Height="30" Margin="6,0,0,0" Style="{StaticResource SubtleBtn}"/>
            </Grid>

            <!-- Live Companion Status + Agent Speech / Action Feed -->
            <Border Background="#14161B" BorderBrush="#2C303C" BorderThickness="1" CornerRadius="10" Padding="10,8">
                <StackPanel>
                    <Grid Margin="0,0,0,4">
                        <Grid.ColumnDefinitions>
                            <ColumnDefinition Width="*"/>
                            <ColumnDefinition Width="Auto"/>
                        </Grid.ColumnDefinitions>
                        <TextBlock x:Name="NowHeaderText" Text="Idle" FontSize="12" FontWeight="SemiBold" Foreground="#A4A9B5"/>
                        <TextBlock x:Name="ModeInfoText" Grid.Column="1" Text="openrouter / dry-run" FontSize="11.5" Foreground="#6D7380"/>
                    </Grid>
                    <TextBlock x:Name="NowDetailText" Text="Type a task, press Mic, or enable Live voice."
                               FontSize="12.5" Foreground="#F3F4F7" TextWrapping="Wrap"/>
                    <ScrollViewer x:Name="FeedScroll" MaxHeight="118" VerticalScrollBarVisibility="Auto" Margin="0,6,0,0" Visibility="Collapsed">
                        <TextBox x:Name="FeedBox" IsReadOnly="True" Background="Transparent" BorderThickness="0"
                                 Foreground="#A4A9B5" FontSize="11.5" TextWrapping="Wrap" VerticalScrollBarVisibility="Disabled"/>
                    </ScrollViewer>
                </StackPanel>
            </Border>

            <!-- Collapsible Settings & Raw Log Drawer -->
            <Border x:Name="SettingsDrawer" Visibility="Collapsed" Background="#16181E" BorderBrush="#303542" BorderThickness="1" CornerRadius="10" Padding="10" Margin="0,8,0,0">
                <StackPanel>
                    <TextBlock Text="Model &amp; Audio Settings" FontSize="12.5" FontWeight="SemiBold" Foreground="#F3F4F7" Margin="0,0,0,7"/>
                    <Grid Margin="0,0,0,5">
                        <Grid.ColumnDefinitions>
                            <ColumnDefinition Width="96"/>
                            <ColumnDefinition Width="*"/>
                        </Grid.ColumnDefinitions>
                        <TextBlock Text="Provider" FontSize="12" Foreground="#A4A9B5" VerticalAlignment="Center"/>
                        <ComboBox x:Name="ProviderBox" Grid.Column="1" IsEditable="True" Height="28" Style="{StaticResource DarkComboBoxStyle}"/>
                    </Grid>
                    <Grid Margin="0,0,0,5">
                        <Grid.ColumnDefinitions>
                            <ColumnDefinition Width="96"/>
                            <ColumnDefinition Width="*"/>
                        </Grid.ColumnDefinitions>
                        <TextBlock Text="Safety checker" FontSize="12" Foreground="#A4A9B5" VerticalAlignment="Center"/>
                        <ComboBox x:Name="DeciderBox" Grid.Column="1" IsEditable="True" Height="28" Style="{StaticResource DarkComboBoxStyle}"/>
                    </Grid>
                    <Grid Margin="0,0,0,5">
                        <Grid.ColumnDefinitions>
                            <ColumnDefinition Width="96"/>
                            <ColumnDefinition Width="*"/>
                        </Grid.ColumnDefinitions>
                        <TextBlock Text="Voice TTS" FontSize="12" Foreground="#A4A9B5" VerticalAlignment="Center"/>
                        <ComboBox x:Name="TtsBox" Grid.Column="1" IsEditable="True" Height="28" Style="{StaticResource DarkComboBoxStyle}"/>
                    </Grid>
                    <Grid Margin="0,0,0,5">
                        <Grid.ColumnDefinitions>
                            <ColumnDefinition Width="96"/>
                            <ColumnDefinition Width="*"/>
                        </Grid.ColumnDefinitions>
                        <TextBlock Text="STT / Live" FontSize="12" Foreground="#A4A9B5" VerticalAlignment="Center"/>
                        <Grid Grid.Column="1">
                            <Grid.ColumnDefinitions>
                                <ColumnDefinition Width="*"/>
                                <ColumnDefinition Width="6"/>
                                <ColumnDefinition Width="*"/>
                            </Grid.ColumnDefinitions>
                            <ComboBox x:Name="SttBox" IsEditable="True" Height="28" Style="{StaticResource DarkComboBoxStyle}"/>
                            <TextBox x:Name="LiveProviderBox" Grid.Column="2" Style="{StaticResource DarkTextBoxStyle}"/>
                        </Grid>
                    </Grid>
                    <Grid Margin="0,0,0,5">
                        <Grid.ColumnDefinitions>
                            <ColumnDefinition Width="96"/>
                            <ColumnDefinition Width="*"/>
                        </Grid.ColumnDefinitions>
                        <TextBlock Text="Display / Rec s" FontSize="12" Foreground="#A4A9B5" VerticalAlignment="Center"/>
                        <Grid Grid.Column="1">
                            <Grid.ColumnDefinitions>
                                <ColumnDefinition Width="*"/>
                                <ColumnDefinition Width="8"/>
                                <ColumnDefinition Width="*"/>
                            </Grid.ColumnDefinitions>
                            <TextBox x:Name="DisplayBox" Style="{StaticResource DarkTextBoxStyle}"/>
                            <TextBox x:Name="RecordSecondsBox" Grid.Column="2" Style="{StaticResource DarkTextBoxStyle}"/>
                        </Grid>
                    </Grid>
                    <Grid Margin="0,0,0,7">
                        <Grid.ColumnDefinitions>
                            <ColumnDefinition Width="96"/>
                            <ColumnDefinition Width="*"/>
                            <ColumnDefinition Width="Auto"/>
                        </Grid.ColumnDefinitions>
                        <TextBlock Text="Voice WAV" FontSize="12" Foreground="#A4A9B5" VerticalAlignment="Center"/>
                        <TextBox x:Name="VoicePathBox" Grid.Column="1" Style="{StaticResource DarkTextBoxStyle}"/>
                        <Button x:Name="BrowseVoiceBtn" Grid.Column="2" Content="Browse" Padding="9,0" Height="28" Margin="6,0,0,0" Style="{StaticResource SubtleBtn}"/>
                    </Grid>

                    <!-- Environment Key Status Badges (names only, never values) -->
                    <StackPanel Orientation="Horizontal" Margin="0,0,0,7">
                        <Border x:Name="BadgeOpenRouter" Background="#242731" CornerRadius="6" Padding="7,3" Margin="0,0,6,0">
                            <TextBlock x:Name="BadgeOpenRouterText" Text="OPENROUTER" FontSize="11" Foreground="#6D7380"/>
                        </Border>
                        <Border x:Name="BadgeOpenAI" Background="#242731" CornerRadius="6" Padding="7,3" Margin="0,0,6,0">
                            <TextBlock x:Name="BadgeOpenAIText" Text="OPENAI" FontSize="11" Foreground="#6D7380"/>
                        </Border>
                        <Border x:Name="BadgeGemini" Background="#242731" CornerRadius="6" Padding="7,3">
                            <TextBlock x:Name="BadgeGeminiText" Text="GEMINI" FontSize="11" Foreground="#6D7380"/>
                        </Border>
                    </StackPanel>

                    <TextBlock Text="Session log" FontSize="11.5" Foreground="#6D7380" Margin="0,0,0,4"/>
                    <TextBox x:Name="RawLogBox" Height="66" IsReadOnly="True" Background="#121419" Foreground="#A4A9B5"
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

$StatusDot = $window.FindName("StatusDot")
$StatusPillText = $window.FindName("StatusPillText")
$HeaderDragArea = $window.FindName("HeaderDragArea")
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

foreach ($item in @("openrouter:google/gemini-3.1-flash-lite", "gemini:gemini-3.5-flash-lite", "gemini:gemini-2.5-flash", "openai:gpt-5.4-mini", "fake:demo")) {
    [void]$ProviderBox.Items.Add($item)
}
$ProviderBox.Text = Get-DefaultProvider

foreach ($item in @("google:gemini-decision-2", "local", "openai:gpt-6-luna")) {
    [void]$DeciderBox.Items.Add($item)
}
$DeciderBox.Text = Get-DefaultDecider

foreach ($item in @("auto", "gemini:gemini-3.8-flash-lite-tts:Kore", "gemini:gemini-3.8-flash-lite-tts:Puck", "gemini:gemini-3.8-flash-lite-tts:Aoede", "gemini:gemini-3.8-flash-lite-tts:Charon", "openai:gpt-4o-mini-tts:coral", "openai:gpt-4o-mini-tts:marin", "local")) {
    [void]$TtsBox.Items.Add($item)
}
$TtsBox.Text = if ($env:FREEFALL_TTS) { $env:FREEFALL_TTS } else { "auto" }

foreach ($item in @("gemini:gemini-3.5-flash-lite", "gemini:gemini-2.5-flash", "openai:gpt-4o-mini-transcribe")) {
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
            $entry.Label.Text = "$($entry.Text): SET"
        }
        else {
            $entry.Border.Background = [System.Windows.Media.BrushConverter]::new().ConvertFromString("#242731")
            $entry.Label.Foreground = [System.Windows.Media.BrushConverter]::new().ConvertFromString("#6D7380")
            $entry.Label.Text = "$($entry.Text): NONE"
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
    $StatusPillText.Text = $Pill
    $StatusDot.Fill = [System.Windows.Media.BrushConverter]::new().ConvertFromString($ColorHex)
    if ($Header) { $NowHeaderText.Text = $Header }
    if ($Detail) { $NowDetailText.Text = $Detail }
}

function Add-FeedLine([string]$Line) {
    if ([string]::IsNullOrWhiteSpace($Line)) { return }
    $FeedScroll.Visibility = [System.Windows.Visibility]::Visible
    if ([string]::IsNullOrEmpty($FeedBox.Text)) {
        $FeedBox.Text = $Line
    }
    else {
        $FeedBox.AppendText([Environment]::NewLine + $Line)
    }
    $FeedScroll.ScrollToEnd()
}

function Refresh-ModeInfo {
    $mode = Get-SelectedMode
    $prov = $ProviderBox.Text.Trim()
    if ($prov -match '^([^:]+):') { $provShort = $matches[1] } else { $provShort = $prov }
    $ModeInfoText.Text = "$provShort / $mode"
    $DisclosureSummary.Text = "Frames and prompts go to $prov. Dry run injects nothing; Guide draws overlays only; Drive asks before pointer/key input."
    if ($mode -eq "background") {
        $TargetRow.Visibility = [System.Windows.Visibility]::Visible
    }
    else {
        $TargetRow.Visibility = [System.Windows.Visibility]::Collapsed
    }
}

function Populate-Windows {
    $current = $TargetCombo.Text
    $TargetCombo.Items.Clear()
    foreach ($name in (Get-VisibleWindowTargets)) {
        [void]$TargetCombo.Items.Add($name)
    }
    if (-not [string]::IsNullOrWhiteSpace($current)) {
        $TargetCombo.Text = $current
    }
    elseif ($TargetCombo.Items.Count -gt 0) {
        $TargetCombo.SelectedIndex = 0
    }
}
Populate-Windows
Refresh-ModeInfo

function Show-Popover {
    if ($window.Visibility -ne [System.Windows.Visibility]::Visible) {
        $window.Show()
    }
    if ($window.WindowState -eq [System.Windows.WindowState]::Minimized) {
        $window.WindowState = [System.Windows.WindowState]::Normal
    }
    $window.Activate() | Out-Null
    if ($script:windowHandle -ne [IntPtr]::Zero) {
        [void][FreefallNative.Win32]::SetForegroundWindow($script:windowHandle)
    }
    [void]$PromptInput.Focus()
}

function Toggle-Popover {
    if ($window.Visibility -eq [System.Windows.Visibility]::Visible -and $window.IsActive) {
        $window.Hide()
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
    $script:clientStdin.WriteLine($json)
    return $true
}

function Ensure-InteractiveSession {
    if (-not $ConsentCheck.IsChecked) {
        $DisclosureCard.BorderBrush = [System.Windows.Media.BrushConverter]::new().ConvertFromString("#FF6233")
        Set-UiStatus "Consent needed" "#F2B44D" "Action needed" "Please check the disclosure box above before starting."
        return $false
    }
    $DisclosureCard.BorderBrush = [System.Windows.Media.BrushConverter]::new().ConvertFromString("#333846")

    $provider = $ProviderBox.Text.Trim()
    $decider = $DeciderBox.Text.Trim()
    $ttsSpec = if ([string]::IsNullOrWhiteSpace($TtsBox.Text)) { "auto" } else { $TtsBox.Text.Trim() }
    $stt = $SttBox.Text.Trim()
    $liveProv = $LiveProviderBox.Text.Trim()
    $mode = Get-SelectedMode
    $target = $TargetCombo.Text.Trim()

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
                $tcp.Connect("127.0.0.1", $script:brainPort)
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
            Stop-ManagedProcesses
            Set-UiStatus "Timeout" "#F06464" "Brain timeout" "Brain did not listen on 127.0.0.1:$($script:brainPort)."
            return $false
        }
    }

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
    if (-not (Ensure-InteractiveSession)) {
        return
    }
    $StopButton.IsEnabled = $true
    Add-FeedLine ("You: $DisplayText")
    if ($null -ne $script:clientStdin) {
        [void](Send-ClientCommand $CommandPayload)
    }
}

$HeaderDragArea.Add_MouseLeftButtonDown({
    param($sender, $e)
    if ($e.ButtonState -eq [System.Windows.Input.MouseButtonState]::Pressed) {
        $window.DragMove()
    }
})

$PromptInput.Add_TextChanged({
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

$SettingsToggle.Add_Click({
    if ($SettingsDrawer.Visibility -eq [System.Windows.Visibility]::Visible) {
        $SettingsDrawer.Visibility = [System.Windows.Visibility]::Collapsed
    }
    else {
        Update-ApiKeyBadges
        $SettingsDrawer.Visibility = [System.Windows.Visibility]::Visible
    }
})

$HideTrayBtn.Add_Click({ $window.Hide() })
$QuitBtn.Add_Click({ $window.Close() })

$RefreshWindowsBtn.Add_Click({ Populate-Windows })
foreach ($rb in @($ModeDryRun, $ModeBackground, $ModeDrive, $ModeGuide)) {
    $rb.Add_Checked({
        Refresh-ModeInfo
        if ($script:isLiveActive) {
            $script:isLiveActive = $false
            [void](Send-ClientCommand @{ type = "live_stop" })
            Stop-ClientProcess
            if (Ensure-InteractiveSession) {
                $script:isLiveActive = $true
                [void](Send-ClientCommand @{ type = "live_start"; provider = $LiveProviderBox.Text.Trim() })
                Set-UiStatus "Live" "#3FD08B" "Live session" "Restarted in $(Get-SelectedMode) mode."
            }
            else {
                $LiveToggle.IsChecked = $false
            }
        }
        elseif ($null -ne $script:clientProcess) {
            Stop-ClientProcess
            $StopButton.IsEnabled = $false
            Set-UiStatus "Ready" "#FF6233" "Mode: $(Get-SelectedMode)" "Send a command to start in $(Get-SelectedMode) mode."
        }
    })
}
$ProviderBox.Add_LostFocus({ Refresh-ModeInfo })

$BrowseVoiceBtn.Add_Click({
    $dialog = [System.Windows.Forms.OpenFileDialog]::new()
    $dialog.Filter = "WAV audio (*.wav)|*.wav|All files (*.*)|*.*"
    if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {
        $VoicePathBox.Text = $dialog.FileName
    }
    $dialog.Dispose()
})

$SendButton.Add_Click({
    $text = $PromptInput.Text.Trim()
    $wav = $VoicePathBox.Text.Trim()
    if (-not [string]::IsNullOrWhiteSpace($text)) {
        $PromptInput.Text = ""
        Submit-Task @{ type = "text"; text = $text } $text
        return
    }
    if (-not [string]::IsNullOrWhiteSpace($wav)) {
        if (-not (Test-Path -LiteralPath $wav)) {
            Set-UiStatus "Missing file" "#F06464" "Audio missing" "Selected WAV file does not exist."
            return
        }
        $VoicePathBox.Text = ""
        Submit-Task @{ type = "voice_file"; path = $wav } "WAV: $(Split-Path -Leaf $wav)"
        return
    }
    Set-UiStatus "Ready" "#FF6233" "Enter a command" "Type a task or click Mic to speak."
})

$MicButton.Add_Click({
    $secs = 8
    [void][int]::TryParse($RecordSecondsBox.Text.Trim(), [ref]$secs)
    if ($secs -lt 1) { $secs = 1 }
    if ($secs -gt 120) { $secs = 120 }
    Submit-Task @{ type = "voice_record"; seconds = $secs } "[Voice clip ${secs}s]"
})

$StopButton.Add_Click({
    if ($LiveToggle.IsChecked) {
        $LiveToggle.IsChecked = $false
    }
    if (Send-ClientCommand @{ type = "stop" }) {
        Set-UiStatus "Stopping" "#F2B44D" "Stopping task" "Sending cancel signal..."
    }
    else {
        Stop-ManagedProcesses
        Set-UiStatus "Stopped" "#6D7380" "Stopped" "Ready for next task."
        $StopButton.IsEnabled = $false
    }
})

$LiveToggle.Add_Checked({
    if (-not (Ensure-InteractiveSession)) {
        $LiveToggle.IsChecked = $false
        return
    }
    $script:isLiveActive = $true
    $StopButton.IsEnabled = $true
    [void](Send-ClientCommand @{ type = "live_start"; provider = $LiveProviderBox.Text.Trim() })
    Set-UiStatus "Live" "#3FD08B" "Live session" "Streaming microphone and screen..."
})

$LiveToggle.Add_Unchecked({
    if ($script:isLiveActive) {
        $script:isLiveActive = $false
        [void](Send-ClientCommand @{ type = "live_stop" })
        Set-UiStatus "Ready" "#FF6233" "Live stopped" "Type a task or enable Live voice."
    }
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

$trayIcon.Add_MouseClick({
    param($sender, $e)
    if ($e.Button -eq [System.Windows.Forms.MouseButtons]::Left) {
        Toggle-Popover
    }
})
$menuShow.Add_Click({ Toggle-Popover })
$menuStop.Add_Click({
    if (Send-ClientCommand @{ type = "stop" }) {
        Set-UiStatus "Stopped" "#F2B44D" "Stopped" "Interrupted from tray."
    }
})
$menuQuit.Add_Click({ $window.Close() })

$window.Add_SourceInitialized({
    $helper = [System.Windows.Interop.WindowInteropHelper]::new($window)
    $script:windowHandle = $helper.Handle
    $script:hotkeyRegistered = [FreefallNative.HotkeyBridge]::Attach($script:windowHandle, $script:hotkeyId)
})

$window.Add_Loaded({
    $workArea = [System.Windows.SystemParameters]::WorkArea
    $window.MaxHeight = [Math]::Max(360, $workArea.Height - 24)
    $window.Left = [Math]::Max($workArea.Left + 12, $workArea.Right - $window.ActualWidth - 16)
    $window.Top = [Math]::Max($workArea.Top + 12, $workArea.Bottom - $window.ActualHeight - 16)
})

$window.Add_SizeChanged({
    $workArea = [System.Windows.SystemParameters]::WorkArea
    $window.MaxHeight = [Math]::Max(360, $workArea.Height - 24)
    $maxBottom = $workArea.Bottom - 12
    if (($window.Top + $window.ActualHeight) -gt $maxBottom) {
        $window.Top = [Math]::Max($workArea.Top + 12, $maxBottom - $window.ActualHeight)
    }
    if ($window.Top -lt ($workArea.Top + 12)) {
        $window.Top = $workArea.Top + 12
    }
})

$timer = [System.Windows.Threading.DispatcherTimer]::new()
$timer.Interval = [TimeSpan]::FromMilliseconds(80)
$timer.Add_Tick({
    if ([FreefallNative.HotkeyBridge]::Consume()) {
        Toggle-Popover
    }

    $rawLine = $null
    while ($script:outputQueue.TryDequeue([ref]$rawLine)) {
        $RawLogBox.AppendText($rawLine + [Environment]::NewLine)
        $RawLogBox.ScrollToEnd()
    }

    $jsonLine = $null
    while ($script:eventQueue.TryDequeue([ref]$jsonLine)) {
        try {
            $ev = $jsonLine | ConvertFrom-Json
            switch ($ev.type) {
                "ready" {
                    Set-UiStatus "Connected" "#3FD08B" "Session ready" "Warm session in $($ev.mode) mode."
                }
                "state" {
                    if ($ev.state -eq "listening") {
                        Set-UiStatus "Listening" "#FF6233" "Listening..." "Speak now..."
                    }
                    elseif ($ev.state -eq "thinking") {
                        $script:isTaskActive = $true
                        Set-UiStatus "Thinking" "#FF6233" "Working..." "Inspecting screen & planning next step..."
                    }
                }
                "label" {
                    if (-not [string]::IsNullOrWhiteSpace($ev.label)) {
                        $NowDetailText.Text = $ev.label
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
                        if ($ev.final -eq $true) {
                            Add-FeedLine ("${who}: $($ev.text)")
                        }
                    }
                }
                "task" {
                    if ($ev.state -eq "done") {
                        $script:isTaskActive = $false
                        $doneDetail = if ($NowDetailText.Text -in @("Thinking", "Listening", "Inspecting screen & planning next step...")) {
                            $(if ($ev.title) { $ev.title } else { "Task complete." })
                        } else { $null }
                        Set-UiStatus "Done" "#3FD08B" "Completed" $doneDetail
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
                "live_state" {
                    if ($ev.on) {
                        Set-UiStatus "Live" "#3FD08B" "Live session" "Voice & screen stream active."
                    }
                    else {
                        $script:isLiveActive = $false
                        if ($LiveToggle.IsChecked) { $LiveToggle.IsChecked = $false }
                        if (-not [string]::IsNullOrWhiteSpace($ev.error)) {
                            Set-UiStatus "Live error" "#F06464" "Live stopped" $ev.error
                            Add-FeedLine ("Live error: $($ev.error)")
                        }
                    }
                }
                "stopped" {
                    $script:isTaskActive = $false
                    $script:isLiveActive = $false
                    if ($LiveToggle.IsChecked) { $LiveToggle.IsChecked = $false }
                    Set-UiStatus "Paused" "#F2B44D" "Paused" "Stopped by user."
                }
                "error" {
                    Set-UiStatus "Error" "#F06464" "Error" $ev.message
                    Add-FeedLine ("Error: $($ev.message)")
                }
            }
        }
        catch {
            $RawLogBox.AppendText("[event] $jsonLine" + [Environment]::NewLine)
        }
    }

    if ($null -ne $script:brainProcess -and $script:brainProcess.HasExited -and $null -ne $script:clientProcess) {
        Stop-ManagedProcesses
        $StopButton.IsEnabled = $false
        Set-UiStatus "Disconnected" "#F06464" "Brain stopped" "The local Python brain exited."
    }
    elseif ($null -ne $script:clientProcess -and $script:clientProcess.HasExited) {
        $code = $script:clientProcess.ExitCode
        Stop-ClientProcess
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
    $timer.Stop()
    if ($script:hotkeyRegistered -and $script:windowHandle -ne [IntPtr]::Zero) {
        [void][FreefallNative.Win32]::UnregisterHotKey($script:windowHandle, $script:hotkeyId)
    }
    $trayIcon.Visible = $false
    $trayIcon.Dispose()
    Stop-ManagedProcesses
})

[void]$window.ShowDialog()

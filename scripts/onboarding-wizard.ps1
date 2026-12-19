<#
.SYNOPSIS
    Skydive-style 5-step Windows first-run onboarding wizard for Freefall.
.DESCRIPTION
    Dot-source from freefall-windows.ps1 to call Show-FreefallOnboarding, or run
    standalone with -PreviewStep <1..5> -Lang ru|en -SavePng <path> for visual QA.
#>
param(
    [int]$PreviewStep = 0,
    [ValidateSet("ru", "en")]
    [string]$Lang = "ru",
    [string]$SavePng = ""
)

Add-Type -AssemblyName PresentationFramework,PresentationCore,WindowsBase,System.Drawing

function Get-OnboardingMarkerPath {
    $base = if ($env:LOCALAPPDATA) { $env:LOCALAPPDATA } else { Join-Path $env:USERPROFILE "AppData\Local" }
    return (Join-Path (Join-Path $base "Freefall") "onboarding-done.json")
}

function Test-OnboardingNeeded {
    if ($env:FREEFALL_SKIP_ONBOARDING -eq "1") { return $false }
    $path = Get-OnboardingMarkerPath
    if (-not (Test-Path -LiteralPath $path)) { return $true }
    try {
        $obj = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json
        return -not ($obj -and $obj.completed -eq $true)
    } catch {
        return $true
    }
}

function Save-OnboardingState {
    param(
        [bool]$VoiceEnabled = $true,
        [bool]$ScreenAllowed = $true
    )
    $path = Get-OnboardingMarkerPath
    $dir = Split-Path -Parent $path
    if (-not (Test-Path -LiteralPath $dir)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }
    $payload = [ordered]@{
        version = 1
        completed = $true
        voice = $VoiceEnabled
        screen_allowed = $ScreenAllowed
        completed_at = [DateTime]::UtcNow.ToString("o")
    } | ConvertTo-Json -Depth 3
    [IO.File]::WriteAllText($path, $payload, [Text.UTF8Encoding]::new($false))
}

function Show-FreefallOnboarding {
    param(
        [bool]$Russian = $true,
        [bool]$InitialConsent = $false,
        [string]$ProviderName = "gemini:gemini-3.5-flash-lite",
        [int]$StartStep = 1,
        [string]$ScreenshotPath = ""
    )

    $script:obRu = $Russian
    $script:obStep = [Math]::Max(1, [Math]::Min(5, $StartStep))
    $script:obConsent = if ($InitialConsent) { $true } else { $true }
    $script:obVoice = $true
    $script:obAction = ""
    $script:obDone = $false

    [xml]$xaml = @"
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="Freefall Setup"
        Width="600" Height="524"
        WindowStyle="None" AllowsTransparency="True" Background="Transparent"
        ResizeMode="NoResize" WindowStartupLocation="CenterScreen"
        FontFamily="Segoe UI" Topmost="True">
    <Window.Resources>
        <Style x:Key="PrimaryBtn" TargetType="Button">
            <Setter Property="Background" Value="#2563EB"/>
            <Setter Property="Foreground" Value="#FFFFFF"/>
            <Setter Property="FontSize" Value="13.5"/>
            <Setter Property="FontWeight" Value="SemiBold"/>
            <Setter Property="Padding" Value="22,9"/>
            <Setter Property="BorderThickness" Value="0"/>
            <Setter Property="Cursor" Value="Hand"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="Button">
                        <Border x:Name="Bd" Background="{TemplateBinding Background}" CornerRadius="19" Padding="{TemplateBinding Padding}">
                            <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Setter TargetName="Bd" Property="Background" Value="#1D4ED8"/>
                            </Trigger>
                            <Trigger Property="IsPressed" Value="True">
                                <Setter TargetName="Bd" Property="Background" Value="#1E40AF"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>
        <Style x:Key="GhostBtn" TargetType="Button">
            <Setter Property="Background" Value="Transparent"/>
            <Setter Property="Foreground" Value="#475569"/>
            <Setter Property="FontSize" Value="13"/>
            <Setter Property="FontWeight" Value="Medium"/>
            <Setter Property="Padding" Value="14,8"/>
            <Setter Property="BorderThickness" Value="0"/>
            <Setter Property="Cursor" Value="Hand"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="Button">
                        <Border x:Name="Bd" Background="{TemplateBinding Background}" CornerRadius="19" Padding="{TemplateBinding Padding}">
                            <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Setter TargetName="Bd" Property="Background" Value="#E2E8F0"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>
        <Style x:Key="ChipBtn" TargetType="Button">
            <Setter Property="Background" Value="#EFF6FF"/>
            <Setter Property="Foreground" Value="#1D4ED8"/>
            <Setter Property="BorderBrush" Value="#BFDBFE"/>
            <Setter Property="BorderThickness" Value="1"/>
            <Setter Property="FontSize" Value="12.5"/>
            <Setter Property="FontWeight" Value="SemiBold"/>
            <Setter Property="Padding" Value="14,6"/>
            <Setter Property="Cursor" Value="Hand"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="Button">
                        <Border x:Name="Bd" Background="{TemplateBinding Background}" BorderBrush="{TemplateBinding BorderBrush}" BorderThickness="{TemplateBinding BorderThickness}" CornerRadius="15" Padding="{TemplateBinding Padding}">
                            <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Setter TargetName="Bd" Property="Background" Value="#DBEAFE"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>
        <Style x:Key="KeyCap" TargetType="Border">
            <Setter Property="Background" Value="#FFFFFF"/>
            <Setter Property="BorderBrush" Value="#CBD5E1"/>
            <Setter Property="BorderThickness" Value="1,1,1,2.5"/>
            <Setter Property="CornerRadius" Value="7"/>
            <Setter Property="Height" Value="36"/>
            <Setter Property="Margin" Value="2.5"/>
        </Style>
        <Style x:Key="KeyCapActive" TargetType="Border" BasedOn="{StaticResource KeyCap}">
            <Setter Property="Background" Value="#357CF4"/>
            <Setter Property="BorderBrush" Value="#1D4ED8"/>
            <Setter Property="Effect">
                <Setter.Value>
                    <DropShadowEffect Color="#357CF4" BlurRadius="12" ShadowDepth="0" Opacity="0.55"/>
                </Setter.Value>
            </Setter>
        </Style>
    </Window.Resources>

    <Border Margin="14" CornerRadius="20" Background="#FFFFFF" BorderBrush="#E2E8F0" BorderThickness="1">
        <Border.Effect>
            <DropShadowEffect Color="#0F172A" BlurRadius="26" ShadowDepth="6" Opacity="0.24"/>
        </Border.Effect>
        <Grid ClipToBounds="True">
            <Grid.RowDefinitions>
                <RowDefinition Height="248"/>
                <RowDefinition Height="*"/>
                <RowDefinition Height="64"/>
            </Grid.RowDefinitions>

            <!-- Hero visual area (changes per step) -->
            <Border Grid.Row="0" CornerRadius="19,19,0,0" ClipToBounds="True">
                <Border.Background>
                    <LinearGradientBrush StartPoint="0.5,0" EndPoint="0.5,1">
                        <GradientStop Color="#1E3A8A" Offset="0"/>
                        <GradientStop Color="#3B82F6" Offset="0.52"/>
                        <GradientStop Color="#BFDBFE" Offset="0.88"/>
                        <GradientStop Color="#F8FAFC" Offset="1"/>
                    </LinearGradientBrush>
                </Border.Background>
                <Grid>
                    <!-- Subtle ambient light orbs -->
                    <Ellipse Width="220" Height="220" Fill="#60A5FA" Opacity="0.22" HorizontalAlignment="Left" VerticalAlignment="Top" Margin="-60,-70,0,0"/>
                    <Ellipse Width="180" Height="180" Fill="#93C5FD" Opacity="0.28" HorizontalAlignment="Right" VerticalAlignment="Bottom" Margin="0,0,-40,-40"/>

                    <!-- Top controls bar -->
                    <StackPanel Orientation="Horizontal" HorizontalAlignment="Right" VerticalAlignment="Top" Margin="0,12,14,0" Panel.ZIndex="10">
                        <Button x:Name="LangBtn" Content="EN" FontSize="11.5" FontWeight="SemiBold" Foreground="#EFF6FF" Background="#330F172A" BorderThickness="0" Padding="10,4" Margin="0,0,6,0" Cursor="Hand">
                            <Button.Template>
                                <ControlTemplate TargetType="Button">
                                    <Border Background="{TemplateBinding Background}" CornerRadius="12" Padding="{TemplateBinding Padding}">
                                        <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
                                    </Border>
                                </ControlTemplate>
                            </Button.Template>
                        </Button>
                        <Button x:Name="CloseBtn" Content="&#x2715;" FontSize="12.5" Foreground="#EFF6FF" Background="#330F172A" BorderThickness="0" Width="26" Height="26" Cursor="Hand">
                            <Button.Template>
                                <ControlTemplate TargetType="Button">
                                    <Border Background="{TemplateBinding Background}" CornerRadius="13">
                                        <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
                                    </Border>
                                </ControlTemplate>
                            </Button.Template>
                        </Button>
                    </StackPanel>

                    <!-- STEP 1 HERO: Welcome miniature UI preview -->
                    <Grid x:Name="Hero1" Visibility="Visible">
                        <!-- Floating pill -->
                        <Border HorizontalAlignment="Center" VerticalAlignment="Top" Margin="0,28,0,0" Background="#F8FAFC" CornerRadius="17" Padding="16,7">
                            <Border.Effect>
                                <DropShadowEffect Color="#0F172A" BlurRadius="16" ShadowDepth="4" Opacity="0.22"/>
                            </Border.Effect>
                            <StackPanel Orientation="Horizontal" VerticalAlignment="Center">
                                <Ellipse Width="10" Height="10" Fill="#357CF4" Margin="0,0,8,0"/>
                                <TextBlock x:Name="H1Pill" Text="Управление экраном" FontSize="13" FontWeight="SemiBold" Foreground="#0F172A"/>
                                <Border Background="#EFF6FF" CornerRadius="9" Padding="7,2" Margin="10,0,0,0">
                                    <TextBlock Text="LIVE" FontSize="10" FontWeight="Bold" Foreground="#2563EB"/>
                                </Border>
                            </StackPanel>
                        </Border>
                        <!-- Mini desktop window card -->
                        <Border Width="344" Height="138" HorizontalAlignment="Center" VerticalAlignment="Bottom" Margin="0,0,0,18" CornerRadius="12" Background="#0F172A" BorderBrush="#93C5FD" BorderThickness="1">
                            <Border.Effect>
                                <DropShadowEffect Color="#0F172A" BlurRadius="22" ShadowDepth="6" Opacity="0.32"/>
                            </Border.Effect>
                            <Grid>
                                <Grid.RowDefinitions>
                                    <RowDefinition Height="24"/>
                                    <RowDefinition Height="*"/>
                                </Grid.RowDefinitions>
                                <Border Grid.Row="0" Background="#1E293B" CornerRadius="11,11,0,0">
                                    <StackPanel Orientation="Horizontal" Margin="10,0,0,0" VerticalAlignment="Center">
                                        <Ellipse Width="7" Height="7" Fill="#EF4444" Margin="0,0,5,0"/>
                                        <Ellipse Width="7" Height="7" Fill="#F59E0B" Margin="0,0,5,0"/>
                                        <Ellipse Width="7" Height="7" Fill="#22C55E" Margin="0,0,10,0"/>
                                        <TextBlock x:Name="H1MiniTitle" Text="2&#xD7;2 · Сетка окон + Подсказки" FontSize="10.5" Foreground="#CBD5E1"/>
                                    </StackPanel>
                                </Border>
                                <Grid Grid.Row="1" Margin="10">
                                    <Grid.ColumnDefinitions>
                                        <ColumnDefinition Width="*"/>
                                        <ColumnDefinition Width="8"/>
                                        <ColumnDefinition Width="*"/>
                                    </Grid.ColumnDefinitions>
                                    <Border Grid.Column="0" CornerRadius="7" Background="#1E293B" BorderBrush="#357CF4" BorderThickness="1.5">
                                        <StackPanel VerticalAlignment="Center" HorizontalAlignment="Center">
                                            <Ellipse Width="30" Height="30" Stroke="#3FD08B" StrokeThickness="2.5" Fill="#1A3FD08B"/>
                                            <Border Background="#357CF4" CornerRadius="10" Padding="9,2.5" Margin="0,6,0,0">
                                                <TextBlock x:Name="H1Badge" Text="1 &#xB7; Сюда" FontSize="10" FontWeight="Bold" Foreground="#FFFFFF"/>
                                            </Border>
                                        </StackPanel>
                                    </Border>
                                    <Border Grid.Column="2" CornerRadius="7" Background="#1E293B" BorderBrush="#334155" BorderThickness="1">
                                        <StackPanel Margin="10,12" VerticalAlignment="Center">
                                            <Border Height="7" Width="96" Background="#334155" CornerRadius="3" HorizontalAlignment="Left" Margin="0,0,0,6"/>
                                            <Border Height="7" Width="120" Background="#475569" CornerRadius="3" HorizontalAlignment="Left" Margin="0,0,0,6"/>
                                            <Border Height="22" Width="88" Background="#FF6C38" CornerRadius="6" HorizontalAlignment="Left">
                                                <TextBlock x:Name="H1Fast" Text="30.8 ms" FontSize="10.5" FontWeight="Bold" Foreground="#FFFFFF" HorizontalAlignment="Center" VerticalAlignment="Center"/>
                                            </Border>
                                        </StackPanel>
                                    </Border>
                                </Grid>
                            </Grid>
                        </Border>
                    </Grid>

                    <!-- STEP 2 HERO: Screen access permission card -->
                    <Grid x:Name="Hero2" Visibility="Collapsed">
                        <Border Width="400" Background="#FFFFFF" CornerRadius="16" Padding="20,18" HorizontalAlignment="Center" VerticalAlignment="Center" Margin="0,12,0,0" BorderBrush="#E2E8F0" BorderThickness="1">
                            <Border.Effect>
                                <DropShadowEffect Color="#0F172A" BlurRadius="22" ShadowDepth="6" Opacity="0.2"/>
                            </Border.Effect>
                            <Grid>
                                <Grid.ColumnDefinitions>
                                    <ColumnDefinition Width="Auto"/>
                                    <ColumnDefinition Width="*"/>
                                    <ColumnDefinition Width="Auto"/>
                                </Grid.ColumnDefinitions>
                                <Border Grid.Column="0" Width="44" Height="44" CornerRadius="12" Background="#EFF6FF" Margin="0,0,14,0">
                                    <TextBlock Text="&#x25A3;" FontSize="22" Foreground="#2563EB" HorizontalAlignment="Center" VerticalAlignment="Center"/>
                                </Border>
                                <StackPanel Grid.Column="1" VerticalAlignment="Center">
                                    <TextBlock x:Name="H2CardTitle" Text="Захват экрана (WGC)" FontSize="14.5" FontWeight="SemiBold" Foreground="#0F172A"/>
                                    <TextBlock x:Name="H2CardSub" Text="Оверлеи скрыты от модели" FontSize="12" Foreground="#64748B" Margin="0,2,0,0"/>
                                </StackPanel>
                                <ToggleButton x:Name="ScreenToggle" Grid.Column="2" IsChecked="True" VerticalAlignment="Center" Cursor="Hand">
                                    <ToggleButton.Template>
                                        <ControlTemplate TargetType="ToggleButton">
                                            <Border x:Name="Pill" Background="#DCFCE7" BorderBrush="#86EFAC" BorderThickness="1" CornerRadius="14" Padding="12,5">
                                                <TextBlock x:Name="H2ToggleTxt" Text="{TemplateBinding Content}" FontSize="12" FontWeight="SemiBold" Foreground="#15803D"/>
                                            </Border>
                                            <ControlTemplate.Triggers>
                                                <Trigger Property="IsChecked" Value="False">
                                                    <Setter TargetName="Pill" Property="Background" Value="#F1F5F9"/>
                                                    <Setter TargetName="Pill" Property="BorderBrush" Value="#CBD5E1"/>
                                                    <Setter TargetName="H2ToggleTxt" Property="Foreground" Value="#475569"/>
                                                </Trigger>
                                            </ControlTemplate.Triggers>
                                        </ControlTemplate>
                                    </ToggleButton.Template>
                                </ToggleButton>
                            </Grid>
                        </Border>
                    </Grid>

                    <!-- STEP 3 HERO: Minimalist keyboard Ctrl + Shift + Space -->
                    <Grid x:Name="Hero3" Visibility="Collapsed">
                        <Border Background="#F1F5F9" CornerRadius="14" Padding="14,12" HorizontalAlignment="Center" VerticalAlignment="Center" Margin="0,12,0,0" BorderBrush="#CBD5E1" BorderThickness="1">
                            <Border.Effect>
                                <DropShadowEffect Color="#0F172A" BlurRadius="20" ShadowDepth="6" Opacity="0.22"/>
                            </Border.Effect>
                            <StackPanel>
                                <StackPanel Orientation="Horizontal">
                                    <Border Style="{StaticResource KeyCap}" Width="34"/><Border Style="{StaticResource KeyCap}" Width="34"/>
                                    <Border Style="{StaticResource KeyCap}" Width="34"/><Border Style="{StaticResource KeyCap}" Width="34"/>
                                    <Border Style="{StaticResource KeyCap}" Width="34"/><Border Style="{StaticResource KeyCap}" Width="34"/>
                                    <Border Style="{StaticResource KeyCap}" Width="34"/><Border Style="{StaticResource KeyCap}" Width="34"/>
                                    <Border Style="{StaticResource KeyCap}" Width="34"/><Border Style="{StaticResource KeyCap}" Width="56"/>
                                </StackPanel>
                                <StackPanel Orientation="Horizontal">
                                    <Border Style="{StaticResource KeyCap}" Width="54"/>
                                    <Border Style="{StaticResource KeyCap}" Width="34"/><Border Style="{StaticResource KeyCap}" Width="34"/>
                                    <Border Style="{StaticResource KeyCap}" Width="34"/><Border Style="{StaticResource KeyCap}" Width="34"/>
                                    <Border Style="{StaticResource KeyCap}" Width="34"/><Border Style="{StaticResource KeyCap}" Width="34"/>
                                    <Border Style="{StaticResource KeyCap}" Width="34"/><Border Style="{StaticResource KeyCap}" Width="34"/>
                                    <Border Style="{StaticResource KeyCap}" Width="38"/>
                                </StackPanel>
                                <StackPanel Orientation="Horizontal">
                                    <Border Style="{StaticResource KeyCapActive}" Width="74">
                                        <TextBlock Text="Shift" FontSize="12" FontWeight="Bold" Foreground="#FFFFFF" HorizontalAlignment="Center" VerticalAlignment="Center"/>
                                    </Border>
                                    <Border Style="{StaticResource KeyCap}" Width="34"/><Border Style="{StaticResource KeyCap}" Width="34"/>
                                    <Border Style="{StaticResource KeyCap}" Width="34"/><Border Style="{StaticResource KeyCap}" Width="34"/>
                                    <Border Style="{StaticResource KeyCap}" Width="34"/><Border Style="{StaticResource KeyCap}" Width="34"/>
                                    <Border Style="{StaticResource KeyCap}" Width="34"/><Border Style="{StaticResource KeyCap}" Width="56"/>
                                </StackPanel>
                                <StackPanel Orientation="Horizontal">
                                    <Border Style="{StaticResource KeyCapActive}" Width="62">
                                        <TextBlock Text="Ctrl" FontSize="12" FontWeight="Bold" Foreground="#FFFFFF" HorizontalAlignment="Center" VerticalAlignment="Center"/>
                                    </Border>
                                    <Border Style="{StaticResource KeyCap}" Width="40"/>
                                    <Border Style="{StaticResource KeyCap}" Width="40"/>
                                    <Border Style="{StaticResource KeyCapActive}" Width="168">
                                        <TextBlock Text="Space" FontSize="12" FontWeight="Bold" Foreground="#FFFFFF" HorizontalAlignment="Center" VerticalAlignment="Center"/>
                                    </Border>
                                    <Border Style="{StaticResource KeyCap}" Width="40"/>
                                    <Border Style="{StaticResource KeyCap}" Width="44"/>
                                </StackPanel>
                            </StackPanel>
                        </Border>
                    </Grid>

                    <!-- STEP 4 HERO: Voice opt-in pointing to top island -->
                    <Grid x:Name="Hero4" Visibility="Collapsed">
                        <Border HorizontalAlignment="Center" VerticalAlignment="Top" Margin="0,28,0,0" Background="#FFFFFF" CornerRadius="21" Padding="18,8">
                            <Border.Effect>
                                <DropShadowEffect Color="#0F172A" BlurRadius="18" ShadowDepth="4" Opacity="0.22"/>
                            </Border.Effect>
                            <StackPanel Orientation="Horizontal" VerticalAlignment="Center">
                                <Ellipse Width="12" Height="12" Fill="#2563EB" Margin="0,0,9,0"/>
                                <TextBlock x:Name="H4Pill" Text="Слушаю..." FontSize="13.5" FontWeight="SemiBold" Foreground="#0F172A" Margin="0,0,12,0"/>
                                <Border Background="#EFF6FF" CornerRadius="13" Width="26" Height="26">
                                    <TextBlock Text="&#x1F3A4;" FontSize="12" HorizontalAlignment="Center" VerticalAlignment="Center"/>
                                </Border>
                            </StackPanel>
                        </Border>
                        <!-- Upward arrow SVG -->
                        <Path Data="M 0,34 L 0,2 M -11,13 L 0,2 L 11,13" Stroke="#FFFFFF" StrokeThickness="3.2" StrokeStartLineCap="Round" StrokeEndLineCap="Round" StrokeLineJoin="Round" HorizontalAlignment="Center" VerticalAlignment="Center" Margin="0,8,0,0"/>
                        <!-- Dark callout card -->
                        <Border Background="#0F172A" CornerRadius="14" Padding="18,12" HorizontalAlignment="Center" VerticalAlignment="Bottom" Margin="0,0,0,26">
                            <Border.Effect>
                                <DropShadowEffect Color="#0F172A" BlurRadius="18" ShadowDepth="6" Opacity="0.3"/>
                            </Border.Effect>
                            <StackPanel>
                                <TextBlock x:Name="H4TipTitle" Text="С голосом Freefall быстрее" FontSize="13.5" FontWeight="SemiBold" Foreground="#FFFFFF" HorizontalAlignment="Center"/>
                                <TextBlock x:Name="H4TipSub" Text="Gemini Live &#xB7; barge-in &#xB7; без рук" FontSize="12" Foreground="#93C5FD" HorizontalAlignment="Center" Margin="0,2,0,0"/>
                            </StackPanel>
                        </Border>
                    </Grid>

                    <!-- STEP 5 HERO: Parachute + Stop safety pill -->
                    <Grid x:Name="Hero5" Visibility="Collapsed">
                        <StackPanel HorizontalAlignment="Center" VerticalAlignment="Center" Margin="0,6,0,0">
                            <!-- Vector parachute + Freefall orb -->
                            <Canvas Width="140" Height="112" HorizontalAlignment="Center">
                                <!-- Canopy cords -->
                                <Line X1="24" Y1="46" X2="59" Y2="84" Stroke="#E2E8F0" StrokeThickness="1.6"/>
                                <Line X1="116" Y1="46" X2="81" Y2="84" Stroke="#E2E8F0" StrokeThickness="1.6"/>
                                <Line X1="52" Y1="48" X2="64" Y2="82" Stroke="#E2E8F0" StrokeThickness="1.4"/>
                                <Line X1="88" Y1="48" X2="76" Y2="82" Stroke="#E2E8F0" StrokeThickness="1.4"/>
                                <!-- Canopy dome -->
                                <Path Data="M 16,46 C 22,6 118,6 124,46 Q 108,38 92,46 Q 70,38 48,46 Q 32,38 16,46 Z" Fill="#FF6C38" Stroke="#FFFFFF" StrokeThickness="1.5"/>
                                <Path Data="M 48,46 C 50,18 90,18 92,46 Q 70,38 48,46 Z" Fill="#FFFFFF" Opacity="0.92"/>
                                <!-- Orb character -->
                                <Ellipse Canvas.Left="50" Canvas.Top="68" Width="40" Height="40" Fill="#2563EB" Stroke="#FFFFFF" StrokeThickness="2"/>
                                <Path Data="M 63,88 L 77,81 L 71,95 L 69,89 Z" Fill="#FFFFFF"/>
                            </Canvas>
                            <!-- Stop / Esc x2 safety pill -->
                            <Border Background="#FFFFFF" CornerRadius="15" Padding="14,6" HorizontalAlignment="Center" Margin="0,6,0,0">
                                <Border.Effect>
                                    <DropShadowEffect Color="#0F172A" BlurRadius="14" ShadowDepth="3" Opacity="0.2"/>
                                </Border.Effect>
                                <StackPanel Orientation="Horizontal" VerticalAlignment="Center">
                                    <Border Background="#EF4444" CornerRadius="4" Width="10" Height="10" Margin="0,0,7,0"/>
                                    <TextBlock x:Name="H5SafetyPill" Text="Stop &#xB7; Esc &#xD7; 2 — мгновенная пауза" FontSize="12" FontWeight="SemiBold" Foreground="#0F172A"/>
                                </StackPanel>
                            </Border>
                        </StackPanel>
                    </Grid>
                </Grid>
            </Border>

            <!-- Copy area -->
            <StackPanel Grid.Row="1" Margin="34,20,34,4" VerticalAlignment="Center">
                <TextBlock x:Name="TitleText" FontSize="22" FontWeight="Bold" Foreground="#0F172A" TextAlignment="Center" TextWrapping="Wrap"/>
                <TextBlock x:Name="BodyText" FontSize="13.5" Foreground="#475569" TextAlignment="Center" TextWrapping="Wrap" LineHeight="20" Margin="0,8,0,0"/>
                <StackPanel x:Name="QuickChips" Orientation="Horizontal" HorizontalAlignment="Center" Margin="0,12,0,0" Visibility="Collapsed">
                    <Button x:Name="ChipGuide" Content="Попробовать Guide" Style="{StaticResource ChipBtn}" Margin="0,0,8,0"/>
                    <Button x:Name="ChipGrid" Content="Сетка окон 2&#xD7;2" Style="{StaticResource ChipBtn}"/>
                </StackPanel>
                <TextBlock x:Name="ProviderNote" FontSize="11.5" Foreground="#64748B" TextAlignment="Center" Margin="0,8,0,0" Visibility="Collapsed"/>
            </StackPanel>

            <!-- Footer -->
            <Border Grid.Row="2" BorderBrush="#F1F5F9" BorderThickness="0,1,0,0" Padding="24,0">
                <Grid>
                    <Grid.ColumnDefinitions>
                        <ColumnDefinition Width="Auto"/>
                        <ColumnDefinition Width="*"/>
                        <ColumnDefinition Width="Auto"/>
                    </Grid.ColumnDefinitions>
                    <Button x:Name="BackBtn" Grid.Column="0" Style="{StaticResource GhostBtn}" Content="Назад"/>
                    <!-- Step dots -->
                    <StackPanel x:Name="DotsPanel" Grid.Column="1" Orientation="Horizontal" HorizontalAlignment="Center" VerticalAlignment="Center">
                        <Border x:Name="Dot1" Width="8" Height="8" CornerRadius="4" Margin="4,0"/>
                        <Border x:Name="Dot2" Width="8" Height="8" CornerRadius="4" Margin="4,0"/>
                        <Border x:Name="Dot3" Width="8" Height="8" CornerRadius="4" Margin="4,0"/>
                        <Border x:Name="Dot4" Width="8" Height="8" CornerRadius="4" Margin="4,0"/>
                        <Border x:Name="Dot5" Width="8" Height="8" CornerRadius="4" Margin="4,0"/>
                    </StackPanel>
                    <StackPanel Grid.Column="2" Orientation="Horizontal" VerticalAlignment="Center">
                        <Button x:Name="SkipBtn" Style="{StaticResource GhostBtn}" Content="Без голоса" Margin="0,0,6,0" Visibility="Collapsed"/>
                        <Button x:Name="NextBtn" Style="{StaticResource PrimaryBtn}" Content="Начать"/>
                    </StackPanel>
                </Grid>
            </Border>
        </Grid>
    </Border>
</Window>
"@

    $reader = New-Object System.Xml.XmlNodeReader $xaml
    $win = [Windows.Markup.XamlReader]::Load($reader)

    $LangBtn = $win.FindName("LangBtn")
    $CloseBtn = $win.FindName("CloseBtn")
    $BackBtn = $win.FindName("BackBtn")
    $SkipBtn = $win.FindName("SkipBtn")
    $NextBtn = $win.FindName("NextBtn")
    $TitleText = $win.FindName("TitleText")
    $BodyText = $win.FindName("BodyText")
    $ProviderNote = $win.FindName("ProviderNote")
    $QuickChips = $win.FindName("QuickChips")
    $ChipGuide = $win.FindName("ChipGuide")
    $ChipGrid = $win.FindName("ChipGrid")
    $ScreenToggle = $win.FindName("ScreenToggle")
    $ScreenToggle.IsChecked = $script:obConsent

    $heroes = @(1..5 | ForEach-Object { $win.FindName("Hero$_") })
    $dots = @(1..5 | ForEach-Object { $win.FindName("Dot$_") })
    $brushActive = [Windows.Media.BrushConverter]::new().ConvertFromString("#2563EB")
    $brushIdle = [Windows.Media.BrushConverter]::new().ConvertFromString("#CBD5E1")

    $render = {
        $ru = $script:obRu
        $s = $script:obStep
        $LangBtn.Content = if ($ru) { "EN" } else { "RU" }
        $BackBtn.Content = if ($ru) { "Назад" } else { "Back" }
        $BackBtn.Visibility = if ($s -eq 1) { "Hidden" } else { "Visible" }
        $SkipBtn.Visibility = if ($s -eq 4) { "Visible" } else { "Collapsed" }
        $SkipBtn.Content = if ($ru) { "Без голоса" } else { "Continue without voice" }
        $QuickChips.Visibility = if ($s -eq 5) { "Visible" } else { "Collapsed" }
        $ProviderNote.Visibility = if ($s -eq 2) { "Visible" } else { "Collapsed" }

        for ($i = 0; $i -lt 5; $i++) {
            $heroes[$i].Visibility = if (($i + 1) -eq $s) { "Visible" } else { "Collapsed" }
            $dots[$i].Background = if (($i + 1) -eq $s) { $brushActive } else { $brushIdle }
            $dots[$i].Width = if (($i + 1) -eq $s) { 20 } else { 8 }
        }
        $ScreenToggle.Content = if ($ScreenToggle.IsChecked -eq $true) {
            if ($ru) { "Разрешено" } else { "Allowed" }
        } else {
            if ($ru) { "Выкл" } else { "Off" }
        }

        # Hero localized strings
        $win.FindName("H1Pill").Text = if ($ru) { "Управление экраном" } else { "Control computer" }
        $win.FindName("H1MiniTitle").Text = if ($ru) { "2×2 · Сетка окон + Подсказки" } else { "2×2 · Window grid + Ink guides" }
        $win.FindName("H1Badge").Text = if ($ru) { "1 · Сюда" } else { "1 · Click" }
        $win.FindName("H1Fast").Text = if ($ru) { "30.8 мс" } else { "30.8 ms" }
        $win.FindName("H2CardTitle").Text = if ($ru) { "Захват экрана (WGC)" } else { "Screen capture (WGC)" }
        $win.FindName("H2CardSub").Text = if ($ru) { "Оверлеи скрыты от модели" } else { "Overlays excluded from capture" }
        $win.FindName("H4Pill").Text = if ($ru) { "Слушаю..." } else { "Listening..." }
        $win.FindName("H4TipTitle").Text = if ($ru) { "С голосом Freefall быстрее" } else { "Freefall is faster with voice" }
        $win.FindName("H4TipSub").Text = if ($ru) { "Gemini Live · перебивание · без рук" } else { "Gemini Live · barge-in · hands-free" }
        $win.FindName("H5SafetyPill").Text = if ($ru) { "Stop · Esc × 2 — мгновенная пауза" } else { "Stop · Esc × 2 — instant stop" }

        switch ($s) {
            1 {
                $TitleText.Text = if ($ru) { "Добро пожаловать в Freefall" } else { "Welcome to Freefall" }
                $BodyText.Text = if ($ru) {
                    "Управляйте Windows голосом или текстом: Freefall видит экран, раскладывает окна за 30 мс, рисует сглаженные подсказки и просит разрешение перед кликами."
                } else {
                    "Control Windows by voice or text: Freefall sees your screen, tiles windows in 30 ms, draws anti-aliased guides, and asks before clicking."
                }
                $NextBtn.Content = if ($ru) { "Начать" } else { "Get started" }
            }
            2 {
                $TitleText.Text = if ($ru) { "Доступ к экрану" } else { "Freefall works with Windows" }
                $BodyText.Text = if ($ru) {
                    "Кадры экрана передаются выбранному провайдеру. Другие окна и уведомления могут попасть в кадр. В режиме Guide Freefall только показывает подсказки и не нажимает."
                } else {
                    "Screen frames go only to your chosen provider. Other windows and notifications may be visible. Guide mode only highlights and never clicks."
                }
                $ProviderNote.Text = if ($ru) { "Активный провайдер: $ProviderName" } else { "Active provider: $ProviderName" }
                $NextBtn.Content = if ($ru) { "Продолжить" } else { "Continue" }
            }
            3 {
                $TitleText.Text = if ($ru) { "Нажмите Ctrl + Shift + Space" } else { "Press Ctrl + Shift + Space" }
                $BodyText.Text = if ($ru) {
                    "Эта комбинация мгновенно открывает или сворачивает компактный остров Freefall поверх любого окна. Можно работать и мышью по иконке."
                } else {
                    "Use this shortcut anytime to show or hide the compact Freefall island above any app. You can also click the orb directly."
                }
                $NextBtn.Content = if ($ru) { "Продолжить" } else { "Continue" }
            }
            4 {
                $TitleText.Text = if ($ru) { "Включить голосовой режим?" } else { "Use Freefall with voice?" }
                $BodyText.Text = if ($ru) {
                    "Когда микрофон включён, аудио передаётся в выбранную голосовую модель. Можно перебивать на полуслове или продолжить только с текстом."
                } else {
                    "When your mic is active, audio goes to your selected voice model. You can interrupt mid-sentence or continue with text only."
                }
                $NextBtn.Content = if ($ru) { "Включить голос" } else { "Enable voice" }
            }
            5 {
                $TitleText.Text = if ($ru) { "Freefall готов к работе" } else { "Freefall is ready" }
                $BodyText.Text = if ($ru) {
                    "Нажмите Stop или дважды Escape в любой момент, чтобы мгновенно остановить действия, микрофон и захват экрана."
                } else {
                    "Click Stop or double-tap Escape anytime to immediately stop actions, listening, and screen capture."
                }
                $ChipGuide.Content = if ($ru) { "Попробовать Guide" } else { "Try Guide" }
                $ChipGrid.Content = if ($ru) { "Сетка окон 2×2" } else { "Tile windows 2×2" }
                $NextBtn.Content = if ($ru) { "Готово" } else { "Done" }
            }
        }
    }

    $LangBtn.Add_Click({
        $script:obRu = -not $script:obRu
        & $render
    })
    $ScreenToggle.Add_Click({
        & $render
    })
    $CloseBtn.Add_Click({
        $win.Close()
    })
    $BackBtn.Add_Click({
        if ($script:obStep -gt 1) {
            $script:obStep--
            & $render
        }
    })
    $SkipBtn.Add_Click({
        $script:obVoice = $false
        $script:obStep = 5
        & $render
    })
    $NextBtn.Add_Click({
        if ($script:obStep -eq 2) {
            $script:obConsent = ($ScreenToggle.IsChecked -eq $true)
        }
        if ($script:obStep -eq 4) {
            $script:obVoice = $true
        }
        if ($script:obStep -lt 5) {
            $script:obStep++
            & $render
        } else {
            $script:obDone = $true
            Save-OnboardingState -VoiceEnabled $script:obVoice -ScreenAllowed $script:obConsent
            $win.Close()
        }
    })
    $ChipGuide.Add_Click({
        $script:obDone = $true
        $script:obAction = "guide"
        Save-OnboardingState -VoiceEnabled $script:obVoice -ScreenAllowed $script:obConsent
        $win.Close()
    })
    $ChipGrid.Add_Click({
        $script:obDone = $true
        $script:obAction = "grid"
        Save-OnboardingState -VoiceEnabled $script:obVoice -ScreenAllowed $script:obConsent
        $win.Close()
    })
    $win.Add_MouseLeftButtonDown({
        try { $win.DragMove() } catch {}
    })
    $win.Add_KeyDown({
        param($s, $e)
        if ($e.Key -eq [System.Windows.Input.Key]::Escape) {
            $win.Close()
        } elseif ($e.Key -eq [System.Windows.Input.Key]::Enter) {
            $NextBtn.RaiseEvent([System.Windows.RoutedEventArgs]::new([System.Windows.Controls.Primitives.ButtonBase]::ClickEvent))
        }
    })

    & $render

    if ($ScreenshotPath) {
        $win.Add_ContentRendered({
            $win.UpdateLayout()
            [System.Windows.Threading.Dispatcher]::CurrentDispatcher.Invoke([Action]{}, [System.Windows.Threading.DispatcherPriority]::Background)
            $rtb = [System.Windows.Media.Imaging.RenderTargetBitmap]::new(
                [int][Math]::Ceiling($win.ActualWidth),
                [int][Math]::Ceiling($win.ActualHeight),
                96, 96,
                [System.Windows.Media.PixelFormats]::Pbgra32
            )
            $rtb.Render($win)
            $enc = [System.Windows.Media.Imaging.PngBitmapEncoder]::new()
            $enc.Frames.Add([System.Windows.Media.Imaging.BitmapFrame]::Create($rtb))
            $fs = [IO.File]::Open($ScreenshotPath, [IO.FileMode]::Create)
            $enc.Save($fs)
            $fs.Dispose()
            $win.Close()
        })
    }

    [void]$win.ShowDialog()
    return [pscustomobject]@{
        completed = $script:obDone
        voice = $script:obVoice
        screen_allowed = $script:obConsent
        action = $script:obAction
        russian = $script:obRu
    }
}

if ($PreviewStep -ge 1 -and $PreviewStep -le 5) {
    $res = Show-FreefallOnboarding -Russian ($Lang -eq "ru") -StartStep $PreviewStep -ScreenshotPath $SavePng
    if ($SavePng) {
        Write-Output "SAVED=$SavePng"
    } else {
        Write-Output ($res | ConvertTo-Json -Compress)
    }
}

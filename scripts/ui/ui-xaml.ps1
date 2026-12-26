# WPF XAML layout definition for the Freefall Windows panel/island.
# Dot-sourced by scripts/freefall-windows.ps1.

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
                <Popup x:Name="Reply27" PlacementTarget="{Binding ElementName=LiveBar}" Placement="Bottom" VerticalOffset="8" AllowsTransparency="True" StaysOpen="True" Focusable="False" IsHitTestVisible="False">
                    <Grid Margin="10,4,10,12">
                        <Border Background="#7A000000" CornerRadius="16" Margin="0,3,0,-3" IsHitTestVisible="False">
                            <Border.Effect>
                                <BlurEffect Radius="14"/>
                            </Border.Effect>
                        </Border>
                        <Border x:Name="Toast34" Background="#F0161A22" BorderBrush="#2EFFFFFF" BorderThickness="1" CornerRadius="16" Padding="14,7" MaxWidth="380">
                            <Border.RenderTransform><TranslateTransform Y="0"/></Border.RenderTransform>
                            <TextBlock x:Name="ReplyText27" Foreground="#F4F6FA" TextWrapping="Wrap" FontSize="12.5" LineHeight="18" MaxHeight="96" TextTrimming="CharacterEllipsis" TextOptions.TextFormattingMode="Display"/>
                        </Border>
                    </Grid>
                </Popup>
            </StackPanel>
            <Grid x:Name="LiveBar" Visibility="Collapsed" Height="40">
                <Grid.ColumnDefinitions>
                    <ColumnDefinition Width="Auto"/>
                    <ColumnDefinition Width="*"/>
                    <ColumnDefinition Width="Auto"/>
                </Grid.ColumnDefinitions>
                <Border x:Name="Grip" Padding="6,0,6,0" Background="Transparent" Cursor="SizeAll" ToolTip="Freefall">
                    <Grid Width="24" Height="24" VerticalAlignment="Center">
                        <Image Width="24" Height="24" Source="{Binding Source,ElementName=Bloom34}" RenderOptions.BitmapScalingMode="HighQuality"/>
                        <Path x:Name="Wave" Visibility="Collapsed" Stroke="#6CB8FF" StrokeThickness="2" Data="M1 7 L1 12">
                            <Path.RenderTransform><ScaleTransform ScaleY="0.45"/></Path.RenderTransform>
                        </Path>
                    </Grid>
                </Border>
                <Grid Grid.Column="1" Margin="2,0,4,0">
                    <TextBox x:Name="QuickText" MaxLength="4000" Text="{Binding Text,ElementName=PromptInput,Mode=TwoWay,UpdateSourceTrigger=PropertyChanged}"
                             Background="Transparent" Foreground="White" CaretBrush="#6CB8FF" BorderThickness="0" FontSize="13.5"
                             VerticalContentAlignment="Center" AutomationProperties.Name="Freefall command"/>
                    <TextBlock x:Name="QuickHint" FontSize="13" FontWeight="Normal" Text="{DynamicResource UiTypeacommand}" IsHitTestVisible="False" VerticalAlignment="Center"
                               Foreground="#9EB0C4" TextTrimming="CharacterEllipsis" Margin="2,0,0,0"/>
                </Grid>
                <StackPanel Grid.Column="2" Orientation="Horizontal" VerticalAlignment="Center" Margin="0,0,2,0">
                    <Button x:Name="QuickSend" Visibility="Collapsed" Width="28" Height="28" Style="{StaticResource IconBtnStyle}" ToolTip="{DynamicResource UiSendEnter}" Content="&#x2191;" Foreground="White" Background="#357CF4"/>
                    <Button x:Name="QuickMic" Width="28" Height="28" Style="{StaticResource IconBtnStyle}" ToolTip="{DynamicResource UiMicrophoneCtrlD}" Foreground="#8EC5FF" FontFamily="Segoe MDL2 Assets" Content="&#xE720;"/>
                    <Button x:Name="QuickAudio" Visibility="Collapsed" Style="{StaticResource IconBtnStyle}" ToolTip="{DynamicResource UiMutespokenreplieskeepcaptions}" FontFamily="Segoe MDL2 Assets" Content="&#xE767;"/>
                    <Button x:Name="MiniStop" Width="28" Height="28" Visibility="{Binding IsEnabled,ElementName=StopButton,Converter={StaticResource FlagVisibility}}" Style="{StaticResource IconBtnStyle}" ToolTip="{DynamicResource UiStopEsctwice}">
                        <Border Background="#FF735B" Width="11" Height="11" CornerRadius="2.5"/>
                    </Button>
                    <Button x:Name="ExpandBar" Width="28" Height="28" Style="{StaticResource IconBtnStyle}" ToolTip="{DynamicResource UiShowconversationandsettings}" Content="&#xE712;" FontFamily="Segoe MDL2 Assets"/>
                    <Button x:Name="MinimizeBar" Visibility="Collapsed" Style="{StaticResource IconBtnStyle}" ToolTip="{DynamicResource UiMinimizetotaskbarLivestaysconnected}" Content="&#x2014;"/>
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
            <!-- 3-Mode Segmented Selector (Dry run lives under Settings) -->
            <Border Background="#0C121B" BorderBrush="#293544" BorderThickness="1" CornerRadius="18" Padding="3" Margin="0,0,0,10">
                <Grid>
                    <Grid.ColumnDefinitions>
                        <ColumnDefinition Width="*"/>
                        <ColumnDefinition Width="*"/>
                        <ColumnDefinition Width="*"/>
                    </Grid.ColumnDefinitions>
                    <RadioButton x:Name="ModeDryRun" Visibility="Collapsed" GroupName="RunMode" Content="{DynamicResource UiDryrun}" Style="{StaticResource ModePillStyle}"/>
                    <RadioButton x:Name="ModeDrive" Grid.Column="0" GroupName="RunMode" Content="{DynamicResource UiDrive}" Style="{StaticResource ModePillStyle}" IsChecked="True"/>
                    <RadioButton x:Name="ModeBackground" Grid.Column="1" GroupName="RunMode" Content="{DynamicResource UiBackground}" Style="{StaticResource ModePillStyle}"/>
                    <RadioButton x:Name="ModeGuide" Grid.Column="2" GroupName="RunMode" Content="{DynamicResource UiGuide}" Style="{StaticResource ModePillStyle}"/>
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
                    <CheckBox x:Name="DryRunSettingCheck" Style="{StaticResource DarkCheckBoxStyle}" FontSize="11.5" Margin="0,1,0,5" Foreground="#C3CAD4" Content="Режим пробы (без ввода) / Dry run" IsChecked="False"/>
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

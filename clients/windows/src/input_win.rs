//! Foreground-only SendInput backend. It is intentionally unavailable in
//! background mode: those actions must use the target's UI Automation APIs.

use std::mem::size_of;
use std::thread;
use std::time::Duration;

use freefall_client_core::backend::Input;
use freefall_client_core::plan::PlannedEvent;
use freefall_client_core::privacy::{ProcessProbe, TargetBinding};
use freefall_client_core::protocol::Mode;
use freefall_client_core::safety::{Decision, InputArbiter, UserEvent, UserEventKind};
use windows::Win32::Foundation::HWND;
use windows::Win32::UI::Input::KeyboardAndMouse::{
    GetAsyncKeyState, GetKeyboardLayout, INPUT, INPUT_0, INPUT_KEYBOARD, INPUT_MOUSE,
    KEYBD_EVENT_FLAGS, KEYBDINPUT, MAPVK_VK_TO_VSC, MOUSE_EVENT_FLAGS, MOUSEINPUT, MapVirtualKeyW,
    SendInput, VIRTUAL_KEY, VkKeyScanExW,
};
use windows::Win32::UI::Shell::ShellExecuteW;
use windows::Win32::UI::WindowsAndMessaging::{
    GetForegroundWindow, GetSystemMetrics, GetWindowThreadProcessId, SM_CXVIRTUALSCREEN,
    SM_CYVIRTUALSCREEN, SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, SW_SHOW,
};
use windows::core::PCWSTR;

use crate::input_monitor::UserInputMonitor;
use crate::keys::{self, MODIFIER_VKS, Record};
use crate::proc::WinProbe;
use crate::wnd;

pub struct WindowsInput {
    monitor: UserInputMonitor,
    paint_input: InputArbiter,
    mouse_held: bool,
    interrupted: Option<UserEvent>,
    last_launch: Option<(String, std::time::Instant)>,
}

impl WindowsInput {
    pub fn new() -> Result<Self, String> {
        let _ = thread::Builder::new()
            .name("app-index".into())
            .spawn(|| with_apps(|_| ()));
        Ok(Self {
            monitor: UserInputMonitor::start()?,
            mouse_held: false,
            interrupted: None,
            paint_input: InputArbiter::new(),
            last_launch: None,
        })
    }

    fn foreground(target: Option<TargetBinding>) -> Result<(HWND, u32), String> {
        let hwnd = unsafe { GetForegroundWindow() };
        if hwnd.0.is_null() {
            return Err("input: there is no foreground window".into());
        }
        let mut pid = 0u32;
        let thread = unsafe { GetWindowThreadProcessId(hwnd, Some(&mut pid)) };
        if thread == 0 || pid == 0 {
            return Err("input: could not identify the foreground window".into());
        }
        if let Some(target) = target {
            let owner = wnd::list()
                .into_iter()
                .find(|window| window.hwnd == hwnd.0 as isize)
                .map(|window| window.info.owner)
                .or_else(|| {
                    WinProbe
                        .start_time(pid)
                        .map(|start_time| TargetBinding { pid, start_time })
                });
            if owner != Some(target) {
                return Err("input: the bound target is not the foreground app".into());
            }
        }
        Ok((hwnd, thread))
    }

    fn modifiers_released() -> Result<(), String> {
        for vk in MODIFIER_VKS {
            if unsafe { GetAsyncKeyState(i32::from(vk)) } < 0 {
                return Err(
                    "input: release Shift, Ctrl, Alt and Windows keys before drive input".into(),
                );
            }
        }
        Ok(())
    }

    fn virtual_screen() -> Result<keys::VirtualScreen, String> {
        let screen = [
            unsafe { GetSystemMetrics(SM_XVIRTUALSCREEN) },
            unsafe { GetSystemMetrics(SM_YVIRTUALSCREEN) },
            unsafe { GetSystemMetrics(SM_CXVIRTUALSCREEN) },
            unsafe { GetSystemMetrics(SM_CYVIRTUALSCREEN) },
        ];
        if screen[2] <= 0 || screen[3] <= 0 {
            return Err("input: Windows reported an invalid virtual desktop".into());
        }
        Ok(screen)
    }

    fn layout_key(ch: char, thread: u32) -> Option<u16> {
        if !ch.is_ascii() {
            return None;
        }
        let layout = unsafe { GetKeyboardLayout(thread) };
        let mapped = unsafe { VkKeyScanExW(ch as u16, layout) };
        if mapped == -1 {
            return None;
        }
        let mapped = mapped as u16;
        (mapped >> 8 == 0).then_some(mapped & 0xff)
    }

    fn scan_code(vk: u16) -> u16 {
        unsafe { MapVirtualKeyW(u32::from(vk), MAPVK_VK_TO_VSC) as u16 }
    }

    fn native(record: &Record) -> Option<INPUT> {
        let input = match record {
            Record::Mouse {
                dx,
                dy,
                data,
                flags,
            } => INPUT {
                r#type: INPUT_MOUSE,
                Anonymous: INPUT_0 {
                    mi: MOUSEINPUT {
                        dx: *dx,
                        dy: *dy,
                        mouseData: *data as u32,
                        dwFlags: MOUSE_EVENT_FLAGS(*flags),
                        time: 0,
                        dwExtraInfo: freefall_client_core::safety::process_event_tag() as usize,
                    },
                },
            },
            Record::Key { vk, scan, flags } => INPUT {
                r#type: INPUT_KEYBOARD,
                Anonymous: INPUT_0 {
                    ki: KEYBDINPUT {
                        wVk: VIRTUAL_KEY(*vk),
                        wScan: *scan,
                        dwFlags: KEYBD_EVENT_FLAGS(*flags),
                        time: 0,
                        dwExtraInfo: freefall_client_core::safety::process_event_tag() as usize,
                    },
                },
            },
            Record::Sleep { .. } => return None,
        };
        Some(input)
    }
}

impl Input for WindowsInput {
    fn background_ready(&self, target: TargetBinding) -> bool {
        let hwnd = unsafe { GetForegroundWindow() };
        let mut pid = 0;
        !hwnd.0.is_null()
            && unsafe { GetWindowThreadProcessId(hwnd, Some(&mut pid)) } != 0
            && pid != 0 && pid != target.pid
            && WinProbe.start_time(target.pid) == Some(target.start_time)
    }
    fn name(&self) -> &'static str {
        "send-input"
    }

    fn post(
        &mut self,
        events: &[PlannedEvent],
        mode: Mode,
        target: Option<TargetBinding>,
    ) -> Result<&'static str, String> {
        match mode {
            Mode::Drive => {}
            Mode::Background => {
                return Err("input: SendInput cannot deliver background input".into());
            }
            Mode::DryRun | Mode::Guide => {
                return Err("input: dry-run/guide events must not be posted".into());
            }
        }
        let (_, thread) = Self::foreground(target)?;
        Self::modifiers_released()?;
        let screen = Self::virtual_screen()?;
        let raw_records = keys::records_with_layout_and_scan(
            events,
            screen,
            |ch| Self::layout_key(ch, thread),
            Self::scan_code,
        )?;
        let records = keys::pace_records(raw_records, &mut self.mouse_held);
        let mut batch = Vec::new();
        for record in records {
            match record {
                Record::Sleep { ms } => {
                    Self::send(&batch, target)?;
                    batch.clear();
                    thread::sleep(Duration::from_millis(ms));
                }
                record => {
                    batch.push(Self::native(&record).ok_or("input: failed to build native input")?)
                }
            }
        }
        Self::send(&batch, target)?;
        Ok("send-input")
    }

    fn poll_user_event(&mut self) -> Result<Option<UserEvent>, String> {
        if self.interrupted.is_some() { return Ok(self.interrupted.take()); }
        let ev = self.monitor.poll()?;
        if ev.is_some() {
            self.mouse_held = false;
        }
        Ok(ev)
    }

    fn paint(&mut self, hwnd: i64, events: &[PlannedEvent]) -> Result<&'static str, String> {
        use freefall_client_core::lines::Button;
        use windows::Win32::Foundation::POINT;
        use windows::Win32::UI::WindowsAndMessaging::{GetAncestor, WindowFromPoint, GA_ROOT};
        let (focused, _) = Self::foreground(None)?;
        let window = unsafe { GetAncestor(focused, GA_ROOT) };
        let mut pid = 0;
        unsafe { GetWindowThreadProcessId(window, Some(&mut pid)) };
        if window.0 as i64 != hwnd || !crate::proc::image_path(pid)
            .is_some_and(|path| crate::proc::exe_matches(&path, "mspaint")) {
            return Err("Paint is no longer in front".into());
        }
        let mut down = false;
        let result = (|| {
            let mut last = None;
            for ev in events {
                while let Some(user) = self.monitor.poll()? {
                    if !freefall_client_core::safety::is_agent_tag(user.tag) {
                        if matches!(user.kind, UserEventKind::MouseMove)
                            && self.paint_input.observe(user, true) == Decision::Ignore
                        {
                            continue;
                        }
                        self.interrupted = Some(user);
                        return Err("Paint interrupted by user".into());
                    }
                }
                if let PlannedEvent::MouseMove { x, y } = ev {
                    last = Some(POINT { x: x.round() as i32, y: y.round() as i32 });
                }
                let pt = last.ok_or("missing Paint point")?;
                if unsafe { GetAncestor(GetForegroundWindow(), GA_ROOT) } != window
                    || unsafe { GetAncestor(WindowFromPoint(pt), GA_ROOT) } != window {
                    return Err("Paint canvas moved or is covered".into());
                }
                match ev {
                    PlannedEvent::MouseMove { .. }
                    | PlannedEvent::MouseDown { button: Button::Left }
                    | PlannedEvent::MouseUp { button: Button::Left } => {}
                    _ => return Err("unexpected Paint input".into()),
                }
                self.post(std::slice::from_ref(ev), Mode::Drive, None)?;
                if matches!(ev, PlannedEvent::MouseDown { .. }) {
                    down = true;
                    thread::sleep(Duration::from_millis(12));
                } else if matches!(ev, PlannedEvent::MouseUp { .. }) {
                    down = false;
                } else if !down {
                    thread::sleep(Duration::from_millis(16));
                }
            }
            Ok("paint-mouse")
        })();
        if down {
            // Release even if focus or modifier state changed during the stroke.
            let up = Self::native(&Record::Mouse { dx: 0, dy: 0, data: 0, flags: 4 }).unwrap();
            unsafe { SendInput(&[up], size_of::<INPUT>() as i32) };
            self.mouse_held = false;
        }
        result
    }

    fn open_app(&mut self, name: &str) -> Result<&'static str, String> {
        self.launch(name, false)
    }

    fn open_inactive(&mut self, name: &str) -> Result<&'static str, String> {
        self.launch(name, true)
    }
}

impl WindowsInput {
    fn launch(&mut self, name: &str, inactive: bool) -> Result<&'static str, String> {
        let target = resolve_open_target(name)
            .ok_or_else(|| "open_not_found: no unique match; ask for the full app name".to_string())?;
        if inactive && !target.to_ascii_lowercase().ends_with(".exe") {
            return Err("inactive launch requires an executable".into());
        }
        // Different spoken aliases can resolve to the very same shortcut.
        if self.last_launch.as_ref().is_some_and(|(path, at)| {
            path.eq_ignore_ascii_case(&target) && at.elapsed() < Duration::from_secs(3)
        }) {
            return Ok("already-launched");
        }
        use windows::Win32::UI::WindowsAndMessaging::{GA_ROOT, GetAncestor};
        let canvas = unsafe { GetAncestor(GetForegroundWindow(), GA_ROOT) };
        let existing = if inactive { wnd::list() } else { Vec::new() };
        let work_dir = exe_working_dir(&target);
        let work_dir_wide: Option<Vec<u16>> = work_dir.as_deref().map(|d| {
            let mut v: Vec<u16> = d.encode_utf16().collect();
            v.push(0);
            v
        });
        let lp_dir = work_dir_wide
            .as_deref()
            .map(|v| PCWSTR(v.as_ptr()))
            .unwrap_or_else(PCWSTR::null);
        let mut wide: Vec<u16> = target.encode_utf16().collect();
        wide.push(0);
        let hinst = unsafe {
            ShellExecuteW(
                None,
                PCWSTR::null(),
                PCWSTR(wide.as_ptr()),
                PCWSTR::null(),
                lp_dir,
                if inactive {
                    windows::Win32::UI::WindowsAndMessaging::SW_SHOWMINNOACTIVE
                } else {
                    SW_SHOW
                },
            )
        };
        if (hinst.0 as usize) <= 32 {
            return Err("open_failed: could not open that app".into());
        }
        if inactive {
            // Packaged applications can activate even a minimized window. Wait
            // between strokes. Never reclaim focus from a user-selected window.
            use windows::Win32::UI::WindowsAndMessaging::{
                IsIconic, SW_MINIMIZE, SetForegroundWindow, ShowWindowAsync,
            };
            let mut canvas_pid = 0;
            unsafe { GetWindowThreadProcessId(canvas, Some(&mut canvas_pid)) };
            let paint = crate::proc::image_path(canvas_pid)
                .is_some_and(|p| crate::proc::exe_matches(&p, "mspaint"));
            let exe = crate::proc::exe_name(&target);
            for _ in 0..40 {
                thread::sleep(Duration::from_millis(25));
                while let Some(user) = self.monitor.poll()? {
                    if !freefall_client_core::safety::is_agent_tag(user.tag) {
                        if matches!(user.kind, UserEventKind::MouseMove)
                            && self.paint_input.observe(user, true) == Decision::Ignore
                        {
                            continue;
                        }
                        self.interrupted = Some(user);
                        return Err("interrupted during launch".into());
                    }
                }
                let front = unsafe { GetAncestor(GetForegroundWindow(), GA_ROOT) };
                if front == canvas || front.0.is_null() {
                    continue;
                }
                let mut pid = 0;
                unsafe { GetWindowThreadProcessId(front, Some(&mut pid)) };
                if !paint || existing.iter().any(|w| w.hwnd == front.0 as isize)
                    || !crate::proc::image_path(pid).is_some_and(|p| crate::proc::exe_matches(&p, exe))
                    || unsafe { GetAncestor(GetForegroundWindow(), GA_ROOT) } != front {
                    break;
                }
                if !unsafe { IsIconic(front) }.as_bool() {
                    let _ = unsafe { ShowWindowAsync(front, SW_MINIMIZE) };
                }
                if unsafe { GetAncestor(GetForegroundWindow(), GA_ROOT) } == front {
                    let _ = unsafe { SetForegroundWindow(canvas) };
                }
            }
        }
        self.last_launch = Some((target, std::time::Instant::now()));
        Ok("shell-execute")
    }
}

/// Parent working directory for `.exe` targets (fixes Qt/portable apps like
/// OBS Studio that fail with `Failed to find locale/en-US.ini` when launched
/// with a null working directory).
fn exe_working_dir(target: &str) -> Option<String> {
    let lower = target.to_ascii_lowercase();
    if lower.starts_with("http://")
        || lower.starts_with("https://")
        || lower.starts_with("shell:")
        || !lower.ends_with(".exe")
    {
        return None;
    }
    let parent = std::path::Path::new(target).parent()?;
    let s = parent.to_string_lossy();
    (!s.is_empty()).then(|| s.into_owned())
}

fn candidate_names(name: &str) -> Vec<&str> {
    let trimmed = name.trim();
    match trimmed.to_lowercase().as_str() {
        "browser" | "браузер" => vec![
            "msedge",
            "Microsoft Edge",
            "chrome",
            "Google Chrome",
            "firefox",
            "Mozilla Firefox",
            "opera",
            "brave",
        ],
        "edge" | "microsoft edge" => vec!["msedge", "Microsoft Edge"],
        "chrome" | "google chrome" => vec!["chrome", "Google Chrome"],
        "yandex" | "яндекс" | "яндекс браузер" | "yandex browser" => {
            vec!["Yandex", "Yandex Browser", "browser"]
        }
        "telegram" | "telegram desktop" | "телеграм" | "телеграмм" | "телега" => {
            vec!["Telegram", "Telegram Desktop"]
        }
        "paint" | "mspaint" | "ms paint" | "microsoft paint" | "пейнт" | "пэйнт" => {
            vec!["mspaint", "Paint"]
        }
        "7-zip" | "7zip" | "7 зип" | "севен зип" | "7z" | "архиватор" => {
            vec!["7-Zip File Manager", "7zFM", "7-Zip"]
        }
        "winrar" | "винрар" => vec!["WinRAR", "winrar"],
        "blender" | "блендер" => vec!["Blender 5.3", "Blender", "blender"],
        "vlc" | "влс" | "виэлси" | "vlc media player" => vec!["VLC media player", "vlc"],
        "obs" | "obs studio" | "обс" | "обс студио" => vec!["OBS Studio", "obs64"],
        "vscode" | "vs code" | "вс код" | "visual studio code" => {
            vec!["Visual Studio Code", "Code"]
        }
        "wireshark" | "вайршарк" | "варшарк" => vec!["Wireshark", "wireshark"],
        "discord" | "дискорд" => vec!["Discord", "discord"],
        "obsidian" | "обсидиан" => vec!["Obsidian", "obsidian"],
        "figma" | "фигма" => vec!["Figma", "figma"],
        "notion" | "ноушн" => vec!["Notion", "notion"],
        "spotify" | "спотифай" => vec!["Spotify", "spotify"],
        "steam" | "стим" => vec!["Steam", "steam"],
        "minecraft" | "майнкрафт" | "майн" | "tlauncher" | "тлаунчер" => {
            vec!["Minecraft", "Minecraft Launcher", "TLauncher"]
        }
        "gta 5" | "gta v" | "гта 5" => {
            vec!["Grand Theft Auto V", "GTA5", "Rockstar Games Launcher"]
        }
        "gta 6" | "gta vi" | "гта 6" | "grand theft auto vi" | "grand theft auto 6" => {
            vec!["Grand Theft Auto VI", "GTA 6", "AmericasLauncher", "game_scarlett_master"]
        }
        "gta" | "гта" => {
            vec!["Grand Theft Auto VI", "Grand Theft Auto V", "GTA 6", "GTA5"]
        }
        "cyberpunk" | "киберпанк" => vec!["Cyberpunk 2077", "Cyberpunk2077"],
        "dcs" | "дкс" => vec!["DCS World", "DCS"],
        "jurassic" | "юрский период" => vec!["Jurassic World Evolution 3", "JWE3"],
        "блокнот" => vec!["notepad"],
        "калькулятор" => vec!["calc"],
        "проводник" => vec!["explorer"],
        "терминал" => vec!["wt", "powershell", "cmd"],
        _ => vec![trimmed],
    }
}

type Apps = std::collections::BTreeMap<String, String>;

fn collect_links(dir: &std::path::Path, depth: usize, apps: &mut Apps) {
    if depth > 6 {
        return;
    }
    let Ok(entries) = std::fs::read_dir(dir) else { return };
    for entry in entries.flatten() {
        let path = entry.path();
        if path.is_symlink() {
            continue;
        }
        if path.is_dir() {
            collect_links(&path, depth + 1, apps);
        } else if path.extension().is_some_and(|ext| ext.eq_ignore_ascii_case("lnk"))
            && let Some(stem) = path.file_stem().and_then(|s| s.to_str())
        {
            let name = stem.to_lowercase();
            apps.entry(name.trim_end_matches(".exe").to_owned())
                .or_insert_with(|| path.to_string_lossy().into_owned());
        }
    }
}

fn collect_packages(index: &mut Apps) -> Option<()> {
    use windows::Win32::System::Com::{
        COINIT_MULTITHREADED, CoInitializeEx, CoTaskMemFree, CoUninitialize,
    };
    use windows::Win32::UI::Shell::{
        BHID_EnumItems, FOLDERID_AppsFolder, IEnumShellItems, IShellItem, KF_FLAG_DEFAULT,
        SHGetKnownFolderItem, SIGDN, SIGDN_NORMALDISPLAY, SIGDN_PARENTRELATIVEPARSING,
    };

    fn display_name(item: &IShellItem, kind: SIGDN) -> Option<String> {
        unsafe {
            let ptr = item.GetDisplayName(kind).ok()?;
            let value = ptr.to_string().ok();
            CoTaskMemFree(Some(ptr.0.cast()));
            value
        }
    }

    struct Apartment;
    impl Drop for Apartment {
        fn drop(&mut self) {
            unsafe { CoUninitialize() };
        }
    }
    let _apartment = unsafe { CoInitializeEx(None, COINIT_MULTITHREADED) }
        .is_ok()
        .then(|| Apartment);
    let folder: IShellItem =
        unsafe { SHGetKnownFolderItem(&FOLDERID_AppsFolder, KF_FLAG_DEFAULT, None) }.ok()?;
    let apps: IEnumShellItems = unsafe { folder.BindToHandler(None, &BHID_EnumItems) }.ok()?;
    loop {
        let mut batch = [None];
        unsafe { apps.Next(&mut batch, None) }.ok()?;
        let Some(item) = batch[0].take() else { break };
        let Some(label) = display_name(&item, SIGDN_NORMALDISPLAY) else {
            continue;
        };
        if let Some(id) = display_name(&item, SIGDN_PARENTRELATIVEPARSING)
            && id.contains('!')
            && id.chars().all(|c| c.is_ascii_alphanumeric() || "._-!".contains(c))
        {
            index.entry(label.to_lowercase()).or_insert_with(|| format!("shell:AppsFolder\\{id}"));
        }
    }
    Some(())
}

fn collect_portable_exes(dir: &std::path::Path, depth: usize, apps: &mut Apps) {
    if depth > 2 {
        return;
    }
    let Ok(entries) = std::fs::read_dir(dir) else { return };
    for entry in entries.flatten() {
        let path = entry.path();
        if path.is_symlink() {
            continue;
        }
        if path.is_dir() {
            collect_portable_exes(&path, depth + 1, apps);
        } else if path.extension().is_some_and(|ext| ext.eq_ignore_ascii_case("exe"))
            && let Some(stem) = path.file_stem().and_then(|s| s.to_str())
        {
            let name = stem.to_lowercase();
            let noisy = [
                "uninstall", "unins0", "update", "updater", "crash", "helper", "setup", "install",
                "elevate", "squirrel", "report",
            ];
            if !noisy.iter().any(|w| name.contains(w)) && name.len() >= 2 {
                apps.entry(name)
                    .or_insert_with(|| path.to_string_lossy().into_owned());
            }
        }
    }
}

fn collect_app_paths(index: &mut Apps) {
    use std::os::windows::process::CommandExt;
    const CREATE_NO_WINDOW: u32 = 0x0800_0000;
    for hive in [
        r"HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths",
        r"HKCU\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths",
    ] {
        let Ok(out) = std::process::Command::new("reg")
            .args(["query", hive, "/s", "/ve"])
            .creation_flags(CREATE_NO_WINDOW)
            .output()
        else {
            continue;
        };
        if !out.status.success() {
            continue;
        }
        let text = String::from_utf8_lossy(&out.stdout);
        let mut current_key: Option<String> = None;
        for line in text.lines() {
            let trimmed = line.trim();
            if trimmed.starts_with("HKEY_") {
                current_key = trimmed
                    .rsplit('\\')
                    .next()
                    .map(|s| s.to_lowercase().trim_end_matches(".exe").to_string());
            } else if let Some(key) = &current_key
                && trimmed.contains("REG_SZ")
                && let Some(val) = trimmed.split("REG_SZ").nth(1)
            {
                let cleaned = val.trim().trim_matches('"');
                if cleaned.to_ascii_lowercase().ends_with(".exe")
                    && std::path::Path::new(cleaned).is_file()
                {
                    index
                        .entry(key.clone())
                        .or_insert_with(|| cleaned.to_string());
                }
            }
        }
    }
}

/// Normalize a folder name like `GTA.6.Recomp-InsaneRamZes` into searchable
/// space-separated words (`"gta 6 recomp insaneramzes"`).
fn clean_game_folder_name(raw: &str) -> String {
    raw.chars()
        .map(|c| match c {
            '.' | '_' | '-' => ' ',
            _ => c,
        })
        .collect::<String>()
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
        .to_lowercase()
}

fn is_noisy_exe(stem_lower: &str) -> bool {
    [
        "uninstall", "unins0", "update", "updater", "crash", "helper", "setup", "install",
        "elevate", "squirrel", "report", "bpreport", "redist", "vcredist", "dxsetup",
        "downloader", "gjagent", "beac_", "_be",
    ]
    .iter()
    .any(|w| stem_lower.contains(w))
}

fn collect_game_root(root: &std::path::Path, apps: &mut Apps) {
    let Ok(entries) = std::fs::read_dir(root) else { return };
    for entry in entries.flatten() {
        let game_dir = entry.path();
        if !game_dir.is_dir() || game_dir.is_symlink() {
            continue;
        }
        let Some(folder_name) = game_dir.file_name().and_then(|s| s.to_str()) else {
            continue;
        };
        if folder_name.starts_with('.') {
            continue;
        }
        let mut candidates: Vec<(bool, u64, std::path::PathBuf)> = Vec::new();
        for sub in [game_dir.clone(), game_dir.join("Launcher"), game_dir.join("Game")] {
            let Ok(files) = std::fs::read_dir(&sub) else { continue };
            for f in files.flatten() {
                let p = f.path();
                if !p.is_file() || !p.extension().is_some_and(|e| e.eq_ignore_ascii_case("exe")) {
                    continue;
                }
                let Some(stem) = p.file_stem().and_then(|s| s.to_str()) else { continue };
                let lower = stem.to_lowercase();
                if is_noisy_exe(&lower) || lower.len() < 2 {
                    continue;
                }
                let size = p.metadata().map(|m| m.len()).unwrap_or(0);
                let is_launcher = lower.contains("launcher");
                candidates.push((is_launcher, size, p.clone()));
                apps.entry(lower)
                    .or_insert_with(|| p.to_string_lossy().into_owned());
            }
        }
        // Prefer launcher exe when present (matches how user opens the game), else largest game exe.
        candidates.sort_by(|a, b| b.0.cmp(&a.0).then_with(|| b.1.cmp(&a.1)));
        if let Some((_, _, best)) = candidates.first() {
            let label = clean_game_folder_name(folder_name);
            if !label.is_empty() {
                apps.entry(label)
                    .or_insert_with(|| best.to_string_lossy().into_owned());
            }
        }
    }
}

fn collect_game_dirs(apps: &mut Apps) {
    use std::path::PathBuf;
    for letter in b'C'..=b'Z' {
        let root = PathBuf::from(format!("{}:\\Games", letter as char));
        if root.is_dir() {
            collect_game_root(&root, apps);
        }
    }
    if let Some(extra) = std::env::var_os("FREEFALL_APPS_DIRS") {
        for dir in std::env::split_paths(&extra) {
            if dir.is_dir() {
                collect_game_root(&dir, apps);
            }
        }
    }
}

fn installed_apps() -> Apps {
    use std::path::PathBuf;
    let mut apps = Apps::new();
    if let Some(base) = std::env::var_os("APPDATA") {
        collect_links(&PathBuf::from(base).join(
            r"Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar",
        ), 0, &mut apps);
    }
    for base in ["APPDATA", "ProgramData"].iter().filter_map(std::env::var_os) {
        collect_links(&PathBuf::from(base).join(r"Microsoft\Windows\Start Menu\Programs"), 0, &mut apps);
    }
    if let Some(local) = std::env::var_os("LOCALAPPDATA") {
        collect_portable_exes(&PathBuf::from(local).join("Programs"), 0, &mut apps);
    }
    collect_game_dirs(&mut apps);
    collect_app_paths(&mut apps);
    collect_packages(&mut apps);
    apps
}

// Windows app enumeration can take hundreds of milliseconds. Build it on a
// worker while the session connects, and replace it periodically on demand.
fn with_apps<T>(lookup: impl FnOnce(&Apps) -> T) -> T {
    use std::sync::Mutex;
    use std::time::Instant;
    static CACHE: Mutex<Option<(Instant, Apps)>> = Mutex::new(None);
    let mut cache = CACHE.lock().unwrap_or_else(|e| e.into_inner());
    if cache.as_ref().is_some_and(|(t, _)| t.elapsed() > Duration::from_secs(60)) {
        *cache = None;
    }
    let (_, apps) = cache.get_or_insert_with(|| (Instant::now(), installed_apps()));
    lookup(apps)
}

// Compare spoken Cyrillic spellings and Latin product names locally. Never
// turn an approximate match into an executable path supplied by the model.
fn spoken_words(name: &str) -> Vec<String> {
    let mut text = String::new();
    for c in name.to_lowercase().chars() {
        text.push_str(match c {
            'а' => "a", 'б' => "b", 'в' => "v", 'г' => "g", 'д' => "d",
            'е' | 'ё' | 'э' => "e", 'ж' => "zh", 'з' => "z", 'и' | 'й' => "i",
            'к' => "k", 'л' => "l", 'м' => "m", 'н' => "n", 'о' => "o",
            'п' => "p", 'р' => "r", 'с' => "s", 'т' => "t", 'у' => "u",
            'ф' => "f", 'х' => "h", 'ц' => "ts", 'ч' => "ch", 'ш' => "sh",
            'щ' => "sch", 'ы' => "y", 'ь' | 'ъ' => "", 'ю' => "yu", 'я' => "ya",
            c if c.is_alphanumeric() => {
                text.push(c);
                continue;
            }
            _ => " ",
        });
    }
    text.split_whitespace()
        .map(|w| {
            w.replace("dzh", "j")
                .replace("ge", "je")
                .replace("gi", "ji")
                .replace("ph", "f")
                .replace("ck", "k")
                .replace('w', "v")
        })
        .collect()
}

fn edit_distance_leq(a: &str, b: &str, max_d: usize) -> bool {
    let ac: Vec<char> = a.chars().collect();
    let bc: Vec<char> = b.chars().collect();
    if ac.len().abs_diff(bc.len()) > max_d {
        return false;
    }
    let mut prev: Vec<usize> = (0..=bc.len()).collect();
    let mut curr = vec![0usize; bc.len() + 1];
    for (i, &ca) in ac.iter().enumerate() {
        curr[0] = i + 1;
        let mut row_min = curr[0];
        for (j, &cb) in bc.iter().enumerate() {
            let cost = usize::from(ca != cb);
            curr[j + 1] = (prev[j + 1] + 1)
                .min(curr[j] + 1)
                .min(prev[j] + cost);
            row_min = row_min.min(curr[j + 1]);
        }
        if row_min > max_d {
            return false;
        }
        std::mem::swap(&mut prev, &mut curr);
    }
    prev[bc.len()] <= max_d
}

fn token_fuzzy_eq(q: &str, t: &str) -> bool {
    if q == t {
        return true;
    }
    let len = q.chars().count().min(t.chars().count());
    if len >= 7 {
        edit_distance_leq(q, t, 2)
    } else if len >= 4 {
        edit_distance_leq(q, t, 1)
    } else {
        false
    }
}

fn is_blocked_fuzzy_app(label: &str) -> bool {
    [
        "anydesk",
        "teamviewer",
        "rustdesk",
        "rudesktop",
        "aomei",
        "partassist",
        "minitool",
        "partition wizard",
        "cheat engine",
        "x64dbg",
        "ollydbg",
        "artmoney",
        "process hacker",
        "uninstall",
        "remove",
        "удалить",
        "удаление",
        "деинстал",
    ]
    .iter()
    .any(|word| label.contains(word))
}

fn lookup_app(apps: &Apps, names: &[&str]) -> Option<String> {
    for name in names {
        if let Some(path) = apps.get(&name.to_lowercase()) {
            return Some(path.clone());
        }
    }
    let queries: Vec<_> = names.iter().map(|name| spoken_words(name)).collect();
    let mut matches = apps.iter().filter(|(label, _)| {
        if is_blocked_fuzzy_app(label) {
            return false;
        }
        let tokens = spoken_words(label);
        queries.iter().any(|q| {
            if q.is_empty() || q[0].len() < 2 || tokens.is_empty() {
                return false;
            }
            let first_ok = q.first() == tokens.first();
            if first_ok && q == &tokens {
                return true;
            }
            if first_ok && q.len() >= 2 && q.iter().all(|t| t.len() >= 2) {
                let mut words = tokens.iter();
                if q.iter().all(|word| words.any(|w| w == word)) {
                    return true;
                }
            }
            // Systemic fallback for unknown apps spelled phonetically or with minor typos.
            if q.len() == 1 && q[0].chars().count() >= 4 && token_fuzzy_eq(&q[0], &tokens[0]) {
                return true;
            }
            if q.len() >= 2 && q[0].len() >= 2 && token_fuzzy_eq(&q[0], &tokens[0]) {
                let mut words = tokens.iter();
                return q.iter().all(|word| words.any(|w| token_fuzzy_eq(word, w)));
            }
            false
        })
    });
    let (_, path) = matches.next()?;
    matches.next().is_none().then(|| path.clone())
}

// Only fixed HTTPS destinations. Never pass arbitrary speech to ShellExecute.
fn known_site(name: &str) -> Option<&'static str> {
    let lower = name.trim().to_lowercase();
    let host = lower.strip_prefix("https://").unwrap_or(&lower).trim_end_matches('/');
    match host.strip_prefix("www.").unwrap_or(host) {
        "youtube" | "you tube" | "ютуб" | "ютюб" | "ютубе" | "youtube.com" => Some("https://www.youtube.com/"),
        "youtube music" | "music.youtube.com" => Some("https://music.youtube.com/"),
        "gmail" | "mail.google.com" => Some("https://mail.google.com/"),
        "google maps" | "maps.google.com" => Some("https://maps.google.com/"),
        "google.com" => Some("https://www.google.com/"),
        "github.com" => Some("https://github.com/"),
        _ => None,
    }
}

fn resolve_open_target(name: &str) -> Option<String> {
    if let Some(site) = known_site(name) {
        return Some(site.to_owned());
    }
    let trimmed = name.trim();
    if trimmed.is_empty() || trimmed.contains('\0') || trimmed.contains("://") {
        return None;
    }
    let direct = std::path::Path::new(trimmed);
    if direct.exists() {
        return Some(trimmed.to_string());
    }
    let path_var = std::env::var_os("PATH").unwrap_or_default();
    let app_bases: Vec<std::path::PathBuf> = [
        "LOCALAPPDATA",
        "ProgramFiles",
        "ProgramFiles(x86)",
        "ProgramW6432",
    ]
    .iter()
    .filter_map(std::env::var_os)
    .map(std::path::PathBuf::from)
    .collect();
    let bare = trimmed
        .strip_suffix(".exe")
        .or_else(|| trimmed.strip_suffix(".EXE"))
        .unwrap_or(trimmed);
    let word = matches!(bare.to_lowercase().as_str(),
        "microsoft word" | "word" | "ворд" | "майкрософт ворд" | "winword");
    if word {
        for base in ["ProgramFiles","ProgramFiles(x86)"].iter().filter_map(std::env::var_os).map(std::path::PathBuf::from) {
            for sub in [r"Microsoft Office\root\Office16\WINWORD.EXE",
                        r"Microsoft Office\Office16\WINWORD.EXE"] {
                let path = base.join(sub);
                if path.is_file() {
                    return Some(path.to_string_lossy().into_owned());
                }
            }
        }
    }
    let names = if word { vec!["Word", "Microsoft Word", "WINWORD"] } else { candidate_names(bare) };
    for &cand in &names {
        let stem = cand
            .strip_suffix(".exe")
            .or_else(|| cand.strip_suffix(".EXE"))
            .or_else(|| cand.strip_suffix(".lnk"))
            .unwrap_or(cand);
        let exe = format!("{stem}.exe");
        for dir in std::env::split_paths(&path_var) {
            let p = dir.join(&exe);
            if p.is_file() {
                return Some(p.to_string_lossy().into_owned());
            }
        }
        for base in &app_bases {
            for p in [
                base.join(&exe),
                base.join(stem).join(&exe),
                base.join("Programs").join(&exe),
                base.join("Programs").join(stem).join(&exe),
                base.join("Microsoft\\Edge\\Application\\msedge.exe"),
                base.join("Google\\Chrome\\Application\\chrome.exe"),
            ] {
                if p.file_name() == Some(std::ffi::OsStr::new(&exe)) && p.is_file() {
                    return Some(p.to_string_lossy().into_owned());
                }
            }
        }
    }
    with_apps(|apps| lookup_app(apps, &names))
}

impl WindowsInput {
    fn send(inputs: &[INPUT], target: Option<TargetBinding>) -> Result<(), String> {
        if inputs.is_empty() {
            return Ok(());
        }
        Self::foreground(target)?;
        Self::modifiers_released()?;
        unsafe { windows::Win32::Foundation::SetLastError(windows::Win32::Foundation::WIN32_ERROR(0)) };
        let sent = unsafe { SendInput(inputs, size_of::<INPUT>() as i32) };
        if sent as usize != inputs.len() {
            let err = unsafe { windows::Win32::Foundation::GetLastError().0 };
            if sent == 0 && err == 5 {
                return Err("elevated_window: an elevated window blocked input (UIPI)".into());
            }
            return Err(format!(
                "input: SendInput accepted {sent} of {} events (err={err})",
                inputs.len()
            ));
        }
        Ok(())
    }
}

#[cfg(test)]
mod open_tests {
    use super::*;

    #[test]
    fn abbreviated_app_names_require_a_unique_match() {
        let mut apps = Apps::from([
            ("studio photo editor".into(), "photo".into()),
            ("example video player".into(), "video".into()),
        ]);
        assert_eq!(lookup_app(&apps, &["Studio Editor"]).as_deref(), Some("photo"));
        assert_eq!(lookup_app(&apps, &["example player"]).as_deref(), Some("video"));
        assert_eq!(lookup_app(&apps, &["editor"]), None);
        apps.insert("studio audio editor".into(), "audio".into());
        assert_eq!(lookup_app(&apps, &["studio editor"]), None);
        assert_eq!(lookup_app(&apps, &["Studio Audio Editor"]).as_deref(), Some("audio"));
        apps.insert("dns tunnel messenger".into(), "link".into());
        assert_eq!(lookup_app(&apps, &["ДНС мессенджер"]).as_deref(), Some("link"));
        assert_eq!(lookup_app(&apps, &["DNS Messenger"]).as_deref(), Some("link"));
        assert_eq!(lookup_app(&apps, &["Web Messenger"]), None);
        apps.insert("sample player uninstall".into(), "remove".into());
        assert_eq!(lookup_app(&apps, &["sample player"]), None);
    }

    #[test]
    fn no_fuzzy_remote_desktop() {
        let mut apps = Apps::new();
        apps.insert("anydesk remote desktop".into(), "remote".into());
        apps.insert("rustdesk client".into(), "rust".into());
        apps.insert("rudesktop".into(), "ru".into());
        apps.insert("aomei partition assistant".into(), "disk".into());
        assert_eq!(lookup_app(&apps, &["AnyDesk Desktop"]), None);
        assert_eq!(lookup_app(&apps, &["Растдеск"]), None);
        assert_eq!(lookup_app(&apps, &["Рудесктоп"]), None);
        assert_eq!(lookup_app(&apps, &["AOMEI Partition"]), None);
    }

    #[test]
    fn exe_working_dir_uses_parent_only_for_executables() {
        assert_eq!(
            exe_working_dir(r"C:\Program Files\obs-studio\bin\64bit\obs64.exe").as_deref(),
            Some(r"C:\Program Files\obs-studio\bin\64bit")
        );
        assert_eq!(exe_working_dir("shell:AppsFolder\\Some.App!Id"), None);
        assert_eq!(exe_working_dir("https://www.youtube.com/"), None);
    }

    #[test]
    fn phonetic_and_typo_discovery_finds_unknown_apps() {
        let apps = Apps::from([
            ("obsidian".into(), "obs.exe".into()),
            ("discord".into(), "disc.exe".into()),
            ("figma".into(), "fig.exe".into()),
            ("blender 5.3".into(), "blend.exe".into()),
            ("krita x64".into(), "krita.exe".into()),
        ]);
        assert_eq!(lookup_app(&apps, &["Обсидиан"]).as_deref(), Some("obs.exe"));
        assert_eq!(lookup_app(&apps, &["Дискорд"]).as_deref(), Some("disc.exe"));
        assert_eq!(lookup_app(&apps, &["Фигма"]).as_deref(), Some("fig.exe"));
        assert_eq!(lookup_app(&apps, &["Блендр"]).as_deref(), Some("blend.exe"));
        assert_eq!(lookup_app(&apps, &["Крита"]).as_deref(), Some("krita.exe"));
    }

    #[test]
    fn custom_games_folder_labels_resolve_russian_and_english() {
        let mut apps = Apps::new();
        apps.insert(
            clean_game_folder_name("GTA.6.Recomp-InsaneRamZes"),
            r"N:\Games\GTA.6.Recomp-InsaneRamZes\Launcher\AmericasLauncher.exe".into(),
        );
        apps.insert(
            clean_game_folder_name("Jurassic.World.Evolution.3.Premium.Edition-InsaneRamZes"),
            r"N:\Games\Jurassic.World.Evolution.3.Premium.Edition-InsaneRamZes\JWE3.exe".into(),
        );
        assert_eq!(
            lookup_app(&apps, &candidate_names("гта 6")).as_deref(),
            Some(r"N:\Games\GTA.6.Recomp-InsaneRamZes\Launcher\AmericasLauncher.exe")
        );
        assert_eq!(
            lookup_app(&apps, &candidate_names("jurassic")).as_deref(),
            Some(r"N:\Games\Jurassic.World.Evolution.3.Premium.Edition-InsaneRamZes\JWE3.exe")
        );
    }

    #[test]
    fn exact_sites_only() {
        for name in ["YouTube", "Ютуб", "https://www.youtube.com/"] {
            assert_eq!(super::known_site(name), Some("https://www.youtube.com/"));
        }
        for name in ["ют", "youtube.com.evil", "youtube.com/@other", "file://youtube.com", "Yelp"] {
            assert_eq!(super::known_site(name), None);
        }
    }

    #[test]
    fn spoken_app_names_include_store_labels() {
        for name in ["Telegram", "Телеграм", "телеграмм", "Telegram Desktop"] {
            assert!(candidate_names(name).contains(&"Telegram Desktop"));
        }
        for name in ["Paint", "Пейнт", "MS Paint", "mspaint"] {
            let names = candidate_names(name);
            assert!(names.contains(&"mspaint") && names.contains(&"Paint"));
        }
    }

    #[test]
    #[ignore = "requires an installed app matching the FREEFALL_TEST_APP abbreviation"]
    fn resolves_installed_abbreviation() {
        let query = std::env::var("FREEFALL_TEST_APP").unwrap();
        let full = std::env::var("FREEFALL_TEST_LABEL").unwrap();
        let target = resolve_open_target(&query).expect("short name");
        assert_eq!(Some(target), resolve_open_target(&full));
    }

    #[test]
    #[ignore = "requires Telegram Desktop and Paint installed from Microsoft Store"]
    fn installed_store_apps_resolve_without_running_windows() {
        for name in ["Телеграм", "Paint"] {
            let mut apps = Apps::new();
            collect_packages(&mut apps);
            let target = lookup_app(&apps, &candidate_names(name)).expect(name);
            assert!(target.starts_with("shell:AppsFolder\\"));
            assert!(resolve_open_target(name).is_some());
        }
    }

    #[test]
    #[ignore = "manually launch installed Paint and Telegram Desktop"]
    fn launch_installed_apps() {
        let mut input = WindowsInput::new().unwrap();
        input.open_app("Телеграм").unwrap();
        input.open_app("Paint").unwrap();
    }

    #[test]
    fn resolves_builtin_windows_apps_and_russian_aliases() {
        assert!(resolve_open_target("notepad").is_some());
        assert!(resolve_open_target("браузер").is_some());
        assert!(resolve_open_target("msedge").is_some());
        assert!(resolve_open_target("definitely-nonexistent-app-xyz-999").is_none());
        assert!(resolve_open_target("https://evil.example").is_none());
    }
}

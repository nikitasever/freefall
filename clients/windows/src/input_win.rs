//! Foreground-only SendInput backend. It is intentionally unavailable in
//! background mode: those actions must use the target's UI Automation APIs.

use std::mem::size_of;
use std::thread;
use std::time::Duration;

use freefall_client_core::backend::Input;
use freefall_client_core::plan::PlannedEvent;
use freefall_client_core::privacy::{ProcessProbe, TargetBinding};
use freefall_client_core::protocol::Mode;
use freefall_client_core::safety::UserEvent;
use windows::Win32::Foundation::HWND;
use windows::Win32::UI::Input::KeyboardAndMouse::{
    GetAsyncKeyState, GetKeyboardLayout, INPUT, INPUT_0, INPUT_KEYBOARD, INPUT_MOUSE,
    KEYBD_EVENT_FLAGS, KEYBDINPUT, MOUSE_EVENT_FLAGS, MOUSEINPUT, SendInput, VIRTUAL_KEY,
    VkKeyScanExW,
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
    mouse_held: bool,
}

impl WindowsInput {
    pub fn new() -> Result<Self, String> {
        Ok(Self {
            monitor: UserInputMonitor::start()?,
            mouse_held: false,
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
                        dwExtraInfo: freefall_client_core::safety::EVENT_TAG as usize,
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
                        dwExtraInfo: freefall_client_core::safety::EVENT_TAG as usize,
                    },
                },
            },
            Record::Sleep { .. } => return None,
        };
        Some(input)
    }
}

impl Input for WindowsInput {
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
        let raw_records =
            keys::records_with_layout(events, screen, |ch| Self::layout_key(ch, thread))?;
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
        let ev = self.monitor.poll()?;
        if ev.is_some() {
            self.mouse_held = false;
        }
        Ok(ev)
    }

    fn open_app(&mut self, name: &str) -> Result<&'static str, String> {
        let target = resolve_open_target(name)
            .ok_or_else(|| "open_not_found: no app or folder by that name".to_string())?;
        let mut wide: Vec<u16> = target.encode_utf16().collect();
        wide.push(0);
        let hinst = unsafe {
            ShellExecuteW(
                None,
                PCWSTR::null(),
                PCWSTR(wide.as_ptr()),
                PCWSTR::null(),
                PCWSTR::null(),
                SW_SHOW,
            )
        };
        if (hinst.0 as usize) <= 32 {
            return Err("open_failed: could not open that app".into());
        }
        Ok("shell-execute")
    }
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
        "блокнот" => vec!["notepad"],
        "калькулятор" => vec!["calc"],
        "проводник" => vec!["explorer"],
        "терминал" => vec!["wt", "powershell", "cmd"],
        _ => vec![trimmed],
    }
}

fn find_in_start_menu(dir: &std::path::Path, stem_lower: &str, depth: usize) -> Option<String> {
    if depth > 3 || !dir.is_dir() {
        return None;
    }
    let entries = std::fs::read_dir(dir).ok()?;
    for entry in entries.flatten() {
        let path = entry.path();
        if path.is_dir() {
            if let Some(found) = find_in_start_menu(&path, stem_lower, depth + 1) {
                return Some(found);
            }
            continue;
        }
        let Some(ext) = path.extension().and_then(|e| e.to_str()) else {
            continue;
        };
        if !ext.eq_ignore_ascii_case("lnk") {
            continue;
        }
        let Some(file_stem) = path.file_stem().and_then(|s| s.to_str()) else {
            continue;
        };
        let s_low = file_stem.to_lowercase();
        if s_low == stem_lower || s_low == format!("{stem_lower}.exe") {
            return Some(path.to_string_lossy().into_owned());
        }
    }
    None
}

fn resolve_open_target(name: &str) -> Option<String> {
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
    let start_roots: Vec<std::path::PathBuf> = ["APPDATA", "ProgramData"]
        .iter()
        .filter_map(std::env::var_os)
        .map(|b| std::path::PathBuf::from(b).join("Microsoft\\Windows\\Start Menu\\Programs"))
        .collect();

    for cand in candidate_names(trimmed) {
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
        let stem_lower = stem.to_lowercase();
        for root in &start_roots {
            if let Some(lnk) = find_in_start_menu(root, &stem_lower, 0) {
                return Some(lnk);
            }
        }
    }
    None
}

impl WindowsInput {
    fn send(inputs: &[INPUT], target: Option<TargetBinding>) -> Result<(), String> {
        if inputs.is_empty() {
            return Ok(());
        }
        Self::foreground(target)?;
        Self::modifiers_released()?;
        let sent = unsafe { SendInput(inputs, size_of::<INPUT>() as i32) };
        if sent as usize != inputs.len() {
            return Err(format!(
                "input: SendInput accepted {sent} of {} events",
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
    fn resolves_builtin_windows_apps_and_russian_aliases() {
        assert!(resolve_open_target("notepad").is_some());
        assert!(resolve_open_target("браузер").is_some());
        assert!(resolve_open_target("msedge").is_some());
        assert!(resolve_open_target("definitely-nonexistent-app-xyz-999").is_none());
        assert!(resolve_open_target("https://evil.example").is_none());
    }
}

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
use windows::Win32::UI::WindowsAndMessaging::{
    GetForegroundWindow, GetSystemMetrics, GetWindowThreadProcessId, SM_CXVIRTUALSCREEN,
    SM_CYVIRTUALSCREEN, SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN,
};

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

//! Listen-only low-level hooks for user takeover and the double-Esc stop.

use std::cell::RefCell;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, Receiver, SyncSender, TryRecvError, TrySendError};
use std::thread::{self, JoinHandle};
use std::time::Instant;

use freefall_client_core::safety::{UserEvent, UserEventKind};
use windows::Win32::Foundation::{GetLastError, HINSTANCE, LPARAM, LRESULT, WPARAM};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::System::Threading::GetCurrentThreadId;
use windows::Win32::UI::Input::KeyboardAndMouse::VK_ESCAPE;
use windows::Win32::UI::WindowsAndMessaging::{
    CallNextHookEx, GetMessageW, KBDLLHOOKSTRUCT, MSG, MSLLHOOKSTRUCT, PEEK_MESSAGE_REMOVE_TYPE,
    PeekMessageW, PostThreadMessageW, SetWindowsHookExW, UnhookWindowsHookEx, WH_KEYBOARD_LL,
    WH_MOUSE_LL, WM_KEYDOWN, WM_KEYUP, WM_LBUTTONDOWN, WM_LBUTTONUP, WM_MBUTTONDOWN, WM_MBUTTONUP,
    WM_MOUSEHWHEEL, WM_MOUSEMOVE, WM_MOUSEWHEEL, WM_QUIT, WM_RBUTTONDOWN, WM_RBUTTONUP,
    WM_SYSKEYDOWN, WM_SYSKEYUP, WM_XBUTTONDOWN, WM_XBUTTONUP,
};

thread_local! {
    static EVENT_SENDER: RefCell<Option<SyncSender<HookMessage>>> = const { RefCell::new(None) };
    static EVENT_OVERFLOW: RefCell<Option<Arc<AtomicBool>>> = const { RefCell::new(None) };
    static STARTED_AT: RefCell<Option<Instant>> = const { RefCell::new(None) };
    static LAST_MOUSE_MOVE: RefCell<Option<Instant>> = const { RefCell::new(None) };
}

pub struct UserInputMonitor {
    events: Receiver<HookMessage>,
    overflow: Arc<AtomicBool>,
    thread_id: u32,
    thread: Option<JoinHandle<()>>,
}

enum HookMessage {
    Event(UserEvent),
    Failure(String),
}

impl UserInputMonitor {
    pub fn start() -> Result<Self, String> {
        let (events_tx, events) = mpsc::sync_channel(4096);
        let (ready_tx, ready_rx) = mpsc::sync_channel(1);
        let overflow = Arc::new(AtomicBool::new(false));
        let thread_overflow = overflow.clone();
        let thread = thread::Builder::new()
            .name("freefall-windows-input-monitor".into())
            .spawn(move || {
                if let Err(error) = run_hooks(events_tx.clone(), thread_overflow, &ready_tx) {
                    let _ = events_tx.try_send(HookMessage::Failure(error.clone()));
                    let _ = ready_tx.send(Err(error));
                }
            })
            .map_err(|error| format!("input monitor: could not start hook thread: {error}"))?;
        let thread_id = match ready_rx.recv_timeout(std::time::Duration::from_secs(3)) {
            Ok(Ok(thread_id)) => thread_id,
            Ok(Err(error)) => {
                let _ = thread.join();
                return Err(error);
            }
            Err(error) => {
                return Err(format!("input monitor: hook startup timed out: {error}"));
            }
        };
        Ok(Self {
            events,
            overflow,
            thread_id,
            thread: Some(thread),
        })
    }

    pub fn poll(&self) -> Result<Option<UserEvent>, String> {
        if self.overflow.swap(false, Ordering::Relaxed) {
            return Err("input monitor: event queue overflowed; stopping for safety".into());
        }
        match self.events.try_recv() {
            Ok(HookMessage::Event(event)) => Ok(Some(event)),
            Ok(HookMessage::Failure(error)) => Err(error),
            Err(TryRecvError::Empty) => Ok(None),
            Err(TryRecvError::Disconnected) => {
                Err("input monitor: hook thread exited unexpectedly".into())
            }
        }
    }
}

impl Drop for UserInputMonitor {
    fn drop(&mut self) {
        let _ = unsafe { PostThreadMessageW(self.thread_id, WM_QUIT, WPARAM(0), LPARAM(0)) };
        if let Some(thread) = self.thread.take() {
            let _ = thread.join();
        }
    }
}

fn run_hooks(
    events: SyncSender<HookMessage>,
    overflow: Arc<AtomicBool>,
    ready: &mpsc::SyncSender<Result<u32, String>>,
) -> Result<(), String> {
    unsafe {
        let mut msg = MSG::default();
        let _ = PeekMessageW(&mut msg, None, 0, 0, PEEK_MESSAGE_REMOVE_TYPE(0));
        EVENT_SENDER.with(|sender| *sender.borrow_mut() = Some(events));
        EVENT_OVERFLOW.with(|slot| *slot.borrow_mut() = Some(overflow));
        STARTED_AT.with(|started| *started.borrow_mut() = Some(Instant::now()));
        let module = GetModuleHandleW(None)
            .map_err(|error| format!("input monitor: GetModuleHandleW: {error}"))?;
        let module = HINSTANCE(module.0);
        let keyboard = SetWindowsHookExW(WH_KEYBOARD_LL, Some(keyboard_proc), Some(module), 0)
            .map_err(|error| format!("input monitor: keyboard hook: {error}"))?;
        let mouse = match SetWindowsHookExW(WH_MOUSE_LL, Some(mouse_proc), Some(module), 0) {
            Ok(mouse) => mouse,
            Err(error) => {
                let _ = UnhookWindowsHookEx(keyboard);
                EVENT_SENDER.with(|sender| *sender.borrow_mut() = None);
                return Err(format!("input monitor: mouse hook: {error}"));
            }
        };
        let thread_id = GetCurrentThreadId();
        if ready.send(Ok(thread_id)).is_err() {
            let _ = UnhookWindowsHookEx(keyboard);
            let _ = UnhookWindowsHookEx(mouse);
            return Ok(());
        }
        loop {
            let result = GetMessageW(&mut msg, None, 0, 0);
            if result.0 == 0 {
                break;
            }
            if result.0 == -1 {
                let _ = UnhookWindowsHookEx(keyboard);
                let _ = UnhookWindowsHookEx(mouse);
                EVENT_SENDER.with(|sender| *sender.borrow_mut() = None);
                return Err(format!("input monitor: message loop: {:?}", GetLastError()));
            }
        }
        let _ = UnhookWindowsHookEx(keyboard);
        let _ = UnhookWindowsHookEx(mouse);
        EVENT_SENDER.with(|sender| *sender.borrow_mut() = None);
    }
    Ok(())
}

fn timestamp() -> f64 {
    STARTED_AT.with(|started| {
        started
            .borrow()
            .map(|instant| instant.elapsed().as_secs_f64())
            .unwrap_or_default()
    })
}

fn send(kind: UserEventKind, tag: usize) {
    EVENT_SENDER.with(|sender| {
        if let Some(sender) = sender.borrow().as_ref() {
            let event = UserEvent {
                kind,
                tag: tag as i64,
                t: timestamp(),
            };
            match sender.try_send(HookMessage::Event(event)) {
                Ok(()) | Err(TrySendError::Disconnected(_)) => {}
                Err(TrySendError::Full(_)) => EVENT_OVERFLOW.with(|overflow| {
                    if let Some(overflow) = overflow.borrow().as_ref() {
                        overflow.store(true, Ordering::Relaxed);
                    }
                }),
            }
        }
    });
}

unsafe extern "system" fn keyboard_proc(code: i32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    if code >= 0 {
        let message = wparam.0 as u32;
        if matches!(message, WM_KEYDOWN | WM_SYSKEYDOWN | WM_KEYUP | WM_SYSKEYUP) {
            let info = unsafe { &*(lparam.0 as *const KBDLLHOOKSTRUCT) };
            let kind = if matches!(message, WM_KEYDOWN | WM_SYSKEYDOWN) {
                UserEventKind::KeyDown {
                    escape: info.vkCode == VK_ESCAPE.0 as u32,
                }
            } else {
                UserEventKind::KeyUp
            };
            send(kind, info.dwExtraInfo);
        }
    }
    unsafe { CallNextHookEx(None, code, wparam, lparam) }
}

unsafe extern "system" fn mouse_proc(code: i32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    if code >= 0 {
        let message = wparam.0 as u32;
        let info = unsafe { &*(lparam.0 as *const MSLLHOOKSTRUCT) };
        let kind = match message {
            WM_LBUTTONDOWN | WM_RBUTTONDOWN | WM_MBUTTONDOWN | WM_XBUTTONDOWN => {
                Some(UserEventKind::MouseDown)
            }
            WM_LBUTTONUP | WM_RBUTTONUP | WM_MBUTTONUP | WM_XBUTTONUP => {
                Some(UserEventKind::MouseUp)
            }
            WM_MOUSEMOVE if should_send_mouse_move() => Some(UserEventKind::MouseMove),
            WM_MOUSEWHEEL | WM_MOUSEHWHEEL => Some(UserEventKind::Scroll),
            _ => None,
        };
        if let Some(kind) = kind {
            send(kind, info.dwExtraInfo);
        }
    }
    unsafe { CallNextHookEx(None, code, wparam, lparam) }
}

fn should_send_mouse_move() -> bool {
    let now = Instant::now();
    LAST_MOUSE_MOVE.with(|last| {
        let mut last = last.borrow_mut();
        if last.is_some_and(|previous| now.duration_since(previous).as_millis() < 10) {
            return false;
        }
        *last = Some(now);
        true
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hook_event_timestamp_is_monotonic() {
        let start = Instant::now();
        STARTED_AT.with(|slot| *slot.borrow_mut() = Some(start));
        let first = timestamp();
        std::thread::sleep(std::time::Duration::from_millis(1));
        assert!(timestamp() >= first);
        STARTED_AT.with(|slot| *slot.borrow_mut() = None);
    }
}

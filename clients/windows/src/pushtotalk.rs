//! Push-to-talk microphone capture for the native Windows client.
//!
//! Hold a key, speak, release: [`record_until_released`] returns exactly what
//! `freefall_client_core::session::Client::send_audio` takes — PCM16
//! little-endian 24 kHz mono — so it plugs into the same voice path a WAV file
//! or `--voice` already uses. The samples come from [`crate::mic`]'s streaming
//! capture (shared mode; nothing is claimed exclusively) and are converted
//! through `freefall_client_core::audio`, so every source is indistinguishable
//! to the brain.
//!
//! The hold key is watched with a *listen-only* low-level keyboard hook
//! (`SetWindowsHookExW(WH_KEYBOARD_LL, ...)`, the same mechanism
//! `input_monitor` uses) on the calling thread; the record loop pumps that
//! thread's messages so the hook sees the release. **The hook can never
//! swallow input**: its single return value is the result of
//! [`CallNextHookEx`], which forwards every event to the next hook in the
//! chain and, through it, to the focused application. A low-level hook eats a
//! keystroke only by returning non-zero without chaining it on, and no path in
//! [`keyboard_proc`] does that — whatever the user types while holding the key
//! still arrives where they typed it.
//!
//! Recording starts at the hold key's press — or immediately when the key is
//! already down when recording begins — and stops at its release; autorepeats
//! of a held key count as "still held", never as a new press. A recording can
//! never be longer than `max_seconds`, hard-capped at
//! [`MAX_RECORD_SECONDS`][crate::mic::MAX_RECORD_SECONDS] like every other
//! source. If the hook cannot be installed, the microphone fails, or the key
//! is not released in time, a clear error is returned and nothing is left
//! behind: the hook is unhooked and the capture device is stopped by `Drop` on
//! every exit path, no separate thread is created, and no timers exist at all
//! (the cap is checked against an `Instant` deadline).
//!
//! Nothing here writes audio to disk or sends it anywhere: the samples go to
//! the caller and stop.

use std::cell::{Cell, RefCell};
use std::collections::VecDeque;
use std::time::{Duration, Instant};

use windows::Win32::Foundation::{HINSTANCE, LPARAM, LRESULT, WPARAM};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::UI::Input::KeyboardAndMouse::GetAsyncKeyState;
use windows::Win32::UI::WindowsAndMessaging::{
    CallNextHookEx, DispatchMessageW, HHOOK, KBDLLHOOKSTRUCT, MSG, PEEK_MESSAGE_REMOVE_TYPE,
    PM_REMOVE, PeekMessageW, SetWindowsHookExW, TranslateMessage, UnhookWindowsHookEx,
    WH_KEYBOARD_LL, WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP,
};

use freefall_client_core::audio;
use freefall_client_core::backend::VoiceCapture;

use crate::mic::{self, MAX_RECORD_SECONDS, MIN_RECORD_SECONDS, MicStream};

/// How often the record loop pumps messages and drains the microphone.
const POLL_INTERVAL: Duration = Duration::from_millis(10);

/// The default hold key: **F24** (`VK_F24`, `0x87`), the same value the CLI
/// uses for `--push-to-talk`.
///
/// F24 never appears in normal typing and no common global hotkey claims it,
/// so holding it cannot collide with the task on screen. This is a plain
/// constant, not a lock-in: pass any other virtual-key code to
/// [`record_until_released`] (the CLI's `--push-to-talk-key` names them) and
/// the whole feature follows that key instead.
pub const DEFAULT_HOLD_KEY: u32 = freefall_client_core::runner::DEFAULT_PUSH_TO_TALK_KEY;

/// A physical event on the hold key, as the keyboard hook reports it.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum HoldEvent {
    /// The key went down. A key that is held down repeats: every autorepeat
    /// arrives as another [`HoldEvent::Down`] and counts as "still held", not
    /// as a new press.
    Down,
    /// The key came up.
    Up,
}

/// Why a push-to-talk attempt ended.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum HoldEnd {
    /// The hold key was released after going down: the recording is complete.
    Released,
    /// The time limit passed while the hold key was still down.
    TimedOut,
    /// The time limit passed and the hold key never went down.
    NeverPressed,
}

/// What the record loop should do after feeding the tracker.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum HoldStep {
    /// Keep waiting: the hold key has not gone down yet.
    Waiting,
    /// The key just went down: start capturing.
    Start,
    /// The key is still held (autorepeat): keep capturing.
    Continue,
    /// Stop: [`HoldEnd`] says why.
    Stop(HoldEnd),
}

/// The phase of one push-to-talk attempt.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum HoldPhase {
    /// The hold key has not been seen down yet.
    WaitingForPress,
    /// The hold key is down: capture.
    Holding,
    /// The attempt is over.
    Finished(HoldEnd),
}

/// Pure push-to-talk key state machine: press, autorepeat, release and the
/// deadline, with no keyboard, clock or microphone of its own.
///
/// This is the whole decision core of [`capture_until_released`], kept free of
/// Windows so it can be tested without a keyboard.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct HoldTracker {
    phase: HoldPhase,
    presses: u32,
    repeats: u32,
    stray_releases: u32,
}

impl HoldTracker {
    /// Start an attempt. `already_down` is what the keyboard reports at the
    /// very beginning: a key pressed before recording began counts as held,
    /// not as a new press.
    pub fn new(already_down: bool) -> Self {
        Self {
            phase: if already_down {
                HoldPhase::Holding
            } else {
                HoldPhase::WaitingForPress
            },
            presses: 0,
            repeats: 0,
            stray_releases: 0,
        }
    }

    /// The current phase.
    pub fn phase(&self) -> HoldPhase {
        self.phase
    }

    /// Feed one hook event and say what the record loop should do.
    pub fn on_event(&mut self, event: HoldEvent) -> HoldStep {
        match (self.phase, event) {
            (HoldPhase::WaitingForPress, HoldEvent::Down) => {
                self.phase = HoldPhase::Holding;
                self.presses += 1;
                HoldStep::Start
            }
            (HoldPhase::WaitingForPress, HoldEvent::Up) => {
                // A release without a press is a stray event (the key came up
                // before the hook was watching, or was never ours): ignore it
                // and keep waiting.
                self.stray_releases += 1;
                HoldStep::Waiting
            }
            (HoldPhase::Holding, HoldEvent::Down) => {
                // A held key repeats: still held, never a second press.
                self.repeats += 1;
                HoldStep::Continue
            }
            (HoldPhase::Holding, HoldEvent::Up) => {
                self.phase = HoldPhase::Finished(HoldEnd::Released);
                HoldStep::Stop(HoldEnd::Released)
            }
            (HoldPhase::Finished(end), _) => HoldStep::Stop(end),
        }
    }

    /// Feed the deadline. Terminal: once finished, neither the deadline nor a
    /// late event can restart the attempt.
    pub fn on_deadline(&mut self) -> HoldStep {
        match self.phase {
            HoldPhase::WaitingForPress => {
                self.phase = HoldPhase::Finished(HoldEnd::NeverPressed);
                HoldStep::Stop(HoldEnd::NeverPressed)
            }
            HoldPhase::Holding => {
                self.phase = HoldPhase::Finished(HoldEnd::TimedOut);
                HoldStep::Stop(HoldEnd::TimedOut)
            }
            HoldPhase::Finished(end) => HoldStep::Stop(end),
        }
    }

    /// Presses observed since the attempt started; a key already down at the
    /// start is held, not pressed, so it is not counted.
    pub fn presses(&self) -> u32 {
        self.presses
    }

    /// Autorepeats counted while the key was held.
    pub fn repeats(&self) -> u32 {
        self.repeats
    }

    /// Releases seen while nothing was held.
    pub fn stray_releases(&self) -> u32 {
        self.stray_releases
    }
}

thread_local! {
    /// The key the hook watches. The callback runs on the record loop's own
    /// thread while it pumps messages, so thread-local state is all the hook
    /// and the loop need to share.
    static HOLD_KEY: Cell<u32> = const { Cell::new(0) };
    static HOLD_EVENTS: RefCell<Option<VecDeque<HoldEvent>>> = const { RefCell::new(None) };
}

/// The listen-only keyboard hook, unhooked by [`Drop`] on every exit path.
struct HoldKeyHook {
    handle: HHOOK,
}

impl HoldKeyHook {
    /// Install `WH_KEYBOARD_LL` on the calling thread for `key`.
    fn install(key: u32) -> Result<Self, String> {
        unsafe {
            // Force the thread's message queue into existence before the hook
            // can deliver events to it (the same trick `input_monitor` uses).
            let mut msg = MSG::default();
            let _ = PeekMessageW(&mut msg, None, 0, 0, PEEK_MESSAGE_REMOVE_TYPE(0));
            HOLD_KEY.with(|slot| slot.set(key));
            HOLD_EVENTS.with(|slot| *slot.borrow_mut() = Some(VecDeque::new()));
            let module = GetModuleHandleW(None)
                .map_err(|error| format!("push-to-talk: GetModuleHandleW: {error}"))?;
            let module = HINSTANCE(module.0);
            match SetWindowsHookExW(WH_KEYBOARD_LL, Some(keyboard_proc), Some(module), 0) {
                Ok(handle) => Ok(Self { handle }),
                Err(error) => {
                    HOLD_EVENTS.with(|slot| *slot.borrow_mut() = None);
                    Err(format!(
                        "push-to-talk: could not install the hold-key hook: {}",
                        error.message()
                    ))
                }
            }
        }
    }

    /// The events the hook saw since the last drain.
    fn drain() -> Vec<HoldEvent> {
        HOLD_EVENTS.with(|slot| {
            slot.borrow_mut()
                .as_mut()
                .map(|queue| queue.drain(..).collect())
                .unwrap_or_default()
        })
    }
}

impl Drop for HoldKeyHook {
    fn drop(&mut self) {
        unsafe {
            let _ = UnhookWindowsHookEx(self.handle);
        }
        HOLD_EVENTS.with(|slot| *slot.borrow_mut() = None);
        HOLD_KEY.with(|slot| slot.set(0));
    }
}

/// The hook callback. Listen-only by construction: every path — including
/// `code < 0`, foreign keys and unhandled messages — falls through to the one
/// final [`CallNextHookEx`] and returns *its* result. Swallowing a keystroke
/// would require returning non-zero without chaining it on; this function has
/// no such return, so the focused application always sees every key.
unsafe extern "system" fn keyboard_proc(code: i32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    if code >= 0 {
        let event = match wparam.0 as u32 {
            WM_KEYDOWN | WM_SYSKEYDOWN => Some(HoldEvent::Down),
            WM_KEYUP | WM_SYSKEYUP => Some(HoldEvent::Up),
            _ => None,
        };
        if let Some(event) = event {
            let info = unsafe { &*(lparam.0 as *const KBDLLHOOKSTRUCT) };
            let tracked = HOLD_KEY.with(|slot| slot.get());
            if info.vkCode == tracked {
                HOLD_EVENTS.with(|slot| {
                    if let Some(queue) = slot.borrow_mut().as_mut() {
                        queue.push_back(event);
                    }
                });
            }
        }
    }
    unsafe { CallNextHookEx(None, code, wparam, lparam) }
}

/// Pump the calling thread's message queue. A low-level hook only sees
/// keyboard events while its installing thread retrieves messages, so the
/// record loop runs this while it waits; [`keyboard_proc`] runs inside
/// `PeekMessageW`. There are no windows on this thread, so the translate and
/// dispatch are no-ops outside the hook's own delivery.
fn pump_messages() {
    unsafe {
        let mut msg = MSG::default();
        while PeekMessageW(&mut msg, None, 0, 0, PM_REMOVE).as_bool() {
            let _ = TranslateMessage(&msg);
            let _ = DispatchMessageW(&msg);
        }
    }
}

/// Whether the keyboard reports `key` down right now, so a key held before
/// recording began counts as held instead of waiting for a fresh press.
fn key_is_down(key: u32) -> bool {
    let state = unsafe { GetAsyncKeyState(key as i32) };
    state as u16 & 0x8000 != 0
}

/// Record while `key` is held down (push-to-talk) and stop at its release.
///
/// Returns the clip as PCM16 little-endian 24 kHz mono, ready for
/// `Client::send_audio`. See [`capture_until_released`] for the full
/// behaviour and the error contract.
pub fn record_until_released(key: u32, max_seconds: u32) -> Result<Vec<u8>, String> {
    Ok(capture_until_released(key, max_seconds)?.pcm)
}

/// [`record_until_released`] with the capture context
/// [`VoiceIn::record`][freefall_client_core::backend::VoiceIn::record] reports:
/// which device, its mix format, and the signal levels.
///
/// * Capture starts at the hold key's press, or immediately when `key` is
///   already down; autorepeats are "still held"; the release stops capture.
/// * `max_seconds` is clamped to 1..=120 and can never be exceeded; a key
///   that is never released (or never pressed) hits the limit and is reported
///   as an error rather than recording without end.
/// * Any failure — hook installation, microphone, capture stream — returns a
///   clear error with no hook, thread, device or timer left behind.
pub fn capture_until_released(key: u32, max_seconds: u32) -> Result<VoiceCapture, String> {
    let max_seconds = max_seconds.clamp(MIN_RECORD_SECONDS, MAX_RECORD_SECONDS);
    let mut tracker = HoldTracker::new(key_is_down(key));
    let deadline = Instant::now() + Duration::from_secs(u64::from(max_seconds));
    // RAII: dropping the hook on any exit path unhooks it and clears the queue.
    let _hook = HoldKeyHook::install(key)?;
    // RAII: dropping the stream stops capture and releases the device.
    let mut stream: Option<MicStream> = None;
    let mut mono: Vec<f32> = Vec::new();
    let mut end: Option<HoldEnd> = None;

    while end.is_none() {
        pump_messages();
        let events = HoldKeyHook::drain();
        let idle = events.is_empty();
        for event in events {
            let step = tracker.on_event(event);
            // Open the microphone at the press itself, so even a quick
            // press-and-release is captured and nothing before the press is.
            if stream.is_none() && tracker.phase() == HoldPhase::Holding {
                stream = Some(mic::open_default()?);
            }
            if let HoldStep::Stop(reason) = step {
                end = Some(reason);
                break;
            }
        }
        if end.is_none()
            && Instant::now() >= deadline
            && let HoldStep::Stop(reason) = tracker.on_deadline()
        {
            end = Some(reason);
        }
        if end.is_none() {
            // The key was already down when the attempt started: begin now.
            if stream.is_none() && tracker.phase() == HoldPhase::Holding {
                stream = Some(mic::open_default()?);
            }
            if let Some(stream) = stream.as_mut() {
                mono.extend_from_slice(&stream.pull()?);
            }
        }
        if idle {
            std::thread::sleep(POLL_INTERVAL);
        }
    }

    // The release can land between two pulls: drain the tail before the
    // device goes away so the end of the utterance is not lost.
    if end == Some(HoldEnd::Released)
        && let Some(stream) = stream.as_mut()
    {
        mono.extend_from_slice(&stream.pull()?);
    }
    let (format, label) = match stream.as_ref() {
        Some(stream) => (Some(stream.format()), stream.label().to_string()),
        None => (None, String::new()),
    };
    // Release the device before anything is reported, on every path.
    if let Some(stream) = stream.take() {
        let _ = stream.close();
    }

    match end {
        Some(HoldEnd::Released) => {}
        Some(HoldEnd::TimedOut) => {
            return Err(format!(
                "push-to-talk: the hold key was not released within {max_seconds} s"
            ));
        }
        Some(HoldEnd::NeverPressed) | None => {
            return Err(format!(
                "push-to-talk: the hold key was never pressed within {max_seconds} s"
            ));
        }
    }

    let Some(format) = format else {
        return Err("push-to-talk: no audio was captured before the key was released".into());
    };
    if mono.is_empty() {
        return Err("push-to-talk: no audio was captured before the key was released".into());
    }
    // Hard cap: the clip can never exceed `max_seconds` or the brain's 120 s.
    mono.truncate(format.rate as usize * max_seconds as usize);

    let pcm = audio::f32_to_24k_mono(&mono, 1, format.rate)?;
    let (peak, rms) = mic::levels(&mono);
    Ok(VoiceCapture {
        pcm,
        device: label,
        source_rate: format.rate,
        source_channels: format.channels,
        peak,
        rms,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn press_then_release_starts_and_finishes_the_recording() {
        let mut tracker = HoldTracker::new(false);
        assert_eq!(tracker.phase(), HoldPhase::WaitingForPress);
        assert_eq!(tracker.on_event(HoldEvent::Down), HoldStep::Start);
        assert_eq!(tracker.phase(), HoldPhase::Holding);
        assert_eq!(
            tracker.on_event(HoldEvent::Up),
            HoldStep::Stop(HoldEnd::Released)
        );
        assert_eq!(tracker.phase(), HoldPhase::Finished(HoldEnd::Released));
        assert_eq!(tracker.presses(), 1);
        assert_eq!(tracker.repeats(), 0);
        assert_eq!(tracker.stray_releases(), 0);
    }

    #[test]
    fn autorepeats_count_as_still_held_not_as_new_presses() {
        let mut tracker = HoldTracker::new(false);
        assert_eq!(tracker.on_event(HoldEvent::Down), HoldStep::Start);
        for _ in 0..5 {
            assert_eq!(tracker.on_event(HoldEvent::Down), HoldStep::Continue);
        }
        assert_eq!(tracker.presses(), 1, "one press, however often the key repeats");
        assert_eq!(tracker.repeats(), 5);
        assert_eq!(
            tracker.on_event(HoldEvent::Up),
            HoldStep::Stop(HoldEnd::Released)
        );
    }

    #[test]
    fn a_release_without_a_press_is_ignored() {
        let mut tracker = HoldTracker::new(false);
        assert_eq!(tracker.on_event(HoldEvent::Up), HoldStep::Waiting);
        assert_eq!(tracker.phase(), HoldPhase::WaitingForPress);
        assert_eq!(tracker.stray_releases(), 1);
        // A later press still works.
        assert_eq!(tracker.on_event(HoldEvent::Down), HoldStep::Start);
    }

    #[test]
    fn a_key_already_down_when_recording_starts_counts_as_held() {
        let mut tracker = HoldTracker::new(true);
        assert_eq!(tracker.phase(), HoldPhase::Holding);
        assert_eq!(tracker.presses(), 0, "held, not pressed");
        assert_eq!(tracker.on_event(HoldEvent::Down), HoldStep::Continue);
        assert_eq!(tracker.repeats(), 1);
        assert_eq!(
            tracker.on_event(HoldEvent::Up),
            HoldStep::Stop(HoldEnd::Released)
        );
    }

    #[test]
    fn the_deadline_ends_a_held_key_and_a_missing_press_differently() {
        let mut holding = HoldTracker::new(false);
        holding.on_event(HoldEvent::Down);
        assert_eq!(holding.on_deadline(), HoldStep::Stop(HoldEnd::TimedOut));
        assert_eq!(holding.phase(), HoldPhase::Finished(HoldEnd::TimedOut));

        let mut waiting = HoldTracker::new(false);
        assert_eq!(waiting.on_deadline(), HoldStep::Stop(HoldEnd::NeverPressed));
        // The end is terminal: neither the deadline nor a late key can
        // restart the attempt.
        assert_eq!(waiting.on_deadline(), HoldStep::Stop(HoldEnd::NeverPressed));
        assert_eq!(
            waiting.on_event(HoldEvent::Down),
            HoldStep::Stop(HoldEnd::NeverPressed)
        );
    }

    #[test]
    fn the_default_hold_key_is_the_cli_default() {
        const { assert!(DEFAULT_HOLD_KEY == freefall_client_core::runner::DEFAULT_PUSH_TO_TALK_KEY) };
    }
}

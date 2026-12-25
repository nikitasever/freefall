//! The OS seams. Each client implements these for its platform; `fakes`
//! implements them for tests on any OS.

use crate::plan::PlannedEvent;
use crate::privacy::{AxNode, CapturePlan, ProcessProbe, TargetBinding, WindowInfo};
use crate::protocol::{AxElement, DisplayInfo, Mode};
use crate::safety::UserEvent;

/// One encoded frame.
#[derive(Debug, Clone)]
pub struct Frame {
    pub jpeg: Vec<u8>,
    pub width: u32,
    pub height: u32,
    /// The process the pixels came from: Some(binding) for a Private-mode
    /// frame built only from that process's windows, None for full screen.
    pub owner: Option<TargetBinding>,
}

pub trait Capture {
    fn displays(&self) -> Vec<DisplayInfo>;
    /// `[x, y, w, h]` of a display in global points.
    fn display_bounds(&self, display: u32) -> Option<[f64; 4]>;
    /// Top-level windows with their owning process (for Private mode).
    fn windows(&self) -> Vec<WindowInfo>;
    /// Capture what `plan` allows: its region, masked to `plan.keep` when set.
    /// Windows: Windows.Graphics.Capture (per window in Private mode).
    /// Linux: X11 per-window capture, or the ScreenCast portal on Wayland.
    fn grab(&mut self, display: u32, plan: &CapturePlan) -> Result<Frame, String>;
}

#[derive(Debug, Clone, PartialEq)]
pub enum AxAction {
    Press,
    Focus,
    Insert(String),
}

pub trait Accessibility {
    /// The bound target's accessibility tree, rects in pixels of the frame
    /// that shows `region` at `frame` size. Reads only that process.
    /// Windows: UI Automation. Linux: AT-SPI.
    fn tree(
        &mut self,
        target: TargetBinding,
        region: [f64; 4],
        frame: [u32; 2],
    ) -> Result<Vec<AxNode>, String>;
    /// Act on an element without the pointer (invoke, focus, set value).
    /// Returns the `observed.via` value: ax-press, ax-focus, ax-insert, ax-value.
    fn act(
        &mut self,
        target: TargetBinding,
        element: &AxElement,
        action: &AxAction,
    ) -> Result<&'static str, String>;
}

pub trait Input {
    /// Fail closed if the platform cannot check for foreground conflicts.
    fn background_ready(&self, _target: TargetBinding) -> bool {
        false
    }
    fn paint(&mut self, _hwnd: i64, _events: &[PlannedEvent]) -> Result<&'static str, String> {
        Err("Paint strokes require the Windows client".into())
    }
    /// `input_backend` in session.create.
    fn name(&self) -> &'static str;
    /// Post events. Background mode delivers to `target` only (no pointer
    /// takeover); drive mode posts system input. Returns `observed.via`.
    fn post(
        &mut self,
        events: &[PlannedEvent],
        mode: Mode,
        target: Option<TargetBinding>,
    ) -> Result<&'static str, String>;
    /// Poll user-originated input for interruption or the emergency stop.
    fn poll_user_event(&mut self) -> Result<Option<UserEvent>, String> {
        Ok(None)
    }
    /// Request a minimized launch while another job owns the pointer.
    fn open_inactive(&mut self, _name: &str) -> Result<&'static str, String> {
        Err("inactive launch unavailable".into())
    }
    /// Launch or bring forward an application or folder (`open "name"`).
    fn open_app(&mut self, _name: &str) -> Result<&'static str, String> {
        Err("open_not_found: opening apps is not supported on this backend".into())
    }
}

/// Live microphone stream: pulls available audio already converted to
/// PCM16 little-endian 24 kHz mono for continuous streaming in Live mode.
pub trait VoiceStream {
    fn pull_24k_pcm(&mut self) -> Result<Vec<u8>, String>;
}

/// Live microphone input. `record` returns exactly what [`crate::session::Client::send_audio`]
/// takes: PCM16 little-endian 24 kHz mono, already downmixed and resampled.
pub trait VoiceIn {
    /// `input_backend` style label for diagnostics.
    fn name(&self) -> &'static str;
    /// The capture devices that are currently connected and active, so the
    /// caller can say which one will be used before it opens it.
    fn inputs(&self) -> Vec<String>;
    /// Record up to `seconds` of audio from the default input device.
    fn record(&mut self, seconds: u32) -> Result<VoiceCapture, String>;
    /// Record while `key` is held down and stop when it is released
    /// (push-to-talk).
    ///
    /// Capture starts at the key's press — or immediately when the key is
    /// already down when recording begins — and stops at its release. `key` is
    /// a platform key code (a Windows virtual key on Windows); watching it is
    /// strictly listen-only: the key must keep reaching other applications.
    /// Recording never runs longer than `max_seconds` (hard cap 120 s) and
    /// returns a clear error — with no hook, thread or device left behind —
    /// when the key is not released in time, when no capture can be started,
    /// or when the microphone fails.
    fn record_until_released(
        &mut self,
        key: u32,
        max_seconds: u32,
    ) -> Result<VoiceCapture, String>;
    /// Open a continuous streaming capture session on the default microphone.
    fn open_stream(&mut self) -> Result<Box<dyn VoiceStream>, String> {
        Err("streaming microphone capture is not available on this backend".into())
    }
}

/// Live audio playback for agent voice (`VoiceOut` binary frames: PCM16 24 kHz mono).
pub trait VoiceOut {
    /// Queue a chunk of PCM16 little-endian 24 kHz mono audio for playback.
    fn play_pcm(&mut self, _pcm: &[u8]) -> Result<(), String> {
        Ok(())
    }
    /// Avoid feeding speaker output back into live microphone input.
    fn suppress_mic(&mut self) -> bool {
        false
    }
    /// Drop any queued audio at once (barge-in or Esc).
    fn flush(&mut self) {}
}

/// A silent voice output backend for headless clients and tests.
#[derive(Debug, Default, Clone, Copy)]
pub struct NoVoiceOut;

impl VoiceOut for NoVoiceOut {}

/// One microphone recording, plus enough context to describe it honestly.
#[derive(Debug, Clone)]
pub struct VoiceCapture {
    /// PCM16 little-endian 24 kHz mono.
    pub pcm: Vec<u8>,
    /// Which device the audio came from.
    pub device: String,
    /// The device's own rate and channel count, before conversion.
    pub source_rate: u32,
    pub source_channels: u16,
    /// Peak and RMS of the converted 16-bit signal, 0.0..=1.0.
    pub peak: f32,
    pub rms: f32,
}

/// What the on-screen companion shows while the agent works.
///
/// Purely present: a headless client may ignore the whole seam and the session
/// must not care either way, which is why [`Companion`] returns nothing and
/// cannot fail.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum AgentState {
    /// Nothing happening; the companion trails the pointer.
    Idle,
    /// The microphone is open and the user is speaking.
    Listening,
    /// Waiting for the model to decide.
    Thinking,
    /// Carrying out a command.
    Working,
    /// Waiting for the human to answer a confirmation.
    Paused,
    /// Something went wrong.
    Error,
    /// The task finished and was verified.
    Done,
}

/// One visual annotation drawn on the on-screen ink layer (Guide mode / inspect).
#[derive(Debug, Clone, PartialEq)]
pub enum InkShape {
    Circle { cx: i32, cy: i32, r: i32 },
    Rect { x: i32, y: i32, w: i32, h: i32, dashed: bool },
    Arrow { x1: i32, y1: i32, x2: i32, y2: i32 },
    Label { x: i32, y: i32, text: String },
}

/// A timed ink stroke on the overlay in physical screen coordinates.
#[derive(Debug, Clone, PartialEq)]
pub struct InkCommand {
    pub shape: InkShape,
    pub color: [u8; 3],
    pub ttl_ms: u64,
}

/// Semantic action shown by Freefall's own floating agent cursor overlay.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CursorAction {
    Move,
    Point,
    Click,
    DoubleClick,
    Drag,
    Scroll,
    Type,
}

/// The on-screen companion. Every method is infallible on purpose: losing the
/// overlay must never change what the agent does.
pub trait Companion {
    fn set_companion_visible(&mut self, _visible: bool) {}
    fn set_state(&mut self, state: AgentState);
    /// A short activity line ("Clicking Save"); `""` restores the state label.
    fn set_label(&mut self, text: &str);
    /// Move to the screen point the agent is about to act on.
    fn fly_to(&mut self, x: i32, y: i32);
    /// Move Freefall's own Skydive-style floating agent cursor overlay to `(x, y)`
    /// (global physical pixels) with an action style and optional badge text.
    fn move_agent_cursor(&mut self, _x: i32, _y: i32, _action: CursorAction, _label: &str) {}
    /// Hide the floating agent cursor overlay immediately (e.g., on Stop / Esc×2).
    fn hide_agent_cursor(&mut self) {}
    /// Backends that can lose their ink layer must report that to Guide.
    fn ink_available(&self) -> bool {
        true
    }
    /// Draw an annotation on the overlay ink layer (Guide / inspect).
    fn draw_ink(&mut self, _cmd: InkCommand) {}
    /// Wipe all active ink annotations immediately.
    fn clear_ink(&mut self) {}
    /// Show a short spoken/status message on the companion (bubble + local TTS).
    fn say(&mut self, _text: &str) {}
    /// Show text in the visual bubble without local TTS (for Live agent audio).
    fn show_bubble(&mut self, _text: &str) {}
    /// Silence local TTS and hide any active speech bubble immediately.
    fn stop_speaking(&mut self) {}
    /// Dispatch the overlay's pending messages. Call it from the session loop.
    fn pump(&mut self);
}

/// A companion that draws nothing, for headless clients and tests.
#[derive(Debug, Default, Clone, Copy)]
pub struct NoCompanion;

impl Companion for NoCompanion {
    fn set_state(&mut self, _state: AgentState) {}
    fn set_label(&mut self, _text: &str) {}
    fn fly_to(&mut self, _x: i32, _y: i32) {}
    fn pump(&mut self) {}
}

/// Every OS seam a client needs, boxed so the session is OS-neutral.
pub struct Backends {
    pub capture: Box<dyn Capture>,
    pub ax: Box<dyn Accessibility>,
    pub input: Box<dyn Input>,
    pub probe: Box<dyn ProcessProbe>,
    pub mic: Box<dyn VoiceIn>,
    pub voice_out: Box<dyn VoiceOut>,
    pub companion: Box<dyn Companion>,
}

//! Fake OS backends: a fixture frame, a scripted accessibility tree, an input
//! recorder. They run on any OS and never touch the real screen, pointer or
//! keyboard, so the whole client is testable on a Mac.

use std::cell::RefCell;
use std::collections::{HashMap, VecDeque};
use std::rc::Rc;

use crate::backend::{
    Accessibility, AgentState, AxAction, Backends, Capture, Companion, CursorAction, Frame,
    InkCommand, Input, VoiceCapture, VoiceIn, VoiceOut, VoiceStream,
};
use crate::plan::PlannedEvent;
use crate::privacy::{AxNode, CapturePlan, ProcessProbe, TargetBinding, WindowInfo};
use crate::protocol::{AxElement, DisplayInfo, Mode};
use crate::safety::UserEvent;

/// 1280x800 JPEG: white, a blue button-sized block in the middle.
pub const FIXTURE_JPEG: &[u8] = include_bytes!("../fixtures/frame.jpg");
pub const FIXTURE_SIZE: [u32; 2] = [1280, 800];

pub struct FakeCapture {
    pub display: DisplayInfo,
    pub windows: Vec<WindowInfo>,
    /// The owner the next frames report (Private mode). None = full screen.
    pub owner: Option<TargetBinding>,
    pub grabs: Rc<RefCell<u32>>,
}

impl FakeCapture {
    pub fn new() -> Self {
        FakeCapture {
            display: DisplayInfo {
                id: 1,
                width_pt: 1280.0,
                height_pt: 800.0,
                scale: 1.0,
                origin: [0.0, 0.0],
            },
            windows: Vec::new(),
            owner: None,
            grabs: Rc::new(RefCell::new(0)),
        }
    }
}

impl Default for FakeCapture {
    fn default() -> Self {
        Self::new()
    }
}

impl Capture for FakeCapture {
    fn displays(&self) -> Vec<DisplayInfo> {
        vec![self.display.clone()]
    }
    fn display_bounds(&self, display: u32) -> Option<[f64; 4]> {
        (display == self.display.id).then_some([
            self.display.origin[0],
            self.display.origin[1],
            self.display.width_pt,
            self.display.height_pt,
        ])
    }
    fn windows(&self) -> Vec<WindowInfo> {
        self.windows.clone()
    }
    fn grab(&mut self, _display: u32, plan: &CapturePlan) -> Result<Frame, String> {
        *self.grabs.borrow_mut() += 1;
        // The fixture stands in for whatever the plan allows; Private-mode
        // frames report the owner the test set.
        let owner = if plan.keep.is_some() {
            self.owner
        } else {
            None
        };
        Ok(Frame {
            jpeg: FIXTURE_JPEG.to_vec(),
            width: FIXTURE_SIZE[0],
            height: FIXTURE_SIZE[1],
            owner,
        })
    }
}

#[derive(Default)]
pub struct FakeAccessibility {
    pub tree: Rc<RefCell<Vec<AxNode>>>,
    pub acted: Rc<RefCell<Vec<(String, AxAction)>>>,
    pub reads: Rc<RefCell<Vec<TargetBinding>>>,
}

impl Accessibility for FakeAccessibility {
    fn tree(
        &mut self,
        target: TargetBinding,
        _region: [f64; 4],
        _frame: [u32; 2],
    ) -> Result<Vec<AxNode>, String> {
        self.reads.borrow_mut().push(target);
        Ok(self.tree.borrow().clone())
    }
    fn act(
        &mut self,
        _target: TargetBinding,
        element: &AxElement,
        action: &AxAction,
    ) -> Result<&'static str, String> {
        let name = element
            .title
            .clone()
            .or(element.label.clone())
            .unwrap_or_default();
        self.acted.borrow_mut().push((name, action.clone()));
        Ok(match action {
            AxAction::Press => "ax-press",
            AxAction::Focus => "ax-focus",
            AxAction::Insert(_) => "ax-insert",
        })
    }
}

#[derive(Default)]
pub struct FakeInput {
    pub posted: Rc<RefCell<Vec<(Mode, PlannedEvent)>>>,
    pub user_events: Rc<RefCell<VecDeque<UserEvent>>>,
    pub event_after_post: Rc<RefCell<Option<UserEvent>>>,
}

impl Input for FakeInput {
    fn background_ready(&self, _target: TargetBinding) -> bool { true }
    fn name(&self) -> &'static str {
        "fake"
    }
    fn post(
        &mut self,
        events: &[PlannedEvent],
        mode: Mode,
        target: Option<TargetBinding>,
    ) -> Result<&'static str, String> {
        assert_ne!(
            mode,
            Mode::DryRun,
            "dry-run must never reach an input backend"
        );
        self.posted
            .borrow_mut()
            .extend(events.iter().cloned().map(|e| (mode, e)));
        if let Some(event) = self.event_after_post.borrow_mut().take() {
            self.user_events.borrow_mut().push_back(event);
        }
        Ok(if mode == Mode::Background && target.is_some() {
            "pid-events"
        } else {
            "hid-events"
        })
    }
    fn poll_user_event(&mut self) -> Result<Option<UserEvent>, String> {
        Ok(self.user_events.borrow_mut().pop_front())
    }
    fn open_app(&mut self, name: &str) -> Result<&'static str, String> {
        if name.to_ascii_lowercase().contains("nonexistent") {
            return Err("open_not_found: no app or folder by that name".into());
        }
        Ok("open")
    }
}

#[derive(Default, Clone)]
pub struct FakeProbe {
    pub alive: Rc<RefCell<HashMap<u32, u64>>>,
}

impl ProcessProbe for FakeProbe {
    fn start_time(&self, pid: u32) -> Option<u64> {
        self.alive.borrow().get(&pid).copied()
    }
}

/// A microphone that never touches hardware: it synthesises a 440 Hz tone at
/// the wire format the brain expects, so voice tests stay deterministic.
#[derive(Clone)]
pub struct FakeMic {
    pub recorded: Rc<RefCell<Vec<u32>>>,
    /// When set, `record` fails with this message instead of producing audio.
    pub fail: Rc<RefCell<Option<String>>>,
    /// Push-to-talk calls, `(key, max_seconds)` in the order they arrived.
    pub hold_calls: Rc<RefCell<Vec<(u32, u32)>>>,
    /// How long the fake hold key stays down, in seconds (clamped to 1..=120).
    /// Longer than the caller's cap models a key that is never released.
    pub hold_seconds: Rc<RefCell<u32>>,
}

impl Default for FakeMic {
    fn default() -> Self {
        Self {
            recorded: Rc::new(RefCell::new(Vec::new())),
            fail: Rc::new(RefCell::new(None)),
            hold_calls: Rc::new(RefCell::new(Vec::new())),
            hold_seconds: Rc::new(RefCell::new(1)),
        }
    }
}

impl FakeMic {
    pub fn new() -> Self {
        Self::default()
    }

    /// The deterministic test tone `record` and `record_until_released` share.
    fn tone(seconds: u32) -> Vec<u8> {
        let frames = 24_000 * seconds as usize;
        let mut pcm = Vec::with_capacity(frames * 2);
        for i in 0..frames {
            let angle = 2.0 * std::f32::consts::PI * 440.0 * i as f32 / 24_000.0;
            pcm.extend_from_slice(&((angle.sin() * 0.5 * 32767.0) as i16).to_le_bytes());
        }
        pcm
    }
}

impl VoiceIn for FakeMic {
    fn name(&self) -> &'static str {
        "fake-mic"
    }

    fn inputs(&self) -> Vec<String> {
        vec!["Fake Microphone".into()]
    }

    fn record(&mut self, seconds: u32) -> Result<VoiceCapture, String> {
        self.recorded.borrow_mut().push(seconds);
        if let Some(message) = self.fail.borrow_mut().take() {
            return Err(message);
        }
        Ok(VoiceCapture {
            pcm: Self::tone(seconds.clamp(1, 120)),
            device: "Fake Microphone".into(),
            source_rate: 24_000,
            source_channels: 1,
            peak: 0.5,
            rms: 0.35,
        })
    }

    fn record_until_released(&mut self, key: u32, max_seconds: u32) -> Result<VoiceCapture, String> {
        self.hold_calls.borrow_mut().push((key, max_seconds));
        if let Some(message) = self.fail.borrow_mut().take() {
            return Err(message);
        }
        let held = (*self.hold_seconds.borrow()).clamp(1, 120);
        let max = max_seconds.clamp(1, 120);
        if held > max {
            return Err(format!(
                "push-to-talk: the hold key was not released within {max} s"
            ));
        }
        Ok(VoiceCapture {
            pcm: Self::tone(held),
            device: "Fake Microphone".into(),
            source_rate: 24_000,
            source_channels: 1,
            peak: 0.5,
            rms: 0.35,
        })
    }

    fn open_stream(&mut self) -> Result<Box<dyn VoiceStream>, String> {
        if let Some(message) = self.fail.borrow_mut().take() {
            return Err(message);
        }
        Ok(Box::new(FakeVoiceStream {
            chunks: VecDeque::from([Self::tone(1)]),
        }))
    }
}

pub struct FakeVoiceStream {
    chunks: VecDeque<Vec<u8>>,
}

impl VoiceStream for FakeVoiceStream {
    fn pull_24k_pcm(&mut self) -> Result<Vec<u8>, String> {
        Ok(self.chunks.pop_front().unwrap_or_default())
    }
}

#[derive(Default, Clone)]
pub struct FakeVoiceOut {
    pub suppress: Rc<RefCell<bool>>,
    pub played: Rc<RefCell<Vec<u8>>>,
    pub flushes: Rc<RefCell<u32>>,
}

impl VoiceOut for FakeVoiceOut {
    fn suppress_mic(&mut self) -> bool {
        *self.suppress.borrow()
    }
    fn play_pcm(&mut self, pcm: &[u8]) -> Result<(), String> {
        self.played.borrow_mut().extend_from_slice(pcm);
        Ok(())
    }
    fn flush(&mut self) {
        *self.flushes.borrow_mut() += 1;
    }
}

/// Handles to inspect the fakes after they are boxed into `Backends`.
/// A companion that records what it was told instead of drawing anything.
pub type CursorMoveLog = Rc<RefCell<Vec<(i32, i32, CursorAction, String)>>>;

#[derive(Default, Clone)]
pub struct FakeCompanion {
    pub states: Rc<RefCell<Vec<AgentState>>>,
    pub labels: Rc<RefCell<Vec<String>>>,
    pub flights: Rc<RefCell<Vec<(i32, i32)>>>,
    pub inks: Rc<RefCell<Vec<InkCommand>>>,
    pub cleared: Rc<RefCell<u32>>,
    pub said: Rc<RefCell<Vec<String>>>,
    pub cursor_moves: CursorMoveLog,
    pub cursor_hides: Rc<RefCell<u32>>,
}

impl Companion for FakeCompanion {
    fn set_state(&mut self, state: AgentState) {
        self.states.borrow_mut().push(state);
    }
    fn set_label(&mut self, text: &str) {
        self.labels.borrow_mut().push(text.to_string());
    }
    fn fly_to(&mut self, x: i32, y: i32) {
        self.flights.borrow_mut().push((x, y));
    }
    fn move_agent_cursor(&mut self, x: i32, y: i32, action: CursorAction, label: &str) {
        self.cursor_moves
            .borrow_mut()
            .push((x, y, action, label.to_string()));
    }
    fn hide_agent_cursor(&mut self) {
        *self.cursor_hides.borrow_mut() += 1;
    }
    fn draw_ink(&mut self, cmd: InkCommand) {
        self.inks.borrow_mut().push(cmd);
    }
    fn clear_ink(&mut self) {
        *self.cleared.borrow_mut() += 1;
    }
    fn say(&mut self, text: &str) {
        self.said.borrow_mut().push(text.to_string());
    }
    fn show_bubble(&mut self, text: &str) {
        self.said.borrow_mut().push(text.to_string());
    }
    fn pump(&mut self) {}
}

pub struct FakeHandles {
    pub grabs: Rc<RefCell<u32>>,
    pub tree: Rc<RefCell<Vec<AxNode>>>,
    pub acted: Rc<RefCell<Vec<(String, AxAction)>>>,
    pub ax_reads: Rc<RefCell<Vec<TargetBinding>>>,
    pub posted: Rc<RefCell<Vec<(Mode, PlannedEvent)>>>,
    pub user_events: Rc<RefCell<VecDeque<UserEvent>>>,
    pub event_after_post: Rc<RefCell<Option<UserEvent>>>,
    pub alive: Rc<RefCell<HashMap<u32, u64>>>,
    pub recorded: Rc<RefCell<Vec<u32>>>,
    pub mic_fail: Rc<RefCell<Option<String>>>,
    pub companion_states: Rc<RefCell<Vec<AgentState>>>,
    pub companion_flights: Rc<RefCell<Vec<(i32, i32)>>>,
    pub companion_inks: Rc<RefCell<Vec<InkCommand>>>,
    pub companion_cleared: Rc<RefCell<u32>>,
    pub companion_said: Rc<RefCell<Vec<String>>>,
    pub cursor_moves: CursorMoveLog,
    pub cursor_hides: Rc<RefCell<u32>>,
    pub suppress_mic: Rc<RefCell<bool>>,
    pub voice_out_played: Rc<RefCell<Vec<u8>>>,
    pub voice_out_flushes: Rc<RefCell<u32>>,
    pub hold_calls: Rc<RefCell<Vec<(u32, u32)>>>,
    pub hold_seconds: Rc<RefCell<u32>>,
}

/// Fake backends. `target` makes the fake capture report frames from that
/// app instance and lists one window for it; it is also alive in the probe.
pub fn backends(target: Option<TargetBinding>) -> (Backends, FakeHandles) {
    let mut capture = FakeCapture::new();
    let probe = FakeProbe::default();
    if let Some(t) = target {
        capture.owner = Some(t);
        capture.windows.push(WindowInfo {
            owner: t,
            rect: [100.0, 100.0, 800.0, 500.0],
            on_screen: true,
        });
        probe.alive.borrow_mut().insert(t.pid, t.start_time);
    }
    let ax = FakeAccessibility::default();
    let input = FakeInput::default();
    let mic = FakeMic::new();
    let voice_out = FakeVoiceOut::default();
    let companion = FakeCompanion::default();
    let handles = FakeHandles {
        grabs: capture.grabs.clone(),
        tree: ax.tree.clone(),
        acted: ax.acted.clone(),
        ax_reads: ax.reads.clone(),
        posted: input.posted.clone(),
        user_events: input.user_events.clone(),
        event_after_post: input.event_after_post.clone(),
        alive: probe.alive.clone(),
        recorded: mic.recorded.clone(),
        mic_fail: mic.fail.clone(),
        companion_states: companion.states.clone(),
        companion_flights: companion.flights.clone(),
        companion_inks: companion.inks.clone(),
        companion_cleared: companion.cleared.clone(),
        companion_said: companion.said.clone(),
        cursor_moves: companion.cursor_moves.clone(),
        cursor_hides: companion.cursor_hides.clone(),
        suppress_mic: voice_out.suppress.clone(),
        voice_out_played: voice_out.played.clone(),
        voice_out_flushes: voice_out.flushes.clone(),
        hold_calls: mic.hold_calls.clone(),
        hold_seconds: mic.hold_seconds.clone(),
    };
    (
        Backends {
            capture: Box::new(capture),
            ax: Box::new(ax),
            input: Box::new(input),
            probe: Box::new(probe),
            mic: Box::new(mic),
            voice_out: Box::new(voice_out),
            companion: Box::new(companion),
        },
        handles,
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fake_mic_push_to_talk_is_deterministic_and_reports_failures() {
        let mut mic = FakeMic::new();
        // The fake key releases after one second, whatever the cap is.
        let capture = mic.record_until_released(0x87, 30).unwrap();
        assert_eq!(capture.device, "Fake Microphone");
        assert_eq!(capture.pcm.len(), 24_000 * 2);
        assert_eq!(capture.pcm, mic.record(1).unwrap().pcm);
        assert_eq!(*mic.hold_calls.borrow(), vec![(0x87, 30)]);

        // A key held past the cap models "never released": a clear error.
        *mic.hold_seconds.borrow_mut() = 5;
        assert_eq!(
            mic.record_until_released(0x87, 2).unwrap_err(),
            "push-to-talk: the hold key was not released within 2 s"
        );

        // The injected failure reaches both recording paths.
        *mic.fail.borrow_mut() = Some("audio: no microphone is connected".into());
        assert_eq!(
            mic.record_until_released(0x87, 30).unwrap_err(),
            "audio: no microphone is connected"
        );
    }
}

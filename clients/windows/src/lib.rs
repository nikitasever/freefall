//! Freefall client for Windows.
//!
//! The session, protocol, safety and privacy rules come from
//! `freefall-client-core`. This crate adds the Windows backends:
//!
//! - process identity ([`proc`]): pid plus creation time (GetProcessTimes),
//!   so a reused pid never passes as the bound target. Built.
//! - windows ([`wnd`]): visible, uncloaked top-level windows with their
//!   owning app instance; Store apps are attributed to their own process, not
//!   ApplicationFrameHost. Physical pixels, per-monitor DPI aware. Built.
//! - accessibility ([`uia`], `uia_win`): UI Automation, scoped to the
//!   target's windows; password fields are never read. Background-mode
//!   actions through UIA patterns, without the pointer. Built.
//! - capture ([`capture_win`]): Windows.Graphics.Capture, D3D11 readback and
//!   WIC JPEG. Private mode captures each target window separately and
//!   composites only its allowed rectangle; there is no screen fallback.
//! - input (`input_win`, `input_monitor`, [`keys`]): tagged SendInput only in
//!   drive mode, with foreground-target and held-modifier checks; listen-only
//!   hooks interrupt pending commands on user takeover and stop on double Esc.
//! - voice ([`mic`]): live microphone capture through WASAPI in shared mode,
//!   downmixed and resampled to the same PCM16 24 kHz mono a WAV file takes.
//!   Nothing is recorded before `--voice` asks for it, and no audio is written
//!   to disk or sent anywhere by the capture itself.
//!
//! The CLI still refuses drive mode until it has an interactive consent flow.
//! `freefall-windows --fake`, `freefall-windows windows`,
//! `freefall-windows elements <app>` and `freefall-windows mic` provide safe
//! diagnostics.

#[cfg(any(windows, test))]
pub mod capture;
#[cfg(windows)]
pub mod capture_win;
pub mod agent_cursor;
pub mod bubble;
pub mod confirm;
pub mod diag;
pub mod ink;
#[cfg(windows)]
mod input_monitor;
#[cfg(windows)]
pub mod input_win;
pub mod keys;
#[cfg(windows)]
pub mod mic;
pub mod overlay;
pub mod proc;
#[cfg(windows)]
pub mod pushtotalk;
pub mod speech;
pub mod uia;
#[cfg(windows)]
pub mod uia_win;
pub mod voice_out;
pub mod wnd;

use freefall_client_core::backend::Backends;

pub const CLIENT_NAME: &str = "freefall-windows/0.1";

/// Construct the native Windows backends.
#[cfg(windows)]
pub fn real_backends() -> Result<Backends, String> {
    let capture = capture_win::WindowsCapture::new()?;
    let ax = uia_win::UiaAccessibility::new()?;
    let input = input_win::WindowsInput::new()?;
    Ok(Backends {
        capture: Box::new(capture),
        ax: Box::new(ax),
        input: Box::new(input),
        probe: Box::new(proc::WinProbe),
        mic: Box::new(mic::WasapiMic::new()),
        voice_out: Box::new(voice_out::WinVoiceOut::new()),
        companion: Box::new(OverlayCompanion::default()),
    })
}

/// The on-screen companion, speech bubble, local speaker, and ink layer.
/// Creating the overlays is best-effort: without them the session runs
/// exactly as before, so a failure here must never be visible to the agent.
struct OverlayCompanion {
    companion: Option<overlay::Companion>,
    bubble: Option<bubble::SpeechBubble>,
    ink: Option<ink::InkOverlay>,
    agent_cursor: Option<agent_cursor::AgentCursor>,
    speaker: speech::WinSpeaker,
}

impl Default for OverlayCompanion {
    fn default() -> Self {
        Self {
            companion: overlay::Companion::new().ok(),
            bubble: bubble::SpeechBubble::new().ok(),
            ink: ink::InkOverlay::new().ok(),
            agent_cursor: agent_cursor::AgentCursor::new().ok(),
            speaker: speech::WinSpeaker::new(false),
        }
    }
}

impl OverlayCompanion {
    fn companion_center(&self) -> [i32; 2] {
        self.companion
            .as_ref()
            .map(overlay::Companion::center)
            .unwrap_or_else(overlay::top_right_anchor)
    }
}

impl freefall_client_core::backend::Companion for OverlayCompanion {
    fn set_companion_visible(&mut self, visible: bool) {
        if !visible {
            // The desktop launcher supplies its own status bar. Keep ink for clicks.
            self.bubble = None;
            if let Some(c) = self.companion.take() {
                c.close();
            }
        } else if self.companion.is_none() {
            self.bubble = bubble::SpeechBubble::new().ok();
            self.companion = overlay::Companion::new().ok();
        }
    }
    fn set_state(&mut self, state: freefall_client_core::backend::AgentState) {
        use freefall_client_core::backend::AgentState as A;
        use overlay::State as S;
        let mapped = match state {
            A::Idle => S::Idle,
            A::Listening => S::Listening,
            A::Thinking => S::Thinking,
            A::Working => S::Working,
            A::Paused => S::Paused,
            A::Error => S::Error,
            A::Done => S::Done,
        };
        if let Some(inner) = self.companion.as_mut() {
            inner.set_state(mapped);
        }
    }
    fn set_label(&mut self, text: &str) {
        if let Some(inner) = self.companion.as_mut() {
            inner.set_label(text);
        }
    }
    fn fly_to(&mut self, x: i32, y: i32) {
        if let Some(inner) = self.companion.as_mut() {
            inner.fly_to(x, y);
            if let Some(bubble) = self.bubble.as_mut() {
                bubble.move_near(x, y);
            }
        } else if let Some(bubble) = self.bubble.as_mut() {
            let [ax, ay] = overlay::top_right_anchor();
            bubble.move_near(ax, ay);
        }
    }
    fn move_agent_cursor(
        &mut self,
        x: i32,
        y: i32,
        action: freefall_client_core::backend::CursorAction,
        label: &str,
    ) {
        if let Some(cursor) = self.agent_cursor.as_mut() {
            cursor.move_to(x, y, action, label);
        }
    }
    fn hide_agent_cursor(&mut self) {
        if let Some(cursor) = self.agent_cursor.as_mut() {
            cursor.hide();
        }
    }
    fn ink_available(&self) -> bool {
        self.ink.is_some()
    }
    fn draw_ink(&mut self, cmd: freefall_client_core::backend::InkCommand) {
        if let Some(ink) = self.ink.as_mut() {
            ink.draw(cmd);
        }
    }
    fn clear_ink(&mut self) {
        if let Some(ink) = self.ink.as_mut() {
            ink.clear();
        }
    }
    fn show_bubble(&mut self, text: &str) {
        let trimmed = text.trim();
        if trimmed.is_empty() {
            return;
        }
        let [cx, cy] = self.companion_center();
        if let Some(bubble) = self.bubble.as_mut() {
            bubble.show(trimmed, cx, cy);
        }
    }
    fn say(&mut self, text: &str) {
        let trimmed = text.trim();
        if trimmed.is_empty() {
            return;
        }
        self.show_bubble(trimmed);
        self.speaker.speak(trimmed);
    }
    fn stop_speaking(&mut self) {
        self.speaker.stop();
        if let Some(bubble) = self.bubble.as_mut() {
            bubble.hide();
        }
    }
    fn pump(&mut self) {
        if let Some(inner) = self.companion.as_mut() {
            inner.pump();
        }
        if let Some(bubble) = self.bubble.as_mut() {
            let cx = inner_cx(self.companion.as_ref());
            bubble.move_near(cx[0], cx[1]);
            bubble.pump();
        }
        if let Some(ink) = self.ink.as_mut() {
            ink.pump();
        }
        if let Some(cursor) = self.agent_cursor.as_mut() {
            cursor.pump();
        }
    }
}

fn inner_cx(companion: Option<&overlay::Companion>) -> [i32; 2] {
    companion
        .map(overlay::Companion::center)
        .unwrap_or([960, 540])
}

/// Real OS backends are available only on Windows.
#[cfg(not(windows))]
pub fn real_backends() -> Result<Backends, String> {
    Err(
        "native Windows backends are only available on Windows; use --fake for a local dry run"
            .into(),
    )
}

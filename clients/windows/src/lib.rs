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
pub mod confirm;
pub mod diag;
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
pub mod uia;
#[cfg(windows)]
pub mod uia_win;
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
        companion: Box::new(OverlayCompanion::default()),
    })
}

/// The on-screen companion behind the session's [`freefall_client_core::backend::Companion`]
/// seam. Creating the overlay is best-effort: without one the session runs
/// exactly as before, so a failure here must never be visible to the agent.
struct OverlayCompanion(Option<overlay::Companion>);

impl Default for OverlayCompanion {
    fn default() -> Self {
        Self(overlay::Companion::new().ok())
    }
}

impl freefall_client_core::backend::Companion for OverlayCompanion {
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
        if let Some(inner) = self.0.as_mut() {
            inner.set_state(mapped);
        }
    }
    fn set_label(&mut self, text: &str) {
        if let Some(inner) = self.0.as_mut() {
            inner.set_label(text);
        }
    }
    fn fly_to(&mut self, x: i32, y: i32) {
        if let Some(inner) = self.0.as_mut() {
            inner.fly_to(x, y);
        }
    }
    fn pump(&mut self) {
        if let Some(inner) = self.0.as_mut() {
            inner.pump();
        }
    }
}

/// Real OS backends are available only on Windows.
#[cfg(not(windows))]
pub fn real_backends() -> Result<Backends, String> {
    Err(
        "native Windows backends are only available on Windows; use --fake for a local dry run"
            .into(),
    )
}

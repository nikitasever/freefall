//! Client-side safety: Esc twice stops everything, user input interrupts the
//! agent, the session mode gates every command, and confirmations default to
//! deny. Mirrors `KillSwitch` and `InputArbiter` in the Swift client.

use crate::protocol::{ConfirmRequest, Mode};

/// Static fallback tag kept for protocol/test compatibility.
pub const EVENT_TAG: i64 = 0x05C7_D1FE;

/// Per-process non-zero `dwExtraInfo` tag in `1..=0x7FFF_FFFF` (Skydive-style),
/// preventing accidental collisions across processes.
pub fn process_event_tag() -> i64 {
    static TAG: std::sync::OnceLock<i64> = std::sync::OnceLock::new();
    *TAG.get_or_init(|| {
        let nanos = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_nanos() as u64)
            .unwrap_or(0x9e37_79b9_7f4a_7c15);
        let pid = u64::from(std::process::id());
        let mixed = nanos ^ (pid.wrapping_mul(0x9e37_79b9_7f4a_7c15)) ^ (EVENT_TAG as u64);
        let masked = (mixed & 0x7FFF_FFFF) as i64;
        if masked == 0 { 1 } else { masked }
    })
}

/// True when an event's OS tag belongs to this agent process.
pub fn is_agent_tag(tag: i64) -> bool {
    tag == EVENT_TAG || tag == process_event_tag()
}

#[derive(Debug, Clone, Default)]
pub struct KillSwitch {
    window_s: f64,
    last_escape: Option<f64>,
    reason: Option<String>,
}

impl KillSwitch {
    pub fn new() -> Self {
        KillSwitch {
            window_s: 1.0,
            last_escape: None,
            reason: None,
        }
    }
    pub fn stopped(&self) -> bool {
        self.reason.is_some()
    }
    pub fn reason(&self) -> Option<&str> {
        self.reason.as_deref()
    }
    /// Returns true when this Esc is the second within the window.
    pub fn on_escape(&mut self, t: f64) -> bool {
        if let Some(last) = self.last_escape
            && t - last >= 0.0
            && t - last <= self.window_s
        {
            self.trigger("Esc pressed twice");
            self.last_escape = None;
            return true;
        }
        self.last_escape = Some(t);
        false
    }
    pub fn trigger(&mut self, why: &str) {
        if self.reason.is_none() {
            self.reason = Some(why.to_string());
        }
    }
    pub fn reset(&mut self) {
        self.reason = None;
        self.last_escape = None;
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum UserEventKind {
    KeyDown { escape: bool },
    KeyUp,
    MouseDown,
    MouseUp,
    MouseMove,
    Scroll,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct UserEvent {
    pub kind: UserEventKind,
    /// The tag the OS reports for the event (`EVENT_TAG` for agent input).
    pub tag: i64,
    pub t: f64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Decision {
    Ignore,
    /// The user took over: NACK pending commands, release held input.
    Interrupt,
    /// Esc twice: stop everything, end Live, release everything.
    KillAll,
}

/// Quiet-period windows (Skydive-style `PhysicalInputMonitor` arbitration):
/// if the user moved the pointer, clicked/scrolled, or typed inside the window,
/// conflicting agent input is softly NACKed instead of fighting the user.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct QuietPeriods {
    pub pointer_s: f64,
    pub click_s: f64,
    pub keyboard_s: f64,
}

impl Default for QuietPeriods {
    fn default() -> Self {
        QuietPeriods {
            pointer_s: 0.35,
            click_s: 0.45,
            keyboard_s: 0.50,
        }
    }
}

#[derive(Debug, Clone, Default)]
pub struct InputArbiter {
    pub kill: KillSwitch,
    pub quiet: QuietPeriods,
    moves: Vec<f64>,
    last_pointer_t: Option<f64>,
    last_click_t: Option<f64>,
    last_keyboard_t: Option<f64>,
}

impl InputArbiter {
    pub fn new() -> Self {
        InputArbiter {
            kill: KillSwitch::new(),
            quiet: QuietPeriods::default(),
            moves: Vec::new(),
            last_pointer_t: None,
            last_click_t: None,
            last_keyboard_t: None,
        }
    }
    pub fn reset(&mut self) {
        self.kill.reset();
        self.moves.clear();
        self.last_pointer_t = None;
        self.last_click_t = None;
        self.last_keyboard_t = None;
    }
    /// Record an untagged physical user event on a caller-chosen monotonic clock
    /// (so `quiet_block(now)` always compares against the same clock origin).
    pub fn record_quiet(&mut self, kind: UserEventKind, tag: i64, clock_t: f64) {
        if is_agent_tag(tag) {
            return;
        }
        match kind {
            UserEventKind::MouseMove => self.last_pointer_t = Some(clock_t),
            UserEventKind::MouseDown | UserEventKind::Scroll => self.last_click_t = Some(clock_t),
            UserEventKind::KeyDown { .. } => self.last_keyboard_t = Some(clock_t),
            UserEventKind::KeyUp | UserEventKind::MouseUp => {}
        }
    }
    /// Return a quiet-period conflict reason if the agent tries to inject input
    /// right after real user activity.
    pub fn quiet_block(&self, now: f64, is_pointer: bool, is_keyboard: bool) -> Option<&'static str> {
        self.quiet_remaining(now, is_pointer, is_keyboard).map(|(why, _)| why)
    }
    /// Same as `quiet_block`, also returning the remaining seconds in the active
    /// quiet window so callers can briefly let a tiny pointer nudge settle.
    pub fn quiet_remaining(
        &self,
        now: f64,
        is_pointer: bool,
        is_keyboard: bool,
    ) -> Option<(&'static str, f64)> {
        if (is_pointer || is_keyboard)
            && let Some(t) = self.last_click_t
            && now >= t
            && now - t < self.quiet.click_s
        {
            return Some(("click_quiet_period", self.quiet.click_s - (now - t)));
        }
        if is_pointer
            && let Some(t) = self.last_pointer_t
            && now >= t
            && now - t < self.quiet.pointer_s
        {
            return Some(("pointer_quiet_period", self.quiet.pointer_s - (now - t)));
        }
        if is_keyboard
            && let Some(t) = self.last_keyboard_t
            && now >= t
            && now - t < self.quiet.keyboard_s
        {
            return Some(("keyboard_quiet_period", self.quiet.keyboard_s - (now - t)));
        }
        None
    }
    pub fn observe(&mut self, e: UserEvent, agent_busy: bool) -> Decision {
        if is_agent_tag(e.tag) {
            return Decision::Ignore;
        }
        self.record_quiet(e.kind, e.tag, e.t);
        if let UserEventKind::KeyDown { escape: true } = e.kind {
            if self.kill.on_escape(e.t) {
                return Decision::KillAll;
            }
            return if agent_busy {
                Decision::Interrupt
            } else {
                Decision::Ignore
            };
        }
        if !agent_busy {
            return Decision::Ignore;
        }
        match e.kind {
            UserEventKind::KeyDown { .. } | UserEventKind::MouseDown | UserEventKind::Scroll => {
                Decision::Interrupt
            }
            UserEventKind::MouseMove => {
                self.moves.retain(|t| e.t - t <= 0.25);
                self.moves.push(e.t);
                if self.moves.len() >= 3 {
                    Decision::Interrupt
                } else {
                    Decision::Ignore
                }
            }
            UserEventKind::KeyUp | UserEventKind::MouseUp => Decision::Ignore,
        }
    }
}

/// Answers one `confirm.request` from a human: true runs the command, false
/// refuses it. The session pump calls this synchronously; blocking on the
/// user is correct for a modal confirmation.
pub trait Confirmer {
    fn confirm(&mut self, request: &ConfirmRequest) -> bool;
}

/// What a client answers to `confirm.request`.
#[derive(Default)]
pub enum ConfirmPolicy {
    /// Deny without asking anyone. The default, and what a client without
    /// UI answers.
    #[default]
    Deny,
    /// Approve without asking anyone.
    Approve,
    /// Ask a human through this confirmer and answer as they decide.
    Interactive(Box<dyn Confirmer>),
}

impl ConfirmPolicy {
    /// The answer to one `confirm.request`. Anything not explicitly
    /// approved is denied.
    pub fn ask(&mut self, request: &ConfirmRequest) -> bool {
        match self {
            ConfirmPolicy::Deny => false,
            ConfirmPolicy::Approve => true,
            ConfirmPolicy::Interactive(confirmer) => confirmer.confirm(request),
        }
    }
}

impl PartialEq for ConfirmPolicy {
    /// Policies compare by variant: which confirmer an `Interactive` policy
    /// carries does not change what kind of policy it is.
    fn eq(&self, other: &Self) -> bool {
        matches!(
            (self, other),
            (ConfirmPolicy::Deny, ConfirmPolicy::Deny)
                | (ConfirmPolicy::Approve, ConfirmPolicy::Approve)
                | (ConfirmPolicy::Interactive(_), ConfirmPolicy::Interactive(_))
        )
    }
}

impl Eq for ConfirmPolicy {}

impl std::fmt::Debug for ConfirmPolicy {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            ConfirmPolicy::Deny => f.write_str("Deny"),
            ConfirmPolicy::Approve => f.write_str("Approve"),
            ConfirmPolicy::Interactive(_) => f.write_str("Interactive(..)"),
        }
    }
}

/// May a command with `cmd_mode` run in a session in `session_mode`?
/// Err is the `bad_command` reason sent back.
pub fn check_mode(
    session_mode: Mode,
    cmd_mode: Option<Mode>,
    drive_consent: bool,
    bound: bool,
) -> Result<(), String> {
    if let Some(m) = cmd_mode
        && m != session_mode
    {
        return Err(format!(
            "bad_command: mode {} in a {} session",
            m.as_str(),
            session_mode.as_str()
        ));
    }
    match session_mode {
        Mode::DryRun => Ok(()),
        Mode::Background if !bound => Err("no_target_app".into()),
        Mode::Background => Ok(()),
        Mode::Drive if !drive_consent => Err("bad_command: drive needs consent".into()),
        Mode::Drive => Ok(()),
        Mode::Guide => Ok(()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn key(escape: bool, t: f64) -> UserEvent {
        UserEvent {
            kind: UserEventKind::KeyDown { escape },
            tag: 0,
            t,
        }
    }

    #[test]
    fn escape_twice_within_a_second_kills() {
        let mut a = InputArbiter::new();
        assert_eq!(a.observe(key(true, 0.0), false), Decision::Ignore);
        assert_eq!(a.observe(key(true, 1.5), false), Decision::Ignore); // too slow: starts again
        assert_eq!(a.observe(key(true, 2.2), true), Decision::KillAll);
        assert!(a.kill.stopped());
    }

    #[test]
    fn agent_input_is_ignored_and_user_input_interrupts() {
        let mut a = InputArbiter::new();
        let ours = UserEvent {
            kind: UserEventKind::MouseDown,
            tag: EVENT_TAG,
            t: 0.0,
        };
        assert_eq!(a.observe(ours, true), Decision::Ignore);
        assert_eq!(
            a.observe(
                UserEvent {
                    kind: UserEventKind::MouseDown,
                    tag: 0,
                    t: 0.1
                },
                true
            ),
            Decision::Interrupt
        );
        assert_eq!(a.observe(key(false, 0.2), false), Decision::Ignore);
        let mv = |t| UserEvent {
            kind: UserEventKind::MouseMove,
            tag: 0,
            t,
        };
        assert_eq!(a.observe(mv(1.0), true), Decision::Ignore);
        assert_eq!(a.observe(mv(1.1), true), Decision::Ignore);
        assert_eq!(a.observe(mv(1.2), true), Decision::Interrupt);
    }

    #[test]
    fn quiet_windows_block_conflicting_input_without_killing() {
        let mut a = InputArbiter::new();
        // Agent's own tagged events never start a quiet window.
        a.observe(UserEvent { kind: UserEventKind::MouseMove, tag: EVENT_TAG, t: 1.0 }, false);
        assert_eq!(a.quiet_block(1.05, true, true), None);

        // User pointer movement triggers pointer quiet window only.
        a.record_quiet(UserEventKind::MouseMove, 0, 2.0);
        assert_eq!(a.quiet_block(2.1, true, false), Some("pointer_quiet_period"));
        let (why, rem) = a.quiet_remaining(2.1, true, false).unwrap();
        assert_eq!(why, "pointer_quiet_period");
        assert!((rem - 0.25).abs() < 1e-6);
        assert_eq!(a.quiet_block(2.1, false, true), None);
        assert_eq!(a.quiet_block(2.4, true, false), None);

        // User typing triggers keyboard quiet window only.
        a.record_quiet(UserEventKind::KeyDown { escape: false }, 0, 3.0);
        assert_eq!(a.quiet_block(3.2, false, true), Some("keyboard_quiet_period"));
        assert_eq!(a.quiet_block(3.2, true, false), None);
        assert_eq!(a.quiet_block(3.6, false, true), None);

        // User click/scroll triggers both pointer and keyboard quiet windows.
        a.record_quiet(UserEventKind::MouseDown, 0, 4.0);
        assert_eq!(a.quiet_block(4.1, true, false), Some("click_quiet_period"));
        assert_eq!(a.quiet_block(4.1, false, true), Some("click_quiet_period"));
        assert_eq!(a.quiet_block(4.5, true, true), None);
        assert!(!a.kill.stopped());

        // Per-process event tag is always non-zero in 1..=0x7FFF_FFFF and recognized.
        let ptag = process_event_tag();
        assert!((1..=0x7FFF_FFFF).contains(&ptag));
        assert!(is_agent_tag(ptag));
        assert!(is_agent_tag(EVENT_TAG));
        assert!(!is_agent_tag(0));
    }

    #[test]
    fn modes_gate_commands() {
        assert!(check_mode(Mode::DryRun, Some(Mode::DryRun), false, false).is_ok());
        assert!(check_mode(Mode::DryRun, Some(Mode::Drive), true, true).is_err());
        assert_eq!(
            check_mode(Mode::Background, None, false, false),
            Err("no_target_app".into())
        );
        assert!(check_mode(Mode::Drive, None, false, true).is_err());
        assert!(check_mode(Mode::Drive, None, true, false).is_ok());
        assert_eq!(ConfirmPolicy::default(), ConfirmPolicy::Deny);
    }
}

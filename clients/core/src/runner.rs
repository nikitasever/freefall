//! The command line both client binaries share.
//!
//! ```text
//! freefall-windows --fake [--brain ws://127.0.0.1:8765/v1/session]
//!                  [--mode dry-run|background] [--private NAME] [--display ID] [--seconds N]
//!                  [--text TEXT | --voice-file WAV | --voice [--voice-seconds N]
//!                   | --push-to-talk [--push-to-talk-key KEY] [--push-to-talk-seconds N]]
//! ```
//!
//! Dry-run is the default. `--fake` uses the fake backends (fixture frame,
//! scripted accessibility tree, input recorder): nothing on this machine is
//! captured or touched. Without `--fake` the native OS backends are used.
//! A headless client denies every confirmation and refuses drive mode.
//! `--display ID` chooses the display from the session's advertised list.
//! `--voice` records the default microphone for `--voice-seconds` (10 s) and
//! sends it exactly like a WAV file: nothing is recorded before that.
//! `--push-to-talk` records only while its hold key is down — hold, speak,
//! release — and sends the clip the same way.

use std::time::{Duration, Instant};

use crate::audio;
use crate::backend::{AgentState, Backends};
use crate::fakes;
use crate::privacy::{CaptureScope, TargetBinding};
use crate::protocol::{BrainEvent, DEFAULT_BRAIN_URL, Mode};
use crate::safety::ConfirmPolicy;
use crate::session::{Client, ClientConfig};
use crate::transport::WsTransport;

#[derive(Debug, Clone, PartialEq)]
pub struct Args {
    pub brain: String,
    pub text: Option<String>,
    pub voice_file: Option<String>,
    pub voice: bool,
    pub voice_seconds: u32,
    pub push_to_talk: bool,
    pub push_to_talk_key: u32,
    pub push_to_talk_seconds: u32,
    pub confirm: ConfirmMode,
    pub mode: Mode,
    pub private: Option<String>,
    pub display: u32,
    pub fake: bool,
    pub seconds: u64,
}

/// What the client answers to `confirm.request`.
///
/// `Deny` is the default and stays the default: a headless client that cannot
/// ask a human must not approve anything. `Interactive` is the only mode that
/// may drive the pointer, because there a human sees each command first.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ConfirmMode {
    /// Refuse every request. Safe anywhere, including unattended.
    Deny,
    /// Approve every request. Opt in deliberately: it removes the human check.
    Approve,
    /// Ask a human through the platform's UI before answering.
    Interactive,
}

impl ConfirmMode {
    pub fn parse(value: &str) -> Option<Self> {
        match value {
            "deny" => Some(Self::Deny),
            "approve" => Some(Self::Approve),
            "interactive" => Some(Self::Interactive),
            _ => None,
        }
    }
}

/// How long `--voice` records before it sends. Short enough to stay a request,
/// long enough to say one sentence.
pub const DEFAULT_VOICE_SECONDS: u32 = 10;

/// The default `--push-to-talk` hold key: **F24** (`VK_F24`, `0x87`).
///
/// F24 never appears in normal typing and no common global hotkey claims it,
/// so holding it cannot collide with the task on screen. Changeable with
/// `--push-to-talk-key`; `freefall_windows::pushtotalk::DEFAULT_HOLD_KEY`
/// exposes the same value to the native client.
pub const DEFAULT_PUSH_TO_TALK_KEY: u32 = 0x87;

/// How long `--push-to-talk` may record before it gives up waiting for the
/// hold key: the recording is cut off and reported as an error at this limit.
pub const DEFAULT_PUSH_TO_TALK_SECONDS: u32 = 30;

/// Hold-key names `--push-to-talk-key` accepts, as Windows virtual-key codes.
/// Only keys that never appear in normal typing and that no common global
/// hotkey uses are listed. Hyphens are optional (`right-ctrl` = `rightctrl`).
const PUSH_TO_TALK_KEYS: &[(&str, u32)] = &[
    ("f13", 0x7C),
    ("f14", 0x7D),
    ("f15", 0x7E),
    ("f16", 0x7F),
    ("f17", 0x80),
    ("f18", 0x81),
    ("f19", 0x82),
    ("f20", 0x83),
    ("f21", 0x84),
    ("f22", 0x85),
    ("f23", 0x86),
    ("f24", 0x87),
    ("scrolllock", 0x91),
    ("numlock", 0x90),
    ("capslock", 0x14),
    ("pause", 0x13),
    ("rightshift", 0xA1),
    ("rightctrl", 0xA3),
    ("rightalt", 0xA5),
];

/// Resolve a `--push-to-talk-key` name to its Windows virtual-key code.
/// Case and hyphens are ignored: `F24`, `f-24` and `f24` are the same key.
/// Unknown names are a clear error listing the accepted ones.
pub fn push_to_talk_key(name: &str) -> Result<u32, String> {
    let normalized: String = name
        .chars()
        .filter(|c| *c != '-')
        .map(|c| c.to_ascii_lowercase())
        .collect();
    PUSH_TO_TALK_KEYS
        .iter()
        .find(|(key, _)| *key == normalized)
        .map(|(_, code)| *code)
        .ok_or_else(|| {
            format!(
                "unknown push-to-talk key {name:?}; use one of {}",
                PUSH_TO_TALK_KEYS
                    .iter()
                    .map(|(key, _)| *key)
                    .collect::<Vec<_>>()
                    .join(", ")
            )
        })
}

pub fn parse_args(args: &[String]) -> Result<Args, String> {
    let mut a = Args {
        brain: DEFAULT_BRAIN_URL.into(),
        text: None,
        voice_file: None,
        voice: false,
        voice_seconds: DEFAULT_VOICE_SECONDS,
        push_to_talk: false,
        push_to_talk_key: DEFAULT_PUSH_TO_TALK_KEY,
        push_to_talk_seconds: DEFAULT_PUSH_TO_TALK_SECONDS,
        confirm: ConfirmMode::Deny,
        mode: Mode::DryRun,
        private: None,
        display: 1,
        fake: false,
        seconds: 30,
    };
    let mut it = args.iter();
    while let Some(flag) = it.next() {
        let mut value = || it.next().cloned().ok_or(format!("{flag} needs a value"));
        match flag.as_str() {
            "--brain" => a.brain = value()?,
            "--text" => a.text = Some(value()?),
            "--voice-file" => a.voice_file = Some(value()?),
            "--voice" => a.voice = true,
            "--voice-seconds" => {
                a.voice_seconds = value()?.parse().map_err(|_| "voice seconds must be a number")?
            }
            "--push-to-talk" => a.push_to_talk = true,
            "--push-to-talk-key" => a.push_to_talk_key = push_to_talk_key(&value()?)?,
            "--push-to-talk-seconds" => {
                a.push_to_talk_seconds = value()?
                    .parse()
                    .map_err(|_| "push-to-talk seconds must be a number")?
            }
            "--mode" => {
                a.mode = Mode::parse(&value()?).ok_or("mode is dry-run, background or drive")?
            }
            "--private" => a.private = Some(value()?),
            "--display" => {
                a.display = value()?
                    .parse()
                    .map_err(|_| "display must be a positive numeric ID")?;
                if a.display == 0 {
                    return Err("display must be a positive numeric ID".into());
                }
            }
            "--seconds" => a.seconds = value()?.parse().map_err(|_| "seconds must be a number")?,
            "--fake" => a.fake = true,
            "--confirm" => {
                a.confirm =
                    ConfirmMode::parse(&value()?).ok_or("confirm is deny, approve or interactive")?
            }
            "--help" | "-h" => return Err(USAGE.into()),
            other => return Err(format!("unknown argument {other}\n{USAGE}")),
        }
    }
    if a.mode == Mode::Drive && a.confirm != ConfirmMode::Interactive {
        return Err(
            "drive mode moves the real pointer and keyboard, so it needs a human approving each \
             command: pass --confirm interactive (there is no headless consent flow)"
                .into(),
        );
    }
    if a.text.as_ref().is_some_and(|text| text.trim().is_empty()) {
        return Err("--text must not be empty".into());
    }
    if a.voice_file
        .as_ref()
        .is_some_and(|path| path.trim().is_empty())
    {
        return Err("--voice-file must not be empty".into());
    }
    if !(1..=120).contains(&a.voice_seconds) {
        return Err("voice seconds must be between 1 and 120".into());
    }
    if !(1..=120).contains(&a.push_to_talk_seconds) {
        return Err("push-to-talk seconds must be between 1 and 120".into());
    }
    if (a.text.is_some() as u8
        + a.voice_file.is_some() as u8
        + a.voice as u8
        + a.push_to_talk as u8)
        > 1
    {
        return Err("choose only one of --text, --voice-file, --voice or --push-to-talk".into());
    }
    Ok(a)
}

/// Whether a run may post real input.
///
/// Drive mode is the only mode that moves the real pointer and keyboard, so its
/// consent is exactly "a human approves every command": `parse_args` refuses
/// `--mode drive` without `--confirm interactive`, and each command then goes
/// through the confirmer before anything is posted.
pub fn drive_consent(mode: Mode, confirm: ConfirmMode) -> bool {
    mode == Mode::Drive && confirm == ConfirmMode::Interactive
}

/// The lines a run reports back: what ran, what the agent said, and why the
/// brain refused a request. The last group matters — without it a refused voice
/// request ends in silence, because the session stops and the run never says
/// what happened.
pub fn report_lines(
    results: &[crate::protocol::CommandResult],
    said: &[String],
    log: &[String],
) -> Vec<String> {
    let mut out = Vec::new();
    for r in results {
        out.push(format!(
            "{} ok={} {}",
            r.cmd_id,
            r.ok,
            r.error.clone().unwrap_or_default()
        ));
    }
    out.extend(said.iter().map(|s| format!("say: {s}")));
    out.extend(
        log.iter()
            .filter(|line| line.starts_with("brain error"))
            .cloned(),
    );
    out
}

pub const USAGE: &str = "usage: freefall-client [--fake] [--brain URL] [--text TEXT | --voice-file WAV | --voice [--voice-seconds N] | --push-to-talk [--push-to-talk-key KEY] [--push-to-talk-seconds N]] [--mode dry-run|background|drive] [--confirm deny|approve|interactive] [--private NAME] [--display ID] [--seconds N]";

/// The fake app instance `--private` binds to in fake runs.
pub const FAKE_TARGET: TargetBinding = TargetBinding {
    pid: 4242,
    start_time: 1,
};

pub fn main(client_name: &str, real: fn() -> Result<Backends, String>) -> i32 {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let a = match parse_args(&args) {
        Ok(a) => a,
        Err(e) => {
            eprintln!("{e}");
            return 2;
        }
    };
    let backends = if a.fake {
        fakes::backends(a.private.as_ref().map(|_| FAKE_TARGET)).0
    } else {
        match real() {
            Ok(b) => b,
            Err(e) => {
                eprintln!("{e}");
                return 2;
            }
        }
    };
    match run(client_name, &a, backends) {
        Ok(lines) => {
            for l in lines {
                println!("{l}");
            }
            0
        }
        Err(e) => {
            eprintln!("error: {e}");
            1
        }
    }
}

/// Connect, send one request, answer the brain until the task ends or time is up.
pub fn run(client_name: &str, a: &Args, backends: Backends) -> Result<Vec<String>, String> {
    let target = (a.fake && a.private.is_some()).then_some(FAKE_TARGET);
    run_with_target(client_name, a, backends, target)
}

/// Run with a platform-resolved private target. Fake clients can use
/// [`run`] and its stable fixture binding; real clients supply their OS
/// process identity here.
pub fn run_with_target(
    client_name: &str,
    a: &Args,
    backends: Backends,
    target: Option<TargetBinding>,
) -> Result<Vec<String>, String> {
    run_with_policy(client_name, a, backends, target, None)
}

/// Run with an explicit confirmation policy.
///
/// `interactive` is the UI half of [`ConfirmMode::Interactive`]: a platform
/// that can ask a human passes its confirmer here. Without one, asking for
/// `--confirm interactive` is a hard error rather than a silent fallback,
/// because a client that cannot ask must never quietly approve.
pub fn run_with_policy(
    client_name: &str,
    a: &Args,
    mut backends: Backends,
    target: Option<TargetBinding>,
    interactive: Option<Box<dyn crate::safety::Confirmer>>,
) -> Result<Vec<String>, String> {
    let confirm = match (a.confirm, interactive) {
        (ConfirmMode::Deny, _) => ConfirmPolicy::Deny,
        (ConfirmMode::Approve, _) => ConfirmPolicy::Approve,
        (ConfirmMode::Interactive, Some(confirmer)) => ConfirmPolicy::Interactive(confirmer),
        (ConfirmMode::Interactive, None) => {
            return Err(
                "interactive confirmation needs a UI, which this client build does not have"
                    .into(),
            );
        }
    };
    let voice_pcm = match (a.voice_file.as_deref(), a.voice, a.push_to_talk) {
        (Some(path), _, _) => Some(audio::load_wav(std::path::Path::new(path))?),
        (None, true, _) => {
            let captured = backends.mic.record(a.voice_seconds)?;
            Some(captured.pcm)
        }
        (None, false, true) => {
            let captured =
                backends
                    .mic
                    .record_until_released(a.push_to_talk_key, a.push_to_talk_seconds)?;
            Some(captured.pcm)
        }
        (None, false, false) => None,
    };
    let mut cfg = ClientConfig::new(client_name);
    cfg.mode = a.mode;
    cfg.confirm = confirm;
    cfg.drive_consent = drive_consent(a.mode, a.confirm);
    if !backends
        .capture
        .displays()
        .iter()
        .any(|display| display.id == a.display)
    {
        return Err(format!("unknown display ID {}", a.display));
    }
    cfg.scope = CaptureScope::FullScreen { display: a.display };
    if let Some(name) = &a.private {
        let binding =
            target.ok_or_else(|| format!("no on-screen window for private target {name:?}"))?;
        cfg.scope = CaptureScope::Private {
            display: a.display,
            binding,
            name: name.clone(),
        };
    }
    let t = WsTransport::connect(&a.brain, Duration::from_secs(5))?;
    let mut c = Client::new(cfg, t, backends);
    if voice_pcm.is_some() {
        c.companion().set_state(AgentState::Listening);
    }
    let created = c.start(Duration::from_secs(5))?;
    let mut out = vec![format!(
        "session {} with {}",
        created.session, created.brain
    )];
    c.capture_once()?;
    if let Some(text) = &a.text {
        c.send_text(text)?;
    }
    if let Some(pcm) = &voice_pcm {
        c.send_audio(pcm)?;
    }
    let deadline = Instant::now() + Duration::from_secs(a.seconds);
    let mut last_frame = Instant::now();
    let mut ended = a.text.is_none() && a.voice_file.is_none() && !a.voice && !a.push_to_talk;
    c.companion().set_state(AgentState::Thinking);
    while Instant::now() < deadline && !ended {
        c.companion().pump();
        if let Some(BrainEvent::TaskUpdated(t)) = c.pump(Duration::from_millis(200))?
            && matches!(t.state.as_str(), "done" | "stopped")
        {
            ended = true;
        }
        if c.stopped() {
            ended = true;
        }
        if last_frame.elapsed() >= Duration::from_secs(1) {
            c.capture_once()?;
            last_frame = Instant::now();
        }
    }
    out.extend(report_lines(&c.results, &c.said, &c.log));
    if !ended {
        out.push("timed out before the task ended".into());
    }
    // The companion is presentational: it reports how the run ended and never
    // decides anything.
    c.companion().set_label("");
    c.companion()
        .set_state(if ended { AgentState::Done } else { AgentState::Error });
    c.companion().pump();
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn s(v: &[&str]) -> Vec<String> {
        v.iter().map(|x| x.to_string()).collect()
    }

    #[test]
    fn drive_mode_stays_refused_without_a_human_in_the_loop() {
        // Drive moves the real pointer and keyboard. With no UI to ask, the
        // client must refuse rather than approve on the user's behalf.
        assert!(parse_args(&s(&["--mode", "drive"])).is_err());
        assert!(parse_args(&s(&["--mode", "drive", "--confirm", "approve"])).is_err());
        assert!(parse_args(&s(&["--mode", "drive", "--confirm", "deny"])).is_err());
        assert_eq!(
            parse_args(&s(&["--mode", "drive", "--confirm", "interactive"]))
                .unwrap()
                .mode,
            Mode::Drive
        );
    }

    #[test]
    fn confirm_defaults_to_deny_and_only_accepts_its_three_modes() {
        assert_eq!(parse_args(&s(&["--text", "hi"])).unwrap().confirm, ConfirmMode::Deny);
        for value in ["deny", "approve", "interactive"] {
            let a = parse_args(&s(&["--confirm", value])).unwrap();
            assert_eq!(a.confirm, ConfirmMode::parse(value).unwrap());
        }
        assert!(parse_args(&s(&["--confirm", "banana"])).is_err());
        assert!(parse_args(&s(&["--confirm"])).is_err());
    }

    #[test]
    fn interactive_confirmation_without_a_ui_is_an_error_not_a_silent_approve() {
        let a = parse_args(&s(&["--fake", "--confirm", "interactive", "--text", "hi"])).unwrap();
        let backends = fakes::backends(None).0;
        let error = run_with_policy("test", &a, backends, None, None).unwrap_err();
        assert!(error.contains("needs a UI"), "{error}");
    }

    #[test]
    fn dry_run_is_the_default_and_drive_is_refused() {
        let a = parse_args(&s(&["--fake", "--text", "hi"])).unwrap();
        assert_eq!(
            (a.mode, a.fake, a.brain.as_str()),
            (Mode::DryRun, true, DEFAULT_BRAIN_URL)
        );
        assert!(parse_args(&s(&["--mode", "drive"])).is_err());
        assert!(parse_args(&s(&["--mode"])).is_err());
        assert!(parse_args(&s(&["--bogus"])).is_err());
        assert_eq!(parse_args(&s(&["--display", "2"])).unwrap().display, 2);
        assert!(parse_args(&s(&["--display", "0"])).is_err());
        assert!(parse_args(&s(&["--display", "second"])).is_err());
        assert_eq!(
            parse_args(&s(&["--voice-file", "request.wav"]))
                .unwrap()
                .voice_file
                .as_deref(),
            Some("request.wav")
        );
        assert!(parse_args(&s(&["--text", "task", "--voice-file", "request.wav"])).is_err());
        assert!(parse_args(&s(&["--voice", "--voice-file", "request.wav"])).is_err());
        assert!(parse_args(&s(&["--voice", "--text", "task"])).is_err());
        let live = parse_args(&s(&["--voice", "--voice-seconds", "3"])).unwrap();
        assert!(live.voice);
        assert_eq!(live.voice_seconds, 3);
        assert_eq!(
            parse_args(&s(&["--voice"])).unwrap().voice_seconds,
            DEFAULT_VOICE_SECONDS
        );
        assert!(parse_args(&s(&["--voice-seconds", "0"])).is_err());
        assert!(parse_args(&s(&["--voice-seconds", "121"])).is_err());
        assert!(parse_args(&s(&["--voice-seconds", "soon"])).is_err());
        assert_eq!(
            parse_args(&s(&["--mode", "background", "--private", "FixtureApp"]))
                .unwrap()
                .private
                .as_deref(),
            Some("FixtureApp")
        );
    }

    #[test]
    fn push_to_talk_parses_alone_and_is_mutually_exclusive() {
        let solo = parse_args(&s(&["--push-to-talk"])).unwrap();
        assert!(solo.push_to_talk);
        assert_eq!(solo.push_to_talk_key, DEFAULT_PUSH_TO_TALK_KEY);
        assert_eq!(solo.push_to_talk_key, 0x87);
        assert_eq!(solo.push_to_talk_seconds, DEFAULT_PUSH_TO_TALK_SECONDS);

        let tuned = parse_args(&s(&[
            "--push-to-talk",
            "--push-to-talk-key",
            "f-23",
            "--push-to-talk-seconds",
            "5",
        ]))
        .unwrap();
        assert_eq!(tuned.push_to_talk_key, 0x86);
        assert_eq!(tuned.push_to_talk_seconds, 5);

        // Key names resolve to virtual-key codes; unknown ones are refused.
        assert_eq!(push_to_talk_key("F24").unwrap(), 0x87);
        assert_eq!(push_to_talk_key("right-ctrl").unwrap(), 0xA3);
        assert_eq!(push_to_talk_key("rightctrl").unwrap(), 0xA3);
        let unknown = push_to_talk_key("banana").unwrap_err();
        assert!(unknown.contains("banana"), "{unknown}");

        // Mutually exclusive with every other request kind.
        assert!(parse_args(&s(&["--push-to-talk", "--text", "task"])).is_err());
        assert!(parse_args(&s(&["--push-to-talk", "--voice"])).is_err());
        assert!(parse_args(&s(&["--push-to-talk", "--voice-file", "request.wav"])).is_err());
        assert!(parse_args(&s(&["--push-to-talk-key", "banana"])).is_err());

        // Durations stay inside the brain's 1..=120 s audio window.
        assert!(parse_args(&s(&["--push-to-talk-seconds", "0"])).is_err());
        assert!(parse_args(&s(&["--push-to-talk-seconds", "121"])).is_err());
        assert!(parse_args(&s(&["--push-to-talk-seconds", "soon"])).is_err());
    }

    #[test]
    fn unknown_display_is_rejected_before_connecting() {
        let args = parse_args(&s(&["--fake", "--display", "2"])).unwrap();
        let backends = fakes::backends(None).0;
        assert_eq!(
            run("test", &args, backends).unwrap_err(),
            "unknown display ID 2"
        );
    }

    #[test]
    fn drive_consent_is_the_human_in_the_loop() {
        // Without this the client refuses every drive command with
        // "drive needs consent" however it was started.
        assert!(drive_consent(Mode::Drive, ConfirmMode::Interactive));
        assert!(!drive_consent(Mode::Drive, ConfirmMode::Approve));
        assert!(!drive_consent(Mode::Drive, ConfirmMode::Deny));
        assert!(!drive_consent(Mode::Background, ConfirmMode::Interactive));
        assert!(!drive_consent(Mode::DryRun, ConfirmMode::Interactive));
    }

    #[test]
    fn the_report_says_why_the_brain_refused_a_request() {
        // A refused request (nothing was heard, the safety gate stopped it) must
        // reach the user: the session ends and the run would otherwise be silent.
        let said = s(&["done"]);
        let log = s(&[
            "brain error audio: I could not hear anything",
            "no frame: stale",
        ]);
        assert_eq!(
            report_lines(&[], &said, &log),
            vec![
                "say: done".to_string(),
                "brain error audio: I could not hear anything".to_string()
            ]
        );
    }
}

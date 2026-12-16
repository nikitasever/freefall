//! The command line both client binaries share.
//!
//! ```text
//! freefall-windows --fake [--brain ws://127.0.0.1:8765/v1/session]
//!                  [--mode dry-run|background] [--private NAME] [--display ID] [--seconds N]
//!                  [--text TEXT | --voice-file WAV | --voice [--voice-seconds N]]
//! ```
//!
//! Dry-run is the default. `--fake` uses the fake backends (fixture frame,
//! scripted accessibility tree, input recorder): nothing on this machine is
//! captured or touched. Without `--fake` the native OS backends are used.
//! A headless client denies every confirmation and refuses drive mode.
//! `--display ID` chooses the display from the session's advertised list.
//! `--voice` records the default microphone for `--voice-seconds` (10 s) and
//! sends it exactly like a WAV file: nothing is recorded before that.

use std::time::{Duration, Instant};

use crate::audio;
use crate::backend::Backends;
use crate::fakes;
use crate::privacy::{CaptureScope, TargetBinding};
use crate::protocol::{BrainEvent, DEFAULT_BRAIN_URL, Mode};
use crate::session::{Client, ClientConfig};
use crate::transport::WsTransport;

#[derive(Debug, Clone, PartialEq)]
pub struct Args {
    pub brain: String,
    pub text: Option<String>,
    pub voice_file: Option<String>,
    pub voice: bool,
    pub voice_seconds: u32,
    pub mode: Mode,
    pub private: Option<String>,
    pub display: u32,
    pub fake: bool,
    pub seconds: u64,
}

/// How long `--voice` records before it sends. Short enough to stay a request,
/// long enough to say one sentence.
pub const DEFAULT_VOICE_SECONDS: u32 = 10;

pub fn parse_args(args: &[String]) -> Result<Args, String> {
    let mut a = Args {
        brain: DEFAULT_BRAIN_URL.into(),
        text: None,
        voice_file: None,
        voice: false,
        voice_seconds: DEFAULT_VOICE_SECONDS,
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
            "--help" | "-h" => return Err(USAGE.into()),
            other => return Err(format!("unknown argument {other}\n{USAGE}")),
        }
    }
    if a.mode == Mode::Drive {
        return Err(
            "drive mode needs the app's consent flow, which this headless client does not have"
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
    if (a.text.is_some() as u8 + a.voice_file.is_some() as u8 + a.voice as u8) > 1 {
        return Err("choose only one of --text, --voice-file or --voice".into());
    }
    Ok(a)
}

pub const USAGE: &str = "usage: freefall-client [--fake] [--brain URL] [--text TEXT | --voice-file WAV | --voice [--voice-seconds N]] [--mode dry-run|background] [--private NAME] [--display ID] [--seconds N]";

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
    mut backends: Backends,
    target: Option<TargetBinding>,
) -> Result<Vec<String>, String> {
    let voice_pcm = match (a.voice_file.as_deref(), a.voice) {
        (Some(path), _) => Some(audio::load_wav(std::path::Path::new(path))?),
        (None, true) => {
            let captured = backends.mic.record(a.voice_seconds)?;
            Some(captured.pcm)
        }
        (None, false) => None,
    };
    let mut cfg = ClientConfig::new(client_name);
    cfg.mode = a.mode;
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
    let mut ended = a.text.is_none() && a.voice_file.is_none() && !a.voice;
    while Instant::now() < deadline && !ended {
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
    for r in &c.results {
        out.push(format!(
            "{} ok={} {}",
            r.cmd_id,
            r.ok,
            r.error.clone().unwrap_or_default()
        ));
    }
    out.extend(c.said.iter().map(|s| format!("say: {s}")));
    if !ended {
        out.push("timed out before the task ended".into());
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn s(v: &[&str]) -> Vec<String> {
        v.iter().map(|x| x.to_string()).collect()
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
    fn unknown_display_is_rejected_before_connecting() {
        let args = parse_args(&s(&["--fake", "--display", "2"])).unwrap();
        let backends = fakes::backends(None).0;
        assert_eq!(
            run("test", &args, backends).unwrap_err(),
            "unknown display ID 2"
        );
    }
}

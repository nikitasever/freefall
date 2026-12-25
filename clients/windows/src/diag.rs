//! `freefall-windows windows`, `freefall-windows elements <app>`,
//! `freefall-windows capture-smoke`, `freefall-windows mic [SECONDS]` and
//! `freefall-windows record <out.wav> [SECONDS]`: show on this terminal what
//! process identity, UI Automation, one capture frame and the microphone path
//! read, or record the microphone to a file the user asked for. The capture and
//! input backends are used by the native session client. Nothing is sent
//! anywhere and nothing is acted on.

use crate::{proc, wnd};

/// List the top-level windows with their owning app instance.
pub fn windows() -> i32 {
    wnd::dpi_aware();
    println!(
        "{:>7}  {:>20}  {:<24}  {:<6}  rect (x y w h, physical px)",
        "pid", "start (FILETIME)", "exe", "shown"
    );
    for w in wnd::list() {
        let o = w.info.owner;
        let exe = proc::image_path(o.pid)
            .map(|p| proc::exe_name(&p).to_string())
            .unwrap_or_default();
        let [x, y, width, height] = w.info.rect;
        println!(
            "{:>7}  {:>20}  {:<24}  {:<6}  {x} {y} {width} {height}",
            o.pid,
            o.start_time,
            exe,
            if w.info.on_screen { "yes" } else { "no" }
        );
    }
    0
}

/// Capture one monitor frame and report metadata without saving or sending it.
#[cfg(windows)]
pub fn capture_smoke() -> i32 {
    use freefall_client_core::backend::Capture;
    use freefall_client_core::privacy::CapturePlan;

    let mut capture = match crate::capture_win::WindowsCapture::new() {
        Ok(capture) => capture,
        Err(error) => {
            eprintln!("{error}");
            return 1;
        }
    };
    let Some(display) = capture.displays().into_iter().next() else {
        eprintln!("capture: Windows reported no displays");
        return 1;
    };
    let Some(region) = capture.display_bounds(display.id) else {
        eprintln!("capture: selected display has no bounds");
        return 1;
    };
    let plan = CapturePlan {
        region,
        target: None,
        keep: None,
        windows: None,
    };
    let frame = match capture.grab(display.id, &plan) {
        Ok(frame) => frame,
        Err(error) => {
            eprintln!("{error}");
            return 1;
        }
    };
    if frame.width == 0
        || frame.height == 0
        || frame.jpeg.len() < 4
        || frame.jpeg[..2] != [0xff, 0xd8]
        || frame.owner.is_some()
    {
        eprintln!("capture: returned frame is not a full-display JPEG");
        return 1;
    }
    println!(
        "WGC captured display {}: {}x{}, {} JPEG bytes",
        display.id,
        frame.width,
        frame.height,
        frame.jpeg.len()
    );
    0
}

#[cfg(not(windows))]
pub fn capture_smoke() -> i32 {
    eprintln!("Windows.Graphics.Capture is only available on Windows");
    1
}

/// List the input devices and record a moment of audio, reporting only
/// metadata and levels. The samples stay in this process and are dropped.
#[cfg(windows)]
pub fn mic(seconds: u32) -> i32 {
    use freefall_client_core::backend::VoiceIn;

    let mut mic = crate::mic::WasapiMic::new();
    let inputs = mic.inputs();
    if inputs.is_empty() {
        println!("no active input devices");
    } else {
        println!("{} active input device(s):", inputs.len());
        for (index, name) in inputs.iter().enumerate() {
            println!("  {}. {name}", index + 1);
        }
    }
    println!("recording {seconds} s from the default input device...");
    let capture = match mic.record(seconds) {
        Ok(capture) => capture,
        Err(error) => {
            eprintln!("{error}");
            return 1;
        }
    };
    let frames = capture.pcm.len() / 2;
    if capture.pcm.is_empty() || capture.pcm.len() % 2 != 0 {
        eprintln!("audio: capture did not produce 16-bit PCM");
        return 1;
    }
    let silent = capture.peak == 0.0;
    println!(
        "microphone {device}: {rate} Hz {channels} ch -> 24000 Hz mono, {frames} frames, peak {peak:.3}, rms {rms:.3}{note}",
        device = capture.device,
        rate = capture.source_rate,
        channels = capture.source_channels,
        peak = capture.peak,
        rms = capture.rms,
        note = if silent { " (silent)" } else { "" },
    );
    println!("no audio was saved or sent.");
    0
}

#[cfg(not(windows))]
pub fn mic(_seconds: u32) -> i32 {
    eprintln!("WASAPI microphone capture is only available on Windows");
    1
}

/// Record the default microphone into a WAV file the user can play back and
/// then hand to `--voice-file`. The brain is not contacted at all here.
pub fn record(args: &[String]) -> i32 {
    let usage = "usage: freefall-windows record <out.wav> [seconds]";
    let (Some(path), seconds) = (args.first(), args.get(1)) else {
        eprintln!("{usage}");
        return 2;
    };
    let seconds = match seconds.map(|value| value.parse::<u32>()) {
        None => Ok(DEFAULT_RECORD_SECONDS),
        Some(Ok(seconds)) if (1..=120).contains(&seconds) => Ok(seconds),
        Some(Ok(_)) => Err("seconds must be between 1 and 120".to_string()),
        Some(Err(_)) => Err("seconds must be a number".to_string()),
    };
    let seconds = match seconds {
        Ok(seconds) => seconds,
        Err(error) => {
            eprintln!("{error}\n{usage}");
            return 2;
        }
    };
    if let Err(error) = write_recording(path, seconds) {
        eprintln!("{error}");
        return 1;
    }
    0
}

/// How long `record` runs when the caller does not say.
pub const DEFAULT_RECORD_SECONDS: u32 = 10;

#[cfg(windows)]
fn write_recording(path: &str, seconds: u32) -> Result<(), String> {
    use freefall_client_core::audio;
    use freefall_client_core::backend::VoiceIn;

    let mut mic = crate::mic::WasapiMic::new();
    let capture = mic.record(seconds)?;
    let wav = audio::wav_file(&capture.pcm, audio::OUTPUT_RATE, 1)?;
    std::fs::write(path, wav)
        .map_err(|error| format!("audio: could not write {path}: {error}"))?;
    println!(
        "recorded {seconds} s from {device} to {path} (peak {peak:.3}, rms {rms:.3})",
        device = capture.device,
        peak = capture.peak,
        rms = capture.rms,
    );
    Ok(())
}

#[cfg(not(windows))]
fn write_recording(_path: &str, _seconds: u32) -> Result<(), String> {
    Err("WASAPI microphone capture is only available on Windows".into())
}

/// Show the interactive confirmation pill once and print the decision.
///
/// Nothing is executed either way: this exercises the consent flow that
/// `--confirm interactive` uses, so it can be checked by eye and by script.
pub fn overlay_demo(seconds: u32, preview_path: Option<&str>) -> i32 {
    #[cfg(windows)]
    {
        use freefall_client_core::backend::{InkCommand, InkShape};
        use std::time::{Duration, Instant};

        let secs = seconds.clamp(1, 30);
        let mut ink = match crate::ink::InkOverlay::new() {
            Ok(o) => o,
            Err(e) => {
                eprintln!("overlay-demo error: {e}");
                return 1;
            }
        };
        let ttl_ms = u64::from(secs) * 1000;
        ink.draw(InkCommand {
            shape: InkShape::Rect {
                x: 220,
                y: 180,
                w: 360,
                h: 220,
                dashed: false,
            },
            color: [53, 124, 244],
            ttl_ms,
        });
        ink.draw(InkCommand {
            shape: InkShape::Circle {
                cx: 400,
                cy: 290,
                r: 46,
            },
            color: [63, 208, 139],
            ttl_ms,
        });
        ink.draw(InkCommand {
            shape: InkShape::Arrow {
                x1: 660,
                y1: 228,
                x2: 454,
                y2: 282,
            },
            color: [255, 108, 56],
            ttl_ms,
        });
        ink.draw(InkCommand {
            shape: InkShape::Label {
                x: 684,
                y: 170,
                text: "1 · Нажмите здесь".into(),
            },
            color: [53, 124, 244],
            ttl_ms,
        });
        if let Some(path) = preview_path {
            std::thread::sleep(std::time::Duration::from_millis(280));
            if let Err(e) = ink.render_preview_bmp(path, [180, 130, 660, 310]) {
                eprintln!("overlay-demo preview error: {e}");
                ink.clear();
                ink.close();
                return 1;
            }
            println!("saved ink alpha preview: {path}");
        }
        println!("showing 32-bit alpha InkOverlay demo for {secs}s (excluded from WGC capture)");
        let deadline = Instant::now() + Duration::from_secs(u64::from(secs));
        while Instant::now() < deadline {
            ink.pump();
            std::thread::sleep(Duration::from_millis(20));
        }
        ink.clear();
        ink.close();
        0
    }
    #[cfg(not(windows))]
    {
        let _ = seconds;
        eprintln!("overlay-demo is only available on Windows");
        1
    }
}

/// Show the animated Skydive-style floating agent cursor gliding across the
/// desktop, and optionally save a dark/light showcase BMP for visual auditing.
pub fn cursor_demo(seconds: u32, preview_path: Option<&str>) -> i32 {
    #[cfg(windows)]
    {
        use freefall_client_core::backend::CursorAction;
        use std::time::{Duration, Instant};

        let secs = seconds.clamp(1, 30);
        let mut cursor = match crate::agent_cursor::AgentCursor::new() {
            Ok(c) => c,
            Err(e) => {
                eprintln!("cursor-demo error: {e}");
                return 1;
            }
        };
        if let Some(path) = preview_path {
            if let Err(e) = cursor.render_showcase_bmp(path) {
                eprintln!("cursor-demo preview error: {e}");
                cursor.close();
                return 1;
            }
            println!("saved agent cursor showcase preview: {path}");
        }
        println!("showing FreefallAgentCursor demo for {secs}s (excluded from WGC capture)");
        let waypoints: [(i32, i32, CursorAction, &str, u64); 4] = [
            (460, 320, CursorAction::Point, "Смотрю", 950),
            (860, 420, CursorAction::Click, "Нажимаю", 900),
            (1160, 360, CursorAction::Drag, "Перетаскиваю", 950),
            (720, 560, CursorAction::DoubleClick, "2× клик", 950),
        ];
        let deadline = Instant::now() + Duration::from_secs(u64::from(secs));
        let mut step = 0usize;
        let mut next_step = Instant::now();
        while Instant::now() < deadline {
            if Instant::now() >= next_step {
                let (x, y, action, label, wait_ms) = waypoints[step % waypoints.len()];
                cursor.move_to(x, y, action, label);
                step += 1;
                next_step = Instant::now() + Duration::from_millis(wait_ms);
            }
            cursor.pump();
            std::thread::sleep(Duration::from_millis(16));
        }
        cursor.hide();
        cursor.close();
        0
    }
    #[cfg(not(windows))]
    {
        let _ = (seconds, preview_path);
        eprintln!("cursor-demo is only available on Windows");
        1
    }
}

pub fn confirm_demo(seconds: u32) -> i32 {
    use freefall_client_core::protocol::ConfirmRequest;

    let request = ConfirmRequest {
        confirm_id: "demo".into(),
        cmd_id: Some("c_000000000001".into()),
        summary: "press Search in the Directory window".into(),
        countdown_s: f64::from(seconds.clamp(1, 3600)),
    };
    println!("showing the confirmation pill; Esc, Enter, the close button and the countdown all cancel; Alt+R or the mouse runs");
    let approved = ask_for_demo(&request);
    println!(
        "answer: {}",
        if approved { "Run (approved)" } else { "Cancel (denied)" }
    );
    0
}

#[cfg(windows)]
fn ask_for_demo(request: &freefall_client_core::protocol::ConfirmRequest) -> bool {
    use freefall_client_core::safety::Confirmer;
    use std::time::Duration;

    let mut confirmer = crate::confirm::WinConfirmer::with_timeout(Duration::from_secs_f64(
        request.countdown_s.max(1.0),
    ));
    confirmer.confirm(request)
}

#[cfg(not(windows))]
fn ask_for_demo(_request: &freefall_client_core::protocol::ConfirmRequest) -> bool {
    eprintln!("the interactive confirmation pill is only available on Windows");
    false
}

/// Print the numbered element table the brain would get for one app.
#[cfg(windows)]
pub fn elements(args: &[String]) -> i32 {
    use freefall_client_core::backend::Accessibility;
    use freefall_client_core::privacy::element_table;

    let raw = args.iter().any(|a| a == "--raw");
    let Some(query) = args
        .iter()
        .find(|a| !a.starts_with("--"))
        .map(String::as_str)
    else {
        eprintln!("usage: freefall-windows elements <pid | exe name> [--raw]");
        return 2;
    };
    wnd::dpi_aware();
    let windows = wnd::list();
    let Some((target, exe)) = wnd::resolve(&windows, query, &proc::image_path) else {
        eprintln!("no on-screen window of {query:?}");
        return 1;
    };
    // One frame pixel per physical pixel over the union of the target's windows.
    let rects: Vec<[f64; 4]> = windows
        .iter()
        .filter(|w| w.info.owner == target && w.info.on_screen)
        .map(|w| w.info.rect)
        .collect();
    let (x1, y1) = rects
        .iter()
        .fold((f64::MAX, f64::MAX), |(a, b), r| (a.min(r[0]), b.min(r[1])));
    let (x2, y2) = rects.iter().fold((f64::MIN, f64::MIN), |(a, b), r| {
        (a.max(r[0] + r[2]), b.max(r[1] + r[3]))
    });
    let region = [x1, y1, x2 - x1, y2 - y1];
    let frame = [region[2] as u32, region[3] as u32];
    let mut ax = match crate::uia_win::UiaAccessibility::new() {
        Ok(ax) => ax,
        Err(e) => {
            eprintln!("{e}");
            return 1;
        }
    };
    let t0 = std::time::Instant::now();
    let tree = match ax.tree(target, region, frame) {
        Ok(t) => t,
        Err(e) => {
            eprintln!("{e}");
            return 1;
        }
    };
    let read_ms = t0.elapsed().as_millis();
    if raw {
        // The tree before the core's filter: every node with its owner, to
        // see why something is or is not listed. Values are never printed.
        fn dump(n: &freefall_client_core::privacy::AxNode, depth: usize, count: &mut usize) {
            *count += 1;
            if *count > 400 {
                return;
            }
            let owner = n
                .owner
                .map(|o| o.pid.to_string())
                .unwrap_or_else(|| "?".into());
            let name = n.title.as_deref().or(n.label.as_deref()).unwrap_or("");
            let secure = if n.secure { " SECURE" } else { "" };
            println!(
                "{:indent$}{} {name:?} pid {owner}{secure} @ {:?}",
                "",
                n.role,
                n.rect,
                indent = depth * 2
            );
            for c in &n.children {
                dump(c, depth + 1, count);
            }
        }
        let mut count = 0;
        for r in &tree {
            dump(r, 0, &mut count);
        }
        return 0;
    }
    let (table, truncated) = element_table(&tree, target, frame);
    println!(
        "{exe} pid {} start {}: {} windows, region {region:?}, {} elements{} ({read_ms} ms)",
        target.pid,
        target.start_time,
        rects.len(),
        table.len(),
        if truncated { " (truncated)" } else { "" }
    );
    for e in table {
        let name = e.title.or(e.label).or(e.id).unwrap_or_default();
        let value = e.value.map(|v| format!(" = {v:?}")).unwrap_or_default();
        let off = if e.enabled == Some(false) {
            " (disabled)"
        } else {
            ""
        };
        println!(
            "#{:<4} {:<9} {name:?}{value}{off}  @ {} {} {} {}",
            e.n.unwrap_or(0),
            e.role,
            e.x,
            e.y,
            e.w,
            e.h
        );
    }
    0
}

#[cfg(not(windows))]
pub fn elements(_args: &[String]) -> i32 {
    eprintln!("UI Automation is only available on Windows");
    1
}

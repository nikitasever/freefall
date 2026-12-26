//! One client session with the brain: send frames and element tables, run the
//! brain's commands through the mode gate, answer confirmations and queries.
//!
//! Defaults are the safe ones: dry-run mode (plan, post nothing), full-screen
//! capture unless the user picks Private mode, confirmations denied by a
//! client without UI, Esc twice stops everything.

use std::collections::VecDeque;
use std::time::{Duration, Instant};

use serde::Serialize;
use serde_json::{Value, json};

use crate::backend::{AxAction, AgentState, Backends, CursorAction, InkCommand, InkShape};
use crate::lines::{self, Line};
use crate::media::{self, MediaKind};
use crate::plan::{self, Mapping};
use crate::privacy::{self, CaptureScope, FrameGuard, TargetBinding};
use crate::protocol::*;
use crate::safety::{self, ConfirmPolicy, Decision, InputArbiter, UserEvent};
use crate::transport::{Incoming, Transport};

/// Not `Clone`: [`ConfirmPolicy::Interactive`] owns its confirmer.
#[derive(Debug)]
pub struct ClientConfig {
    /// `client` in session.create, e.g. "freefall-windows/0.1".
    pub client_name: String,
    pub mode: Mode,
    pub scope: CaptureScope,
    pub drive_consent: bool,
    pub confirm: ConfirmPolicy,
    pub local_tts: bool,
    pub show_companion: bool,
}

impl ClientConfig {
    pub fn new(client_name: &str) -> Self {
        ClientConfig {
            client_name: client_name.to_string(),
            mode: Mode::DryRun,
            scope: CaptureScope::FullScreen { display: 1 },
            drive_consent: false,
            confirm: ConfirmPolicy::Deny,
            local_tts: true,
            show_companion: true,
        }
    }
}

// At 250 ms capture interval (4 fps) during active tasks, 16 frames evicted
// mappings after only 4 s — faster than slow LLM turns or confirm dialogs.
// 512 Mapping entries (~24 KB) keep 128 s of history while unknown seqs still
// fail closed with `no_frame_mapping`.
const KEEP_FRAMES: usize = 512;
const KEEP_TABLES: usize = 8;

pub struct Client<T: Transport> {
    pub cfg: ClientConfig,
    t: T,
    b: Backends,
    started: Instant,
    ids: u64,
    pub session: Option<String>,
    seq: u32,
    audio_seq: u32,
    frames: VecDeque<(u32, Mapping)>,
    guard: FrameGuard,
    tables: VecDeque<(String, Vec<AxElement>)>,
    last_table: Option<(Vec<AxElement>, [u32; 2])>,
    table_serial: u32,
    arbiter: InputArbiter,
    in_flight: Vec<String>,
    stopped: bool,
    /// Local-only notes (never sent to the brain or a model).
    pub log: Vec<String>,
    pub said: Vec<String>,
    pub labels: Vec<String>,
    pub results: Vec<CommandResult>,
    pub live_active: bool,
    pub headset_mode: bool,
    pub speak_live: bool,
    live_output_muted: bool,
    pub live_error: Option<String>,
    pub transcripts: Vec<LiveTranscript>,
}

impl<T: Transport> Client<T> {
    pub fn new(cfg: ClientConfig, t: T, b: Backends) -> Self {
        let guard = FrameGuard::new(&cfg.scope);
        Client {
            cfg,
            t,
            b,
            started: Instant::now(),
            ids: 0,
            session: None,
            seq: 0,
            audio_seq: 0,
            frames: VecDeque::new(),
            guard,
            tables: VecDeque::new(),
            last_table: None,
            table_serial: 0,
            arbiter: InputArbiter::new(),
            in_flight: Vec::new(),
            stopped: false,
            log: Vec::new(),
            said: Vec::new(),
            labels: Vec::new(),
            results: Vec::new(),
            live_active: false,
            headset_mode: false,
            speak_live: false,
            live_output_muted: false,
            live_error: None,
            transcripts: Vec::new(),
        }
    }

    pub fn now(&self) -> f64 {
        self.started.elapsed().as_secs_f64()
    }

    /// The on-screen companion, so the driver can animate it while it waits.
    /// Purely present: nothing the agent does depends on it.
    pub fn companion(&mut self) -> &mut dyn crate::backend::Companion {
        &mut *self.b.companion
    }

    /// Record a fixed-length WAV/PCM clip from the microphone backend.
    pub fn record_mic(&mut self, seconds: u32) -> Result<Vec<u8>, String> {
        self.b.mic.record(seconds).map(|clip| clip.pcm)
    }

    /// Open a streaming 24 kHz PCM16 microphone feed for Live mode.
    pub fn open_mic_stream(&mut self) -> Result<Box<dyn crate::backend::VoiceStream>, String> {
        self.b.mic.open_stream()
    }

    pub fn stopped(&self) -> bool {
        self.stopped
    }

    /// Clear a previous stop/kill-switch so a persistent interactive session can
    /// accept the next user request.
    pub fn resume(&mut self) {
        self.stopped = false;
        self.arbiter.reset();
        while let Ok(Some(_)) = self.b.input.poll_user_event() {}
    }

    /// Stop the active task immediately (user clicked Stop in the tray UI).
    pub fn user_stop(&mut self) -> Result<(), String> {
        self.stopped = true;
        self.b.voice_out.flush();
        self.b.companion.stop_speaking();
        self.b.companion.clear_ink();
        self.b.companion.hide_agent_cursor();
        let nack = InputNack {
            scope: NackScope::Escape,
            cmd_ids: self.in_flight.clone(),
            released: Vec::new(),
            reason: None,
        };
        self.in_flight.clear();
        self.send(ev::INPUT_NACK, &nack)
    }

    fn send(&mut self, kind: &str, data: &impl Serialize) -> Result<(), String> {
        self.ids += 1;
        let text = encode(kind, self.session.as_deref(), self.now(), self.ids, data);
        self.t.send_text(text)
    }

    fn isolated(&self) -> bool {
        self.cfg.mode == Mode::Background
            && matches!(&self.cfg.scope, CaptureScope::Private { name, binding, .. }
                if name == &format!("{}@{}", binding.pid, binding.start_time))
    }

    fn check_isolated_window(&self, target: TargetBinding) -> Result<(), String> {
        if self.isolated() && !privacy::single_window(target, &self.b.capture.windows()) {
            return Err("background: expected one visible target window".into());
        }
        Ok(())
    }

    fn binding(&self) -> Option<TargetBinding> {
        self.cfg.scope.binding()
    }

    /// Send `session.create` and wait for `session.created`.
    pub fn start(&mut self, timeout: Duration) -> Result<SessionCreated, String> {
        let mut modes = vec![Mode::DryRun, Mode::Guide];
        if !modes.contains(&self.cfg.mode) {
            modes.push(self.cfg.mode);
        }
        let target_app = match &self.cfg.scope {
            CaptureScope::Private { name, .. } => Some(name.clone()),
            CaptureScope::FullScreen { .. } => None,
        };
        let mut capabilities = Vec::new();
        if target_app.is_some() {
            capabilities.push(CAPABILITIES[0].to_string()); // ax.query
            capabilities.push(CAPABILITIES[1].to_string()); // ax.elements
        }
        capabilities.push(CAPABILITIES[2].to_string()); // live
        capabilities.push(CAPABILITIES[3].to_string()); // voice.out
        if self.b.input.name() == "send-input" && target_app.is_none() {
            capabilities.push(CAPABILITIES[4].to_string());
            capabilities.push(CAPABILITIES[5].to_string());
        }
        let create = SessionCreate {
            client: self.cfg.client_name.clone(),
            displays: self.b.capture.displays(),
            modes,
            mode: self.cfg.mode,
            input_backend: if matches!(self.cfg.mode, Mode::DryRun | Mode::Guide) {
                "dry-run".into()
            } else {
                self.b.input.name().into()
            },
            target_app,
            capabilities,
            drive_consent: (self.cfg.mode == Mode::Drive).then_some(self.cfg.drive_consent),
        };
        self.send(ev::SESSION_CREATE, &create)?;
        let deadline = Instant::now() + timeout;
        while Instant::now() < deadline {
            if let Some(BrainEvent::SessionCreated(c)) = self.pump(deadline - Instant::now())? {
                return Ok(c);
            }
        }
        Err("no session.created from the brain".into())
    }

    pub fn send_text(&mut self, text: &str) -> Result<(), String> {
        self.send(ev::INPUT_TEXT_APPEND, &json!({ "text": text }))
    }

    pub fn send_live_mic(&mut self, pcm: &mut [u8]) -> Result<(), String> {
        if !self.live_active || pcm.is_empty() || self.stopped {
            return Ok(());
        }
        if !self.headset_mode && self.b.voice_out.suppress_mic() {
            pcm.fill(0);
        }
        self.send_audio_chunk(pcm)
    }

    pub fn send_audio_chunk(&mut self, pcm: &[u8]) -> Result<(), String> {
        const CHUNK_BYTES: usize = 24 * 1024;
        if pcm.is_empty() {
            return Ok(());
        }
        if pcm.len() % 2 != 0 {
            return Err("audio: expected PCM16 sample alignment".into());
        }
        for chunk in pcm.chunks(CHUNK_BYTES) {
            self.audio_seq = self.audio_seq.wrapping_add(1);
            self.t.send_binary(media::encode(
                MediaKind::AudioIn,
                self.now(),
                self.audio_seq,
                chunk,
            ))?;
        }
        Ok(())
    }

    pub fn send_audio(&mut self, pcm: &[u8]) -> Result<(), String> {
        const MAX_AUDIO_BYTES: usize = 24_000 * 2 * 120;
        if pcm.is_empty() || pcm.len() % 2 != 0 || pcm.len() > MAX_AUDIO_BYTES {
            return Err("audio: expected 1 to 120 seconds of PCM16 audio".into());
        }
        self.send_audio_chunk(pcm)?;
        self.send(ev::INPUT_AUDIO_END, &json!({}))
    }

    pub fn start_live(&mut self, provider: Option<&str>) -> Result<(), String> {
        self.speak_live = true;
        self.live_error = None;
        self.send(
            ev::LIVE_START,
            &LiveStart {
                provider: provider.map(str::to_string),
            },
        )
    }

    pub fn mute_live_output(&mut self, muted: bool) {
        self.live_output_muted = muted;
        if muted && self.live_active {
            self.b.voice_out.flush();
        }
    }

    pub fn stop_live(&mut self) -> Result<(), String> {
        self.live_active = false;
        self.speak_live = false;
        self.b.voice_out.flush();
        self.send(ev::LIVE_STOP, &json!({}))
    }

    /// Capture and send one frame if the scope allows it, then the target's
    /// element table (Private mode). Returns whether a frame was sent.
    pub fn capture_once(&mut self) -> Result<bool, String> {
        if self.stopped || self.guard.tripped().is_some() {
            return Ok(false);
        }
        let display = self.cfg.scope.display();
        let bounds = self
            .b
            .capture
            .display_bounds(display)
            .ok_or("unknown display")?;
        let windows = self.b.capture.windows();
        if self.isolated() {
            let target = self.binding().ok_or("no_target_app")?;
            if !privacy::single_window(target, &windows) {
                return Err("background: expected one visible target window".into());
            }
        }
        let plan = match privacy::plan_capture(&self.cfg.scope, bounds, &windows) {
            Ok(p) => p,
            Err(why) => {
                self.log.push(format!("no frame: {why:?}"));
                return Ok(false);
            }
        };
        let frame = self.b.capture.grab(display, &plan)?;
        if !self.guard.allow(frame.owner, self.b.probe.as_ref()) {
            self.log.push(format!(
                "capture stopped: {}",
                self.guard.tripped().unwrap_or("guard")
            ));
            return Ok(false);
        }
        self.seq += 1;
        let seq = self.seq;
        let size = [frame.width, frame.height];
        self.t.send_binary(media::encode(
            MediaKind::ScreenFrame,
            self.now(),
            seq,
            &frame.jpeg,
        ))?;
        let private = plan.keep.is_some();
        let meta = FrameMeta {
            seq,
            width: frame.width,
            height: frame.height,
            display,
            scale: frame.width as f64 / plan.region[2],
            changed_rect: None,
            region: private.then_some(plan.region),
            windows: plan.windows,
        };
        self.send(ev::FRAME_META, &meta)?;
        self.frames.push_back((
            seq,
            Mapping {
                region: plan.region,
                frame: size,
            },
        ));
        while self.frames.len() > KEEP_FRAMES {
            self.frames.pop_front();
        }
        if let Some(target) = self.binding() {
            self.send_table(target, seq, plan.region, size)?;
        }
        Ok(true)
    }

    fn send_table(
        &mut self,
        target: TargetBinding,
        seq: u32,
        region: [f64; 4],
        size: [u32; 2],
    ) -> Result<(), String> {
        self.check_isolated_window(target)?;
        let tree = self.b.ax.tree(target, region, size)?;
        let (elements, truncated) = privacy::element_table(&tree, target, size);
        if self.last_table.as_ref() == Some(&(elements.clone(), size))
            && let Some((table, _)) = self.tables.back()
        {
            let table = table.clone();
            return self.send(
                ev::AX_ELEMENTS,
                &AxElements {
                    table,
                    frame_seq: seq,
                    frame: size,
                    elements: None,
                    truncated: None,
                    unchanged: Some(true),
                },
            );
        }
        self.table_serial += 1;
        let table = format!("t{}", self.table_serial);
        self.tables.push_back((table.clone(), elements.clone()));
        while self.tables.len() > KEEP_TABLES {
            self.tables.pop_front();
        }
        self.last_table = Some((elements.clone(), size));
        self.send(
            ev::AX_ELEMENTS,
            &AxElements {
                table,
                frame_seq: seq,
                frame: size,
                elements: Some(elements),
                truncated: truncated.then_some(true),
                unchanged: None,
            },
        )
    }

    /// Receive and handle at most one message.
    pub fn pump(&mut self, timeout: Duration) -> Result<Option<BrainEvent>, String> {
        let deadline = Instant::now() + timeout;
        loop {
            self.drain_user_events()?;
            let remaining = deadline.saturating_duration_since(Instant::now());
            if remaining.is_zero() {
                return Ok(None);
            }
            let wait = remaining.min(Duration::from_millis(25));
            let incoming = match self.t.recv(wait)? {
                None => continue,
                Some(Incoming::Binary(bytes)) => {
                    if let Ok((MediaKind::VoiceOut, _, _, payload)) = media::decode(&bytes)
                        && !self.stopped
                        && !(self.live_output_muted && (self.live_active || self.speak_live))
                    {
                        let _ = self.b.voice_out.play_pcm(payload);
                    }
                    continue;
                }
                Some(Incoming::Closed) => return Err("brain closed the session".into()),
                Some(Incoming::Text(t)) => t,
            };
            self.drain_user_events()?;
            let event = BrainEvent::parse(&incoming)?;
            self.handle(&event)?;
            return Ok(Some(event));
        }
    }

    fn handle(&mut self, event: &BrainEvent) -> Result<(), String> {
        match event {
            BrainEvent::SessionCreated(c) => self.session = Some(c.session.clone()),
            BrainEvent::Label(l) => {
                self.labels.push(l.label.clone());
                let state = match l.label.as_str() {
                    "Listening" => AgentState::Listening,
                    "Thinking" => AgentState::Thinking,
                    "Working" => AgentState::Working,
                    "Paused" | "Waiting for you" => AgentState::Paused,
                    "Error" => AgentState::Error,
                    "Done" => AgentState::Done,
                    _ => AgentState::Idle,
                };
                self.b.companion.set_state(state);
                self.b
                    .companion
                    .set_label(l.detail.as_deref().unwrap_or(""));
            }
            BrainEvent::Say(s) => {
                self.said.push(s.text.clone());
                if self.cfg.local_tts && !self.speak_live {
                    self.b.companion.say(&s.text);
                } else {
                    self.b.companion.show_bubble(&s.text);
                }
            }
            BrainEvent::InkDraw(ink) => {
                self.handle_ink_draw(ink);
            }
            BrainEvent::Error(e) => {
                self.log
                    .push(format!("brain error {}: {}", e.code, e.message));
                self.b.companion.set_state(AgentState::Error);
            }
            BrainEvent::LiveState(ls) => {
                self.live_active = ls.on;
                self.live_error = ls.error.clone();
                if !ls.on {
                    self.speak_live = false;
                    self.b.voice_out.flush();
                }
                self.b.companion.set_state(if ls.on {
                    AgentState::Listening
                } else if ls.error.is_some() {
                    AgentState::Error
                } else {
                    AgentState::Idle
                });
            }
            BrainEvent::LiveTranscript(t) => {
                self.transcripts.push(t.clone());
                if t.role == "agent" {
                    self.b.companion.show_bubble(&t.text);
                } else {
                    self.b.companion.set_label(&t.text);
                }
            }
            BrainEvent::LiveActivity(a) => {
                if a.interrupted == Some(true) || (self.headset_mode && a.who == "user" && a.active) {
                    self.b.voice_out.flush();
                }
                if a.who == "user" && a.active {
                    self.b.companion.set_state(AgentState::Listening);
                }
            }
            BrainEvent::Commands(c) => {
                let mut results = Vec::with_capacity(c.cmds.len());
                self.in_flight = c.cmds.iter().map(|c| c.cmd_id.clone()).collect();
                let mut interrupted = false;
                for (index, command) in c.cmds.iter().enumerate() {
                    self.in_flight = c.cmds[index..].iter().map(|c| c.cmd_id.clone()).collect();
                    if !interrupted && self.drain_user_events()? {
                        interrupted = true;
                    }
                    if interrupted {
                        results.push(CommandResult {
                            cmd_id: command.cmd_id.clone(),
                            ok: false,
                            at: self.now(),
                            error: Some("bad_command: interrupted by user input".into()),
                            observed: None,
                        });
                    } else {
                        if let Some(target) = command.target
                            && let Some(m) = self.frame_mapping(command.frame_seq.or(command.seq))
                            && let Ok((gx, gy)) =
                                m.to_global(target.x.round() as i64, target.y.round() as i64)
                        {
                            self.b
                                .companion
                                .fly_to(gx.round() as i32, gy.round() as i32);
                        }
                        results.push(self.execute(command));
                        if self.drain_user_events()? {
                            interrupted = true;
                        }
                    }
                }
                self.in_flight.clear();
                self.results.extend(results.iter().cloned());
                self.send(ev::COMMAND_RESULTS, &CommandResults { results })?;
            }
            BrainEvent::ConfirmRequest(r) => {
                // Safety property: a stopped session denies without asking
                // anyone, whatever the policy (or its confirmer) would say.
                let approved = if self.stopped {
                    false
                } else {
                    self.cfg.confirm.ask(r)
                };
                self.log
                    .push(format!("confirm {:?}: {}", approved, r.summary));
                self.send(
                    ev::CONFIRM_REPLY,
                    &ConfirmReply {
                        confirm_id: r.confirm_id.clone(),
                        approved,
                    },
                )?;
            }
            BrainEvent::AxQuery(q) => {
                // Only the bound target's elements; without one, nothing (no other app is read).
                let (elements, frame) = match (self.binding(), self.frames.back().map(|(_, m)| *m))
                {
                    (Some(target), Some(m)) => {
                        self.check_isolated_window(target)?;
                        let tree = self.b.ax.tree(target, m.region, m.frame)?;
                        (
                            privacy::element_table(&tree, target, m.frame).0,
                            Some(m.frame),
                        )
                    }
                    _ => (Vec::new(), None),
                };
                let app = match &self.cfg.scope {
                    CaptureScope::Private { name, .. } => Some(name.clone()),
                    CaptureScope::FullScreen { .. } => None,
                };
                self.send(
                    ev::AX_RESULT,
                    &AxResult {
                        query_id: q.query_id.clone(),
                        app,
                        elements,
                        frame,
                    },
                )?;
            }
            BrainEvent::TaskUpdated(_) | BrainEvent::Other(_) => {}
        }
        Ok(())
    }

    fn execute(&mut self, c: &WireCommand) -> CommandResult {
        let outcome = self.run(c);
        let at = self.now();
        match outcome {
            Ok(observed) => CommandResult {
                cmd_id: c.cmd_id.clone(),
                ok: true,
                at,
                error: None,
                observed: Some(observed),
            },
            Err(error) => CommandResult {
                cmd_id: c.cmd_id.clone(),
                ok: false,
                at,
                error: Some(error),
                observed: None,
            },
        }
    }

    fn frame_mapping(&self, seq: Option<u32>) -> Option<Mapping> {
        if let Some(seq) = seq {
            self.frames.iter().find(|(s, _)| *s == seq).map(|(_, m)| *m)
        } else {
            self.frames.back().map(|(_, m)| *m)
        }
    }

    fn handle_ink_draw(&mut self, ink: &InkDraw) {
        if ink.shape == "clear" {
            self.b.companion.clear_ink();
            return;
        }
        let Some(m) = self.frames.back().map(|(_, m)| *m) else {
            return;
        };
        let color = parse_hex_color(ink.color.as_deref()).unwrap_or([33, 160, 138]);
        let ttl_ms = ink.ttl_ms.unwrap_or(1200);
        let num = |k: &str| ink.params.get(k).and_then(|v| v.as_f64());
        let x = num("x").unwrap_or(0.0);
        let y = num("y").unwrap_or(0.0);
        let scale_x = m.region[2] / (m.frame[0].max(1) as f64);
        let scale_y = m.region[3] / (m.frame[1].max(1) as f64);
        let to_pt = |px: f64, py: f64| -> (i32, i32) {
            (
                (m.region[0] + px * scale_x).round() as i32,
                (m.region[1] + py * scale_y).round() as i32,
            )
        };
        let shape = match ink.shape.as_str() {
            "circle" => {
                if let Some(r) = num("r") {
                    let (cx, cy) = to_pt(x, y);
                    let rad = (r * ((scale_x + scale_y) * 0.5)).round().max(4.0) as i32;
                    InkShape::Circle { cx, cy, r: rad }
                } else {
                    let w = num("w").unwrap_or(28.0);
                    let h = num("h").unwrap_or(w);
                    let (cx, cy) = to_pt(x + w * 0.5, y + h * 0.5);
                    let rad = ((w.min(h) * 0.5) * ((scale_x + scale_y) * 0.5))
                        .round()
                        .max(4.0) as i32;
                    InkShape::Circle { cx, cy, r: rad }
                }
            }
            "arrow" | "line" => {
                let x1 = num("x1").unwrap_or(x);
                let y1 = num("y1").unwrap_or(y);
                let x2 = num("x2").unwrap_or(x1 + num("w").unwrap_or(40.0));
                let y2 = num("y2").unwrap_or(y1 + num("h").unwrap_or(0.0));
                let (gx1, gy1) = to_pt(x1, y1);
                let (gx2, gy2) = to_pt(x2, y2);
                InkShape::Arrow {
                    x1: gx1,
                    y1: gy1,
                    x2: gx2,
                    y2: gy2,
                }
            }
            "text" => {
                let text = ink
                    .params
                    .get("text")
                    .and_then(|v| v.as_str())
                    .unwrap_or("")
                    .to_string();
                let (gx, gy) = to_pt(x, y);
                InkShape::Label {
                    x: gx,
                    y: gy,
                    text,
                }
            }
            _ => {
                let w = num("w").unwrap_or(40.0);
                let h = num("h").unwrap_or(w);
                let (gx, gy) = to_pt(x, y);
                let (gx2, gy2) = to_pt(x + w, y + h);
                InkShape::Rect {
                    x: gx,
                    y: gy,
                    w: (gx2 - gx).max(4),
                    h: (gy2 - gy).max(4),
                    dashed: ink.shape == "rect",
                }
            }
        };
        self.b.companion.draw_ink(InkCommand {
            shape,
            color,
            ttl_ms,
        });
    }

    fn run(&mut self, c: &WireCommand) -> Result<Value, String> {
        if self.stopped {
            return Err("bad_command: stopped by the user".into());
        }
        let line = lines::parse(&c.line).map_err(|e| format!("bad_command: {e}"))?;
        if self.cfg.mode == Mode::Guide && !line.is_guide_safe() {
            return Err("guide_mode: Guide never acts".into());
        }
        // say/done/note/task/inspect/point "instruction": acknowledged, nothing is posted.
        if matches!(line, Line::NoInput { .. }) {
            return Ok(json!({ "via": "noop" }));
        }
        if matches!(line, Line::ClearInk) {
            self.b.companion.clear_ink();
            return Ok(json!({ "via": "noop" }));
        }
        // `wait MS` sleeps here in every mode: it posts no input and needs
        // neither a target nor a frame, so it must work everywhere. Pacing is
        // the point of the line -- a plan that waits for an app to open would
        // otherwise race it.
        if let Line::Wait { ms } = line {
            let planned: Vec<String> = plan::plan(&line, &Mapping::UNMAPPED)?
                .iter()
                .map(ToString::to_string)
                .collect();
            if self.cfg.mode == Mode::DryRun {
                return Ok(json!({ "via": "dry-run", "planned": planned }));
            }
            std::thread::sleep(Duration::from_millis(ms));
            return Ok(json!({ "via": "sleep" }));
        }
        let target = self.binding();
        safety::check_mode(
            self.cfg.mode,
            c.mode,
            self.cfg.drive_consent,
            target.is_some(),
        )?;
        // Skydive invariant: never let the agent press its own global launcher toggle shortcut.
        if let Line::Press { keys } = &line {
            let norm: std::collections::HashSet<String> = keys
                .iter()
                .map(|k| {
                    let s = k.to_ascii_lowercase();
                    s.strip_prefix("right").filter(|rest| !rest.is_empty()).unwrap_or(&s).to_string()
                })
                .collect();
            if norm.contains("control") && norm.contains("shift") && norm.contains("space") {
                return Err("bad_command: reserved launcher shortcut (Ctrl+Shift+Space)".into());
            }
        }
        if self.isolated() && !matches!(line, Line::PressElement { .. } | Line::TypeElement { .. }) {
            return Err("background: only UI Automation press and value actions are available".into());
        }
        // Guide has already handled NoInput, ClearInk and Wait above.
        if self.cfg.mode == Mode::Guide && !self.b.companion.ink_available() {
            return Err("guide_overlay_unavailable".into());
        }
        if line.is_element() {
            return self.run_element(c, &line);
        }
        // Guide visual annotations (never post OS input).
        const GUIDE_COLOR: [u8; 3] = [33, 160, 138];
        const GUIDE_TTL_MS: u64 = 8000;
        match &line {
            Line::PointAt { x, y, label } => {
                let seq = c.frame_seq.or(c.seq).ok_or("no_frame_mapping")?;
                let m = self.frame_mapping(Some(seq)).ok_or("no_frame_mapping")?;
                let (gx, gy) = m.to_global(*x, *y)?;
                let (px, py) = (gx.round() as i32, gy.round() as i32);
                self.b.companion.fly_to(px, py);
                self.b.companion.move_agent_cursor(px, py, CursorAction::Point, label);
                // The Windows panel hides the companion. Keep a visible anchor even without a label.
                if self.cfg.mode == Mode::Guide {
                    let scale = m.region[2] / m.frame[0].max(1) as f64;
                    self.b.companion.draw_ink(InkCommand {
                        shape: InkShape::Circle {
                            cx: px,
                            cy: py,
                            r: (18.0 * scale).round().clamp(12.0, 48.0) as i32,
                        },
                        color: GUIDE_COLOR,
                        ttl_ms: GUIDE_TTL_MS,
                    });
                }
                if !label.is_empty() {
                    self.b.companion.draw_ink(InkCommand {
                        shape: InkShape::Label {
                            x: px,
                            y: py,
                            text: label.clone(),
                        },
                        color: GUIDE_COLOR,
                        ttl_ms: GUIDE_TTL_MS,
                    });
                }
                return Ok(json!({ "via": "noop" }));
            }
            Line::Circle { x, y, r } => {
                let seq = c.frame_seq.or(c.seq).ok_or("no_frame_mapping")?;
                let m = self.frame_mapping(Some(seq)).ok_or("no_frame_mapping")?;
                let (gx, gy) = m.to_global(*x, *y)?;
                let scale = ((m.region[2] / m.frame[0].max(1) as f64)
                    + (m.region[3] / m.frame[1].max(1) as f64))
                    * 0.5;
                let rad = (*r as f64 * scale).round().max(4.0) as i32;
                self.b.companion.draw_ink(InkCommand {
                    shape: InkShape::Circle {
                        cx: gx.round() as i32,
                        cy: gy.round() as i32,
                        r: rad,
                    },
                    color: GUIDE_COLOR,
                    ttl_ms: GUIDE_TTL_MS,
                });
                return Ok(json!({ "via": "noop" }));
            }
            Line::Arrow { x1, y1, x2, y2 } => {
                let seq = c.frame_seq.or(c.seq).ok_or("no_frame_mapping")?;
                let m = self.frame_mapping(Some(seq)).ok_or("no_frame_mapping")?;
                let (gx1, gy1) = m.to_global(*x1, *y1)?;
                let (gx2, gy2) = m.to_global(*x2, *y2)?;
                self.b.companion.draw_ink(InkCommand {
                    shape: InkShape::Arrow {
                        x1: gx1.round() as i32,
                        y1: gy1.round() as i32,
                        x2: gx2.round() as i32,
                        y2: gy2.round() as i32,
                    },
                    color: GUIDE_COLOR,
                    ttl_ms: GUIDE_TTL_MS,
                });
                return Ok(json!({ "via": "noop" }));
            }
            Line::Highlight { x, y, w, h } => {
                let seq = c.frame_seq.or(c.seq).ok_or("no_frame_mapping")?;
                let m = self.frame_mapping(Some(seq)).ok_or("no_frame_mapping")?;
                let (gx1, gy1) = m.to_global(*x, *y)?;
                let (gx2, gy2) = m.to_global(*x + (*w - 1).max(0), *y + (*h - 1).max(0))?;
                self.b.companion.draw_ink(InkCommand {
                    shape: InkShape::Rect {
                        x: gx1.round() as i32,
                        y: gy1.round() as i32,
                        w: (gx2 - gx1).round().max(4.0) as i32,
                        h: (gy2 - gy1).round().max(4.0) as i32,
                        dashed: false,
                    },
                    color: GUIDE_COLOR,
                    ttl_ms: GUIDE_TTL_MS,
                });
                return Ok(json!({ "via": "noop" }));
            }
            Line::Open { name } => {
                if self.cfg.mode == Mode::DryRun {
                    return Ok(json!({
                        "via": "dry-run",
                        "planned": [format!("open {name:?}")]
                    }));
                }
                if target.is_some() {
                    return Err("off_target_app: this session only acts in its target app".into());
                }
                let via = if c.inactive == Some(true) {
                    if self.cfg.mode != Mode::Drive || !self.cfg.drive_consent {
                        return Err("inactive launch requires Drive consent".into());
                    }
                    self.b.input.open_inactive(name)?
                } else {
                    self.b.input.open_app(name)?
                };
                return Ok(json!({ "via": via }));
            }
            _ => {}
        }
        // Only a line with a point needs the frame it was planned against;
        // `type "text"` goes to the focused field whatever the frame was.
        let events = if line.point().is_some() {
            let seq = c.frame_seq.or(c.seq).ok_or("no_frame_mapping")?;
            let mapping = self
                .frames
                .iter()
                .find(|(s, _)| *s == seq)
                .map(|(_, m)| *m)
                .ok_or("no_frame_mapping")?;
            let mut events = plan::plan(&line, &mapping)?;
            if let Some(stroke) = &c.paint {
                if target.is_some() || stroke.points.len() > 32 {
                    return Err("invalid Paint scope or length".into());
                }
                match line {
                    Line::Drag { .. } => {
                        let mut inner = Vec::new();
                        for &[px, py] in &stroke.points {
                            let (x, y) = mapping.to_global(px, py)?;
                            inner.push(plan::PlannedEvent::MouseMove { x, y });
                        }
                        events.splice(2..2, inner);
                    }
                    Line::Click { .. } if stroke.points.is_empty() => {}
                    _ => return Err("expected Paint click or drag".into()),
                }
            }
            events
        } else {
            plan::plan(&line, &Mapping::UNMAPPED)?
        };
        if self.cfg.mode == Mode::DryRun {
            let planned: Vec<String> = events.iter().map(ToString::to_string).collect();
            return Ok(json!({ "via": "dry-run", "planned": planned }));
        }
        if self.cfg.mode == Mode::Drive {
            let is_pointer = matches!(
                line,
                Line::Move { .. }
                    | Line::Click { .. }
                    | Line::Double { .. }
                    | Line::Drag { .. }
                    | Line::Scroll { .. }
            );
            let is_keyboard = matches!(
                line,
                Line::Type { .. } | Line::Press { .. } | Line::Hold { .. } | Line::Release { .. }
            );
            let is_escape = matches!(&line, Line::Press { keys } if keys.len() == 1 && keys[0].eq_ignore_ascii_case("escape"));
            if !is_escape
                && let Some((mut why, mut rem)) =
                    self.arbiter.quiet_remaining(self.now(), is_pointer, is_keyboard)
            {
                // A subtle mouse hover right before the user finishes speaking
                // shouldn't abort a click immediately: wait up to the remaining
                // pointer_s window while watching for Esc or continued movement.
                if why == "pointer_quiet_period" {
                    let deadline = Instant::now() + Duration::from_secs_f64(rem.clamp(0.01, 0.36));
                    while Instant::now() < deadline {
                        if let Ok(true) = self.drain_user_events() {
                            return Err("bad_command: interrupted by user input".into());
                        }
                        std::thread::sleep(Duration::from_millis(25));
                        if self.arbiter.quiet_remaining(self.now(), is_pointer, is_keyboard).is_none() {
                            break;
                        }
                    }
                    if let Some((w2, r2)) = self.arbiter.quiet_remaining(self.now(), is_pointer, is_keyboard) {
                        why = w2;
                        rem = r2;
                    } else {
                        rem = 0.0;
                    }
                }
                if rem > 0.0 {
                    let nack = InputNack {
                        scope: NackScope::QuietPeriod,
                        cmd_ids: vec![c.cmd_id.clone()],
                        released: Vec::new(),
                        reason: Some(why.into()),
                    };
                    let _ = self.send(ev::INPUT_NACK, &nack);
                    return Err(format!("quiet_period: {why}"));
                }
            }
        }
        if let Some(stroke) = &c.paint {
            if self.cfg.mode != Mode::Drive || target.is_some() || line.point().is_none() {
                return Err("Paint needs foreground Drive".into());
            }
            if let Some(plan::PlannedEvent::MouseMove { x, y }) = events.first() {
                let kind = match line {
                    Line::Drag { .. } => CursorAction::Drag,
                    Line::Click { count, .. } if count >= 2 => CursorAction::DoubleClick,
                    _ => CursorAction::Click,
                };
                self.b.companion.move_agent_cursor(x.round() as i32, y.round() as i32, kind, "Рисую");
                self.b.companion.pump();
            }
            let via = self.b.input.paint(stroke.hwnd, &events)?;
            if matches!(line, Line::Drag { .. })
                && let Some(plan::PlannedEvent::MouseMove { x, y }) =
                    events.iter().rev().find(|e| matches!(e, plan::PlannedEvent::MouseMove { .. }))
            {
                self.b.companion.move_agent_cursor(x.round() as i32, y.round() as i32, CursorAction::Drag, "Рисую");
                self.b.companion.pump();
            }
            return Ok(json!({ "via": via }));
        }
        if self.cfg.mode == Mode::Drive
            && let Some(plan::PlannedEvent::MouseMove { x, y }) = events.first()
        {
            let kind = match line {
                Line::Move { .. } => CursorAction::Move,
                Line::Click { count, .. } if count >= 2 => CursorAction::DoubleClick,
                Line::Click { .. } => CursorAction::Click,
                Line::Double { .. } => CursorAction::DoubleClick,
                Line::Drag { .. } => CursorAction::Drag,
                Line::Scroll { .. } => CursorAction::Scroll,
                _ => CursorAction::Move,
            };
            self.b
                .companion
                .move_agent_cursor(x.round() as i32, y.round() as i32, kind, "");
            self.b.companion.pump();
        }
        let via = self.b.input.post(&events, self.cfg.mode, target)?;
        if self.cfg.mode == Mode::Drive
            && matches!(line, Line::Click { .. } | Line::Double { .. } | Line::Drag { .. })
            && let Some(plan::PlannedEvent::MouseMove { x, y }) = events.first()
        {
            if matches!(line, Line::Drag { .. })
                && let Some(plan::PlannedEvent::MouseMove { x: x2, y: y2 }) =
                    events.iter().rev().find(|e| matches!(e, plan::PlannedEvent::MouseMove { .. }))
            {
                self.b.companion.move_agent_cursor(
                    x2.round() as i32,
                    y2.round() as i32,
                    CursorAction::Drag,
                    "",
                );
            }
            self.b.companion.draw_ink(InkCommand {
                shape: InkShape::Circle {
                    cx: x.round() as i32,
                    cy: y.round() as i32,
                    r: 17,
                },
                color: [255, 98, 51],
                ttl_ms: 550,
            });
            self.b.companion.pump();
        }
        Ok(json!({ "via": via }))
    }

    fn run_element(&mut self, c: &WireCommand, line: &Line) -> Result<Value, String> {
        let target = self.binding().ok_or("no_target_app")?;
        let r = c
            .element
            .as_ref()
            .ok_or("bad_command: element line without a table")?;
        let n = match line {
            Line::PressElement { n }
            | Line::TypeElement { n, .. }
            | Line::FocusElement { n }
            | Line::PointElement { n, .. } => *n,
            _ => unreachable!(),
        };
        if n != r.n {
            return Err("bad_command: element id differs from the table reference".into());
        }
        let (_, table) = self
            .tables
            .iter()
            .find(|(t, _)| *t == r.table)
            .ok_or("stale_target")?;
        let el = table
            .iter()
            .find(|e| e.n == Some(n))
            .cloned()
            .ok_or("stale_target")?;
        // Re-read: the element must still be there with the same role, name and frame.
        let m = self
            .frames
            .back()
            .map(|(_, m)| *m)
            .ok_or("no_frame_mapping")?;
        self.check_isolated_window(target)?;
        let tree = self.b.ax.tree(target, m.region, m.frame)?;
        let (now, _) = privacy::element_table(&tree, target, m.frame);
        let same = |e: &AxElement| {
            e.role == el.role
                && (
                    e.title.as_ref(),
                    e.label.as_ref(),
                    e.placeholder.as_ref(),
                    e.id.as_ref(),
                ) == (
                    el.title.as_ref(),
                    el.label.as_ref(),
                    el.placeholder.as_ref(),
                    el.id.as_ref(),
                )
                && (e.x - el.x).abs() <= 1
                && (e.y - el.y).abs() <= 1
                && (e.w - el.w).abs() <= 1
                && (e.h - el.h).abs() <= 1
        };
        let current = now.into_iter().find(same).ok_or("stale_target")?;
        let read_back =
            json!({ "role": current.role, "title": current.title, "label": current.label });
        if let Line::PointElement { label, .. } = line {
            let scale_x = m.region[2] / (m.frame[0].max(1) as f64);
            let scale_y = m.region[3] / (m.frame[1].max(1) as f64);
            let gx = (m.region[0] + current.x as f64 * scale_x).round() as i32;
            let gy = (m.region[1] + current.y as f64 * scale_y).round() as i32;
            let gw = (current.w as f64 * scale_x).round().max(4.0) as i32;
            let gh = (current.h as f64 * scale_y).round().max(4.0) as i32;
            let cx = gx + gw / 2;
            let cy = gy + gh / 2;
            self.b.companion.fly_to(cx, cy);
            let shown = if !label.is_empty() {
                label.clone()
            } else {
                current
                    .title
                    .clone()
                    .or_else(|| current.label.clone())
                    .unwrap_or_default()
            };
            self.b
                .companion
                .move_agent_cursor(cx, cy, CursorAction::Point, &shown);
            self.b.companion.draw_ink(InkCommand {
                shape: InkShape::Rect {
                    x: gx,
                    y: gy,
                    w: gw,
                    h: gh,
                    dashed: false,
                },
                color: [33, 160, 138],
                ttl_ms: 8000,
            });
            if !shown.is_empty() {
                self.b.companion.draw_ink(InkCommand {
                    shape: InkShape::Label {
                        x: cx,
                        y: gy + gh,
                        text: shown,
                    },
                    color: [33, 160, 138],
                    ttl_ms: 8000,
                });
            }
            return Ok(json!({ "via": "noop", "element": read_back }));
        }
        let action = match line {
            Line::PressElement { .. } => AxAction::Press,
            Line::FocusElement { .. } => AxAction::Focus,
            Line::TypeElement { text, .. } => AxAction::Insert(text.clone()),
            _ => unreachable!(),
        };
        if current.enabled == Some(false) && action != AxAction::Focus {
            return Err("element_disabled".into());
        }
        if self.cfg.mode == Mode::DryRun {
            let verb = match action {
                AxAction::Press => "press",
                AxAction::Focus => "focus",
                AxAction::Insert(_) => "insert",
            };
            return Ok(
                json!({ "via": "dry-run", "planned": [format!("ax {verb} #{n}")], "element": read_back }),
            );
        }
        if self.isolated() {
            if action == AxAction::Press && current.role == "field" {
                return Err("background: refusing to move keyboard focus".into());
            }
            if !self.b.input.background_ready(target) {
                return Err("background: target is in use or unavailable".into());
            }
        }
        self.check_isolated_window(target)?;
        {
            let scale_x = m.region[2] / (m.frame[0].max(1) as f64);
            let scale_y = m.region[3] / (m.frame[1].max(1) as f64);
            let cx = (m.region[0] + (current.x as f64 + current.w as f64 * 0.5) * scale_x).round() as i32;
            let cy = (m.region[1] + (current.y as f64 + current.h as f64 * 0.5) * scale_y).round() as i32;
            let kind = match action {
                AxAction::Press => CursorAction::Click,
                AxAction::Focus => CursorAction::Point,
                AxAction::Insert(_) => CursorAction::Type,
            };
            let lbl = current
                .title
                .as_deref()
                .or(current.label.as_deref())
                .unwrap_or("");
            self.b.companion.move_agent_cursor(cx, cy, kind, lbl);
            self.b.companion.pump();
        }
        let via = self.b.ax.act(target, &current, &action)?;
        Ok(json!({ "via": via, "element": read_back }))
    }

    /// Feed one user input event from the OS monitor. Esc twice stops the
    /// session for good; other user input NACKs what is in flight.
    pub fn on_user_event(&mut self, e: UserEvent) -> Result<Decision, String> {
        // Ordinary input in another app does not interrupt isolated UIA.
        // Escape still reaches the emergency stop even between commands.
        let unrelated = self.isolated()
            && !matches!(e.kind, safety::UserEventKind::KeyDown { escape: true })
            && self.binding().is_some_and(|target| self.b.input.background_ready(target));
        let busy = !unrelated && !self.in_flight.is_empty();
        let d = self.arbiter.observe(e, busy);
        if !safety::is_agent_tag(e.tag) {
            self.arbiter.record_quiet(e.kind, e.tag, self.now());
        }
        let scope = match d {
            Decision::Ignore => return Ok(d),
            Decision::Interrupt => NackScope::UserInput,
            Decision::KillAll => {
                self.stopped = true;
                self.b.voice_out.flush();
                self.b.companion.stop_speaking();
                self.b.companion.clear_ink();
                self.b.companion.hide_agent_cursor();
                NackScope::Escape
            }
        };
        let nack = InputNack {
            scope,
            cmd_ids: self.in_flight.clone(),
            released: Vec::new(),
            reason: None,
        };
        self.send(ev::INPUT_NACK, &nack)?;
        Ok(d)
    }

    fn drain_user_events(&mut self) -> Result<bool, String> {
        let mut interrupted = false;
        while let Some(event) = self.b.input.poll_user_event()? {
            if self.on_user_event(event)? != Decision::Ignore {
                interrupted = true;
            }
        }
        Ok(interrupted)
    }

    /// `client.state` with the pointer and held keys. `frontmost` is the
    /// frontmost app instance; only the target's name is ever sent.
    pub fn send_state(
        &mut self,
        held: Vec<String>,
        pointer: Point,
        frontmost: Option<TargetBinding>,
    ) -> Result<(), String> {
        let state = ClientState {
            held,
            frontmost_app: privacy::frontmost_for_wire(frontmost, &self.cfg.scope),
            pointer,
            drive_consent: (self.cfg.mode == Mode::Drive).then_some(self.cfg.drive_consent),
        };
        self.send(ev::CLIENT_STATE, &state)
    }
}

fn parse_hex_color(raw: Option<&str>) -> Option<[u8; 3]> {
    let hex = raw?.trim().strip_prefix('#')?;
    if hex.len() != 6 {
        return None;
    }
    let r = u8::from_str_radix(&hex[0..2], 16).ok()?;
    let g = u8::from_str_radix(&hex[2..4], 16).ok()?;
    let b = u8::from_str_radix(&hex[4..6], 16).ok()?;
    Some([r, g, b])
}

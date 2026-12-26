//! A whole client session against a scripted brain in memory, with the fake
//! OS backends. Nothing on this machine is captured or touched.

use std::time::Duration;

use freefall_client_core::fakes::{self, FakeHandles};
use freefall_client_core::media;
use freefall_client_core::privacy::{AxNode, CaptureScope, TargetBinding};
use freefall_client_core::protocol::*;
use freefall_client_core::safety::{ConfirmPolicy, Decision, UserEvent, UserEventKind};
use freefall_client_core::transport::{Incoming, MemTransport, Transport, mem_pair};
use freefall_client_core::{Client, ClientConfig};
use serde_json::{Value, json};

const APP: TargetBinding = TargetBinding {
    pid: 4242,
    start_time: 1,
};
const T: Duration = Duration::from_millis(200);

struct Brain(MemTransport);

impl Brain {
    fn say(&mut self, kind: &str, data: Value) {
        let env = json!({"type": kind, "id": "evt_b", "session": "s_1", "ts": 1.0, "data": data});
        self.0.send_text(env.to_string()).unwrap();
    }
    /// The next text event from the client (binary frames are returned as `media`).
    fn next(&mut self) -> (String, Value) {
        match self.0.recv(T).unwrap().expect("client sent nothing") {
            Incoming::Text(t) => {
                let v: Value = serde_json::from_str(&t).unwrap();
                (v["type"].as_str().unwrap().to_string(), v["data"].clone())
            }
            Incoming::Binary(b) => {
                let (kind, _, seq, _) = media::decode(&b).unwrap();
                ("media".into(), json!({"kind": kind as u8, "seq": seq}))
            }
            Incoming::Closed => panic!("closed"),
        }
    }
    fn expect(&mut self, kind: &str) -> Value {
        let (k, d) = self.next();
        assert_eq!(k, kind, "{d}");
        d
    }
    fn idle(&mut self) -> bool {
        self.0.recv(Duration::from_millis(20)).unwrap().is_none()
    }
}

fn session(mode: Mode, private: bool) -> (Client<MemTransport>, Brain, FakeHandles) {
    let (client_end, brain_end) = mem_pair();
    let (backends, handles) = fakes::backends(private.then_some(APP));
    let mut cfg = ClientConfig::new("freefall-test/0.1");
    cfg.mode = mode;
    if private {
        cfg.scope = CaptureScope::Private {
            display: 1,
            binding: APP,
            name: "FixtureApp".into(),
        };
    }
    let mut brain = Brain(brain_end);
    brain.say(
        "session.created",
        json!({"session": "s_1", "brain": "freefall/0.2"}),
    );
    let mut c = Client::new(cfg, client_end, backends);
    c.start(Duration::from_secs(1)).unwrap();
    let create = brain.expect("session.create");
    assert_eq!(create["mode"], json!(mode.as_str()));
    (c, brain, handles)
}

fn command(brain: &mut Brain, c: &mut Client<MemTransport>, cmds: Value) -> Vec<Value> {
    brain.say("computer.commands", json!({ "cmds": cmds }));
    c.pump(T).unwrap();
    brain.expect("computer.command.results")["results"]
        .as_array()
        .unwrap()
        .clone()
}

fn button(title: &str, rect: [i64; 4], enabled: bool) -> AxNode {
    AxNode {
        role: "button".into(),
        title: Some(title.into()),
        enabled,
        owner: Some(APP),
        rect,
        ..Default::default()
    }
}

#[test]
fn paint_path_keeps_button_down_and_rejects_out_of_frame_points() {
    let (mut c, mut brain, _) = session(Mode::DryRun, false);
    c.capture_once().unwrap();
    brain.expect("media");
    brain.expect("media.frame.meta");
    let results = command(&mut brain, &mut c, json!([
        {"cmd_id":"a", "line":"drag 1 2 7 8", "frame_seq":1, "mode":"dry-run",
         "paint":{"hwnd":45,"points":[[3,4],[5,6]]}},
        {"cmd_id":"b", "line":"drag 1 2 7 8", "frame_seq":1, "mode":"dry-run",
         "paint":{"hwnd":45,"points":[[9999,4]]}}
    ]));
    assert_eq!(results[0]["observed"]["planned"], json!([
        "mouse_move 1.5 2.5", "mouse_down left", "mouse_move 3.5 4.5",
        "mouse_move 5.5 6.5", "mouse_move 7.5 8.5", "mouse_up left"
    ]));
    assert_eq!(results[1]["ok"], false);
}

#[test]
fn drive_marks_only_successfully_posted_clicks() {
    let (mut c, mut brain, h) = session(Mode::Drive, false);
    c.cfg.drive_consent = true;
    c.capture_once().unwrap();
    brain.expect("media");
    brain.expect("media.frame.meta");
    let results = command(&mut brain, &mut c, json!([
        {"cmd_id":"a", "line":"click 80 90", "frame_seq":1, "mode":"drive"},
        {"cmd_id":"b", "line":"click 80 90", "frame_seq":999, "mode":"drive"}
    ]));
    assert_eq!(results[0]["ok"], true);
    assert_eq!(results[1]["ok"], false);
    assert_eq!(h.companion_inks.borrow().len(), 1);
}

#[test]
fn full_screen_dry_run_plans_and_posts_nothing() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    assert!(c.capture_once().unwrap());
    assert_eq!(brain.expect("media")["seq"], json!(1));
    let meta = brain.expect("media.frame.meta");
    assert_eq!(
        (meta["width"].clone(), meta.get("region")),
        (json!(1280), None)
    );
    assert!(brain.idle(), "no element table without a bound target");
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c1", "line": "click 640 360", "frame_seq": 1, "mode": "dry-run"},
            {"cmd_id": "c2", "line": "type \"hello\"", "frame_seq": 1, "mode": "dry-run"},
            {"cmd_id": "c3", "line": "say \"hi\"", "frame_seq": 1, "mode": "dry-run"},
            {"cmd_id": "c4", "line": "click 640 360", "frame_seq": 99, "mode": "dry-run"},
            {"cmd_id": "c5", "line": "click 640 360", "frame_seq": 1, "mode": "drive"},
            {"cmd_id": "c6", "line": "press #1", "frame_seq": 1, "mode": "dry-run", "element": {"table": "t1", "n": 1}},
        ]),
    );
    assert_eq!(r[0]["observed"]["via"], json!("dry-run"));
    assert_eq!(
        r[0]["observed"]["planned"],
        json!(["mouse_move 640.5 360.5", "mouse_down left", "mouse_up left"])
    );
    assert_eq!(r[1]["observed"]["planned"], json!(["unicode 5 chars"]));
    assert_eq!(r[2]["observed"]["via"], json!("noop"));
    assert_eq!(r[3]["error"], json!("no_frame_mapping"));
    assert!(
        r[4]["error"]
            .as_str()
            .unwrap()
            .starts_with("bad_command: mode drive")
    );
    assert_eq!(r[5]["error"], json!("no_target_app"));
    assert!(h.posted.borrow().is_empty(), "dry-run never posts");
    assert!(
        h.ax_reads.borrow().is_empty(),
        "no app is read without a target"
    );
}

#[test]
fn wait_sleeps_in_place_in_every_mode() {
    // Pacing is the point of `wait`: a plan that waits for an app to open must
    // not race it, so the client sleeps itself instead of acknowledging.
    let (mut c, mut brain, _h) = session(Mode::Drive, false);
    let t0 = std::time::Instant::now();
    let r = command(&mut brain, &mut c, json!([{"cmd_id": "c1", "line": "wait 30"}]));
    assert!(
        t0.elapsed() >= Duration::from_millis(30),
        "wait must really sleep"
    );
    assert_eq!(r[0]["observed"]["via"], json!("sleep"));
}

#[test]
fn lines_without_a_point_need_no_frame_mapping() {
    // `type`/`press`/`wait` never look at the frame, so they must work even
    // before the first capture or after the frame left the deque. A line with
    // a point still fails closed without its frame.
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c1", "line": "type \"hi\"", "mode": "dry-run"},
            {"cmd_id": "c2", "line": "wait 5", "mode": "dry-run"},
            {"cmd_id": "c3", "line": "click 640 360", "mode": "dry-run"},
        ]),
    );
    assert_eq!(r[0]["observed"]["planned"], json!(["unicode 2 chars"]));
    assert_eq!(r[1]["observed"]["planned"], json!(["sleep 5"]));
    assert_eq!(r[2]["error"], json!("no_frame_mapping"));
    assert!(h.posted.borrow().is_empty(), "dry-run never posts");
}

#[test]
fn confirmations_are_denied_and_queries_never_read_other_apps() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    assert_eq!(c.cfg.confirm, ConfirmPolicy::Deny);
    brain.say("confirm.request", json!({"confirm_id": "k1", "cmd_id": "c1", "summary": "press return (send)", "countdown_s": 60}));
    c.pump(T).unwrap();
    assert_eq!(
        brain.expect("confirm.reply"),
        json!({"confirm_id": "k1", "approved": false})
    );
    brain.say("ax.query", json!({"query_id": "q1"}));
    c.pump(T).unwrap();
    assert_eq!(
        brain.expect("ax.result"),
        json!({"query_id": "q1", "app": null, "elements": []})
    );
    assert!(h.ax_reads.borrow().is_empty());
}

#[test]
fn private_background_session_acts_on_the_target_without_the_pointer() {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    h.tree.borrow_mut().extend([
        button("Search", [600, 300, 80, 30], true),
        button("Later", [100, 100, 80, 30], false),
    ]);
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    let meta = brain.expect("media.frame.meta");
    assert_eq!(meta["region"], json!([92.0, 92.0, 816.0, 516.0]));
    assert_eq!(meta["windows"], json!(1));
    let table = brain.expect("ax.elements");
    assert_eq!(table["table"], json!("t1"));
    assert_eq!(table["elements"][0]["title"], json!("Search"));
    assert_eq!(table["elements"][1]["enabled"], json!(false));
    assert!(c.capture_once().unwrap());
    brain.expect("media");
    brain.expect("media.frame.meta");
    assert_eq!(brain.expect("ax.elements")["unchanged"], json!(true));

    let el = |n| json!({"table": "t1", "n": n});
    let r = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "c1", "line": "press #1", "frame_seq": 2, "mode": "background", "element": el(1)},
            {"cmd_id": "c2", "line": "type #1 \"Jev\"", "frame_seq": 2, "mode": "background", "element": el(1)},
            {"cmd_id": "c3", "line": "press #2", "frame_seq": 2, "mode": "background", "element": el(2)},
            {"cmd_id": "c4", "line": "press #1", "frame_seq": 2, "mode": "background", "element": {"table": "t9", "n": 1}},
            {"cmd_id": "c5", "line": "click 10 10", "frame_seq": 2, "mode": "background"},
        ]),
    );
    assert_eq!(r[0]["observed"]["via"], json!("ax-press"));
    assert_eq!(r[1]["observed"]["via"], json!("ax-insert"));
    assert_eq!(r[2]["error"], json!("element_disabled"));
    assert_eq!(r[3]["error"], json!("stale_target"));
    assert_eq!(r[4]["observed"]["via"], json!("pid-events"));
    assert_eq!(h.acted.borrow().len(), 2);
    assert!(
        h.posted
            .borrow()
            .iter()
            .all(|(m, _)| *m == Mode::Background)
    );

    // The element moved: the old table no longer holds.
    h.tree.borrow_mut()[0].rect = [10, 10, 80, 30];
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c6", "line": "press #1", "frame_seq": 2, "mode": "background", "element": el(1)}]),
    );
    assert_eq!(r[0]["error"], json!("stale_target"));
    // Queries answer with the target's elements only.
    brain.say("ax.query", json!({"query_id": "q1"}));
    c.pump(T).unwrap();
    let res = brain.expect("ax.result");
    assert_eq!(res["app"], json!("FixtureApp"));
    assert_eq!(res["elements"].as_array().unwrap().len(), 2);
    assert!(h.ax_reads.borrow().iter().all(|b| *b == APP));
}

#[test]
fn private_capture_stops_for_good_when_the_pid_is_reused() {
    let (mut c, mut brain, h) = session(Mode::DryRun, true);
    assert!(c.capture_once().unwrap());
    while !brain.idle() {}
    h.alive.borrow_mut().insert(APP.pid, 999); // same pid, another process
    assert!(!c.capture_once().unwrap());
    h.alive.borrow_mut().insert(APP.pid, APP.start_time);
    assert!(!c.capture_once().unwrap(), "latched");
    assert!(brain.idle(), "nothing sent after the guard tripped");
    assert_eq!(*h.grabs.borrow(), 2);
    assert!(c.log.iter().any(|l| l.contains("pid was reused")));
}

#[test]
fn escape_twice_nacks_and_stops_every_later_command() {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    c.capture_once().unwrap();
    while !brain.idle() {}
    let esc = |t| UserEvent {
        kind: UserEventKind::KeyDown { escape: true },
        tag: 0,
        t,
    };
    assert_eq!(c.on_user_event(esc(1.0)).unwrap(), Decision::Ignore);
    assert_eq!(c.on_user_event(esc(1.4)).unwrap(), Decision::KillAll);
    assert_eq!(
        brain.expect("computer.input.nack"),
        json!({"scope": "escape", "cmd_ids": [], "released": []})
    );
    assert!(c.stopped());
    let r = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id": "c1", "line": "click 10 10", "frame_seq": 1, "mode": "background"}]),
    );
    assert_eq!(r[0]["ok"], json!(false));
    assert!(h.posted.borrow().is_empty());
    assert!(!c.capture_once().unwrap());
}

#[test]
fn user_input_nacks_pending_commands_and_prevents_their_execution() {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    c.capture_once().unwrap();
    while !brain.idle() {}
    *h.event_after_post.borrow_mut() = Some(UserEvent {
        kind: UserEventKind::MouseDown,
        tag: 0,
        t: 1.0,
    });
    brain.say(
        "computer.commands",
        json!({"cmds": [
            {"cmd_id": "c1", "line": "click 10 10", "frame_seq": 1, "mode": "background"},
            {"cmd_id": "c2", "line": "click 20 20", "frame_seq": 1, "mode": "background"}
        ]}),
    );
    c.pump(T).unwrap();
    assert_eq!(
        brain.expect("computer.input.nack"),
        json!({"scope": "user-input", "cmd_ids": ["c1", "c2"], "released": []})
    );
    let r = brain.expect("computer.command.results")["results"]
        .as_array()
        .unwrap()
        .clone();
    assert_eq!(r.len(), 2);
    assert_eq!(r[0]["ok"], json!(true));
    assert_eq!(r[1]["ok"], json!(false));
    assert_eq!(
        h.posted.borrow().len(),
        3,
        "only the first click was posted"
    );
}

#[test]
fn voice_pcm_is_sent_in_media_frames_before_the_audio_end_event() {
    let (mut c, mut brain, _) = session(Mode::DryRun, false);
    c.send_audio(&[0x01, 0x00, 0xff, 0xff]).unwrap();
    let (kind, frame) = brain.next();
    assert_eq!(kind, "media");
    assert_eq!(frame["kind"], json!(2));
    assert_eq!(frame["seq"], json!(1));
    assert_eq!(brain.expect("input.audio.end"), json!({}));
    assert!(c.send_audio(&[]).is_err());
    assert!(c.send_audio(&[1]).is_err());
}

#[test]
fn client_state_never_names_another_app() {
    let (mut c, mut brain, _) = session(Mode::DryRun, true);
    let other = TargetBinding {
        pid: 7,
        start_time: 7,
    };
    c.send_state(vec![], Point { x: 1.0, y: 2.0 }, Some(other))
        .unwrap();
    assert_eq!(brain.expect("client.state")["frontmost_app"], Value::Null);
    c.send_state(vec![], Point { x: 1.0, y: 2.0 }, Some(APP))
        .unwrap();
    assert_eq!(
        brain.expect("client.state")["frontmost_app"],
        json!("FixtureApp")
    );
}

#[test]
fn guide_mode_draws_ink_and_refuses_acting_commands() {
    use freefall_client_core::backend::InkShape;

    let (mut c, mut brain, h) = session(Mode::Guide, false);
    assert!(c.capture_once().unwrap());
    assert_eq!(brain.expect("media")["seq"], json!(1));
    assert_eq!(brain.expect("media.frame.meta")["seq"], json!(1));

    let res = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "g1", "line": "point 640 400 \"Search\"", "seq": 1, "mode": "guide"},
            {"cmd_id": "g2", "line": "circle 100 100 20", "seq": 1, "mode": "guide"},
            {"cmd_id": "g3", "line": "arrow 10 10 50 50", "seq": 1, "mode": "guide"},
            {"cmd_id": "g4", "line": "highlight 20 20 80 40", "seq": 1, "mode": "guide"},
            {"cmd_id": "g5", "line": "click 640 400", "seq": 1, "mode": "guide"},
            {"cmd_id": "g6", "line": "clear", "seq": 1, "mode": "guide"}
        ]),
    );
    assert_eq!(res[0]["ok"], json!(true));
    assert_eq!(res[1]["ok"], json!(true));
    assert_eq!(res[2]["ok"], json!(true));
    assert_eq!(res[3]["ok"], json!(true));
    assert_eq!(res[4]["ok"], json!(false));
    assert!(
        res[4]["error"]
            .as_str()
            .unwrap()
            .contains("guide_mode")
    );
    assert_eq!(res[5]["ok"], json!(true));
    assert!(h.posted.borrow().is_empty(), "guide mode must never post OS input");
    assert_eq!(h.companion_flights.borrow().len(), 1);
    assert_eq!(h.companion_inks.borrow().len(), 5);
    let res = command(
        &mut brain,
        &mut c,
        json!([{"cmd_id":"g7","line":"point 100 100","seq":1,"mode":"guide"}]),
    );
    assert_eq!(res[0]["ok"], true);
    assert_eq!(h.companion_inks.borrow().len(), 6);
    let (x, y) = h.companion_flights.borrow()[1];
    assert!(matches!(h.companion_inks.borrow()[5].shape,
        InkShape::Circle { cx, cy, r } if cx == x && cy == y && r >= 12));
    assert_eq!(h.companion_inks.borrow()[5].ttl_ms, 8000);
    assert!(h.posted.borrow().is_empty());
    assert!(matches!(
        h.companion_inks.borrow()[2].shape,
        InkShape::Circle { .. }
    ));
    assert_eq!(*h.companion_cleared.borrow(), 1);
}

#[test]
fn quiet_live_keeps_captions_and_can_resume_without_reconnecting() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    c.live_active = true;
    for muted in [true, false] {
        c.mute_live_output(muted);
        brain.0.send_binary(media::encode(media::MediaKind::VoiceOut, 1.0, 1, &[1, 2])).unwrap();
        brain.say("live.transcript", json!({"role":"agent", "text":"Ready", "final":true}));
        c.pump(T).unwrap();
        assert_eq!(h.voice_out_played.borrow().is_empty(), muted);
    }
    assert_eq!(c.transcripts.len(), 2);
    assert_eq!(*h.voice_out_flushes.borrow(), 1);
}

#[test]
fn headset_mode_accepts_interruptions_only_when_enabled() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    c.live_active = true;
    *h.suppress_mic.borrow_mut() = true;
    for enabled in [false, true, false] {
        c.headset_mode = enabled;
        c.send_live_mic(&mut [3, 4]).unwrap();
        let Some(Incoming::Binary(data)) = brain.0.recv(T).unwrap() else {
            panic!("expected microphone data");
        };
        assert_eq!(media::decode(&data).unwrap().3, if enabled { [3, 4] } else { [0, 0] });
        brain.say("live.activity", json!({"who":"user","active":true}));
        c.pump(T).unwrap();
    }
    assert_eq!(*h.voice_out_flushes.borrow(), 1);
}

#[test]
fn live_mic_sends_silence_during_playback_then_resumes() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    c.send_live_mic(&mut [1, 2]).unwrap();
    assert!(brain.idle());
    c.live_active = true;
    for (playing, expected) in [(true, [0, 0]), (false, [1, 2])] {
        *h.suppress_mic.borrow_mut() = playing;
        c.send_live_mic(&mut [1, 2]).unwrap();
        let Some(Incoming::Binary(data)) = brain.0.recv(T).unwrap() else {
            panic!("expected microphone data");
        };
        assert_eq!(media::decode(&data).unwrap().3, expected);
    }
}

#[test]
fn live_mode_streams_audio_and_flushes_voice_out_on_barge_in() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    c.start_live(Some("fake:fixture")).unwrap();
    let ls = brain.expect("live.start");
    assert_eq!(ls["provider"], json!("fake:fixture"));

    // Simulate brain sending live.state, live.transcript, VoiceOut binary frame, then interrupted.
    brain.say(
        "live.state",
        json!({"on": true, "provider": "fake:fixture", "fps": 1.0, "audio_rate": 24000}),
    );
    c.pump(T).unwrap();
    assert!(c.live_active);

    brain.say(
        "live.transcript",
        json!({"role": "agent", "text": "Opening search", "final": true}),
    );
    c.pump(T).unwrap();
    assert_eq!(c.transcripts.len(), 1);
    assert_eq!(h.companion_said.borrow().as_slice(), ["Opening search"]);

    let voice_pcm = vec![1u8, 2, 3, 4, 5, 6];
    brain
        .0
        .send_binary(media::encode(media::MediaKind::VoiceOut, 1.0, 1, &voice_pcm))
        .unwrap();
    brain.say(
        "live.activity",
        json!({"who": "agent", "active": false, "interrupted": true}),
    );
    c.pump(T).unwrap();
    assert_eq!(*h.voice_out_played.borrow(), voice_pcm);
    assert_eq!(*h.voice_out_flushes.borrow(), 1);

    c.send_audio_chunk(&[0u8; 480]).unwrap();
    let media_ev = brain.expect("media");
    assert_eq!(media_ev["kind"], json!(media::MediaKind::AudioIn as u8));
    c.stop_live().unwrap();
    assert!(!c.live_active);
    brain.expect("live.stop");
}

#[test]
fn non_live_voice_out_plays_even_when_local_tts_is_disabled() {
    let (mut c, mut brain, h) = session(Mode::DryRun, false);
    c.cfg.local_tts = false;
    brain.say("say", json!({"text": "Using Gemini voice"}));
    let voice_pcm = vec![10u8, 0, 20, 0, 30, 0];
    brain
        .0
        .send_binary(media::encode(media::MediaKind::VoiceOut, 1.0, 1, &voice_pcm))
        .unwrap();
    c.pump(T).unwrap();
    c.pump(T).unwrap();
    assert_eq!(h.companion_said.borrow().as_slice(), ["Using Gemini voice"]);
    assert_eq!(*h.voice_out_played.borrow(), voice_pcm);
}

#[test]
fn open_command_simulates_in_dry_run_and_launches_in_drive() {
    let (mut c_dry, mut b_dry, _) = session(Mode::DryRun, false);
    b_dry.say(
        "computer.commands",
        json!({"cmds":[{"cmd_id":"o1","line":"open \"браузер\"","seq":1,"mode":"dry-run"}]}),
    );
    c_dry.pump(T).unwrap();
    assert_eq!(c_dry.results.len(), 1);
    assert!(c_dry.results[0].ok, "{:?}", c_dry.results[0]);

    let (mut c_drv, mut b_drv, _) = session(Mode::Drive, false);
    c_drv.cfg.drive_consent = true;
    b_drv.say(
        "computer.commands",
        json!({"cmds":[{"cmd_id":"o2","line":"open \"браузер\"","seq":1,"mode":"drive"}]}),
    );
    c_drv.pump(T).unwrap();
    assert_eq!(c_drv.results.len(), 1);
    assert!(c_drv.results[0].ok, "{:?}", c_drv.results[0]);
}

#[test]
fn isolated_session_never_posts_input_or_focuses_fields() {
    let (mut c, mut brain, h) = session(Mode::Background, true);
    if let CaptureScope::Private { name, .. } = &mut c.cfg.scope {
        *name = "4242@1".into();
    }
    h.tree.borrow_mut().push(button("Go", [600, 300, 80, 30], true));
    c.capture_once().unwrap();
    while !brain.idle() {}
    for line in ["focus #1", "click 100 100", "press enter", "open \"Paint\"", "drag 1 1 2 2"] {
        let r = command(&mut brain, &mut c, json!([{
            "cmd_id":"x", "line":line, "frame_seq":1, "mode":"background",
            "element":{"table":"t1","n":1}
        }]));
        assert_eq!(r[0]["ok"], false, "{line}");
    }
    let r = command(&mut brain, &mut c, json!([{
        "cmd_id":"ok", "line":"press #1", "frame_seq":1, "mode":"background",
        "element":{"table":"t1","n":1}
    }]));
    assert_eq!(r[0]["ok"], true);
    assert!(h.posted.borrow().is_empty());
    let esc = |t| UserEvent { kind: UserEventKind::KeyDown { escape: true }, tag: 0, t };
    c.on_user_event(esc(1.0)).unwrap();
    assert_eq!(c.on_user_event(esc(1.2)).unwrap(), Decision::KillAll);
    assert_eq!(*h.cursor_hides.borrow(), 1);
}

#[test]
fn agent_cursor_tracks_drive_guide_and_background_actions() {
    use freefall_client_core::backend::CursorAction;

    // Guide mode: point moves floating cursor without posting OS input.
    let (mut c_g, mut b_g, h_g) = session(Mode::Guide, false);
    c_g.capture_once().unwrap();
    while !b_g.idle() {}
    let r = command(&mut b_g, &mut c_g, json!([{
        "cmd_id":"g1", "line":"point 160 100 \"Кнопка\"", "frame_seq":1, "mode":"guide"
    }]));
    assert_eq!(r[0]["ok"], true);
    let moves = h_g.cursor_moves.borrow();
    assert_eq!(moves.len(), 1);
    assert_eq!(moves[0].2, CursorAction::Point);
    assert_eq!(moves[0].3, "Кнопка");
    assert!(h_g.posted.borrow().is_empty());

    // Drive mode: click, double, drag (start + end), and scroll drive matching cursor actions.
    let (mut c_d, mut b_d, h_d) = session(Mode::Drive, false);
    c_d.cfg.drive_consent = true;
    c_d.capture_once().unwrap();
    while !b_d.idle() {}
    for (id, line) in [
        ("d1", "click 100 100"),
        ("d2", "double 120 120"),
        ("d3", "drag 100 100 200 150"),
        ("d4", "scroll 150 120 0 -3"),
    ] {
        let r = command(&mut b_d, &mut c_d, json!([{
            "cmd_id":id, "line":line, "frame_seq":1, "mode":"drive"
        }]));
        assert_eq!(r[0]["ok"], true, "{line}");
    }
    let actions: Vec<CursorAction> = h_d.cursor_moves.borrow().iter().map(|m| m.2).collect();
    assert_eq!(
        actions,
        vec![
            CursorAction::Click,
            CursorAction::DoubleClick,
            CursorAction::Drag,
            CursorAction::Drag,
            CursorAction::Scroll,
        ]
    );
    c_d.user_stop().unwrap();
    assert_eq!(*h_d.cursor_hides.borrow(), 1);
}

#[test]
fn frame_mapping_survives_more_than_16_captures_and_unknown_seq_fails_closed() {
    let (mut c, mut brain, _) = session(Mode::DryRun, false);
    for _ in 0..40 {
        c.capture_once().unwrap();
        brain.expect("media");
        brain.expect("media.frame.meta");
    }
    let results = command(
        &mut brain,
        &mut c,
        json!([
            {"cmd_id": "old_ok", "line": "click 100 100", "frame_seq": 1, "mode": "dry-run"},
            {"cmd_id": "bad_seq", "line": "click 100 100", "frame_seq": 9999, "mode": "dry-run"}
        ]),
    );
    assert_eq!(results[0]["ok"], true);
    assert_eq!(results[1]["ok"], false);
    assert_eq!(results[1]["error"], json!("no_frame_mapping"));
}

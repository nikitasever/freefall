//! The `confirm.request` seam: Deny denies, Approve approves, Interactive
//! asks the injected confirmer and answers as it decides — and a stopped
//! session denies without asking anyone at all.

use std::cell::RefCell;
use std::rc::Rc;
use std::time::Duration;

use freefall_client_core::fakes;
use freefall_client_core::protocol::ConfirmRequest;
use freefall_client_core::safety::{Confirmer, ConfirmPolicy, UserEvent, UserEventKind};
use freefall_client_core::transport::{Incoming, MemTransport, Transport, mem_pair};
use freefall_client_core::{Client, ClientConfig};
use serde_json::{Value, json};

const T: Duration = Duration::from_millis(200);

fn request() -> ConfirmRequest {
    ConfirmRequest {
        confirm_id: "k1".into(),
        cmd_id: Some("c1".into()),
        summary: "press return (send)".into(),
        countdown_s: 60.0,
    }
}

/// A confirmer that records every question and answers with `answer`.
struct Stub {
    answer: bool,
    asked: Rc<RefCell<Vec<ConfirmRequest>>>,
}

impl Confirmer for Stub {
    fn confirm(&mut self, request: &ConfirmRequest) -> bool {
        self.asked.borrow_mut().push(request.clone());
        self.answer
    }
}

fn stub(answer: bool) -> (Stub, Rc<RefCell<Vec<ConfirmRequest>>>) {
    let asked = Rc::new(RefCell::new(Vec::new()));
    (
        Stub {
            answer,
            asked: Rc::clone(&asked),
        },
        asked,
    )
}

#[test]
fn deny_policy_denies() {
    let mut policy = ConfirmPolicy::Deny;
    assert!(!policy.ask(&request()));
}

#[test]
fn approve_policy_approves() {
    let mut policy = ConfirmPolicy::Approve;
    assert!(policy.ask(&request()));
}

#[test]
fn interactive_delegates_and_returns_the_confirmer_answer() {
    for answer in [true, false] {
        let (confirmer, asked) = stub(answer);
        let mut policy = ConfirmPolicy::Interactive(Box::new(confirmer));
        assert_eq!(policy.ask(&request()), answer);
        let asked = asked.borrow();
        assert_eq!(asked.len(), 1);
        assert_eq!(asked[0].confirm_id, "k1");
        assert_eq!(asked[0].summary, "press return (send)");
    }
}

// The session-level tests drive a whole client against a scripted brain.

struct Brain(MemTransport);

impl Brain {
    fn say(&mut self, kind: &str, data: Value) {
        let env = json!({"type": kind, "id": "evt_b", "session": "s_1", "ts": 1.0, "data": data});
        self.0.send_text(env.to_string()).unwrap();
    }
    fn expect(&mut self, kind: &str) -> Value {
        match self.0.recv(T).unwrap().expect("client sent nothing") {
            Incoming::Text(t) => {
                let v: Value = serde_json::from_str(&t).unwrap();
                assert_eq!(v["type"], kind, "{t}");
                v["data"].clone()
            }
            other => panic!("unexpected {other:?}"),
        }
    }
}

fn session(confirm: ConfirmPolicy) -> (Client<MemTransport>, Brain) {
    let (client_end, brain_end) = mem_pair();
    let (backends, _handles) = fakes::backends(None);
    let mut cfg = ClientConfig::new("freefall-test/0.1");
    cfg.confirm = confirm;
    let mut brain = Brain(brain_end);
    brain.say(
        "session.created",
        json!({"session": "s_1", "brain": "freefall/0.2"}),
    );
    let mut c = Client::new(cfg, client_end, backends);
    c.start(Duration::from_secs(1)).unwrap();
    brain.expect("session.create");
    (c, brain)
}

/// Send one `confirm.request` and return what the client answered.
fn ask(brain: &mut Brain, c: &mut Client<MemTransport>) -> bool {
    brain.say(
        "confirm.request",
        json!({"confirm_id": "k1", "cmd_id": "c1", "summary": "press return (send)", "countdown_s": 60}),
    );
    c.pump(T).unwrap();
    brain.expect("confirm.reply")["approved"].as_bool().unwrap()
}

/// Esc twice stops the session for good.
fn stop(c: &mut Client<MemTransport>, brain: &mut Brain) {
    let esc = |t| UserEvent {
        kind: UserEventKind::KeyDown { escape: true },
        tag: 0,
        t,
    };
    c.on_user_event(esc(1.0)).unwrap();
    c.on_user_event(esc(1.4)).unwrap();
    assert!(c.stopped());
    brain.expect("computer.input.nack");
}

#[test]
fn an_interactive_session_asks_the_human() {
    let (confirmer, asked) = stub(true);
    let (mut c, mut brain) = session(ConfirmPolicy::Interactive(Box::new(confirmer)));
    assert!(ask(&mut brain, &mut c));
    assert_eq!(asked.borrow().len(), 1);
}

#[test]
fn a_stopped_session_denies_even_when_the_policy_approves() {
    let (mut c, mut brain) = session(ConfirmPolicy::Approve);
    assert!(
        ask(&mut brain, &mut c),
        "the same request is approved while the session runs"
    );
    stop(&mut c, &mut brain);
    assert!(!ask(&mut brain, &mut c), "a stopped session never approves");
}

#[test]
fn a_stopped_session_never_consults_the_confirmer() {
    let (confirmer, asked) = stub(true);
    let (mut c, mut brain) = session(ConfirmPolicy::Interactive(Box::new(confirmer)));
    stop(&mut c, &mut brain);
    assert!(!ask(&mut brain, &mut c));
    assert!(
        asked.borrow().is_empty(),
        "the confirmer is never asked once the session is stopped"
    );
}

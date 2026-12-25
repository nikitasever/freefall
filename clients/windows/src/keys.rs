//! Key names to Windows virtual-key codes, and planned events to SendInput
//! records. Pure: no Win32 calls, so it is tested on any OS.
//!
//! Ported from the Windows port in the aievolutionpl/Voice-control-agent fork
//! of Freefall, file `src/freefall/act/windows.py`, MIT licensed
//! (<https://github.com/aievolutionpl/Voice-control-agent/blob/main/LICENSE>):
//! the virtual-key table, extended keys,
//! the 65536-unit absolute pointer mapping, Unicode typing as UTF-16 units and
//! the wheel range check.
//!
//! SendInput posts system input: it moves the user's pointer and goes to the
//! foreground window. Freefall uses it only in drive mode. Background mode
//! acts through UI Automation patterns on the bound target instead.

use freefall_client_core::lines::Button;
use freefall_client_core::plan::PlannedEvent;

pub const KEYEVENTF_EXTENDEDKEY: u32 = 0x0001;
pub const KEYEVENTF_KEYUP: u32 = 0x0002;
pub const KEYEVENTF_UNICODE: u32 = 0x0004;
pub const KEYEVENTF_SCANCODE: u32 = 0x0008;
pub const MOUSEEVENTF_MOVE: u32 = 0x0001;
pub const MOUSEEVENTF_WHEEL: u32 = 0x0800;
pub const MOUSEEVENTF_HWHEEL: u32 = 0x1000;
pub const MOUSEEVENTF_VIRTUALDESK: u32 = 0x4000;
pub const MOUSEEVENTF_ABSOLUTE: u32 = 0x8000;
pub const WHEEL_DELTA: i64 = 120;
/// Maximum relative mouse movement per step for 3D camera `look DX DY`.
/// Splitting large turns prevents DirectInput/RawInput/RAGE/LWJGL clamping.
pub const MAX_RELATIVE_STEP: i64 = 24;
/// Pause between relative camera look steps (~125 Hz smooth wrist motion).
pub const RELATIVE_STEP_PAUSE_MS: u64 = 8;

/// Pacing added between pointer moves while a mouse button is held, so
/// Windows does not coalesce consecutive `WM_MOUSEMOVE` messages into a jagged
/// polyline.
pub const DRAG_MOVE_PACING_MS: u64 = 12;
/// Maximum UTF-16 Unicode key pairs (down+up) sent in one `SendInput` burst.
pub const UNICODE_CHUNK_PAIRS: usize = 8;
pub const UNICODE_CHUNK_PAUSE_MS: u64 = 2;
pub const UNICODE_SEPARATOR_PAUSE_MS: u64 = 15;

/// Shift, Ctrl, Alt, left and right Windows keys: input must not start while
/// the user holds one, or plain input would become a different shortcut.
pub const MODIFIER_VKS: [u16; 5] = [0x10, 0x11, 0x12, 0x5B, 0x5C];

const NAMED: &[(&str, u16)] = &[
    ("delete", 0x08),
    ("backspace", 0x08),
    ("tab", 0x09),
    ("return", 0x0D),
    ("enter", 0x0D),
    ("capslock", 0x14),
    ("escape", 0x1B),
    ("esc", 0x1B),
    ("space", 0x20),
    ("pageup", 0x21),
    ("pagedown", 0x22),
    ("end", 0x23),
    ("home", 0x24),
    ("left", 0x25),
    ("up", 0x26),
    ("right", 0x27),
    ("down", 0x28),
    ("forwarddelete", 0x2E),
    ("help", 0x2F),
    ("cmd", 0x5B),
    ("win", 0x5B),
    ("rightcmd", 0x5C),
    ("shift", 0xA0),
    ("rightshift", 0xA1),
    ("control", 0xA2),
    ("ctrl", 0xA2),
    ("rightcontrol", 0xA3),
    ("option", 0xA4),
    ("alt", 0xA4),
    ("rightoption", 0xA5),
    ("mute", 0xAD),
    ("volumedown", 0xAE),
    ("volumeup", 0xAF),
];

const EXTENDED: &[&str] = &[
    "pageup",
    "pagedown",
    "end",
    "home",
    "left",
    "up",
    "right",
    "down",
    "forwarddelete",
    "cmd",
    "win",
    "rightcmd",
    "rightcontrol",
    "rightoption",
    "mute",
    "volumedown",
    "volumeup",
];

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Vk {
    Code(u16),
    /// Punctuation: the code depends on the target window's keyboard layout
    /// (VkKeyScanExW). The real backend resolves it and must refuse a key
    /// that would need extra modifiers.
    NeedsLayout(char),
}

pub fn virtual_key(key: &str) -> Result<Vk, String> {
    let k = key.to_ascii_lowercase();
    if let Some((_, vk)) = NAMED.iter().find(|(n, _)| *n == k) {
        return Ok(Vk::Code(*vk));
    }
    if let Some(n) = k.strip_prefix('f').and_then(|n| n.parse::<u16>().ok())
        && (1..=12).contains(&n)
    {
        return Ok(Vk::Code(0x70 + n - 1));
    }
    let mut chars = k.chars();
    match (chars.next(), chars.next()) {
        (Some(c), None) if c.is_ascii_alphanumeric() => Ok(Vk::Code(c.to_ascii_uppercase() as u16)),
        (Some(c), None) => Ok(Vk::NeedsLayout(c)),
        _ => Err(format!("unsupported Windows key: {key}")),
    }
}

pub fn is_extended(key: &str) -> bool {
    EXTENDED.contains(&key.to_ascii_lowercase().as_str())
}

/// A global pixel to SendInput's 0..65535 absolute space over the virtual
/// desktop (`origin`, `size` from SM_X/YVIRTUALSCREEN, SM_CX/CYVIRTUALSCREEN),
/// aiming inside the target pixel.
pub fn absolute(point: f64, origin: i32, size: i32) -> Result<i32, String> {
    let pixel = point.floor() as i64 - origin as i64;
    if !(0 < size && size <= 65536 && 0 <= pixel && pixel < size as i64) {
        return Err("pointer outside the addressable Windows desktop".into());
    }
    Ok((((pixel as f64 + 0.5) * 65536.0 / size as f64) - 0.5).ceil() as i32)
}

pub fn utf16_units(text: &str) -> Vec<u16> {
    text.encode_utf16().collect()
}

/// One SendInput INPUT record, before it becomes the Win32 struct.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Record {
    Mouse {
        dx: i32,
        dy: i32,
        data: i32,
        flags: u32,
    },
    Key {
        vk: u16,
        scan: u16,
        flags: u32,
    },
    Sleep {
        ms: u64,
    },
}

/// The virtual desktop: `[x, y, width, height]` in physical pixels.
pub type VirtualScreen = [i32; 4];

fn buttons(b: Button) -> (u32, u32) {
    match b {
        Button::Left => (0x0002, 0x0004),
        Button::Right => (0x0008, 0x0010),
        Button::Middle => (0x0020, 0x0040),
    }
}

/// Planned events to SendInput records. Keys that need the target's layout
/// are refused here; the real backend resolves them first.
pub fn records(events: &[PlannedEvent], screen: VirtualScreen) -> Result<Vec<Record>, String> {
    records_with_layout(events, screen, |_| None)
}

/// Subdivide a relative 3D camera delta `(dx, dy)` into smooth steps whose
/// integer sum equals `(dx, dy)` exactly.
pub fn split_relative_delta(dx: i64, dy: i64) -> Vec<(i32, i32)> {
    let peak = dx.abs().max(dy.abs());
    if peak == 0 {
        return Vec::new();
    }
    let steps = (peak + MAX_RELATIVE_STEP - 1) / MAX_RELATIVE_STEP;
    let mut out = Vec::with_capacity(steps as usize);
    let mut prev_x = 0i64;
    let mut prev_y = 0i64;
    for i in 1..=steps {
        let cur_x = (dx * i) / steps;
        let cur_y = (dy * i) / steps;
        out.push(((cur_x - prev_x) as i32, (cur_y - prev_y) as i32));
        prev_x = cur_x;
        prev_y = cur_y;
    }
    out
}

/// Like [`records`], but lets the Windows backend resolve a key whose virtual
/// key depends on the foreground thread's keyboard layout.
pub fn records_with_layout(
    events: &[PlannedEvent],
    screen: VirtualScreen,
    resolve_layout: impl FnMut(char) -> Option<u16>,
) -> Result<Vec<Record>, String> {
    records_with_layout_and_scan(events, screen, resolve_layout, |_| 0)
}

/// Like [`records_with_layout`], and attaches hardware scan codes
/// (`KEYEVENTF_SCANCODE`) for keys when `resolve_scan(vk)` returns non-zero so
/// DirectInput / Raw Input / LWJGL / RAGE / Unreal / Unity games accept input.
pub fn records_with_layout_and_scan(
    events: &[PlannedEvent],
    screen: VirtualScreen,
    mut resolve_layout: impl FnMut(char) -> Option<u16>,
    mut resolve_scan: impl FnMut(u16) -> u16,
) -> Result<Vec<Record>, String> {
    let mut out = Vec::new();
    for e in events {
        match e {
            PlannedEvent::MouseMove { x, y } => out.push(Record::Mouse {
                dx: absolute(*x, screen[0], screen[2])?,
                dy: absolute(*y, screen[1], screen[3])?,
                data: 0,
                flags: MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
            }),
            PlannedEvent::MouseDelta { dx, dy } => {
                if dx.abs() > 1200 || dy.abs() > 1200 || (*dx == 0 && *dy == 0) {
                    return Err("relative look delta must be non-zero and within -1200..=1200".into());
                }
                let steps = split_relative_delta(*dx, *dy);
                for (idx, (sx, sy)) in steps.iter().enumerate() {
                    out.push(Record::Mouse {
                        dx: *sx,
                        dy: *sy,
                        data: 0,
                        flags: MOUSEEVENTF_MOVE,
                    });
                    if idx + 1 < steps.len() {
                        out.push(Record::Sleep {
                            ms: RELATIVE_STEP_PAUSE_MS,
                        });
                    }
                }
            }
            PlannedEvent::MouseDown { button } => out.push(Record::Mouse {
                dx: 0,
                dy: 0,
                data: 0,
                flags: buttons(*button).0,
            }),
            PlannedEvent::MouseUp { button } => out.push(Record::Mouse {
                dx: 0,
                dy: 0,
                data: 0,
                flags: buttons(*button).1,
            }),
            PlannedEvent::Scroll { dx, dy } => {
                // Positive wheel deltas scroll up or right; the value is a signed 16-bit count.
                // Checked: a huge or i64::MIN distance must be refused, not overflow.
                let reach = dx
                    .checked_abs()
                    .zip(dy.checked_abs())
                    .and_then(|(a, b)| a.max(b).checked_mul(WHEEL_DELTA));
                if !matches!(reach, Some(r) if r <= 32767) {
                    return Err("scroll distance exceeds the Windows wheel range".into());
                }
                for (flags, lines) in [(MOUSEEVENTF_WHEEL, *dy), (MOUSEEVENTF_HWHEEL, -*dx)] {
                    if lines != 0 {
                        out.push(Record::Mouse {
                            dx: 0,
                            dy: 0,
                            data: (lines * WHEEL_DELTA) as i32,
                            flags,
                        });
                    }
                }
            }
            PlannedEvent::KeyDown { key } | PlannedEvent::KeyUp { key } => {
                let vk = match virtual_key(key)? {
                    Vk::Code(vk) => vk,
                    Vk::NeedsLayout(c) => resolve_layout(c)
                        .ok_or_else(|| format!("key {c:?} needs the target's keyboard layout"))?,
                };
                let mut flags = if is_extended(key) {
                    KEYEVENTF_EXTENDEDKEY
                } else {
                    0
                };
                let scan = resolve_scan(vk);
                if scan != 0 {
                    flags |= KEYEVENTF_SCANCODE;
                }
                if matches!(e, PlannedEvent::KeyUp { .. }) {
                    flags |= KEYEVENTF_KEYUP;
                }
                out.push(Record::Key { vk, scan, flags });
            }
            PlannedEvent::Unicode { text } => {
                // UTF-16 units straight to the window: the clipboard and the
                // user's layout stay untouched; surrogate pairs included.
                for unit in utf16_units(text) {
                    out.push(Record::Key {
                        vk: 0,
                        scan: unit,
                        flags: KEYEVENTF_UNICODE,
                    });
                    out.push(Record::Key {
                        vk: 0,
                        scan: unit,
                        flags: KEYEVENTF_UNICODE | KEYEVENTF_KEYUP,
                    });
                }
            }
            PlannedEvent::Sleep { ms } => out.push(Record::Sleep { ms: *ms }),
        }
    }
    Ok(out)
}

const MOUSE_DOWN_MASK: u32 = 0x0002 | 0x0008 | 0x0020;
const MOUSE_UP_MASK: u32 = 0x0004 | 0x0010 | 0x0040;

/// Insert pacing sleeps for held-button mouse moves (prevents `WM_MOUSEMOVE`
/// coalescing in drawing apps) and bounded Unicode typing chunks (prevents
/// dropped characters in fast `SendInput` bursts and path-completion dialogs).
pub fn pace_records(records: Vec<Record>, mouse_held: &mut bool) -> Vec<Record> {
    let mut out = Vec::with_capacity(records.len());
    let mut unicode_pairs = 0usize;
    for r in records {
        match r {
            Record::Mouse { flags, .. } => {
                unicode_pairs = 0;
                let is_move = (flags & MOUSEEVENTF_MOVE) != 0;
                let is_down = (flags & MOUSE_DOWN_MASK) != 0;
                let is_up = (flags & MOUSE_UP_MASK) != 0;
                out.push(r);
                if is_down {
                    *mouse_held = true;
                }
                if is_move && *mouse_held {
                    out.push(Record::Sleep {
                        ms: DRAG_MOVE_PACING_MS,
                    });
                }
                if is_up {
                    *mouse_held = false;
                }
            }
            Record::Key { vk, scan, flags } => {
                let is_unicode = (flags & KEYEVENTF_UNICODE) != 0;
                let is_up = (flags & KEYEVENTF_KEYUP) != 0;
                out.push(Record::Key { vk, scan, flags });
                if is_unicode && is_up {
                    unicode_pairs += 1;
                    if scan == u16::from(b'\\') || scan == u16::from(b'/') {
                        out.push(Record::Sleep {
                            ms: UNICODE_SEPARATOR_PAUSE_MS,
                        });
                        unicode_pairs = 0;
                    } else if unicode_pairs >= UNICODE_CHUNK_PAIRS {
                        out.push(Record::Sleep {
                            ms: UNICODE_CHUNK_PAUSE_MS,
                        });
                        unicode_pairs = 0;
                    }
                } else if !is_unicode {
                    unicode_pairs = 0;
                }
            }
            Record::Sleep { ms } => {
                unicode_pairs = 0;
                out.push(Record::Sleep { ms });
            }
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn named_letters_function_and_layout_keys() {
        assert_eq!(virtual_key("return").unwrap(), Vk::Code(0x0D));
        assert_eq!(virtual_key("cmd").unwrap(), Vk::Code(0x5B));
        assert_eq!(virtual_key("a").unwrap(), Vk::Code(0x41));
        assert_eq!(virtual_key("7").unwrap(), Vk::Code(0x37));
        assert_eq!(virtual_key("F12").unwrap(), Vk::Code(0x7B));
        assert_eq!(virtual_key(";").unwrap(), Vk::NeedsLayout(';'));
        assert!(virtual_key("f13").is_err());
        assert!(virtual_key("hyper").is_err());
        assert!(is_extended("left") && !is_extended("a"));
    }

    #[test]
    fn absolute_mapping_hits_the_pixel_and_refuses_outside() {
        assert_eq!(absolute(0.0, 0, 1920).unwrap(), 17);
        assert_eq!(absolute(1919.9, 0, 1920).unwrap(), 65519);
        assert_eq!(absolute(-1920.0, -1920, 3840).unwrap(), 9);
        assert!(absolute(1920.0, 0, 1920).is_err());
        assert!(absolute(-1.0, 0, 1920).is_err());
        assert!(absolute(0.0, 0, 70000).is_err());
    }

    #[test]
    fn records_for_a_click_a_combo_text_and_scroll() {
        let screen = [0, 0, 1920, 1080];
        let ev = |e| vec![e];
        let r = records(&ev(PlannedEvent::MouseMove { x: 960.0, y: 540.0 }), screen).unwrap();
        assert_eq!(
            r,
            vec![Record::Mouse {
                dx: 32785,
                dy: 32798,
                data: 0,
                flags: 0xC001
            }]
        );
        let r = records(
            &[
                PlannedEvent::KeyDown {
                    key: "control".into(),
                },
                PlannedEvent::KeyUp {
                    key: "right".into(),
                },
            ],
            screen,
        )
        .unwrap();
        assert_eq!(
            r,
            vec![
                Record::Key {
                    vk: 0xA2,
                    scan: 0,
                    flags: 0
                },
                Record::Key {
                    vk: 0x27,
                    scan: 0,
                    flags: 3
                }
            ]
        );
        let r = records(
            &ev(PlannedEvent::Unicode {
                text: "é😀".into()
            }),
            screen,
        )
        .unwrap();
        assert_eq!(
            r.len(),
            6,
            "one BMP unit plus a surrogate pair, down and up each"
        );
        let r = records(&ev(PlannedEvent::Scroll { dx: 1, dy: -2 }), screen).unwrap();
        assert_eq!(
            r,
            vec![
                Record::Mouse {
                    dx: 0,
                    dy: 0,
                    data: -240,
                    flags: MOUSEEVENTF_WHEEL
                },
                Record::Mouse {
                    dx: 0,
                    dy: 0,
                    data: -120,
                    flags: MOUSEEVENTF_HWHEEL
                },
            ]
        );
        assert!(records(&ev(PlannedEvent::Scroll { dx: 0, dy: 300 }), screen).is_err());
        for (dx, dy) in [
            (i64::MAX, 0),
            (0, i64::MIN),
            (i64::MIN, i64::MIN),
            (i64::MAX / 100, 1),
        ] {
            assert!(
                records(&ev(PlannedEvent::Scroll { dx, dy }), screen).is_err(),
                "{dx} {dy}"
            );
        }
        assert_eq!(
            records(&ev(PlannedEvent::Scroll { dx: 0, dy: 273 }), screen)
                .unwrap()
                .len(),
            1
        );
        assert!(records(&ev(PlannedEvent::KeyDown { key: ";".into() }), screen).is_err());
    }

    #[test]
    fn layout_keys_are_resolved_without_adding_implicit_modifiers() {
        let event = [PlannedEvent::KeyDown { key: ";".into() }];
        assert!(records(&event, [0, 0, 1920, 1080]).is_err());
        assert_eq!(
            records_with_layout(&event, [0, 0, 1920, 1080], |ch| (ch == ';').then_some(0xBA))
                .unwrap(),
            vec![Record::Key {
                vk: 0xBA,
                scan: 0,
                flags: 0
            }]
        );
        assert!(records_with_layout(&event, [0, 0, 1920, 1080], |_| None).is_err());
    }

    #[test]
    fn pace_records_inserts_sleeps_for_held_moves_and_unicode_chunks() {
        let screen = [0, 0, 1920, 1080];
        let raw = records(
            &[
                PlannedEvent::MouseMove { x: 10.0, y: 10.0 }, // unheld move: no sleep
                PlannedEvent::MouseDown {
                    button: Button::Left,
                },
                PlannedEvent::MouseMove { x: 20.0, y: 20.0 }, // held move: sleep
                PlannedEvent::MouseMove { x: 30.0, y: 30.0 }, // held move: sleep
                PlannedEvent::MouseUp {
                    button: Button::Left,
                },
                PlannedEvent::MouseMove { x: 40.0, y: 40.0 }, // unheld again: no sleep
            ],
            screen,
        )
        .unwrap();
        let mut held = false;
        let paced = pace_records(raw, &mut held);
        assert!(!held);
        let sleeps: Vec<u64> = paced
            .iter()
            .filter_map(|r| match r {
                Record::Sleep { ms } => Some(*ms),
                _ => None,
            })
            .collect();
        assert_eq!(sleeps, vec![DRAG_MOVE_PACING_MS, DRAG_MOVE_PACING_MS]);

        // Cross-call held state (hold mouse -> move -> release mouse) also paces moves.
        let move_only = records(&[PlannedEvent::MouseMove { x: 50.0, y: 50.0 }], screen).unwrap();
        let mut cross_held = true;
        let paced_cross = pace_records(move_only, &mut cross_held);
        assert!(cross_held);
        assert!(matches!(
            paced_cross.last(),
            Some(Record::Sleep {
                ms: DRAG_MOVE_PACING_MS
            })
        ));

        // Long Unicode typing chunks and path separators get pacing sleeps.
        let typed = records(
            &[PlannedEvent::Unicode {
                text: r"C:\folder\abcdefghij".into(),
            }],
            screen,
        )
        .unwrap();
        let mut held3 = false;
        let paced_typed = pace_records(typed, &mut held3);
        let type_sleeps: Vec<u64> = paced_typed
            .iter()
            .filter_map(|r| match r {
                Record::Sleep { ms } => Some(*ms),
                _ => None,
            })
            .collect();
        assert_eq!(
            type_sleeps,
            vec![
                UNICODE_SEPARATOR_PAUSE_MS,
                UNICODE_SEPARATOR_PAUSE_MS,
                UNICODE_CHUNK_PAUSE_MS
            ]
        );
    }

    #[test]
    fn hardware_scan_codes_and_relative_look_deltas() {
        let screen: VirtualScreen = [0, 0, 1920, 1080];
        let recs = records_with_layout_and_scan(
            &[
                PlannedEvent::KeyDown { key: "w".into() },
                PlannedEvent::KeyUp { key: "w".into() },
            ],
            screen,
            |_| None,
            |vk| if vk == b'W' as u16 { 0x11 } else { 0 },
        )
        .unwrap();
        assert_eq!(
            recs,
            vec![
                Record::Key {
                    vk: b'W' as u16,
                    scan: 0x11,
                    flags: KEYEVENTF_SCANCODE,
                },
                Record::Key {
                    vk: b'W' as u16,
                    scan: 0x11,
                    flags: KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP,
                },
            ]
        );
        let look = records(&[PlannedEvent::MouseDelta { dx: 120, dy: -45 }], screen).unwrap();
        let moves: Vec<(i32, i32, u32)> = look
            .iter()
            .filter_map(|r| match r {
                Record::Mouse { dx, dy, flags, .. } => Some((*dx, *dy, *flags)),
                _ => None,
            })
            .collect();
        assert!(moves.len() >= 5);
        assert!(moves.iter().all(|(_, _, f)| *f == MOUSEEVENTF_MOVE));
        let sum_x: i32 = moves.iter().map(|(x, _, _)| *x).sum();
        let sum_y: i32 = moves.iter().map(|(_, y, _)| *y).sum();
        assert_eq!((sum_x, sum_y), (120, -45));
        assert!(records(&[PlannedEvent::MouseDelta { dx: 0, dy: 0 }], screen).is_err());
        assert!(records(&[PlannedEvent::MouseDelta { dx: 1500, dy: 0 }], screen).is_err());
    }
}

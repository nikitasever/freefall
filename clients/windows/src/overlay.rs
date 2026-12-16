//! The on-screen companion overlay: a small always-on-top shape that shows
//! what the agent is doing and moves to where it is about to act — the
//! Windows half of the macOS companion's interface parity.
//!
//! The companion is one rounded, friendly shape ([`State`] colours below)
//! with a short status label under it. It lives for the whole session: the
//! caller creates it once, updates it as the agent works, and drives
//! [`Companion::pump`] from its own synchronous loop. It is modeless — it
//! never blocks the caller, unlike [`crate::confirm`]'s modal pill.
//!
//! # It never steals input
//!
//! The window is created with `WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW |
//! WS_EX_TOPMOST | WS_EX_LAYERED | WS_EX_NOACTIVATE` (see
//! [`overlay_ex_style`], covered by tests):
//!
//! - `WS_EX_TRANSPARENT` sends **every mouse message — clicks and drags
//!   included — straight through to the application underneath**. The
//!   overlay is purely decorative and can never intercept, delay or redirect
//!   input. This is a hard guarantee of the feature, not a nicety.
//! - `WS_EX_NOACTIVATE` plus `SW_SHOWNOACTIVATE` means it never takes
//!   keyboard focus away from the app the human is using.
//! - `WS_EX_TOOLWINDOW` keeps it out of the taskbar and Alt+Tab.
//! - `WS_EX_TOPMOST` keeps it visible above normal windows.
//! - `WS_EX_LAYERED` with a colour key (`SetLayeredWindowAttributes`,
//!   `LWA_COLORKEY`) makes every pixel painted in the key colour — pure
//!   magenta `RGB(255, 0, 255)`, and nothing else — fully transparent. The
//!   background is therefore see-through without any hand-premultiplied
//!   alpha, while the shape and label stay opaque and crisp.
//!
//! # States
//!
//! Seven states mirror the macOS companion's vocabulary. Each one has a
//! documented fill colour, a clear short label and a distinct inner mark, so
//! the state reads **without relying on colour** (label text and mark differ
//! per state); the shape keeps a dark outline so it reads on light and dark
//! desktops alike:
//!
//! | [`State`]   | fill colour        | label       | inner mark                    |
//! |-------------|--------------------|-------------|-------------------------------|
//! | `Idle`      | blue `#4F8FE0`     | `Idle`      | centred dot                   |
//! | `Listening` | teal `#21A08A`     | `Listening` | three equaliser bars          |
//! | `Thinking`  | violet `#8A6FE8`   | `Thinking`  | three ellipsis dots           |
//! | `Working`   | amber `#E8A23C`    | `Working`   | open spinner ring             |
//! | `Paused`    | slate `#7D8794`    | `Paused`    | two pause bars                |
//! | `Error`     | red `#DC4C4C`      | `Error`     | exclamation mark              |
//! | `Done`      | green `#3EA96B`    | `Done`      | check mark                    |
//!
//! # Movement
//!
//! [`Companion::fly_to`] animates the companion toward the screen point the
//! agent is about to act on; [`Companion::follow`] trails a moving point
//! (the pointer for `Idle`, as the macOS companion does). Motion is eased
//! (smoothstep) over a few hundred milliseconds on a `WM_TIMER` timer that
//! only runs **while the companion is moving**, so an idle overlay costs
//! nothing. The target point becomes the centre of the shape and the window
//! is clamped fully into that monitor's work area, so it is never half off
//! screen.
//!
//! # Threading and lifetime
//!
//! Everything happens on the calling thread: [`Companion::new`],
//! [`Companion::pump`] and [`Companion::close`] must run on the same thread,
//! but no message loop is required — [`Companion::pump`] is a non-blocking
//! `PeekMessageW` pass that dispatches **only the overlay's own messages**,
//! so it can never swallow the caller's. No thread is created. `close`
//! (and dropping the `Companion`) leaves no window, timer, font, GDI object
//! or window class behind, on every exit path including an unwinding one.
//!
//! # Failure is safe by design
//!
//! If the overlay cannot be created — no display, a failed
//! `CreateWindowExW`, a refused class registration — [`Companion::new`]
//! returns a clear `Err` and leaves **nothing** behind (no window, no class,
//! no timer, no GDI object). A failure must never break the session: the
//! caller is expected to simply continue without a companion, so every
//! method is a no-op once the overlay is gone and the error may be ignored
//! or logged.
//!
//! # What is pure
//!
//! Only the `sys` module touches Win32. The state-to-look mapping, the
//! animation interpolation and easing, the work-area clamping, the DPI
//! metrics, the label truncation and the window-style bits are pure
//! functions, tested headlessly (CI runs `windows-latest` with no visible
//! desktop and no test may create a real window).

// ---------------------------------------------------------------- durations

/// How long [`Companion::fly_to`] eases toward its target.
pub(crate) const FLIGHT_MS: u64 = 260;
/// How long [`Companion::follow`] trails a moving point. Slower than a
/// flight so the companion visibly follows instead of snapping along.
pub(crate) const FOLLOW_MS: u64 = 420;
/// The animation timer tick. The timer runs only while the companion moves.
pub(crate) const TICK_MS: u32 = 16;
/// The most label characters shown; longer text ends in `…`.
pub(crate) const MAX_LABEL_CHARS: usize = 22;

// ---------------------------------------------------------------- states

/// What the agent is doing right now — the companion's seven states, the
/// same vocabulary the macOS companion uses.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum State {
    /// Nothing happening; the companion trails the pointer.
    #[default]
    Idle,
    /// The microphone is open and the human is speaking.
    Listening,
    /// The brain is considering what to do.
    Thinking,
    /// The agent is acting on the target app.
    Working,
    /// Waiting (for approval, or a hold key); nothing is being done.
    Paused,
    /// Something went wrong; look at the status line.
    Error,
    /// The task finished successfully.
    Done,
}

/// The inner mark drawn on the shape. Every state has its own mark, so the
/// state reads without colour; labels differ per state as well.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum Mark {
    /// One centred dot (`Idle`).
    Dot,
    /// Three vertical bars of different heights, an equaliser (`Listening`).
    Waves,
    /// Three dots in a row, an ellipsis (`Thinking`).
    Dots,
    /// An open ring with a gap, a spinner (`Working`).
    Spinner,
    /// Two vertical bars (`Paused`).
    Pause,
    /// A bar over a dot (`Error`).
    Exclaim,
    /// A tick (`Done`).
    Check,
}

/// How one state looks: fill colour, short label and inner mark. The colours
/// are documented in the module table; each is high-contrast against both
/// light and dark desktops thanks to the dark outline, and none of them is
/// ever the magenta colour key.
pub(crate) struct Look {
    pub(crate) fill: [u8; 3],
    pub(crate) label: &'static str,
    pub(crate) mark: Mark,
}

/// The documented look of each state.
pub(crate) fn state_look(state: State) -> Look {
    match state {
        State::Idle => Look {
            fill: [79, 143, 224],
            label: "Idle",
            mark: Mark::Dot,
        },
        State::Listening => Look {
            fill: [33, 160, 138],
            label: "Listening",
            mark: Mark::Waves,
        },
        State::Thinking => Look {
            fill: [138, 111, 232],
            label: "Thinking",
            mark: Mark::Dots,
        },
        State::Working => Look {
            fill: [232, 162, 60],
            label: "Working",
            mark: Mark::Spinner,
        },
        State::Paused => Look {
            fill: [125, 135, 148],
            label: "Paused",
            mark: Mark::Pause,
        },
        State::Error => Look {
            fill: [220, 76, 76],
            label: "Error",
            mark: Mark::Exclaim,
        },
        State::Done => Look {
            fill: [62, 169, 107],
            label: "Done",
            mark: Mark::Check,
        },
    }
}

/// The label that is actually drawn: the caller's text when it set one,
/// else the state's own label. An empty custom text means "back to the
/// state's label".
pub(crate) fn shown_label(state: State, custom: &str) -> &str {
    if custom.is_empty() {
        state_look(state).label
    } else {
        custom
    }
}

/// Shorten `text` to `max_chars` characters, ending long text in `…` (the
/// ellipsis counts toward the limit). Counts characters, not bytes, so
/// non-ASCII labels truncate cleanly.
pub(crate) fn short_label(text: &str, max_chars: usize) -> String {
    if max_chars == 0 {
        return String::new();
    }
    if text.chars().count() <= max_chars {
        return text.to_string();
    }
    let mut out: String = text.chars().take(max_chars - 1).collect();
    out.push('…');
    out
}

// ---------------------------------------------------------------- colour key

/// The layered-window colour key: pure magenta in COLORREF layout
/// (`0x00bbggrr`). Every pixel painted in this exact colour is transparent;
/// nothing else is ever drawn in it (tested).
pub(crate) const KEY_COLOR: u32 = 0x00FF_00FF;

/// The mark and label ink: near-white, readable over every state's fill.
pub(crate) const INK: [u8; 3] = [248, 250, 252];

/// The outline drawn around the shape, the marks and the label text, so the
/// companion reads on both light and dark desktops.
pub(crate) const OUTLINE: [u8; 3] = [30, 36, 44];

/// `[r, g, b]` to the COLORREF layout GDI wants (`0x00bbggrr`).
pub(crate) fn colorref(rgb: [u8; 3]) -> u32 {
    u32::from(rgb[0]) | (u32::from(rgb[1]) << 8) | (u32::from(rgb[2]) << 16)
}

// ---------------------------------------------------------------- layout

/// The overlay layout at one dpi: everything the painter needs, scaled from
/// the 96-dpi design (120 px shape in a 160 x 172 window with a label band
/// under it).
pub(crate) struct Metrics {
    /// Client width (the window has no chrome).
    pub(crate) width: i32,
    /// Client height.
    pub(crate) height: i32,
    /// Shape bounding box.
    pub(crate) shape_x: i32,
    pub(crate) shape_y: i32,
    pub(crate) shape: i32,
    /// Label band.
    pub(crate) label_y: i32,
    pub(crate) label_h: i32,
    /// Outline pen width.
    pub(crate) outline: i32,
    /// Label font height (positive = character height in pixels).
    pub(crate) font: i32,
}

/// The layout at `dpi` (96 = 100% scale), rounded to whole pixels. The dpi
/// is clamped to a sane range first: a nonsense value must not make the
/// overlay huge or invisible.
pub(crate) fn metrics(dpi: u32) -> Metrics {
    let dpi = dpi.clamp(48, 768) as i32;
    let px = |base: i32| (base * dpi + 48) / 96;
    Metrics {
        width: px(160),
        height: px(172),
        shape_x: px(20),
        shape_y: px(10),
        shape: px(120),
        label_y: px(136),
        label_h: px(26),
        outline: px(2),
        font: px(13),
    }
}

// ---------------------------------------------------------------- movement

/// One eased flight from `from` to `to` over `duration_ms`. Positions are
/// window top-lefts in physical pixels; the maths is pure and the timer in
/// `sys` only supplies elapsed time.
pub(crate) struct Motion {
    from: [f64; 2],
    to: [f64; 2],
    duration_ms: u64,
}

impl Motion {
    pub(crate) fn new(from: [f64; 2], to: [f64; 2], duration_ms: u64) -> Self {
        Motion {
            from,
            to,
            duration_ms,
        }
    }

    /// Where the window is after `elapsed_ms`: eased interpolation, clamped
    /// to the endpoints outside `[0, duration]`.
    pub(crate) fn position(&self, elapsed_ms: u64) -> [f64; 2] {
        let t = if self.duration_ms == 0 {
            1.0
        } else {
            (elapsed_ms as f64 / self.duration_ms as f64).min(1.0)
        };
        let eased = ease(t);
        [
            lerp(self.from[0], self.to[0], eased),
            lerp(self.from[1], self.to[1], eased),
        ]
    }

    /// True once the flight has landed and the timer can stop.
    pub(crate) fn finished(&self, elapsed_ms: u64) -> bool {
        elapsed_ms >= self.duration_ms
    }
}

/// Smoothstep easing: slow in, slow out, monotonic, exact at 0, ½ and 1.
pub(crate) fn ease(t: f64) -> f64 {
    let t = t.clamp(0.0, 1.0);
    t * t * (3.0 - 2.0 * t)
}

fn lerp(from: f64, to: f64, t: f64) -> f64 {
    from + (to - from) * t
}

// ---------------------------------------------------------------- placement

/// Move `rect` ([left, top, right, bottom]) so it lies fully inside `area`
/// (a monitor work area). A rect bigger than the area in an axis is shrunk
/// to the area and aligned to its start in that axis; otherwise the rect
/// only moves, never changes size.
pub(crate) fn clamp_rect(rect: [i32; 4], area: [i32; 4]) -> [i32; 4] {
    let [al, at, ar, ab] = area;
    let (aw, ah) = (ar.saturating_sub(al).max(0), ab.saturating_sub(at).max(0));
    let width = rect[2].saturating_sub(rect[0]).clamp(0, aw);
    let height = rect[3].saturating_sub(rect[1]).clamp(0, ah);
    let x = rect[0].clamp(al, ar - width);
    let y = rect[1].clamp(at, ab - height);
    [x, y, x + width, y + height]
}

/// The window rect for a companion of `size` centred on the target point
/// `(x, y)` and clamped fully into `area` (the target monitor's work area):
/// the companion goes where the agent is about to act without ever hanging
/// off the screen.
pub(crate) fn target_rect(x: i32, y: i32, size: [i32; 2], area: [i32; 4]) -> [i32; 4] {
    let (width, height) = (size[0].max(0), size[1].max(0));
    let left = x.saturating_sub(width / 2);
    let top = y.saturating_sub(height / 2);
    clamp_rect(
        [
            left,
            top,
            left.saturating_add(width),
            top.saturating_add(height),
        ],
        area,
    )
}

// ---------------------------------------------------------------- window style

/// `WS_EX_TOPMOST` (8): above normal windows.
pub(crate) const WS_EX_TOPMOST_BITS: u32 = 0x0000_0008;
/// `WS_EX_TRANSPARENT` (32): clicks and drags pass through to the app below.
pub(crate) const WS_EX_TRANSPARENT_BITS: u32 = 0x0000_0020;
/// `WS_EX_TOOLWINDOW` (128): no taskbar button, no Alt+Tab entry.
pub(crate) const WS_EX_TOOLWINDOW_BITS: u32 = 0x0000_0080;
/// `WS_EX_LAYERED` (524288): enables the colour key.
pub(crate) const WS_EX_LAYERED_BITS: u32 = 0x0008_0000;
/// `WS_EX_NOACTIVATE` (134217728): never takes keyboard focus.
pub(crate) const WS_EX_NOACTIVATE_BITS: u32 = 0x0800_0000;

/// The overlay's extended window style, as raw bits so the guarantee is
/// testable without a display: layered (colour-keyed transparency),
/// transparent to input, tool window, topmost and never activating.
pub(crate) fn overlay_ex_style() -> u32 {
    WS_EX_TOPMOST_BITS
        | WS_EX_TRANSPARENT_BITS
        | WS_EX_TOOLWINDOW_BITS
        | WS_EX_LAYERED_BITS
        | WS_EX_NOACTIVATE_BITS
}

// ---------------------------------------------------------------- the API

/// The companion overlay. Create one per session with [`Companion::new`],
/// update it as the agent works, call [`Companion::pump`] regularly from the
/// session loop, and finish with [`Companion::close`] (or just drop it).
///
/// Every method is a safe no-op after a failure or a close, and
/// [`Companion::new`] leaves nothing behind when it errors, so the caller
/// may ignore an error entirely: the session keeps working without a
/// companion. Everything runs on the calling thread; `pump` is non-blocking
/// and dispatches only the overlay's own window messages.
pub struct Companion {
    sys: sys::Overlay,
}

impl Companion {
    /// Create the overlay, shown near the cursor and fully on screen. On
    /// error nothing is left behind and the session must continue without a
    /// companion — the error is safe to ignore.
    pub fn new() -> Result<Self, String> {
        Ok(Companion {
            sys: sys::Overlay::new()?,
        })
    }

    /// Change what the companion is doing. The label falls back to the
    /// state's own text unless [`Companion::set_label`] set one.
    pub fn set_state(&mut self, state: State) {
        self.sys.set_state(state);
    }

    /// Set a custom status line (for example "Clicking Save"). An empty
    /// string returns to the state's own label.
    pub fn set_label(&mut self, text: &str) {
        self.sys.set_label(text);
    }

    /// Fly toward the screen point `(x, y)` the agent is about to act on:
    /// a short eased animation, never a jump, ending fully on screen.
    pub fn fly_to(&mut self, x: i32, y: i32) {
        self.sys.fly_to(x, y);
    }

    /// Trail a moving screen point `(x, y)` — the pointer for [`State::Idle`],
    /// as the macOS companion does. Call it whenever the point moves; each
    /// call retargets the animation.
    pub fn follow(&mut self, x: i32, y: i32) {
        self.sys.follow(x, y);
    }

    /// Dispatch the overlay's pending window messages without blocking. The
    /// caller's own loop drives this — call it regularly (the animation
    /// timer and repaints arrive here). It never retrieves or dispatches
    /// messages meant for other windows of the thread.
    pub fn pump(&mut self) {
        self.sys.pump();
    }

    /// Hide the overlay (it keeps its state and position).
    pub fn hide(&mut self) {
        self.sys.hide();
    }

    /// Show the overlay again, without activating it.
    pub fn show(&mut self) {
        self.sys.show();
    }

    /// Current center point of the companion in physical screen pixels.
    pub fn center(&self) -> [i32; 2] {
        self.sys.center()
    }

    /// Tear everything down: window, timer, fonts, GDI objects and the
    /// window class. Idempotent; dropping the `Companion` does the same.
    pub fn close(mut self) {
        self.sys.close();
    }
}

// ---------------------------------------------------------------- the window

#[cfg(windows)]
mod sys {
    use std::ffi::c_void;
    use std::time::Instant;

    use windows::Win32::Foundation::{
        COLORREF, ERROR_CLASS_ALREADY_EXISTS, GetLastError, HINSTANCE, HWND, LPARAM, LRESULT, POINT,
        RECT, WPARAM,
    };
    use windows::Win32::Graphics::Gdi::{
        ANSI_CHARSET, AngleArc, BeginPaint, BitBlt, CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY,
        CreateCompatibleBitmap, CreateCompatibleDC, CreateFontW, CreatePen, CreateSolidBrush,
        DEFAULT_GUI_FONT, DeleteDC, DeleteObject, DrawTextW, DT_CALCRECT, DT_CENTER, DT_NOPREFIX,
        DT_SINGLELINE,
        DT_VCENTER, Ellipse, EndPaint, FillRect, FW_BOLD, GetMonitorInfoW, GetStockObject,
        HBRUSH, HDC, HFONT, HGDIOBJ, HMONITOR, InvalidateRect, MONITORINFO, MONITOR_DEFAULTTONEAREST,
        MoveToEx, MonitorFromPoint, MonitorFromWindow, OUT_DEFAULT_PRECIS, PAINTSTRUCT, PS_SOLID,
        Polyline, RoundRect, SRCCOPY, SelectObject, SetBkMode, SetTextColor, TRANSPARENT,
    };
    use windows::Win32::System::LibraryLoader::GetModuleHandleW;
    use windows::Win32::UI::HiDpi::GetDpiForWindow;
    use windows::Win32::UI::WindowsAndMessaging::{
        CREATESTRUCTW, CreateWindowExW, DefWindowProcW, DestroyWindow, DispatchMessageW,
        GetClientRect, GetCursorPos, GetWindowLongPtrW, GetWindowRect, GWLP_USERDATA, HWND_TOPMOST,
        IDC_ARROW, KillTimer, LoadCursorW, LWA_COLORKEY, MSG, PM_REMOVE, PeekMessageW,
        RegisterClassW, SetLayeredWindowAttributes, SetTimer, SetWindowDisplayAffinity,
        SetWindowLongPtrW, SetWindowPos, ShowWindow, SWP_NOACTIVATE, SW_HIDE, SW_SHOWNOACTIVATE,
        TranslateMessage, UnregisterClassW, WDA_EXCLUDEFROMCAPTURE, WINDOW_EX_STYLE, WINDOW_STYLE,
        WM_DESTROY, WM_DPICHANGED, WM_ERASEBKGND, WM_NCDESTROY, WM_NCCREATE, WM_PAINT, WM_TIMER,
        WNDCLASSW, WS_POPUP,
    };
    use windows::core::PCWSTR;

    use super::{
        FLIGHT_MS, FOLLOW_MS, INK, KEY_COLOR, MAX_LABEL_CHARS, Mark, Metrics, Motion, OUTLINE,
        State, TICK_MS, clamp_rect, colorref, metrics, overlay_ex_style, short_label, shown_label,
        state_look, target_rect,
    };

    /// Window class of the overlay. Registered on creation and unregistered
    /// again on close, so nothing outlives the companion.
    const CLASS_NAME: &str = "FreefallCompanionOverlay";
    const TITLE: &str = "Freefall companion";
    /// The animation timer id (`SetTimer`'s nIDEvent).
    const TIMER_ID: usize = 1;

    fn hr(context: &str, error: windows::core::Error) -> String {
        format!("overlay: {context}: {}", error.message())
    }

    fn wide(text: &str) -> Vec<u16> {
        text.encode_utf16().chain(std::iter::once(0)).collect()
    }

    /// A chrome-less popup; the layered colour key does the rest.
    fn window_style() -> WINDOW_STYLE {
        WS_POPUP
    }

    fn ex_style() -> WINDOW_EX_STYLE {
        WINDOW_EX_STYLE(overlay_ex_style())
    }

    // ------------------------------------------------------------ GDI guards

    /// One GDI object owned by the paint code and deleted exactly once when
    /// it goes out of scope — no handle leaks on any path.
    struct Owned(HGDIOBJ);

    impl Owned {
        fn brush(color: COLORREF) -> Option<Owned> {
            let brush = unsafe { CreateSolidBrush(color) };
            if brush.is_invalid() {
                None
            } else {
                Some(Owned(HGDIOBJ(brush.0)))
            }
        }

        fn pen(width: i32, color: COLORREF) -> Option<Owned> {
            let pen = unsafe { CreatePen(PS_SOLID, width.max(1), color) };
            if pen.is_invalid() {
                None
            } else {
                Some(Owned(HGDIOBJ(pen.0)))
            }
        }
    }

    impl Drop for Owned {
        fn drop(&mut self) {
            unsafe {
                let _ = DeleteObject(self.0);
            }
        }
    }

    /// Draw with `pen` and `brush` selected, restoring both afterwards.
    fn with_pen_brush<F: FnOnce()>(dc: HDC, pen: &Owned, brush: &Owned, draw: F) {
        unsafe {
            let old_pen = SelectObject(dc, pen.0);
            let old_brush = SelectObject(dc, brush.0);
            draw();
            SelectObject(dc, old_pen);
            SelectObject(dc, old_brush);
        }
    }

    /// Draw with `object` selected, restoring it afterwards.
    fn with_object<F: FnOnce()>(dc: HDC, object: &Owned, draw: F) {
        unsafe {
            let old = SelectObject(dc, object.0);
            draw();
            SelectObject(dc, old);
        }
    }

    /// The double-buffer target for one paint: a memory DC and bitmap
    /// deleted (and deselected) exactly once when the paint ends.
    struct Buffer {
        dc: HDC,
        bitmap: HGDIOBJ,
        previous: HGDIOBJ,
    }

    impl Buffer {
        fn new(hdc: HDC, width: i32, height: i32) -> Option<Buffer> {
            unsafe {
                let dc = CreateCompatibleDC(Some(hdc));
                if dc.is_invalid() {
                    return None;
                }
                let bitmap = CreateCompatibleBitmap(hdc, width, height);
                if bitmap.is_invalid() {
                    let _ = DeleteDC(dc);
                    return None;
                }
                let previous = SelectObject(dc, HGDIOBJ(bitmap.0));
                Some(Buffer {
                    dc,
                    bitmap: HGDIOBJ(bitmap.0),
                    previous,
                })
            }
        }
    }

    impl Drop for Buffer {
        fn drop(&mut self) {
            unsafe {
                SelectObject(self.dc, self.previous);
                let _ = DeleteObject(self.bitmap);
                let _ = DeleteDC(self.dc);
            }
        }
    }

    // ------------------------------------------------------------ fonts

    struct Fonts {
        label: HFONT,
        /// False for the stock fallback font, which is never deleted.
        owned: bool,
    }

    fn create_fonts(dpi: u32) -> Fonts {
        match label_font(dpi) {
            Some(label) => Fonts { label, owned: true },
            None => {
                let stock = unsafe { GetStockObject(DEFAULT_GUI_FONT) };
                Fonts {
                    label: HFONT(stock.0),
                    owned: false,
                }
            }
        }
    }

    fn delete_fonts(fonts: &mut Fonts) {
        if fonts.owned {
            unsafe {
                let _ = DeleteObject(HGDIOBJ(fonts.label.0));
            }
            fonts.owned = false;
        }
    }

    fn replace_fonts(fonts: &mut Fonts, dpi: u32) {
        delete_fonts(fonts);
        *fonts = create_fonts(dpi);
    }

    /// The label font at `dpi`: bold Segoe UI at the scaled character
    /// height. Falls back to the stock GUI font (never deleted) when GDI
    /// refuses to create one.
    fn label_font(dpi: u32) -> Option<HFONT> {
        let m = metrics(dpi);
        let face = wide("Segoe UI");
        let font = unsafe {
            CreateFontW(
                -m.font,
                0,
                0,
                0,
                FW_BOLD.0 as i32,
                0,
                0,
                0,
                ANSI_CHARSET,
                OUT_DEFAULT_PRECIS,
                CLIP_DEFAULT_PRECIS,
                CLEARTYPE_QUALITY,
                0,
                PCWSTR(face.as_ptr()),
            )
        };
        (!font.is_invalid()).then_some(font)
    }

    // ------------------------------------------------------------ the window

    /// Everything the window procedure and the `Overlay` methods share. The
    /// box behind the pointer lives exactly as long as the `Overlay`.
    struct Inner {
        hwnd: HWND,
        instance: HINSTANCE,
        /// True only when this instance registered the class and must
        /// unregister it on close.
        registered: bool,
        state: State,
        /// Caller-set label; empty means the state's own label.
        label: String,
        fonts: Fonts,
        /// Current window top-left in physical pixels.
        pos: [f64; 2],
        /// The flight in progress and when it started.
        motion: Option<(Motion, Instant)>,
        /// The animation timer id, 0 when no timer is running.
        timer: usize,
        /// The window is gone; the timer and fonts are released.
        destroyed: bool,
    }

    impl Inner {
        /// Idempotent teardown: kill the timer, destroy the window, free
        /// the fonts and unregister the class. Safe to call twice and on a
        /// half-built overlay, so every failure path of `new` and every drop
        /// path (including an unwinding one) leaves nothing behind.
        fn close(&mut self) {
            stop_motion(self);
            if !self.destroyed && !self.hwnd.is_invalid() {
                let _ = unsafe { DestroyWindow(self.hwnd) };
            }
            self.hwnd = HWND::default();
            delete_fonts(&mut self.fonts);
            if self.registered {
                let class = wide(CLASS_NAME);
                let _ = unsafe { UnregisterClassW(PCWSTR(class.as_ptr()), Some(self.instance)) };
                self.registered = false;
            }
        }
    }

    pub(super) struct Overlay {
        inner: Box<Inner>,
    }

    impl Overlay {
        pub(super) fn new() -> Result<Self, String> {
            // Physical pixels on every monitor, like the other backends.
            crate::wnd::dpi_aware();
            let module = unsafe { GetModuleHandleW(None) }
                .map_err(|error| hr("get the module handle", error))?;
            let instance = HINSTANCE(module.0);
            let registered = register_class(instance)?;
            let mut inner = Box::new(Inner {
                hwnd: HWND::default(),
                instance,
                registered,
                state: State::Idle,
                label: String::new(),
                fonts: Fonts {
                    label: HFONT::default(),
                    owned: false,
                },
                pos: [0.0, 0.0],
                motion: None,
                timer: 0,
                destroyed: false,
            });
            let raw: *mut Inner = &mut *inner;
            let class = wide(CLASS_NAME);
            let title = wide(TITLE);
            let provisional = metrics(96);
            let created = unsafe {
                CreateWindowExW(
                    ex_style(),
                    PCWSTR(class.as_ptr()),
                    PCWSTR(title.as_ptr()),
                    window_style(),
                    0,
                    0,
                    provisional.width,
                    provisional.height,
                    None,
                    None,
                    Some(instance),
                    Some(raw as *const c_void),
                )
            };
            let hwnd = match created {
                Ok(hwnd) => hwnd,
                Err(error) => {
                    inner.close();
                    return Err(hr("create the overlay window", error));
                }
            };
            inner.hwnd = hwnd;
            let dpi = window_dpi(hwnd);
            inner.fonts = create_fonts(dpi);
            // The colour key: every magenta pixel of the window is
            // transparent from here on.
            if let Err(error) = unsafe {
                SetLayeredWindowAttributes(hwnd, COLORREF(KEY_COLOR), 0, LWA_COLORKEY)
            } {
                inner.close();
                return Err(hr("key the overlay's transparent colour", error));
            }
            exclude_from_capture(hwnd);
            let size = window_size(dpi);
            let (x, y) = initial_pos(size);
            inner.pos = [f64::from(x), f64::from(y)];
            move_window(&inner);
            // Shown without activating: the overlay must never take focus.
            unsafe {
                let _ = ShowWindow(hwnd, SW_SHOWNOACTIVATE);
            }
            Ok(Overlay { inner })
        }

        pub(super) fn set_state(&mut self, state: State) {
            self.inner.state = state;
            repaint(&self.inner);
        }

        pub(super) fn set_label(&mut self, text: &str) {
            self.inner.label = text.to_string();
            repaint(&self.inner);
        }

        pub(super) fn fly_to(&mut self, x: i32, y: i32) {
            self.travel(x, y, FLIGHT_MS);
        }

        pub(super) fn follow(&mut self, x: i32, y: i32) {
            self.travel(x, y, FOLLOW_MS);
        }

        pub(super) fn pump(&mut self) {
            if self.inner.destroyed {
                return;
            }
            let hwnd = self.inner.hwnd;
            // Only the overlay's own messages: the caller's queue is never
            // touched, so this can never swallow anything meant for the
            // session loop. Non-blocking by construction (PeekMessageW).
            let mut msg = MSG::default();
            while unsafe { PeekMessageW(&mut msg, Some(hwnd), 0, 0, PM_REMOVE) }.as_bool() {
                unsafe {
                    let _ = TranslateMessage(&msg);
                    DispatchMessageW(&msg);
                }
            }
        }

        pub(super) fn hide(&mut self) {
            if self.inner.destroyed {
                return;
            }
            // Nothing to animate while hidden; land where we are.
            stop_motion(&mut self.inner);
            unsafe {
                let _ = ShowWindow(self.inner.hwnd, SW_HIDE);
            }
        }

        pub(super) fn show(&mut self) {
            if self.inner.destroyed {
                return;
            }
            unsafe {
                let _ = ShowWindow(self.inner.hwnd, SW_SHOWNOACTIVATE);
            }
        }

        pub(super) fn center(&self) -> [i32; 2] {
            if self.inner.destroyed {
                return [0, 0];
            }
            let size = window_size(window_dpi(self.inner.hwnd));
            [
                self.inner.pos[0].round() as i32 + size[0] / 2,
                self.inner.pos[1].round() as i32 + size[1] / 2,
            ]
        }

        pub(super) fn close(&mut self) {
            self.inner.close();
        }

        /// Ease toward the target point, centring the companion on it and
        /// clamping it into the target monitor's work area. A missing
        /// monitor is ignored — movement must never break the session.
        fn travel(&mut self, x: i32, y: i32, duration_ms: u64) {
            let inner = &mut *self.inner;
            if inner.destroyed {
                return;
            }
            let size = window_size(window_dpi(inner.hwnd));
            let Some(work) = work_area_at(x, y) else {
                return;
            };
            let [left, top, ..] = target_rect(x, y, size, work);
            let to = [f64::from(left), f64::from(top)];
            let distance = (to[0] - inner.pos[0]).abs() + (to[1] - inner.pos[1]).abs();
            if distance < 1.0 {
                // Already there: no timer, no animation.
                inner.pos = to;
                move_window(inner);
                return;
            }
            let motion = Motion::new(inner.pos, to, duration_ms);
            inner.motion = Some((motion, Instant::now()));
            if inner.timer == 0 && !start_timer(inner) {
                // No timer available: snap to the target rather than never
                // arriving. The session keeps working either way.
                inner.motion = None;
                inner.pos = to;
                move_window(inner);
            }
        }
    }

    impl Drop for Overlay {
        fn drop(&mut self) {
            self.inner.close();
        }
    }

    // ------------------------------------------------------------ movement

    fn start_timer(inner: &mut Inner) -> bool {
        let timer = unsafe { SetTimer(Some(inner.hwnd), TIMER_ID, TICK_MS, None) };
        if timer == 0 {
            return false;
        }
        inner.timer = timer;
        true
    }

    /// Kill the animation timer and drop the pending flight. Idempotent.
    fn stop_motion(inner: &mut Inner) {
        inner.motion = None;
        if inner.timer != 0 {
            let _ = unsafe { KillTimer(Some(inner.hwnd), inner.timer) };
            inner.timer = 0;
        }
    }

    /// One animation step: advance the flight and move the window. The
    /// timer stops itself the moment the companion lands, so an idle
    /// overlay never ticks (and never burns CPU).
    fn tick(raw: *mut Inner) {
        let inner = unsafe { &mut *raw };
        let Some((motion, started)) = inner.motion.take() else {
            stop_motion(inner);
            return;
        };
        let elapsed = started.elapsed().as_millis() as u64;
        inner.pos = motion.position(elapsed);
        if motion.finished(elapsed) {
            stop_motion(inner);
        } else {
            inner.motion = Some((motion, started));
        }
        move_window(inner);
    }

    fn move_window(inner: &Inner) {
        let size = window_size(window_dpi(inner.hwnd));
        let x = inner.pos[0].round() as i32;
        let y = inner.pos[1].round() as i32;
        // HWND_TOPMOST reasserts the topmost band on every move; the window
        // is never activated.
        let _ = unsafe {
            SetWindowPos(
                inner.hwnd,
                Some(HWND_TOPMOST),
                x,
                y,
                size[0],
                size[1],
                SWP_NOACTIVATE,
            )
        };
    }

    /// Pull the window back into its monitor's work area (after a dpi
    /// change moved it).
    fn clamp_window(inner: &mut Inner) {
        let mut rect = RECT::default();
        if unsafe { GetWindowRect(inner.hwnd, &mut rect) }.is_err() {
            return;
        }
        let monitor = unsafe { MonitorFromWindow(inner.hwnd, MONITOR_DEFAULTTONEAREST) };
        let Some(work) = work_area(monitor) else {
            return;
        };
        let [left, top, right, bottom] =
            clamp_rect([rect.left, rect.top, rect.right, rect.bottom], work);
        let _ = unsafe {
            SetWindowPos(
                inner.hwnd,
                Some(HWND_TOPMOST),
                left,
                top,
                right - left,
                bottom - top,
                SWP_NOACTIVATE,
            )
        };
        inner.pos = [f64::from(left), f64::from(top)];
    }

    fn repaint(inner: &Inner) {
        if inner.destroyed {
            return;
        }
        unsafe {
            let _ = InvalidateRect(Some(inner.hwnd), None, false);
        }
    }

    // ------------------------------------------------------------ monitors

    fn work_area(monitor: HMONITOR) -> Option<[i32; 4]> {
        let mut info = MONITORINFO {
            cbSize: std::mem::size_of::<MONITORINFO>() as u32,
            ..Default::default()
        };
        if !unsafe { GetMonitorInfoW(monitor, &mut info) }.as_bool() {
            return None;
        }
        let work = info.rcWork;
        Some([work.left, work.top, work.right, work.bottom])
    }

    /// The work area of the monitor with the point `(x, y)`.
    fn work_area_at(x: i32, y: i32) -> Option<[i32; 4]> {
        let monitor = unsafe { MonitorFromPoint(POINT { x, y }, MONITOR_DEFAULTTONEAREST) };
        work_area(monitor)
    }

    /// The starting spot: top-right corner of the cursor's work area so the
    /// companion stays out of the way of the bottom-right control popover.
    fn initial_pos(size: [i32; 2]) -> (i32, i32) {
        let mut cursor = POINT::default();
        let target = if unsafe { GetCursorPos(&mut cursor) }.is_ok() {
            (cursor.x, cursor.y)
        } else {
            (0, 0)
        };
        match work_area_at(target.0, target.1) {
            Some(work) => {
                let margin = 24;
                let left = (work[2] - size[0] - margin).max(work[0]);
                let top = (work[1] + margin).min(work[3] - size[1]);
                (left, top)
            }
            None => (0, 0),
        }
    }

    fn window_size(dpi: u32) -> [i32; 2] {
        let m = metrics(dpi);
        [m.width, m.height]
    }

    fn window_dpi(hwnd: HWND) -> u32 {
        let dpi = unsafe { GetDpiForWindow(hwnd) };
        if dpi == 0 {
            96
        } else {
            dpi
        }
    }

    // ------------------------------------------------------------ painting

    fn paint(raw: *mut Inner, hwnd: HWND) {
        let mut ps = PAINTSTRUCT::default();
        let hdc = unsafe { BeginPaint(hwnd, &mut ps) };
        if !hdc.is_invalid() {
            let mut rect = RECT::default();
            if unsafe { GetClientRect(hwnd, &mut rect) }.is_ok() {
                scene(raw, hdc, rect.right - rect.left, rect.bottom - rect.top);
            }
            unsafe {
                let _ = EndPaint(hwnd, &ps);
            }
        }
    }

    /// Draw one frame into a double buffer and blit it in, so state changes
    /// never flicker. The buffer (dc + bitmap) is freed by `Drop`.
    fn scene(raw: *mut Inner, hdc: HDC, width: i32, height: i32) {
        let Some(buffer) = Buffer::new(hdc, width, height) else {
            // No buffer to draw into: paint straight into the window and
            // accept possible flicker rather than show nothing.
            draw(raw, hdc, width, height);
            return;
        };
        draw(raw, buffer.dc, width, height);
        unsafe {
            let _ = BitBlt(hdc, 0, 0, width, height, Some(buffer.dc), 0, 0, SRCCOPY);
        }
    }

    fn draw(raw: *mut Inner, dc: HDC, width: i32, height: i32) {
        let inner = unsafe { &*raw };
        let look = state_look(inner.state);
        let m = metrics(window_dpi(inner.hwnd));
        let Some(key) = Owned::brush(COLORREF(KEY_COLOR)) else {
            return;
        };
        let Some(fill) = Owned::brush(COLORREF(colorref(look.fill))) else {
            return;
        };
        let Some(edge) = Owned::pen(m.outline, COLORREF(colorref(OUTLINE))) else {
            return;
        };
        // The colour-keyed ground: transparent everywhere it shows.
        let ground = RECT {
            left: 0,
            top: 0,
            right: width,
            bottom: height,
        };
        unsafe {
            FillRect(dc, &ground, HBRUSH(key.0.0));
        }
        // The rounded companion shape, filled with the state colour and
        // outlined so it reads on light and dark desktops alike.
        let (x0, y0) = (m.shape_x, m.shape_y);
        let (x1, y1) = (x0 + m.shape, y0 + m.shape);
        let radius = m.shape / 4;
        with_pen_brush(dc, &edge, &fill, || unsafe {
            let _ = RoundRect(dc, x0, y0, x1, y1, radius, radius);
        });
        draw_mark(dc, look.mark, [x0, y0, x1, y1], m.outline);
        draw_label(dc, inner, &m);
    }

    /// The inner mark that — with the label — makes every state readable
    /// without colour. Ink with a dark outline, scaled into the shape.
    fn draw_mark(dc: HDC, mark: Mark, rect: [i32; 4], outline: i32) {
        let [x0, y0, x1, y1] = rect;
        let size = x1 - x0;
        let (cx, cy) = ((x0 + x1) / 2, (y0 + y1) / 2);
        let Some(ink) = Owned::brush(COLORREF(colorref(INK))) else {
            return;
        };
        let Some(edge) = Owned::pen(outline, COLORREF(colorref(OUTLINE))) else {
            return;
        };
        match mark {
            Mark::Dot => {
                let r = size * 15 / 100;
                with_pen_brush(dc, &edge, &ink, || unsafe {
                    let _ = Ellipse(dc, cx - r, cy - r, cx + r, cy + r);
                });
            }
            Mark::Waves => {
                let width = size * 10 / 100;
                let gap = size * 8 / 100;
                for (index, height) in [size * 30 / 100, size * 52 / 100, size * 74 / 100]
                    .into_iter()
                    .enumerate()
                {
                    let bx = cx + (index as i32 - 1) * (width + gap);
                    let top = cy - height / 2;
                    with_pen_brush(dc, &edge, &ink, || unsafe {
                        let _ = RoundRect(
                            dc,
                            bx - width / 2,
                            top,
                            bx + width / 2,
                            top + height,
                            width,
                            width,
                        );
                    });
                }
            }
            Mark::Dots => {
                let r = size * 8 / 100;
                for index in 0..3 {
                    let dx = cx + (index - 1) * size * 22 / 100;
                    with_pen_brush(dc, &edge, &ink, || unsafe {
                        let _ = Ellipse(dc, dx - r, cy - r, dx + r, cy + r);
                    });
                }
            }
            Mark::Spinner => {
                let radius = size * 28 / 100;
                let width = (size * 8 / 100).max(2);
                if let Some(dark) = Owned::pen(width + 2 * outline, COLORREF(colorref(OUTLINE))) {
                    spinner(dc, &dark, cx, cy, radius);
                }
                if let Some(bright) = Owned::pen(width, COLORREF(colorref(INK))) {
                    spinner(dc, &bright, cx, cy, radius);
                }
            }
            Mark::Pause => {
                let width = size * 12 / 100;
                let height = size * 44 / 100;
                for index in 0..2 {
                    let bx = cx + (index * 2 - 1) * size * 13 / 100;
                    with_pen_brush(dc, &edge, &ink, || unsafe {
                        let _ = RoundRect(
                            dc,
                            bx - width / 2,
                            cy - height / 2,
                            bx + width / 2,
                            cy + height / 2,
                            width,
                            width,
                        );
                    });
                }
            }
            Mark::Exclaim => {
                let bar = size * 12 / 100;
                let top = cy - size * 28 / 100;
                let height = size * 34 / 100;
                with_pen_brush(dc, &edge, &ink, || unsafe {
                    let _ = RoundRect(
                        dc,
                        cx - bar / 2,
                        top,
                        cx + bar / 2,
                        top + height,
                        bar,
                        bar,
                    );
                });
                let r = size * 7 / 100;
                let dy = cy + size * 18 / 100;
                with_pen_brush(dc, &edge, &ink, || unsafe {
                    let _ = Ellipse(dc, cx - r, dy - r, cx + r, dy + r);
                });
            }
            Mark::Check => {
                let points = [
                    POINT {
                        x: cx - size * 22 / 100,
                        y: cy + size * 2 / 100,
                    },
                    POINT {
                        x: cx - size * 6 / 100,
                        y: cy + size * 18 / 100,
                    },
                    POINT {
                        x: cx + size * 24 / 100,
                        y: cy - size * 18 / 100,
                    },
                ];
                let width = (size * 9 / 100).max(2);
                if let Some(dark) = Owned::pen(width + 2 * outline, COLORREF(colorref(OUTLINE))) {
                    with_object(dc, &dark, || unsafe {
                        let _ = Polyline(dc, &points);
                    });
                }
                if let Some(bright) = Owned::pen(width, COLORREF(colorref(INK))) {
                    with_object(dc, &bright, || unsafe {
                        let _ = Polyline(dc, &points);
                    });
                }
            }
        }
    }

    /// An open 270° ring — the spinner. `AngleArc` extends a line from the
    /// current position to the arc start, so the pen is moved to the start
    /// point first and no stray line is drawn.
    fn spinner(dc: HDC, pen: &Owned, cx: i32, cy: i32, radius: i32) {
        let radius = radius.max(1);
        with_object(dc, pen, || unsafe {
            let _ = MoveToEx(dc, cx + radius, cy, None);
            let _ = AngleArc(dc, cx, cy, radius as u32, 0.0, 270.0);
        });
    }

    /// The status label under the shape, drawn inside a crisp dark rounded
    /// pill so antialiased ClearType text never creates magenta colour-key halos.
    fn draw_label(dc: HDC, inner: &Inner, m: &Metrics) {
        let label = short_label(shown_label(inner.state, &inner.label), MAX_LABEL_CHARS);
        let mut text = wide(&label);
        let format = DT_CENTER | DT_SINGLELINE | DT_VCENTER | DT_NOPREFIX;
        unsafe {
            SetBkMode(dc, TRANSPARENT);
            let previous = SelectObject(dc, HGDIOBJ(inner.fonts.label.0));
            let mut calc = RECT {
                left: 0,
                top: 0,
                right: m.width - 8,
                bottom: m.label_h,
            };
            let _ = DrawTextW(
                dc,
                &mut text,
                &mut calc,
                DT_CALCRECT | DT_SINGLELINE | DT_NOPREFIX,
            );
            let text_w = (calc.right - calc.left).clamp(32, m.width - 14);
            let pill_w = (text_w + 18).min(m.width - 4);
            let pill_left = (m.width - pill_w) / 2;
            let pill_top = m.label_y + 1;
            let pill_bottom = (m.label_y + m.label_h - 1).max(pill_top + 18);
            if let (Some(pill_bg), Some(pill_edge)) = (
                Owned::brush(COLORREF(colorref([22, 25, 34]))),
                Owned::pen(1, COLORREF(colorref([54, 62, 82]))),
            ) {
                let old_b = SelectObject(dc, HGDIOBJ(pill_bg.0.0));
                let old_p = SelectObject(dc, HGDIOBJ(pill_edge.0.0));
                let radius = (pill_bottom - pill_top).min(16);
                let _ = RoundRect(
                    dc,
                    pill_left,
                    pill_top,
                    pill_left + pill_w,
                    pill_bottom,
                    radius,
                    radius,
                );
                SelectObject(dc, old_p);
                SelectObject(dc, old_b);
            }
            SetTextColor(dc, COLORREF(colorref(INK)));
            let mut band = RECT {
                left: pill_left + 4,
                top: pill_top,
                right: pill_left + pill_w - 4,
                bottom: pill_bottom,
            };
            DrawTextW(dc, &mut text, &mut band, format);
            SelectObject(dc, previous);
        }
    }

    pub(crate) fn exclude_from_capture(hwnd: HWND) {
        unsafe {
            let _ = SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE);
        }
    }

    pub(crate) fn top_right_anchor() -> [i32; 2] {
        let m = metrics(96);
        match work_area_at(0, 0) {
            Some(work) => [work[2] - m.width / 2 - 20, work[1] + 20 + m.height / 2],
            None => [1800, 96],
        }
    }

    // ------------------------------------------------------------ plumbing

    fn register_class(instance: HINSTANCE) -> Result<bool, String> {
        let class = wide(CLASS_NAME);
        let cursor = unsafe { LoadCursorW(None, IDC_ARROW) }.unwrap_or_default();
        let class_info = WNDCLASSW {
            lpfnWndProc: Some(wnd_proc),
            hInstance: instance,
            hCursor: cursor,
            // No background brush: the paint fills the colour key itself.
            hbrBackground: HBRUSH::default(),
            lpszClassName: PCWSTR(class.as_ptr()),
            ..Default::default()
        };
        if unsafe { RegisterClassW(&class_info) } == 0 {
            if unsafe { GetLastError() } == ERROR_CLASS_ALREADY_EXISTS {
                // Another overlay in this process owns the class; it will
                // unregister it. This instance must not.
                return Ok(false);
            }
            return Err(hr(
                "register the overlay window class",
                windows::core::Error::from_thread(),
            ));
        }
        Ok(true)
    }

    fn cleanup(raw: *mut Inner) {
        let inner = unsafe { &mut *raw };
        // The window is gone: no timer, no fonts may outlive it.
        stop_motion(inner);
        delete_fonts(&mut inner.fonts);
        inner.destroyed = true;
    }

    unsafe extern "system" fn wnd_proc(
        hwnd: HWND,
        msg: u32,
        wparam: WPARAM,
        lparam: LPARAM,
    ) -> LRESULT {
        if msg == WM_NCCREATE {
            let create = unsafe { &*(lparam.0 as *const CREATESTRUCTW) };
            let raw = create.lpCreateParams as *mut Inner;
            unsafe {
                SetWindowLongPtrW(hwnd, GWLP_USERDATA, raw as isize);
                (*raw).hwnd = hwnd;
            }
            return LRESULT(1);
        }
        let raw = unsafe { GetWindowLongPtrW(hwnd, GWLP_USERDATA) } as *mut Inner;
        if raw.is_null() {
            return unsafe { DefWindowProcW(hwnd, msg, wparam, lparam) };
        }
        match msg {
            WM_PAINT => {
                paint(raw, hwnd);
                LRESULT(0)
            }
            WM_ERASEBKGND => {
                // The paint fills the colour key; no erase, no flicker.
                LRESULT(1)
            }
            WM_TIMER => {
                if wparam.0 == TIMER_ID && unsafe { (*raw).timer } != 0 {
                    tick(raw);
                }
                LRESULT(0)
            }
            WM_DPICHANGED => {
                dpi_changed(raw, wparam, lparam);
                LRESULT(0)
            }
            WM_DESTROY => {
                cleanup(raw);
                LRESULT(0)
            }
            WM_NCDESTROY => {
                unsafe {
                    SetWindowLongPtrW(hwnd, GWLP_USERDATA, 0);
                    (*raw).destroyed = true;
                }
                unsafe { DefWindowProcW(hwnd, msg, wparam, lparam) }
            }
            _ => unsafe { DefWindowProcW(hwnd, msg, wparam, lparam) },
        }
    }

    /// The monitor moved the window to another dpi: take the suggested
    /// position, rebuild the fonts and window at the new scale, and clamp
    /// fully back onto the screen.
    fn dpi_changed(raw: *mut Inner, wparam: WPARAM, lparam: LPARAM) {
        let inner = unsafe { &mut *raw };
        let dpi = (wparam.0 as u32).clamp(48, 768);
        replace_fonts(&mut inner.fonts, dpi);
        let suggested = unsafe { &*(lparam.0 as *const RECT) };
        inner.pos = [f64::from(suggested.left), f64::from(suggested.top)];
        move_window(inner);
        clamp_window(inner);
        repaint(inner);
    }
}

#[cfg(not(windows))]
mod sys {
    use super::State;

    /// No Windows, no overlay to create: the error is safe to ignore, and
    /// every method is the same no-op a failed `new` leaves behind.
    pub(super) struct Overlay;

    impl Overlay {
        pub(super) fn new() -> Result<Self, String> {
            Err("overlay: the companion overlay is only available on Windows".into())
        }

        pub(super) fn set_state(&mut self, _state: State) {}
        pub(super) fn set_label(&mut self, _text: &str) {}
        pub(super) fn fly_to(&mut self, _x: i32, _y: i32) {}
        pub(super) fn follow(&mut self, _x: i32, _y: i32) {}
        pub(super) fn pump(&mut self) {}
        pub(super) fn hide(&mut self) {}
        pub(super) fn show(&mut self) {}
        pub(super) fn center(&self) -> [i32; 2] {
            [0, 0]
        }
        pub(super) fn close(&mut self) {}
    }
}

#[cfg(windows)]
pub(crate) use sys::{exclude_from_capture, top_right_anchor};

#[cfg(not(windows))]
pub(crate) fn top_right_anchor() -> [i32; 2] {
    [960, 120]
}

// ---------------------------------------------------------------- tests
//
// Headless (CI runs on windows-latest with no visible desktop): no test may
// create a window. Everything interesting is a pure function above.

#[cfg(test)]
mod tests {
    use super::*;

    const ALL_STATES: [State; 7] = [
        State::Idle,
        State::Listening,
        State::Thinking,
        State::Working,
        State::Paused,
        State::Error,
        State::Done,
    ];

    #[test]
    fn every_state_is_distinguishable_without_colour() {
        for (i, a) in ALL_STATES.iter().enumerate() {
            for b in &ALL_STATES[i + 1..] {
                let (a, b) = (state_look(*a), state_look(*b));
                assert_ne!(a.label, b.label, "labels must differ");
                assert_ne!(a.mark, b.mark, "inner marks must differ");
                assert_ne!(a.fill, b.fill, "fill colours must differ");
            }
        }
    }

    #[test]
    fn the_states_read_clearly_and_never_use_the_key_colour() {
        let expected = [
            (State::Idle, "Idle"),
            (State::Listening, "Listening"),
            (State::Thinking, "Thinking"),
            (State::Working, "Working"),
            (State::Paused, "Paused"),
            (State::Error, "Error"),
            (State::Done, "Done"),
        ];
        for (state, label) in expected {
            let look = state_look(state);
            assert_eq!(look.label, label);
            assert!(!look.label.is_empty());
            assert_ne!(colorref(look.fill), KEY_COLOR);
        }
        assert_ne!(colorref(INK), KEY_COLOR);
        assert_ne!(colorref(OUTLINE), KEY_COLOR);
    }

    #[test]
    fn the_label_is_the_custom_one_or_the_states() {
        assert_eq!(shown_label(State::Working, ""), "Working");
        assert_eq!(shown_label(State::Done, ""), "Done");
        assert_eq!(
            shown_label(State::Working, "Clicking Save"),
            "Clicking Save"
        );
        assert_eq!(shown_label(State::Idle, "…"), "…");
    }

    #[test]
    fn long_labels_truncate_with_an_ellipsis() {
        assert_eq!(short_label("Idle", 22), "Idle");
        assert_eq!(short_label("01234567890123456789012345", 10), "012345678…");
        // Characters, not bytes: Cyrillic truncates cleanly too.
        assert_eq!(short_label("привет, мир", 6), "приве…");
        assert_eq!(short_label("héllo…", 6), "héllo…");
        assert_eq!(short_label("abc", 1), "…");
        assert_eq!(short_label("abc", 0), "");
    }

    #[test]
    fn the_animation_interpolates_and_lands_exactly() {
        let motion = Motion::new([0.0, 0.0], [100.0, 50.0], 250);
        assert_eq!(motion.position(0), [0.0, 0.0], "t = 0 is the start");
        assert_eq!(motion.position(125), [50.0, 25.0], "mid-flight is halfway");
        assert_eq!(motion.position(250), [100.0, 50.0], "t = 1 lands on target");
        assert_eq!(
            motion.position(9_999),
            [100.0, 50.0],
            "past the end clamps to the target"
        );
        assert!(!motion.finished(249));
        assert!(motion.finished(250));
        // A zero-length flight is instantly done.
        let snap = Motion::new([1.0, 1.0], [2.0, 2.0], 0);
        assert_eq!(snap.position(0), [2.0, 2.0]);
        assert!(snap.finished(0));
    }

    #[test]
    fn easing_is_monotonic_and_soft_at_both_ends() {
        assert_eq!(ease(0.0), 0.0);
        assert_eq!(ease(0.5), 0.5);
        assert_eq!(ease(1.0), 1.0);
        // Out of range t clamps to the endpoints.
        assert_eq!(ease(-3.0), 0.0);
        assert_eq!(ease(4.0), 1.0);
        let mut previous = -1.0;
        for step in 0..=20 {
            let eased = ease(step as f64 / 20.0);
            assert!(eased >= previous, "easing must never go backwards");
            previous = eased;
        }
    }

    #[test]
    fn the_companion_stays_fully_on_screen() {
        let work = [0, 0, 1920, 1040];
        // A target in the middle: centred on the point.
        assert_eq!(
            target_rect(960, 520, [160, 172], work),
            [880, 434, 1040, 606]
        );
        // A target in the corner: the window slides in, size unchanged.
        assert_eq!(target_rect(10, 10, [160, 172], work), [0, 0, 160, 172]);
        // A target past the right edge: pinned to the edge.
        assert_eq!(
            target_rect(1900, 500, [160, 172], work),
            [1760, 414, 1920, 586]
        );
        // Window-rect clamping only moves, and shrinks what cannot fit.
        assert_eq!(
            clamp_rect([1800, 900, 2000, 1100], work),
            [1720, 840, 1920, 1040]
        );
        assert_eq!(clamp_rect([-50, -50, 150, 150], work), [0, 0, 200, 200]);
        assert_eq!(
            clamp_rect([500, 500, 3000, 2000], work),
            [0, 0, 1920, 1040]
        );
        // A monitor with a negative origin.
        let work = [-1920, 0, -1, 1040];
        assert_eq!(
            target_rect(-400, 500, [160, 172], work),
            [-480, 414, -320, 586]
        );
    }

    #[test]
    fn size_and_font_follow_the_dpi() {
        let base = metrics(96);
        assert_eq!([base.width, base.height], [160, 172]);
        assert_eq!([base.shape_x, base.shape_y, base.shape], [20, 10, 120]);
        assert_eq!([base.label_y, base.label_h], [136, 26]);
        assert_eq!(base.font, 13);
        let double = metrics(192);
        assert_eq!([double.width, double.height], [320, 344]);
        assert_eq!(double.shape, 240);
        assert_eq!(double.font, 26);
        let one_half = metrics(144);
        assert_eq!([one_half.width, one_half.height], [240, 258]);
        assert_eq!(one_half.shape, 180);
        assert_eq!(one_half.font, 20);
        // A nonsense dpi is clamped to a sane scale, never zero-sized.
        assert_eq!(metrics(0).width, metrics(48).width);
        assert_eq!(metrics(100_000).width, metrics(768).width);
    }

    #[test]
    fn the_style_bits_make_it_click_through_and_out_of_the_way() {
        let style = overlay_ex_style();
        for (name, bit) in [
            ("WS_EX_TRANSPARENT", WS_EX_TRANSPARENT_BITS),
            ("WS_EX_TOOLWINDOW", WS_EX_TOOLWINDOW_BITS),
            ("WS_EX_TOPMOST", WS_EX_TOPMOST_BITS),
            ("WS_EX_LAYERED", WS_EX_LAYERED_BITS),
            ("WS_EX_NOACTIVATE", WS_EX_NOACTIVATE_BITS),
        ] {
            assert_eq!(style & bit, bit, "{name} must be set");
        }
    }

    /// The raw bits above must be exactly the Windows constants the window
    /// is created with — otherwise the click-through guarantee is a lie.
    #[cfg(windows)]
    #[test]
    fn the_style_bits_match_the_windows_crate() {
        use windows::Win32::UI::WindowsAndMessaging::{
            WS_EX_LAYERED, WS_EX_NOACTIVATE, WS_EX_TOPMOST, WS_EX_TOOLWINDOW, WS_EX_TRANSPARENT,
        };
        assert_eq!(
            overlay_ex_style(),
            (WS_EX_LAYERED
                | WS_EX_TRANSPARENT
                | WS_EX_TOOLWINDOW
                | WS_EX_TOPMOST
                | WS_EX_NOACTIVATE)
                .0
        );
    }

    #[test]
    fn the_colour_key_is_the_documented_magenta() {
        assert_eq!(KEY_COLOR, 0x00FF_00FF);
        assert_eq!(colorref([255, 0, 255]), KEY_COLOR);
        assert_eq!(colorref([0, 0, 0]), 0);
        assert_eq!(colorref([1, 2, 3]), 0x0003_0201);
    }
}

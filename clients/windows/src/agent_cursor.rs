//! Animated Skydive-style floating agent cursor overlay (`FreefallAgentCursor`).
//!
//! Renders a crisp, DPI-aware, 32-bit premultiplied BGRA vector pointer with
//! soft drop shadow, ambient halo, expanding click-ripple rings, press bounce,
//! and an optional dark-glass status pill beside the arrow.
//!
//! Guarantees:
//! - Strictly click-through & non-activating: `WS_EX_LAYERED | WS_EX_TRANSPARENT
//!   | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE`.
//! - Excluded from screen capture (`WDA_EXCLUDEFROMCAPTURE`) so the model never
//!   sees its own cursor in frames.
//! - Lightweight sprite surface (~248x112 at 96 dpi, not full-screen), updated
//!   atomically with `UpdateLayeredWindow` + `ULW_ALPHA` at 60 fps while active.
//! - Zero idle CPU: hides and kills its `WM_TIMER` after the idle TTL expires.

use std::time::Instant;

use freefall_client_core::backend::CursorAction;

use crate::overlay::{KEY_COLOR, colorref, overlay_ex_style};

/// Timer interval while animating (60 fps; stopped automatically when hidden).
pub(crate) const TICK_MS: u32 = 16;
/// Smooth fade-in duration when waking from hidden.
pub(crate) const FADE_IN_MS: f32 = 90.0;
/// Smooth fade-out duration right before auto-hide.
pub(crate) const FADE_OUT_MS: f32 = 450.0;
/// Default visibility lifetime after a Drive/Background action.
pub(crate) const IDLE_TTL_MS: u64 = 3_600;
/// Longer visibility lifetime when pointing in Guide mode.
pub(crate) const GUIDE_TTL_MS: u64 = 6_000;
/// Duration of one expanding click ripple ring.
pub(crate) const RIPPLE_DURATION_MS: f32 = 440.0;
/// Delay between the first and second ripple on a double-click.
pub(crate) const DOUBLE_RIPPLE_DELAY_MS: f32 = 125.0;
/// Duration of the subtle arrow press-down bounce on click.
pub(crate) const PRESS_BOUNCE_MS: f32 = 190.0;
/// Maximum characters shown inside the badge pill (including `…`).
pub(crate) const MAX_BADGE_CHARS: usize = 18;

/// Visual styling for each cursor action state.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) struct CursorStyle {
    pub(crate) accent: [u8; 3],
    pub(crate) default_label: &'static str,
    pub(crate) ripples: u8,
    pub(crate) press_bounce: bool,
}

/// Never let the cursor accent match the layered colour key.
pub(crate) fn safe_accent(rgb: [u8; 3]) -> [u8; 3] {
    if colorref(rgb) == KEY_COLOR {
        [59, 130, 246]
    } else {
        rgb
    }
}

pub(crate) fn style_for(action: CursorAction) -> CursorStyle {
    match action {
        CursorAction::Move => CursorStyle {
            accent: safe_accent([59, 130, 246]),
            default_label: "Freefall",
            ripples: 0,
            press_bounce: false,
        },
        CursorAction::Point => CursorStyle {
            accent: safe_accent([33, 160, 138]),
            default_label: "Смотрю",
            ripples: 1,
            press_bounce: false,
        },
        CursorAction::Click => CursorStyle {
            accent: safe_accent([255, 98, 51]),
            default_label: "Нажимаю",
            ripples: 1,
            press_bounce: true,
        },
        CursorAction::DoubleClick => CursorStyle {
            accent: safe_accent([255, 98, 51]),
            default_label: "2× клик",
            ripples: 2,
            press_bounce: true,
        },
        CursorAction::Drag => CursorStyle {
            accent: safe_accent([245, 158, 11]),
            default_label: "Перетаскиваю",
            ripples: 1,
            press_bounce: false,
        },
        CursorAction::Scroll => CursorStyle {
            accent: safe_accent([33, 160, 138]),
            default_label: "Прокрутка",
            ripples: 1,
            press_bounce: false,
        },
        CursorAction::Type => CursorStyle {
            accent: safe_accent([138, 111, 232]),
            default_label: "Пишу",
            ripples: 0,
            press_bounce: false,
        },
    }
}

/// DPI-scaled sprite dimensions anchored so the arrow tip sits at `(hotspot_x, hotspot_y)`.
#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) struct CursorMetrics {
    pub(crate) width: i32,
    pub(crate) height: i32,
    pub(crate) hotspot_x: i32,
    pub(crate) hotspot_y: i32,
    pub(crate) scale: f32,
}

pub(crate) fn metrics(dpi: u32) -> CursorMetrics {
    let clamped = dpi.clamp(48, 384) as f32;
    let scale = clamped / 96.0;
    let px = |base: f32| (base * scale).round() as i32;
    CursorMetrics {
        width: px(252.0).max(120),
        height: px(112.0).max(60),
        hotspot_x: px(40.0).max(20),
        hotspot_y: px(40.0).max(20),
        scale,
    }
}

/// Sprite top-left so the arrow tip lands accurately on target screen pixel `(x, y)`.
pub(crate) fn sprite_origin(x: f64, y: f64, m: CursorMetrics) -> [i32; 2] {
    [
        x.round() as i32 - m.hotspot_x,
        y.round() as i32 - m.hotspot_y,
    ]
}

/// Shorten badge text to `max_chars` characters, appending `…` when truncated.
pub(crate) fn short_badge(text: &str, max_chars: usize) -> String {
    let trimmed = text.trim();
    if max_chars == 0 || trimmed.is_empty() {
        return String::new();
    }
    if trimmed.chars().count() <= max_chars {
        return trimmed.to_string();
    }
    let mut out: String = trimmed.chars().take(max_chars - 1).collect();
    out.push('…');
    out
}

/// Distance-adaptive glide duration in milliseconds (snappy on short hops, smooth across screen).
pub(crate) fn glide_duration_ms(distance_px: f64) -> u64 {
    if distance_px <= 2.0 {
        return 0;
    }
    (75.0 + distance_px * 0.19).clamp(80.0, 290.0).round() as u64
}

/// Cubic ease-out curve in `0.0..=1.0`.
#[inline]
pub(crate) fn ease_out_cubic(t: f32) -> f32 {
    let c = t.clamp(0.0, 1.0);
    1.0 - (1.0 - c).powi(3)
}

/// Smoothly interpolated pointer coordinate with a subtle natural arc on longer moves.
pub(crate) fn glide_point(from: [f64; 2], to: [f64; 2], progress: f32) -> [f64; 2] {
    if progress <= 0.0 {
        return from;
    }
    if progress >= 1.0 {
        return to;
    }
    let t = progress;
    let e = f64::from(ease_out_cubic(t));
    let dx = to[0] - from[0];
    let dy = to[1] - from[1];
    let dist = (dx * dx + dy * dy).sqrt();
    let mut px = from[0] + dx * e;
    let mut py = from[1] + dy * e;
    if dist > 48.0 {
        let nx = -dy / dist;
        let ny = dx / dist;
        let arc_amp = (dist * 0.042).min(24.0);
        let arc = f64::from((t * std::f32::consts::PI).sin()) * arc_amp;
        px += nx * arc;
        py += ny * arc;
    }
    [px, py]
}

/// Scale factor for the arrow press-down bounce on click/double-click.
pub(crate) fn press_scale(action: CursorAction, elapsed_ms: f32) -> f32 {
    if !style_for(action).press_bounce || elapsed_ms < 0.0 || elapsed_ms >= PRESS_BOUNCE_MS {
        return 1.0;
    }
    let t = (elapsed_ms / PRESS_BOUNCE_MS).clamp(0.0, 1.0);
    1.0 - 0.16 * (t * std::f32::consts::PI).sin()
}

/// Radius (in unscaled 96-dpi pixels) and opacity for ripple `index` at `elapsed_ms`.
pub(crate) fn ripple_state(index: u8, elapsed_ms: f32) -> Option<(f32, f32)> {
    let delay = f32::from(index) * DOUBLE_RIPPLE_DELAY_MS;
    let local = elapsed_ms - delay;
    if local < 0.0 || local >= RIPPLE_DURATION_MS {
        return None;
    }
    let t = (local / RIPPLE_DURATION_MS).clamp(0.0, 1.0);
    let radius = 5.0 + 30.0 * ease_out_cubic(t);
    let alpha = (1.0 - t).powi(2) * 0.88;
    Some((radius, alpha))
}

/// Overall visibility opacity envelope with snappy fade-in and soft fade-out.
pub(crate) fn cursor_alpha(
    shown_at: Instant,
    action_at: Instant,
    ttl_ms: u64,
    now: Instant,
) -> f32 {
    let idle_ms = now.saturating_duration_since(action_at).as_secs_f32() * 1000.0;
    let ttl = ttl_ms.max(1) as f32;
    if idle_ms >= ttl {
        return 0.0;
    }
    let awake_ms = now.saturating_duration_since(shown_at).as_secs_f32() * 1000.0;
    let fade_in = ease_out_cubic((awake_ms / FADE_IN_MS).clamp(0.0, 1.0));
    let rem_ms = ttl - idle_ms;
    let fade_out = (rem_ms / FADE_OUT_MS).clamp(0.0, 1.0).powi(2);
    fade_in.min(fade_out).clamp(0.0, 1.0)
}

/// TTL appropriate for the given action.
pub(crate) fn ttl_for(action: CursorAction) -> u64 {
    match action {
        CursorAction::Point => GUIDE_TTL_MS,
        _ => IDLE_TTL_MS,
    }
}

/// Native floating agent cursor overlay.
pub struct AgentCursor {
    sys: sys::Sprite,
}

impl AgentCursor {
    pub fn new() -> Result<Self, String> {
        Ok(Self {
            sys: sys::Sprite::new()?,
        })
    }

    pub fn move_to(&mut self, x: i32, y: i32, action: CursorAction, label: &str) {
        self.sys.move_to(x, y, action, label);
    }

    pub fn hide(&mut self) {
        self.sys.hide();
    }

    pub fn pump(&mut self) {
        self.sys.pump();
    }

    /// Save a composite verification BMP showing all primary cursor states over
    /// both dark (`#181C24`) and light (`#ECF0F6`) backgrounds.
    pub fn render_showcase_bmp(&mut self, path: &str) -> Result<(), String> {
        self.sys.render_showcase_bmp(path)
    }

    pub fn close(mut self) {
        self.sys.close();
    }
}

#[cfg(windows)]
mod sys {
    use std::ffi::c_void;
    use std::time::Instant;

    use freefall_client_core::backend::CursorAction;
    use windows::Win32::Foundation::{
        COLORREF, ERROR_CLASS_ALREADY_EXISTS, GetLastError, HINSTANCE, HWND, LPARAM, LRESULT,
        POINT, RECT, SIZE, WPARAM,
    };
    use windows::Win32::Graphics::Gdi::{
        AC_SRC_ALPHA, AC_SRC_OVER, ANTIALIASED_QUALITY, BI_RGB, BITMAPINFO, BITMAPINFOHEADER,
        BLENDFUNCTION, BeginPaint, CLIP_DEFAULT_PRECIS, CreateCompatibleDC, CreateDIBSection,
        CreateFontW, DEFAULT_CHARSET, DEFAULT_GUI_FONT, DIB_RGB_COLORS, DT_LEFT, DT_NOPREFIX,
        DT_SINGLELINE, DT_VCENTER, DeleteDC, DeleteObject, DrawTextW, EndPaint, FW_SEMIBOLD,
        GetDC, GetStockObject, GetTextExtentPoint32W, HBRUSH, HDC, HFONT, HGDIOBJ,
        MONITOR_DEFAULTTONEAREST, MonitorFromPoint, OUT_DEFAULT_PRECIS, PAINTSTRUCT, ReleaseDC,
        SelectObject, SetBkMode, SetTextColor, TRANSPARENT,
    };
    use windows::Win32::System::LibraryLoader::GetModuleHandleW;
    use windows::Win32::UI::HiDpi::GetDpiForMonitor;
    use windows::Win32::UI::WindowsAndMessaging::{
        CREATESTRUCTW, CreateWindowExW, DefWindowProcW, DestroyWindow, DispatchMessageW,
        GWLP_USERDATA, GetWindowLongPtrW, HWND_TOPMOST, IDC_ARROW, KillTimer, LoadCursorW, MSG,
        PM_REMOVE, PeekMessageW, RegisterClassW, SW_HIDE, SW_SHOWNOACTIVATE, SWP_NOACTIVATE,
        SetTimer, SetWindowLongPtrW, SetWindowPos, ShowWindow, TranslateMessage, ULW_ALPHA,
        UnregisterClassW, UpdateLayeredWindow, WINDOW_EX_STYLE, WINDOW_STYLE, WM_DESTROY,
        WM_ERASEBKGND, WM_NCDESTROY, WM_NCCREATE, WM_PAINT, WM_TIMER, WNDCLASSW, WS_POPUP,
    };
    use windows::core::PCWSTR;

    use super::{
        CursorMetrics, MAX_BADGE_CHARS, TICK_MS, cursor_alpha, glide_duration_ms, glide_point,
        metrics, overlay_ex_style, press_scale, ripple_state, short_badge, sprite_origin,
        style_for, ttl_for,
    };

    const CLASS_NAME: &str = "FreefallAgentCursor";
    const TITLE: &str = "Freefall cursor";
    const TIMER_ID: usize = 3;

    /// Sleek notched Skydive/macOS-style pointer silhouette anchored at tip `(0, 0)`.
    const ARROW_POLY: [[f32; 2]; 7] = [
        [0.0, 0.0],
        [19.5, 13.0],
        [10.2, 14.7],
        [14.4, 24.4],
        [10.1, 26.2],
        [6.1, 16.5],
        [0.0, 22.0],
    ];

    fn wide(text: &str) -> Vec<u16> {
        text.encode_utf16().chain(std::iter::once(0)).collect()
    }

    fn monitor_dpi(x: i32, y: i32) -> u32 {
        let mon = unsafe { MonitorFromPoint(POINT { x, y }, MONITOR_DEFAULTTONEAREST) };
        let mut dx = 96u32;
        let mut dy = 96u32;
        if unsafe { GetDpiForMonitor(mon, windows::Win32::UI::HiDpi::MDT_EFFECTIVE_DPI, &mut dx, &mut dy) }.is_ok()
            && dx > 0
        {
            dx
        } else {
            96
        }
    }

    struct DibSurface {
        dc: HDC,
        bmp: HGDIOBJ,
        previous: HGDIOBJ,
        bits: *mut u8,
        w: i32,
        h: i32,
    }

    impl DibSurface {
        fn new(screen_dc: HDC, w: i32, h: i32) -> Option<Self> {
            if w <= 0 || h <= 0 {
                return None;
            }
            let dc = unsafe { CreateCompatibleDC(Some(screen_dc)) };
            if dc.is_invalid() {
                return None;
            }
            let bmi = BITMAPINFO {
                bmiHeader: BITMAPINFOHEADER {
                    biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                    biWidth: w,
                    biHeight: -h,
                    biPlanes: 1,
                    biBitCount: 32,
                    biCompression: BI_RGB.0,
                    ..Default::default()
                },
                ..Default::default()
            };
            let mut bits: *mut c_void = std::ptr::null_mut();
            let bmp = unsafe { CreateDIBSection(Some(dc), &bmi, DIB_RGB_COLORS, &mut bits, None, 0) }
                .ok()?;
            if bmp.is_invalid() || bits.is_null() {
                unsafe {
                    let _ = DeleteDC(dc);
                }
                return None;
            }
            let previous = unsafe { SelectObject(dc, HGDIOBJ(bmp.0)) };
            Some(Self {
                dc,
                bmp: HGDIOBJ(bmp.0),
                previous,
                bits: bits as *mut u8,
                w,
                h,
            })
        }

        fn pixels_mut(&mut self) -> &mut [u32] {
            let len = (self.w as usize) * (self.h as usize);
            unsafe { std::slice::from_raw_parts_mut(self.bits as *mut u32, len) }
        }
    }

    impl Drop for DibSurface {
        fn drop(&mut self) {
            unsafe {
                SelectObject(self.dc, self.previous);
                let _ = DeleteObject(self.bmp);
                let _ = DeleteDC(self.dc);
            }
        }
    }

    struct Inner {
        hwnd: HWND,
        instance: HINSTANCE,
        registered: bool,
        font: HFONT,
        font_owned: bool,
        font_dpi: u32,
        dpi: u32,
        from: [f64; 2],
        to: [f64; 2],
        pos: [f64; 2],
        has_pos: bool,
        glide_started: Instant,
        glide_ms: u64,
        action: CursorAction,
        action_at: Instant,
        shown_at: Instant,
        label: String,
        timer: usize,
        visible: bool,
        destroyed: bool,
    }

    impl Inner {
        fn close(&mut self) {
            stop_timer(self);
            if !self.destroyed && !self.hwnd.is_invalid() {
                let _ = unsafe { DestroyWindow(self.hwnd) };
            }
            self.hwnd = HWND::default();
            if self.font_owned {
                unsafe {
                    let _ = DeleteObject(HGDIOBJ(self.font.0));
                }
                self.font_owned = false;
            }
            if self.registered {
                let class = wide(CLASS_NAME);
                let _ = unsafe { UnregisterClassW(PCWSTR(class.as_ptr()), Some(self.instance)) };
                self.registered = false;
            }
        }

        fn ensure_font(&mut self, dpi: u32) {
            if self.font_dpi == dpi && !self.font.is_invalid() {
                return;
            }
            if self.font_owned {
                unsafe {
                    let _ = DeleteObject(HGDIOBJ(self.font.0));
                }
                self.font_owned = false;
            }
            let (font, owned) = create_font(dpi);
            self.font = font;
            self.font_owned = owned;
            self.font_dpi = dpi;
        }
    }

    pub(super) struct Sprite {
        inner: Box<Inner>,
    }

    impl Sprite {
        pub(super) fn new() -> Result<Self, String> {
            crate::wnd::dpi_aware();
            let module = unsafe { GetModuleHandleW(None) }
                .map_err(|e| format!("cursor: module handle: {}", e.message()))?;
            let instance = HINSTANCE(module.0);
            let registered = register_class(instance)?;
            let now = Instant::now();
            let (font, font_owned) = create_font(96);
            let m = metrics(96);
            let mut inner = Box::new(Inner {
                hwnd: HWND::default(),
                instance,
                registered,
                font,
                font_owned,
                font_dpi: 96,
                dpi: 96,
                from: [0.0, 0.0],
                to: [0.0, 0.0],
                pos: [0.0, 0.0],
                has_pos: false,
                glide_started: now,
                glide_ms: 0,
                action: CursorAction::Move,
                action_at: now,
                shown_at: now,
                label: String::new(),
                timer: 0,
                visible: false,
                destroyed: false,
            });
            let raw: *mut Inner = &mut *inner;
            let class = wide(CLASS_NAME);
            let title = wide(TITLE);
            let created = unsafe {
                CreateWindowExW(
                    WINDOW_EX_STYLE(overlay_ex_style()),
                    PCWSTR(class.as_ptr()),
                    PCWSTR(title.as_ptr()),
                    WS_POPUP as WINDOW_STYLE,
                    0,
                    0,
                    m.width,
                    m.height,
                    None,
                    None,
                    Some(instance),
                    Some(raw as *const c_void),
                )
            };
            let hwnd = match created {
                Ok(h) => h,
                Err(e) => {
                    inner.close();
                    return Err(format!("cursor: create window: {}", e.message()));
                }
            };
            inner.hwnd = hwnd;
            crate::overlay::exclude_from_capture(hwnd);
            Ok(Self { inner })
        }

        pub(super) fn move_to(&mut self, x: i32, y: i32, action: CursorAction, label: &str) {
            if self.inner.destroyed {
                return;
            }
            let now = Instant::now();
            let dpi = monitor_dpi(x, y);
            self.inner.dpi = dpi;
            self.inner.ensure_font(dpi);
            let target = [f64::from(x), f64::from(y)];
            if !self.inner.has_pos || !self.inner.visible {
                self.inner.from = target;
                self.inner.to = target;
                self.inner.pos = target;
                self.inner.glide_ms = 0;
                self.inner.has_pos = true;
                self.inner.shown_at = now;
            } else {
                let dist = ((target[0] - self.inner.pos[0]).powi(2)
                    + (target[1] - self.inner.pos[1]).powi(2))
                .sqrt();
                self.inner.from = self.inner.pos;
                self.inner.to = target;
                self.inner.glide_ms = glide_duration_ms(dist);
                self.inner.glide_started = now;
            }
            self.inner.action = action;
            self.inner.action_at = now;
            let trimmed = label.trim();
            let text = if trimmed.is_empty() {
                style_for(action).default_label
            } else {
                trimmed
            };
            self.inner.label = short_badge(text, MAX_BADGE_CHARS);
            if !self.inner.visible {
                unsafe {
                    let _ = ShowWindow(self.inner.hwnd, SW_SHOWNOACTIVATE);
                }
                self.inner.visible = true;
            }
            present(&mut self.inner, now);
            if self.inner.timer == 0 {
                let t = unsafe { SetTimer(Some(self.inner.hwnd), TIMER_ID, TICK_MS, None) };
                self.inner.timer = t;
            }
        }

        pub(super) fn hide(&mut self) {
            if self.inner.destroyed {
                return;
            }
            stop_timer(&mut self.inner);
            if self.inner.visible {
                unsafe {
                    let _ = ShowWindow(self.inner.hwnd, SW_HIDE);
                }
                self.inner.visible = false;
            }
        }

        pub(super) fn pump(&mut self) {
            if self.inner.destroyed {
                return;
            }
            let hwnd = self.inner.hwnd;
            let mut msg = MSG::default();
            for _ in 0..64 {
                if !unsafe { PeekMessageW(&mut msg, Some(hwnd), 0, 0, PM_REMOVE) }.as_bool() {
                    break;
                }
                unsafe {
                    let _ = TranslateMessage(&msg);
                    DispatchMessageW(&msg);
                }
            }
        }

        pub(super) fn render_showcase_bmp(&mut self, path: &str) -> Result<(), String> {
            let screen_dc = unsafe { GetDC(None) };
            if screen_dc.is_invalid() {
                return Err("cursor: GetDC failed".into());
            }
            let result = (|| -> Result<(), String> {
                let m = metrics(96);
                let tile_w = m.width;
                let tile_h = m.height;
                let cols = 2i32;
                let rows = 4i32;
                let out_w = tile_w * cols;
                let out_h = tile_h * rows;
                let states: [(CursorAction, &str, f32); 4] = [
                    (CursorAction::Move, "Freefall", 0.0),
                    (CursorAction::Point, "Смотрю", 180.0),
                    (CursorAction::Click, "Нажимаю", 110.0),
                    (CursorAction::Drag, "Перетаскиваю", 140.0),
                ];
                let mut canvas = vec![0u32; (out_w as usize) * (out_h as usize)];
                let (font, owned) = create_font(96);
                let mut sprite =
                    DibSurface::new(screen_dc, tile_w, tile_h).ok_or("cursor: DibSurface failed")?;
                for (row, (action, label, elapsed_ms)) in states.iter().enumerate() {
                    render_sprite(
                        screen_dc,
                        font,
                        sprite.pixels_mut(),
                        m,
                        *action,
                        label,
                        *elapsed_ms,
                        1.0,
                    );
                    let src = sprite.pixels_mut();
                    for col in 0..cols {
                        let bg = if col == 0 {
                            [24.0_f32, 28.0, 36.0]
                        } else {
                            [236.0_f32, 240.0, 246.0]
                        };
                        let ox = col * tile_w;
                        let oy = (row as i32) * tile_h;
                        for py in 0..tile_h {
                            for px in 0..tile_w {
                                let d = src[(py as usize) * (tile_w as usize) + (px as usize)];
                                let a = ((d >> 24) & 0xFF) as f32 / 255.0;
                                let sr = ((d >> 16) & 0xFF) as f32;
                                let sg = ((d >> 8) & 0xFF) as f32;
                                let sb = (d & 0xFF) as f32;
                                let r = (sr + bg[0] * (1.0 - a)).clamp(0.0, 255.0) as u32;
                                let g = (sg + bg[1] * (1.0 - a)).clamp(0.0, 255.0) as u32;
                                let b = (sb + bg[2] * (1.0 - a)).clamp(0.0, 255.0) as u32;
                                canvas[((oy + py) as usize) * (out_w as usize) + ((ox + px) as usize)] =
                                    (r << 16) | (g << 8) | b;
                            }
                        }
                    }
                }
                if owned {
                    unsafe {
                        let _ = DeleteObject(HGDIOBJ(font.0));
                    }
                }
                write_bmp_24(path, out_w, out_h, &canvas)
            })();
            unsafe {
                let _ = ReleaseDC(None, screen_dc);
            }
            result
        }

        pub(super) fn close(&mut self) {
            self.inner.close();
        }
    }

    impl Drop for Sprite {
        fn drop(&mut self) {
            self.inner.close();
        }
    }

    fn write_bmp_24(path: &str, w: i32, h: i32, argb: &[u32]) -> Result<(), String> {
        let mut bgr = Vec::with_capacity((w as usize) * (h as usize) * 3);
        for py in (0..h).rev() {
            for px in 0..w {
                let c = argb[(py as usize) * (w as usize) + (px as usize)];
                let r = ((c >> 16) & 0xFF) as u8;
                let g = ((c >> 8) & 0xFF) as u8;
                let b = (c & 0xFF) as u8;
                bgr.extend_from_slice(&[b, g, r]);
            }
            while (bgr.len() % 4) != 0 {
                bgr.push(0);
            }
        }
        let data_size = bgr.len() as u32;
        let file_size = 54u32 + data_size;
        let mut out = Vec::with_capacity(file_size as usize);
        out.extend_from_slice(b"BM");
        out.extend_from_slice(&file_size.to_le_bytes());
        out.extend_from_slice(&0u32.to_le_bytes());
        out.extend_from_slice(&54u32.to_le_bytes());
        out.extend_from_slice(&40u32.to_le_bytes());
        out.extend_from_slice(&w.to_le_bytes());
        out.extend_from_slice(&h.to_le_bytes());
        out.extend_from_slice(&1u16.to_le_bytes());
        out.extend_from_slice(&24u16.to_le_bytes());
        out.extend_from_slice(&0u32.to_le_bytes());
        out.extend_from_slice(&data_size.to_le_bytes());
        out.extend_from_slice(&2835u32.to_le_bytes());
        out.extend_from_slice(&2835u32.to_le_bytes());
        out.extend_from_slice(&0u32.to_le_bytes());
        out.extend_from_slice(&0u32.to_le_bytes());
        out.extend_from_slice(&bgr);
        std::fs::write(path, out).map_err(|e| format!("cursor: write preview: {e}"))
    }

    fn create_font(dpi: u32) -> (HFONT, bool) {
        let px = ((12.5 * (dpi.clamp(48, 384) as f32 / 96.0)).round() as i32).max(10);
        let face = wide("Segoe UI");
        let f = unsafe {
            CreateFontW(
                -px,
                0,
                0,
                0,
                FW_SEMIBOLD.0 as i32,
                0,
                0,
                0,
                DEFAULT_CHARSET,
                OUT_DEFAULT_PRECIS,
                CLIP_DEFAULT_PRECIS,
                ANTIALIASED_QUALITY,
                0,
                PCWSTR(face.as_ptr()),
            )
        };
        if !f.is_invalid() {
            (f, true)
        } else {
            let stock = unsafe { GetStockObject(DEFAULT_GUI_FONT) };
            (HFONT(stock.0), false)
        }
    }

    fn stop_timer(inner: &mut Inner) {
        if inner.timer != 0 {
            unsafe {
                let _ = KillTimer(Some(inner.hwnd), inner.timer);
            }
            inner.timer = 0;
        }
    }

    fn register_class(instance: HINSTANCE) -> Result<bool, String> {
        let class = wide(CLASS_NAME);
        let cursor = unsafe { LoadCursorW(None, IDC_ARROW) }.unwrap_or_default();
        let wc = WNDCLASSW {
            lpfnWndProc: Some(wnd_proc),
            hInstance: instance,
            hCursor: cursor,
            hbrBackground: HBRUSH::default(),
            lpszClassName: PCWSTR(class.as_ptr()),
            ..Default::default()
        };
        if unsafe { RegisterClassW(&wc) } == 0 {
            if unsafe { GetLastError() } == ERROR_CLASS_ALREADY_EXISTS {
                return Ok(false);
            }
            return Err(format!(
                "cursor: register class: {}",
                windows::core::Error::from_thread().message()
            ));
        }
        Ok(true)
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
                unsafe {
                    let mut ps = PAINTSTRUCT::default();
                    let _ = BeginPaint(hwnd, &mut ps);
                    let _ = EndPaint(hwnd, &ps);
                }
                LRESULT(0)
            }
            WM_ERASEBKGND => LRESULT(1),
            WM_TIMER => {
                if wparam.0 == TIMER_ID {
                    let inner = unsafe { &mut *raw };
                    let now = Instant::now();
                    let ttl = ttl_for(inner.action);
                    if cursor_alpha(inner.shown_at, inner.action_at, ttl, now) <= 0.004 {
                        stop_timer(inner);
                        if inner.visible {
                            unsafe {
                                let _ = ShowWindow(hwnd, SW_HIDE);
                            }
                            inner.visible = false;
                        }
                    } else {
                        present(inner, now);
                    }
                }
                LRESULT(0)
            }
            WM_DESTROY => {
                let inner = unsafe { &mut *raw };
                stop_timer(inner);
                inner.destroyed = true;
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

    #[inline]
    fn blend_px(pixels: &mut [u32], w: i32, h: i32, x: i32, y: i32, rgb: [u8; 3], cov: f32) {
        if x < 0 || y < 0 || x >= w || y >= h || cov <= 0.002 {
            return;
        }
        let a = cov.clamp(0.0, 1.0);
        let idx = (y as usize) * (w as usize) + (x as usize);
        let dst = pixels[idx];
        let da = ((dst >> 24) & 0xFF) as f32 / 255.0;
        let dr = ((dst >> 16) & 0xFF) as f32 / 255.0;
        let dg = ((dst >> 8) & 0xFF) as f32 / 255.0;
        let db = (dst & 0xFF) as f32 / 255.0;
        let sr = rgb[0] as f32 / 255.0;
        let sg = rgb[1] as f32 / 255.0;
        let sb = rgb[2] as f32 / 255.0;
        let oa = a + da * (1.0 - a);
        let out_r = (sr * a + dr * (1.0 - a)).clamp(0.0, 1.0);
        let out_g = (sg * a + dg * (1.0 - a)).clamp(0.0, 1.0);
        let out_b = (sb * a + db * (1.0 - a)).clamp(0.0, 1.0);
        pixels[idx] = (((oa * 255.0 + 0.5) as u32) << 24)
            | (((out_r * 255.0 + 0.5) as u32) << 16)
            | (((out_g * 255.0 + 0.5) as u32) << 8)
            | ((out_b * 255.0 + 0.5) as u32);
    }

    #[inline]
    fn sd_round_box(px: f32, py: f32, cx: f32, cy: f32, hw: f32, hh: f32, r: f32) -> f32 {
        let qx = (px - cx).abs() - (hw - r);
        let qy = (py - cy).abs() - (hh - r);
        let ox = qx.max(0.0);
        let oy = qy.max(0.0);
        (ox * ox + oy * oy).sqrt() + qx.max(qy).min(0.0) - r
    }

    /// Exact signed distance to a closed polygon (negative inside, positive outside).
    #[inline]
    fn sd_polygon(px: f32, py: f32, poly: &[[f32; 2]]) -> f32 {
        let n = poly.len();
        let mut min_d2 = f32::MAX;
        let mut inside = false;
        let mut j = n - 1;
        for i in 0..n {
            let [vx, vy] = poly[i];
            let [wx, wy] = poly[j];
            let ex = wx - vx;
            let ey = wy - vy;
            let pvx = px - vx;
            let pvy = py - vy;
            let denom = ex * ex + ey * ey;
            let t = if denom > 1e-6 {
                ((pvx * ex + pvy * ey) / denom).clamp(0.0, 1.0)
            } else {
                0.0
            };
            let bx = pvx - ex * t;
            let by = pvy - ey * t;
            let d2 = bx * bx + by * by;
            if d2 < min_d2 {
                min_d2 = d2;
            }
            let intersects = ((vy > py) != (wy > py))
                && (px < (wx - vx) * (py - vy) / (wy - vy + 1e-9) + vx);
            if intersects {
                inside = !inside;
            }
            j = i;
        }
        let d = min_d2.sqrt();
        if inside { -d } else { d }
    }

    #[inline]
    fn tint(rgb: [u8; 3], factor: f32) -> [u8; 3] {
        [
            (rgb[0] as f32 * factor).clamp(0.0, 255.0).round() as u8,
            (rgb[1] as f32 * factor).clamp(0.0, 255.0).round() as u8,
            (rgb[2] as f32 * factor).clamp(0.0, 255.0).round() as u8,
        ]
    }

    #[allow(clippy::too_many_arguments)]
    fn render_sprite(
        screen_dc: HDC,
        font: HFONT,
        pixels: &mut [u32],
        m: CursorMetrics,
        action: CursorAction,
        label: &str,
        elapsed_ms: f32,
        global_alpha: f32,
    ) {
        pixels.fill(0);
        if global_alpha <= 0.004 {
            return;
        }
        let style = style_for(action);
        let accent = style.accent;
        let s = m.scale;
        let hx = m.hotspot_x as f32;
        let hy = m.hotspot_y as f32;

        // 1. Soft ambient halo around hotspot tip + expanding click ripple(s).
        for y in 0..m.height {
            let py = y as f32 + 0.5;
            let dy = py - hy;
            for x in 0..m.width {
                let px = x as f32 + 0.5;
                let dx = px - hx;
                let dist = (dx * dx + dy * dy).sqrt();
                let halo_r = 22.0 * s;
                if dist < halo_r {
                    let g = (1.0 - dist / halo_r).powi(2) * 0.16;
                    blend_px(pixels, m.width, m.height, x, y, accent, g);
                }
                for ri in 0..style.ripples {
                    if let Some((rad_96, ra)) = ripple_state(ri, elapsed_ms) {
                        let r = rad_96 * s;
                        let dr = (dist - r).abs();
                        if dist < r {
                            let fill = (1.0 - dist / r.max(1.0)).powi(2) * ra * 0.14;
                            blend_px(pixels, m.width, m.height, x, y, accent, fill);
                        }
                        let dark_rim = (3.0 * s - dr).clamp(0.0, 1.0) * ra * 0.35;
                        blend_px(pixels, m.width, m.height, x, y, [12, 18, 28], dark_rim);
                        let ring = (1.85 * s - dr).clamp(0.0, 1.0) * ra;
                        blend_px(pixels, m.width, m.height, x, y, accent, ring);
                    }
                }
            }
        }

        // 2. Crisp SDF notched vector arrow with drop shadow, white rim, and accent gradient.
        let bounce = press_scale(action, elapsed_ms);
        let eff_s = s * bounce;
        let poly: [[f32; 2]; 7] = ARROW_POLY.map(|[px, py]| [hx + px * eff_s, hy + py * eff_s]);
        let sh_poly: [[f32; 2]; 7] =
            poly.map(|[px, py]| [px + 1.6 * s, py + 2.8 * s]);
        let pad = 8.0 * s;
        let ax0 = ((hx - pad).floor() as i32).max(0);
        let ay0 = ((hy - pad).floor() as i32).max(0);
        let ax1 = ((hx + 24.0 * s + pad).ceil() as i32).min(m.width - 1);
        let ay1 = ((hy + 28.0 * s + pad).ceil() as i32).min(m.height - 1);
        let white_border = 2.0 * s;
        let corner_round = 0.65 * s;
        for y in ay0..=ay1 {
            let py = y as f32 + 0.5;
            for x in ax0..=ax1 {
                let px = x as f32 + 0.5;
                let ds = sd_polygon(px, py, &sh_poly) - white_border;
                if ds < 5.5 * s {
                    let sh = ((5.5 * s - ds).clamp(0.0, 6.0 * s) / (6.0 * s)).powi(2) * 0.42;
                    blend_px(pixels, m.width, m.height, x, y, [8, 12, 22], sh);
                }
                let d = sd_polygon(px, py, &poly) - corner_round;
                let rim_cov = (0.75 - (d - white_border)).clamp(0.0, 1.0);
                if rim_cov > 0.002 {
                    blend_px(pixels, m.width, m.height, x, y, [248, 250, 252], rim_cov);
                }
                let fill_cov = (0.65 - d).clamp(0.0, 1.0);
                if fill_cov > 0.002 {
                    let gy = ((py - hy) / (26.0 * eff_s)).clamp(0.0, 1.0);
                    let grad = 1.12 - gy * 0.24;
                    let col = tint(accent, grad);
                    blend_px(pixels, m.width, m.height, x, y, col, fill_cov);
                }
            }
        }

        // 3. Compact dark-glass badge pill tucked bottom-right of the arrow.
        if !label.is_empty() {
            let mut wtext = wide(label);
            let len = wtext.len().saturating_sub(1);
            let mut extent = SIZE::default();
            unsafe {
                let old_f = SelectObject(screen_dc, HGDIOBJ(font.0));
                let _ = GetTextExtentPoint32W(screen_dc, &wtext[..len], &mut extent);
                SelectObject(screen_dc, old_f);
            }
            let dot_r = 3.2 * s;
            let dot_gap = 6.0 * s;
            let pad_l = (9.0 * s).round() as i32;
            let pad_r = (10.0 * s).round() as i32;
            let dot_block = (dot_r * 2.0 + dot_gap).round() as i32;
            let pill_w = (pad_l + dot_block + extent.cx + pad_r).min(m.width - m.hotspot_x - 24);
            let pill_h = ((26.0 * s).round() as i32)
                .max(20)
                .max(extent.cy + (8.0 * s).round() as i32);
            let px0 = (hx + 19.0 * s).round() as i32;
            let py0 = (hy + 23.0 * s).round() as i32;
            let px0 = px0.clamp(4, (m.width - pill_w - 6).max(4));
            let py0 = py0.clamp(4, (m.height - pill_h - 8).max(4));
            let cx = px0 as f32 + pill_w as f32 * 0.5;
            let cy = py0 as f32 + pill_h as f32 * 0.5;
            let hw = pill_w as f32 * 0.5;
            let hh = pill_h as f32 * 0.5;
            let rad = hh.min(13.0 * s);
            let bx0 = (px0 - (5.0 * s).ceil() as i32).max(0);
            let by0 = (py0 - (4.0 * s).ceil() as i32).max(0);
            let bx1 = (px0 + pill_w + (5.0 * s).ceil() as i32).min(m.width - 1);
            let by1 = (py0 + pill_h + (8.0 * s).ceil() as i32).min(m.height - 1);
            let rim_col = [
                ((accent[0] as f32) * 0.55 + 61.0 * 0.45).round() as u8,
                ((accent[1] as f32) * 0.55 + 86.0 * 0.45).round() as u8,
                ((accent[2] as f32) * 0.55 + 112.0 * 0.45).round() as u8,
            ];
            let dot_cx = px0 as f32 + pad_l as f32 + dot_r;
            let dot_cy = cy;
            for y in by0..=by1 {
                let py = y as f32 + 0.5;
                for x in bx0..=bx1 {
                    let px = x as f32 + 0.5;
                    let ds = sd_round_box(px, py - 2.0 * s, cx, cy, hw, hh, rad);
                    if ds > 0.0 && ds < 5.0 * s {
                        let sh = (1.0 - ds / (5.0 * s)).powi(2) * 0.36;
                        blend_px(pixels, m.width, m.height, x, y, [8, 12, 20], sh);
                    }
                    let d = sd_round_box(px, py, cx, cy, hw, hh, rad);
                    let body = (0.7 - d).clamp(0.0, 1.0) * 0.93;
                    blend_px(pixels, m.width, m.height, x, y, [16, 23, 34], body);
                    let rim = (1.15 * s - d.abs()).clamp(0.0, 1.0) * 0.85;
                    blend_px(pixels, m.width, m.height, x, y, rim_col, rim);
                    let dd = ((px - dot_cx).powi(2) + (py - dot_cy).powi(2)).sqrt() - dot_r;
                    let dot_cov = (0.7 - dd).clamp(0.0, 1.0);
                    if dot_cov > 0.002 {
                        blend_px(pixels, m.width, m.height, x, y, accent, dot_cov);
                    }
                }
            }
            let text_x = px0 + pad_l + dot_block;
            let text_w = (px0 + pill_w - pad_r - text_x).max(1);
            if let Some(mut txt_buf) = DibSurface::new(screen_dc, text_w, pill_h) {
                txt_buf.pixels_mut().fill(0);
                unsafe {
                    let old_f = SelectObject(txt_buf.dc, HGDIOBJ(font.0));
                    SetBkMode(txt_buf.dc, TRANSPARENT);
                    SetTextColor(txt_buf.dc, COLORREF(0x00FF_FFFF));
                    let mut r = RECT {
                        left: 0,
                        top: 0,
                        right: text_w,
                        bottom: pill_h,
                    };
                    DrawTextW(
                        txt_buf.dc,
                        &mut wtext,
                        &mut r,
                        DT_LEFT | DT_SINGLELINE | DT_VCENTER | DT_NOPREFIX,
                    );
                    SelectObject(txt_buf.dc, old_f);
                }
                let src = txt_buf.pixels_mut();
                for ty in 0..pill_h {
                    for tx in 0..text_w {
                        let c = src[(ty as usize) * (text_w as usize) + (tx as usize)];
                        let cov = ((c & 0xFF).max((c >> 8) & 0xFF).max((c >> 16) & 0xFF)) as f32
                            / 255.0;
                        if cov > 0.02 {
                            blend_px(
                                pixels,
                                m.width,
                                m.height,
                                text_x + tx,
                                py0 + ty,
                                [245, 248, 252],
                                cov,
                            );
                        }
                    }
                }
            }
        }

        // 4. Global premultiplied alpha envelope.
        if global_alpha < 0.999 {
            let scale = global_alpha.clamp(0.0, 1.0);
            for px in pixels.iter_mut() {
                if *px != 0 {
                    let a = (((*px >> 24) & 0xFF) as f32 * scale).round() as u32;
                    let r = (((*px >> 16) & 0xFF) as f32 * scale).round() as u32;
                    let g = (((*px >> 8) & 0xFF) as f32 * scale).round() as u32;
                    let b = ((*px & 0xFF) as f32 * scale).round() as u32;
                    *px = (a << 24) | (r << 16) | (g << 8) | b;
                }
            }
        }
    }

    fn present(inner: &mut Inner, now: Instant) {
        if inner.destroyed || !inner.has_pos {
            return;
        }
        let progress = if inner.glide_ms == 0 {
            1.0
        } else {
            (now.saturating_duration_since(inner.glide_started).as_secs_f32() * 1000.0
                / inner.glide_ms as f32)
                .clamp(0.0, 1.0)
        };
        inner.pos = glide_point(inner.from, inner.to, progress);
        let alpha = cursor_alpha(inner.shown_at, inner.action_at, ttl_for(inner.action), now);
        let elapsed_ms = now.saturating_duration_since(inner.action_at).as_secs_f32() * 1000.0;
        let m = metrics(inner.dpi);
        let [ox, oy] = sprite_origin(inner.pos[0], inner.pos[1], m);
        let screen_dc = unsafe { GetDC(None) };
        if screen_dc.is_invalid() {
            return;
        }
        if let Some(mut surf) = DibSurface::new(screen_dc, m.width, m.height) {
            render_sprite(
                screen_dc,
                inner.font,
                surf.pixels_mut(),
                m,
                inner.action,
                &inner.label,
                elapsed_ms,
                alpha,
            );
            let dst = POINT { x: ox, y: oy };
            let src_pt = POINT { x: 0, y: 0 };
            let sz = SIZE {
                cx: m.width,
                cy: m.height,
            };
            let blend = BLENDFUNCTION {
                BlendOp: AC_SRC_OVER as u8,
                BlendFlags: 0,
                SourceConstantAlpha: 255,
                AlphaFormat: AC_SRC_ALPHA as u8,
            };
            let _ = unsafe {
                SetWindowPos(
                    inner.hwnd,
                    Some(HWND_TOPMOST),
                    ox,
                    oy,
                    m.width,
                    m.height,
                    SWP_NOACTIVATE,
                )
            };
            let _ = unsafe {
                UpdateLayeredWindow(
                    inner.hwnd,
                    Some(screen_dc),
                    Some(&dst),
                    Some(&sz),
                    Some(surf.dc),
                    Some(&src_pt),
                    COLORREF(0),
                    Some(&blend),
                    ULW_ALPHA,
                )
            };
        }
        unsafe {
            let _ = ReleaseDC(None, screen_dc);
        }
    }
}

#[cfg(not(windows))]
mod sys {
    use freefall_client_core::backend::CursorAction;

    pub(super) struct Sprite;
    impl Sprite {
        pub(super) fn new() -> Result<Self, String> {
            Err("cursor: the agent cursor overlay is only available on Windows".into())
        }
        pub(super) fn move_to(&mut self, _x: i32, _y: i32, _action: CursorAction, _label: &str) {}
        pub(super) fn hide(&mut self) {}
        pub(super) fn pump(&mut self) {}
        pub(super) fn render_showcase_bmp(&mut self, _path: &str) -> Result<(), String> {
            Err("cursor: preview only available on Windows".into())
        }
        pub(super) fn close(&mut self) {}
    }
}

#[cfg(test)]
mod tests {
    use std::time::Duration;

    use super::*;
    use crate::overlay::{
        WS_EX_LAYERED_BITS, WS_EX_NOACTIVATE_BITS, WS_EX_TOOLWINDOW_BITS, WS_EX_TOPMOST_BITS,
        WS_EX_TRANSPARENT_BITS,
    };

    #[test]
    fn style_flags_guarantee_click_through_and_no_focus() {
        let ex = overlay_ex_style();
        assert_ne!(ex & WS_EX_LAYERED_BITS, 0);
        assert_ne!(ex & WS_EX_TRANSPARENT_BITS, 0);
        assert_ne!(ex & WS_EX_TOPMOST_BITS, 0);
        assert_ne!(ex & WS_EX_TOOLWINDOW_BITS, 0);
        assert_ne!(ex & WS_EX_NOACTIVATE_BITS, 0);
    }

    #[test]
    fn no_action_uses_color_key() {
        for action in [
            CursorAction::Move,
            CursorAction::Point,
            CursorAction::Click,
            CursorAction::DoubleClick,
            CursorAction::Drag,
            CursorAction::Scroll,
            CursorAction::Type,
        ] {
            assert_ne!(colorref(style_for(action).accent), KEY_COLOR);
        }
        assert_ne!(colorref(safe_accent([255, 0, 255])), KEY_COLOR);
    }

    #[test]
    fn hotspot_origin_lands_exactly_on_target_pixel() {
        let m = metrics(96);
        let [ox, oy] = sprite_origin(640.0, 360.0, m);
        assert_eq!(ox + m.hotspot_x, 640);
        assert_eq!(oy + m.hotspot_y, 360);
    }

    #[test]
    fn glide_starts_ends_exact_and_arcs_gently() {
        let a = [100.0, 100.0];
        let b = [900.0, 100.0];
        assert_eq!(glide_point(a, b, 0.0), a);
        assert_eq!(glide_point(a, b, 1.0), b);
        let mid = glide_point(a, b, 0.5);
        assert!(mid[0] > 500.0 && mid[0] < 900.0);
        assert!((mid[1] - 100.0).abs() > 1.0);
        assert!((mid[1] - 100.0).abs() <= 24.1);
    }

    #[test]
    fn glide_duration_scales_and_caps() {
        assert_eq!(glide_duration_ms(0.0), 0);
        assert!(glide_duration_ms(20.0) >= 80);
        assert_eq!(glide_duration_ms(5000.0), 290);
    }

    #[test]
    fn double_click_emits_two_staggered_ripples() {
        assert!(ripple_state(0, 50.0).is_some());
        assert!(ripple_state(1, 50.0).is_none());
        let (r0, a0) = ripple_state(0, 200.0).unwrap();
        let (r1, a1) = ripple_state(1, 200.0).unwrap();
        assert!(r0 > r1);
        assert!(a1 > a0);
        assert!(ripple_state(0, RIPPLE_DURATION_MS + 10.0).is_none());
    }

    #[test]
    fn press_bounce_only_affects_clicks() {
        assert_eq!(press_scale(CursorAction::Move, 80.0), 1.0);
        let s = press_scale(CursorAction::Click, PRESS_BOUNCE_MS * 0.5);
        assert!(s < 0.9 && s > 0.8);
        assert_eq!(press_scale(CursorAction::Click, PRESS_BOUNCE_MS), 1.0);
    }

    #[test]
    fn alpha_envelope_fades_in_and_out_cleanly() {
        let t0 = Instant::now();
        assert_eq!(cursor_alpha(t0, t0, IDLE_TTL_MS, t0), 0.0);
        assert_eq!(
            cursor_alpha(t0, t0, IDLE_TTL_MS, t0 + Duration::from_millis(500)),
            1.0
        );
        let fading = cursor_alpha(
            t0,
            t0,
            IDLE_TTL_MS,
            t0 + Duration::from_millis(IDLE_TTL_MS - 225),
        );
        assert!(fading > 0.1 && fading < 0.4);
        assert_eq!(
            cursor_alpha(t0, t0, IDLE_TTL_MS, t0 + Duration::from_millis(IDLE_TTL_MS)),
            0.0
        );
    }

    #[test]
    fn badge_truncates_utf8_cleanly() {
        assert_eq!(short_badge("Смотрю", 18), "Смотрю");
        let long = short_badge("Очень длинное название кнопки", 12);
        assert_eq!(long.chars().count(), 12);
        assert!(long.ends_with('…'));
    }
}

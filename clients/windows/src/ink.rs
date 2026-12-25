//! Transparent click-through on-screen ink layer for Guide mode and `ink.draw`.
//!
//! Draws anti-aliased circles, arrows, highlighted rectangles, and label pills
//! directly over the Windows desktop using a 32-bit premultiplied BGRA surface
//! (`UpdateLayeredWindow` + `ULW_ALPHA`), without ever stealing focus or
//! intercepting mouse clicks (`WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW |
//! WS_EX_TOPMOST | WS_EX_LAYERED | WS_EX_NOACTIVATE`, excluded from capture via
//! `WDA_EXCLUDEFROMCAPTURE`).

use std::time::Instant;

use freefall_client_core::backend::InkCommand;

use crate::overlay::{KEY_COLOR, OUTLINE, colorref, overlay_ex_style};

/// Default ink lifetime when the caller specifies 0.
pub(crate) const DEFAULT_TTL_MS: u64 = 5_000;
/// Timer interval while strokes are visible (30 fps animation + TTL pruning; stopped when empty).
pub(crate) const PRUNE_TICK_MS: u32 = 33;
/// Smooth fade-in duration for newly drawn strokes.
pub(crate) const FADE_IN_MS: u64 = 140;
/// Smooth fade-out duration right before a stroke expires.
pub(crate) const FADE_OUT_MS: u64 = 350;
/// Pulse cycle period for `InkShape::Circle` target beacons.
pub(crate) const PULSE_PERIOD_MS: u64 = 1_100;

#[derive(Debug, Clone)]
pub(crate) struct Stroke {
    pub(crate) cmd: InkCommand,
    pub(crate) created_at: Instant,
    pub(crate) expires_at: Instant,
}

/// Smooth alpha envelope (0.0..=1.0) with cubic ease-out fade-in and ease-in fade-out.
pub(crate) fn stroke_alpha(created_at: Instant, expires_at: Instant, now: Instant) -> f32 {
    if now >= expires_at {
        return 0.0;
    }
    let age_ms = now.saturating_duration_since(created_at).as_secs_f32() * 1000.0;
    let rem_ms = expires_at.saturating_duration_since(now).as_secs_f32() * 1000.0;
    let fade_in = if FADE_IN_MS > 0 {
        let t = (age_ms / FADE_IN_MS as f32).clamp(0.0, 1.0);
        1.0 - (1.0 - t).powi(3)
    } else {
        1.0
    };
    let fade_out = if FADE_OUT_MS > 0 {
        let t = (rem_ms / FADE_OUT_MS as f32).clamp(0.0, 1.0);
        t * t
    } else {
        1.0
    };
    fade_in.min(fade_out).clamp(0.0, 1.0)
}

/// Repeating normalized pulse progress (0.0..1.0) for active target rings.
pub(crate) fn pulse_phase(created_at: Instant, now: Instant) -> f32 {
    let age_ms = now.saturating_duration_since(created_at).as_millis() as u64;
    (age_ms % PULSE_PERIOD_MS) as f32 / PULSE_PERIOD_MS as f32
}

/// Never let an ink stroke be painted in the exact transparent colour key.
pub(crate) fn safe_color(rgb: [u8; 3]) -> [u8; 3] {
    if colorref(rgb) == KEY_COLOR {
        [33, 160, 138]
    } else {
        rgb
    }
}

/// Remove strokes whose TTL has elapsed.
pub(crate) fn prune_expired(strokes: &mut Vec<Stroke>, now: Instant) -> bool {
    let before = strokes.len();
    strokes.retain(|s| s.expires_at > now);
    strokes.len() != before
}

/// Compute the triangle vertices of an arrowhead at `(x2, y2)` pointing from `(x1, y1)`.
pub(crate) fn arrow_head_points(x1: i32, y1: i32, x2: i32, y2: i32, head: f64) -> [[i32; 2]; 3] {
    let dx = f64::from(x2 - x1);
    let dy = f64::from(y2 - y1);
    let angle = dy.atan2(dx);
    let spread = std::f64::consts::FRAC_PI_6;
    let p1 = [
        (f64::from(x2) - (angle - spread).cos() * head).round() as i32,
        (f64::from(y2) - (angle - spread).sin() * head).round() as i32,
    ];
    let p2 = [
        (f64::from(x2) - (angle + spread).cos() * head).round() as i32,
        (f64::from(y2) - (angle + spread).sin() * head).round() as i32,
    ];
    [[x2, y2], p1, p2]
}

/// Place a label pill near `(x, y)` inside `bounds = [left, top, right, bottom]`.
pub(crate) fn label_pill_rect(
    x: i32,
    y: i32,
    text_w: i32,
    text_h: i32,
    bounds: [i32; 4],
) -> [i32; 4] {
    let pad_x = 12;
    let pad_y = 6;
    let w = (text_w + pad_x * 2).max(32);
    let h = (text_h + pad_y * 2).max(24);
    let gap = 14;
    let [bl, bt, br, bb] = bounds;
    let px = (x - w / 2).clamp(bl + 8, (br - w - 8).max(bl + 8));
    let below_top = y + gap;
    let py = if below_top + h <= bb - 8 {
        below_top
    } else {
        (y - gap - h).max(bt + 8)
    };
    [px, py, px + w, py + h]
}

pub struct InkOverlay {
    sys: sys::Canvas,
}

impl InkOverlay {
    pub fn new() -> Result<Self, String> {
        Ok(Self {
            sys: sys::Canvas::new()?,
        })
    }

    pub fn draw(&mut self, cmd: InkCommand) {
        self.sys.draw(cmd);
    }

    pub fn clear(&mut self) {
        self.sys.clear();
    }

    pub fn pump(&mut self) {
        self.sys.pump();
    }

    pub fn render_preview_bmp(&mut self, path: &str, crop: [i32; 4]) -> Result<(), String> {
        self.sys.render_preview_bmp(path, crop)
    }

    pub fn close(mut self) {
        self.sys.close();
    }
}

#[cfg(windows)]
mod sys {
    use std::ffi::c_void;
    use std::time::{Duration, Instant};

    use freefall_client_core::backend::{InkCommand, InkShape};
    use windows::Win32::Foundation::{
        COLORREF, ERROR_CLASS_ALREADY_EXISTS, GetLastError, HINSTANCE, HWND, LPARAM, LRESULT,
        POINT, RECT, SIZE, WPARAM,
    };
    use windows::Win32::Graphics::Gdi::{
        AC_SRC_ALPHA, AC_SRC_OVER, ANTIALIASED_QUALITY, BI_RGB, BITMAPINFO,
        BITMAPINFOHEADER, BLENDFUNCTION, BeginPaint, CLIP_DEFAULT_PRECIS, CreateCompatibleDC,
        CreateDIBSection, CreateFontW, DEFAULT_CHARSET, DIB_RGB_COLORS, DEFAULT_GUI_FONT,
        DeleteDC, DeleteObject, DrawTextW, DT_CENTER, DT_NOPREFIX, DT_SINGLELINE, DT_VCENTER,
        EndPaint, FW_BOLD, GetDC, GetStockObject, GetTextExtentPoint32W, HBRUSH, HDC, HFONT,
        HGDIOBJ, OUT_DEFAULT_PRECIS, PAINTSTRUCT, ReleaseDC, SelectObject, SetBkMode,
        SetTextColor, TRANSPARENT,
    };
    use windows::Win32::System::LibraryLoader::GetModuleHandleW;
    use windows::Win32::UI::WindowsAndMessaging::{
        CREATESTRUCTW, CreateWindowExW, DefWindowProcW, DestroyWindow, DispatchMessageW,
        GWLP_USERDATA, GetSystemMetrics, GetWindowLongPtrW, HWND_TOPMOST, IDC_ARROW, KillTimer,
        LoadCursorW, MSG, PM_REMOVE, PeekMessageW, RegisterClassW, SM_CXVIRTUALSCREEN,
        SM_CYVIRTUALSCREEN, SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, SWP_NOACTIVATE, SW_HIDE,
        SW_SHOWNOACTIVATE, SetTimer, SetWindowLongPtrW, SetWindowPos, ShowWindow, TranslateMessage,
        ULW_ALPHA, UnregisterClassW, UpdateLayeredWindow, WINDOW_EX_STYLE, WINDOW_STYLE,
        WM_DESTROY, WM_ERASEBKGND, WM_NCDESTROY, WM_NCCREATE, WM_PAINT, WM_TIMER, WNDCLASSW,
        WS_POPUP,
    };
    use windows::core::PCWSTR;

    use super::{
        DEFAULT_TTL_MS, OUTLINE, PRUNE_TICK_MS, Stroke, arrow_head_points, label_pill_rect,
        overlay_ex_style, prune_expired, pulse_phase, safe_color, stroke_alpha,
    };

    const CLASS_NAME: &str = "FreefallInkOverlay";
    const TITLE: &str = "Freefall ink";
    const TIMER_ID: usize = 2;

    fn wide(text: &str) -> Vec<u16> {
        text.encode_utf16().chain(std::iter::once(0)).collect()
    }

    fn virtual_bounds() -> [i32; 4] {
        unsafe {
            let x = GetSystemMetrics(SM_XVIRTUALSCREEN);
            let y = GetSystemMetrics(SM_YVIRTUALSCREEN);
            let w = GetSystemMetrics(SM_CXVIRTUALSCREEN).max(1);
            let h = GetSystemMetrics(SM_CYVIRTUALSCREEN).max(1);
            [x, y, w, h]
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
                    biHeight: -h, // top-down DIB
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
        strokes: Vec<Stroke>,
        origin: [i32; 2],
        size: [i32; 2],
        font: HFONT,
        font_owned: bool,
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
    }

    pub(super) struct Canvas {
        inner: Box<Inner>,
    }

    impl Canvas {
        pub(super) fn new() -> Result<Self, String> {
            crate::wnd::dpi_aware();
            let module = unsafe { GetModuleHandleW(None) }
                .map_err(|e| format!("ink: module handle: {}", e.message()))?;
            let instance = HINSTANCE(module.0);
            let registered = register_class(instance)?;
            let bounds = virtual_bounds();
            let (font, font_owned) = create_font();
            let mut inner = Box::new(Inner {
                hwnd: HWND::default(),
                instance,
                registered,
                strokes: Vec::new(),
                origin: [bounds[0], bounds[1]],
                size: [bounds[2], bounds[3]],
                font,
                font_owned,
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
                    bounds[0],
                    bounds[1],
                    bounds[2],
                    bounds[3],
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
                    return Err(format!("ink: create window: {}", e.message()));
                }
            };
            inner.hwnd = hwnd;
            crate::overlay::exclude_from_capture(hwnd);
            Ok(Self { inner })
        }

        pub(super) fn draw(&mut self, mut cmd: InkCommand) {
            if self.inner.destroyed {
                return;
            }
            cmd.color = safe_color(cmd.color);
            let ttl = if cmd.ttl_ms == 0 {
                DEFAULT_TTL_MS
            } else {
                cmd.ttl_ms
            };
            let now = Instant::now();
            prune_expired(&mut self.inner.strokes, now);
            self.inner.strokes.push(Stroke {
                cmd,
                created_at: now,
                expires_at: now + Duration::from_millis(ttl),
            });
            let bounds = virtual_bounds();
            self.inner.origin = [bounds[0], bounds[1]];
            self.inner.size = [bounds[2], bounds[3]];
            unsafe {
                let _ = SetWindowPos(
                    self.inner.hwnd,
                    Some(HWND_TOPMOST),
                    bounds[0],
                    bounds[1],
                    bounds[2],
                    bounds[3],
                    SWP_NOACTIVATE,
                );
                if !self.inner.visible {
                    let _ = ShowWindow(self.inner.hwnd, SW_SHOWNOACTIVATE);
                    self.inner.visible = true;
                }
            }
            present(&mut self.inner);
            if self.inner.timer == 0 {
                let t = unsafe { SetTimer(Some(self.inner.hwnd), TIMER_ID, PRUNE_TICK_MS, None) };
                self.inner.timer = t;
            }
        }

        pub(super) fn clear(&mut self) {
            if self.inner.destroyed {
                return;
            }
            self.inner.strokes.clear();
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

        pub(super) fn render_preview_bmp(
            &mut self,
            path: &str,
            crop: [i32; 4],
        ) -> Result<(), String> {
            let [ox, oy] = self.inner.origin;
            let [w, h] = self.inner.size;
            let screen_dc = unsafe { GetDC(None) };
            if screen_dc.is_invalid() {
                return Err("ink: GetDC failed".into());
            }
            let rendered = (|| -> Result<(), String> {
                let mut surf =
                    DibSurface::new(screen_dc, w, h).ok_or("ink: DibSurface creation failed")?;
                render_strokes(
                    screen_dc,
                    self.inner.font,
                    surf.pixels_mut(),
                    ox,
                    oy,
                    w,
                    h,
                    &self.inner.strokes,
                    Instant::now(),
                );
                let src = surf.pixels_mut();
                let [cx, cy, cw, ch] = crop;
                let cw = cw.max(1);
                let ch = ch.max(1);
                let mut bgr = Vec::with_capacity((cw as usize) * (ch as usize) * 3);
                for py in (0..ch).rev() {
                    let sy = cy + py;
                    for px in 0..cw {
                        let sx = cx + px;
                        let bg = if px < cw / 2 {
                            [24.0_f32, 28.0, 36.0]
                        } else {
                            [236.0_f32, 240.0, 246.0]
                        };
                        let (r, g, b) = if sx >= 0 && sy >= 0 && sx < w && sy < h {
                            let d = src[(sy as usize) * (w as usize) + (sx as usize)];
                            let a = ((d >> 24) & 0xFF) as f32 / 255.0;
                            let sr = ((d >> 16) & 0xFF) as f32;
                            let sg = ((d >> 8) & 0xFF) as f32;
                            let sb = (d & 0xFF) as f32;
                            (
                                (sr + bg[0] * (1.0 - a)).clamp(0.0, 255.0) as u8,
                                (sg + bg[1] * (1.0 - a)).clamp(0.0, 255.0) as u8,
                                (sb + bg[2] * (1.0 - a)).clamp(0.0, 255.0) as u8,
                            )
                        } else {
                            (bg[0] as u8, bg[1] as u8, bg[2] as u8)
                        };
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
                out.extend_from_slice(&cw.to_le_bytes());
                out.extend_from_slice(&ch.to_le_bytes());
                out.extend_from_slice(&1u16.to_le_bytes());
                out.extend_from_slice(&24u16.to_le_bytes());
                out.extend_from_slice(&0u32.to_le_bytes());
                out.extend_from_slice(&data_size.to_le_bytes());
                out.extend_from_slice(&2835u32.to_le_bytes());
                out.extend_from_slice(&2835u32.to_le_bytes());
                out.extend_from_slice(&0u32.to_le_bytes());
                out.extend_from_slice(&0u32.to_le_bytes());
                out.extend_from_slice(&bgr);
                std::fs::write(path, out).map_err(|e| format!("ink: write preview: {e}"))
            })();
            unsafe {
                let _ = ReleaseDC(None, screen_dc);
            }
            rendered
        }

        pub(super) fn close(&mut self) {
            self.inner.close();
        }
    }

    impl Drop for Canvas {
        fn drop(&mut self) {
            self.inner.close();
        }
    }

    fn create_font() -> (HFONT, bool) {
        let face = wide("Segoe UI");
        let f = unsafe {
            CreateFontW(
                -15,
                0,
                0,
                0,
                FW_BOLD.0 as i32,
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
                "ink: register class: {}",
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
                    prune_expired(&mut inner.strokes, now);
                    if inner.strokes.is_empty() {
                        stop_timer(inner);
                        if inner.visible {
                            unsafe {
                                let _ = ShowWindow(hwnd, SW_HIDE);
                            }
                            inner.visible = false;
                        }
                    } else {
                        present(inner);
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

    #[inline]
    fn seg_dist(px: f32, py: f32, ax: f32, ay: f32, bx: f32, by: f32) -> f32 {
        let pax = px - ax;
        let pay = py - ay;
        let bax = bx - ax;
        let bay = by - ay;
        let denom = bax * bax + bay * bay;
        let h = if denom > 1e-6 {
            ((pax * bax + pay * bay) / denom).clamp(0.0, 1.0)
        } else {
            0.0
        };
        let dx = pax - bax * h;
        let dy = pay - bay * h;
        (dx * dx + dy * dy).sqrt()
    }

    #[allow(clippy::too_many_arguments)]
    fn draw_circle_aa(
        pixels: &mut [u32],
        w: i32,
        h: i32,
        cx: f32,
        cy: f32,
        r: f32,
        rgb: [u8; 3],
        pulse: f32,
    ) {
        let pulse_r = r + 2.0 + pulse * 16.0;
        let pulse_a = (1.0 - pulse).powi(2) * 0.42;
        let pad = (pulse_r - r).max(9.0) + 4.0;
        let x0 = ((cx - r - pad).floor() as i32).max(0);
        let y0 = ((cy - r - pad).floor() as i32).max(0);
        let x1 = ((cx + r + pad).ceil() as i32).min(w - 1);
        let y1 = ((cy + r + pad).ceil() as i32).min(h - 1);
        for y in y0..=y1 {
            let py = y as f32 + 0.5;
            for x in x0..=x1 {
                let px = x as f32 + 0.5;
                let dist = ((px - cx) * (px - cx) + (py - cy) * (py - cy)).sqrt();
                if pulse_a > 0.01 {
                    let dp = (dist - pulse_r).abs();
                    let halo = (1.8 - dp).clamp(0.0, 1.0) * pulse_a;
                    if halo > 0.0 {
                        blend_px(pixels, w, h, x, y, rgb, halo);
                    }
                }
                let d = dist - r;
                if d < 0.5 {
                    let fill_cov = (0.5 - d).clamp(0.0, 1.0) * 0.11;
                    blend_px(pixels, w, h, x, y, rgb, fill_cov);
                }
                let shadow = (4.0 - d.abs()).clamp(0.0, 1.0) * 0.34;
                if shadow > 0.0 {
                    blend_px(pixels, w, h, x, y, OUTLINE, shadow);
                }
                let ring = (2.3 - d.abs()).clamp(0.0, 1.0);
                if ring > 0.0 {
                    blend_px(pixels, w, h, x, y, rgb, ring);
                }
            }
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn draw_rect_aa(
        pixels: &mut [u32],
        w: i32,
        h: i32,
        rx: f32,
        ry: f32,
        rw: f32,
        rh: f32,
        dashed: bool,
        rgb: [u8; 3],
    ) {
        let rad = 12.0_f32.min(rw * 0.35).min(rh * 0.35).max(2.0);
        let cx = rx + rw * 0.5;
        let cy = ry + rh * 0.5;
        let hw = (rw * 0.5).max(1.0);
        let hh = (rh * 0.5).max(1.0);
        let pad = 8.0;
        let x0 = ((rx - pad).floor() as i32).max(0);
        let y0 = ((ry - pad).floor() as i32).max(0);
        let x1 = ((rx + rw + pad).ceil() as i32).min(w - 1);
        let y1 = ((ry + rh + pad).ceil() as i32).min(h - 1);
        for y in y0..=y1 {
            let py = y as f32 + 0.5;
            for x in x0..=x1 {
                let px = x as f32 + 0.5;
                let d = sd_round_box(px, py, cx, cy, hw, hh, rad);
                if d < 0.5 {
                    let fill_cov = (0.5 - d).clamp(0.0, 1.0) * 0.09;
                    blend_px(pixels, w, h, x, y, rgb, fill_cov);
                }
                let dash_ok = if dashed {
                    ((px - rx) + (py - ry)).rem_euclid(18.0) < 11.0
                } else {
                    true
                };
                if dash_ok {
                    let shadow = (3.5 - d.abs()).clamp(0.0, 1.0) * 0.32;
                    blend_px(pixels, w, h, x, y, OUTLINE, shadow);
                    let stroke = (2.1 - d.abs()).clamp(0.0, 1.0);
                    blend_px(pixels, w, h, x, y, rgb, stroke);
                }
            }
        }
    }

    #[inline]
    fn tri_dist(px: f32, py: f32, p0: [f32; 2], p1: [f32; 2], p2: [f32; 2]) -> f32 {
        let e = |a: [f32; 2], b: [f32; 2]| -> f32 {
            (px - a[0]) * (b[1] - a[1]) - (py - a[1]) * (b[0] - a[0])
        };
        let d0 = e(p0, p1);
        let d1 = e(p1, p2);
        let d2 = e(p2, p0);
        let inside = (d0 >= 0.0 && d1 >= 0.0 && d2 >= 0.0) || (d0 <= 0.0 && d1 <= 0.0 && d2 <= 0.0);
        let edge = seg_dist(px, py, p0[0], p0[1], p1[0], p1[1])
            .min(seg_dist(px, py, p1[0], p1[1], p2[0], p2[1]))
            .min(seg_dist(px, py, p2[0], p2[1], p0[0], p0[1]));
        if inside { -edge } else { edge }
    }

    #[allow(clippy::too_many_arguments)]
    fn draw_arrow_aa(
        pixels: &mut [u32],
        w: i32,
        h: i32,
        ax: f32,
        ay: f32,
        bx: f32,
        by: f32,
        rgb: [u8; 3],
    ) {
        let pts = arrow_head_points(ax as i32, ay as i32, bx as i32, by as i32, 18.0);
        let p0 = [pts[0][0] as f32, pts[0][1] as f32];
        let p1 = [pts[1][0] as f32, pts[1][1] as f32];
        let p2 = [pts[2][0] as f32, pts[2][1] as f32];
        // Pull shaft endpoint back into the arrowhead base so the tip stays razor-sharp.
        let vx = bx - ax;
        let vy = by - ay;
        let vlen = (vx * vx + vy * vy).sqrt();
        let pullback = 11.0_f32.min(vlen * 0.45);
        let (sx, sy) = if vlen > 1e-3 {
            (bx - vx / vlen * pullback, by - vy / vlen * pullback)
        } else {
            (bx, by)
        };
        let pad = 26.0;
        let x0 = ((ax.min(bx) - pad).floor() as i32).max(0);
        let y0 = ((ay.min(by) - pad).floor() as i32).max(0);
        let x1 = ((ax.max(bx) + pad).ceil() as i32).min(w - 1);
        let y1 = ((ay.max(by) + pad).ceil() as i32).min(h - 1);
        for y in y0..=y1 {
            let py = y as f32 + 0.5;
            for x in x0..=x1 {
                let px = x as f32 + 0.5;
                let ds = seg_dist(px, py, ax, ay, sx, sy) - 2.1;
                let dt = tri_dist(px, py, p0, p1, p2);
                let d = ds.min(dt);
                let shadow = (2.8 - d).clamp(0.0, 1.0) * 0.34;
                blend_px(pixels, w, h, x, y, OUTLINE, shadow);
                let fill = (0.75 - d).clamp(0.0, 1.0);
                blend_px(pixels, w, h, x, y, rgb, fill);
            }
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn draw_label_aa(
        screen_dc: HDC,
        font: HFONT,
        pixels: &mut [u32],
        w: i32,
        h: i32,
        lx: i32,
        ly: i32,
        text: &str,
        rgb: [u8; 3],
    ) {
        if text.is_empty() {
            return;
        }
        let mut wtext = wide(text);
        let len = wtext.len().saturating_sub(1);
        let mut extent = SIZE::default();
        unsafe {
            let old_f = SelectObject(screen_dc, HGDIOBJ(font.0));
            let _ = GetTextExtentPoint32W(screen_dc, &wtext[..len], &mut extent);
            SelectObject(screen_dc, old_f);
        }
        let rect = label_pill_rect(lx, ly, extent.cx, extent.cy, [0, 0, w, h]);
        let pw = (rect[2] - rect[0]).max(1);
        let ph = (rect[3] - rect[1]).max(1);
        let rad = (ph as f32 * 0.5).min(14.0);
        let cx = rect[0] as f32 + pw as f32 * 0.5;
        let cy = rect[1] as f32 + ph as f32 * 0.5;
        let hw = pw as f32 * 0.5;
        let hh = ph as f32 * 0.5;
        let x0 = (rect[0] - 6).max(0);
        let y0 = (rect[1] - 4).max(0);
        let x1 = (rect[2] + 6).min(w - 1);
        let y1 = (rect[3] + 8).min(h - 1);
        for y in y0..=y1 {
            let py = y as f32 + 0.5;
            for x in x0..=x1 {
                let px = x as f32 + 0.5;
                let ds = sd_round_box(px, py - 2.0, cx, cy, hw, hh, rad);
                let sh = (4.0 - ds.max(0.0)).clamp(0.0, 4.0) / 4.0 * 0.34;
                if ds > 0.0 && sh > 0.0 {
                    blend_px(pixels, w, h, x, y, [8, 12, 20], sh);
                }
                let d = sd_round_box(px, py, cx, cy, hw, hh, rad);
                let body = (0.7 - d).clamp(0.0, 1.0) * 0.94;
                blend_px(pixels, w, h, x, y, rgb, body);
                let rim = (1.1 - d.abs()).clamp(0.0, 1.0) * 0.45;
                blend_px(pixels, w, h, x, y, [245, 250, 255], rim);
            }
        }
        if let Some(mut txt_buf) = DibSurface::new(screen_dc, pw, ph) {
            txt_buf.pixels_mut().fill(0);
            unsafe {
                let old_f = SelectObject(txt_buf.dc, HGDIOBJ(font.0));
                SetBkMode(txt_buf.dc, TRANSPARENT);
                SetTextColor(txt_buf.dc, COLORREF(0x00FF_FFFF));
                let mut r = RECT {
                    left: 0,
                    top: 0,
                    right: pw,
                    bottom: ph,
                };
                DrawTextW(
                    txt_buf.dc,
                    &mut wtext,
                    &mut r,
                    DT_CENTER | DT_SINGLELINE | DT_VCENTER | DT_NOPREFIX,
                );
                SelectObject(txt_buf.dc, old_f);
            }
            let src = txt_buf.pixels_mut();
            for ty in 0..ph {
                for tx in 0..pw {
                    let px = src[(ty as usize) * (pw as usize) + (tx as usize)];
                    let cov = ((px & 0xFF).max((px >> 8) & 0xFF).max((px >> 16) & 0xFF)) as f32 / 255.0;
                    if cov > 0.02 {
                        blend_px(pixels, w, h, rect[0] + tx, rect[1] + ty, [252, 254, 255], cov);
                    }
                }
            }
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn render_strokes(
        screen_dc: HDC,
        font: HFONT,
        pixels: &mut [u32],
        ox: i32,
        oy: i32,
        w: i32,
        h: i32,
        strokes: &[Stroke],
        now: Instant,
    ) {
        pixels.fill(0);
        let mut avg_alpha = 0.0f32;
        let mut count = 0usize;
        for stroke in strokes {
            let alpha = stroke_alpha(stroke.created_at, stroke.expires_at, now);
            if alpha <= 0.005 {
                continue;
            }
            avg_alpha = avg_alpha.max(alpha);
            count += 1;
            let rgb = stroke.cmd.color;
            match &stroke.cmd.shape {
                InkShape::Circle { cx, cy, r } => {
                    let pulse = pulse_phase(stroke.created_at, now);
                    draw_circle_aa(
                        pixels,
                        w,
                        h,
                        (cx - ox) as f32,
                        (cy - oy) as f32,
                        *r as f32,
                        rgb,
                        pulse,
                    );
                }
                InkShape::Rect {
                    x,
                    y,
                    w: rw,
                    h: rh,
                    dashed,
                } => {
                    draw_rect_aa(
                        pixels,
                        w,
                        h,
                        (x - ox) as f32,
                        (y - oy) as f32,
                        *rw as f32,
                        *rh as f32,
                        *dashed,
                        rgb,
                    );
                }
                InkShape::Arrow { x1, y1, x2, y2 } => {
                    draw_arrow_aa(
                        pixels,
                        w,
                        h,
                        (x1 - ox) as f32,
                        (y1 - oy) as f32,
                        (x2 - ox) as f32,
                        (y2 - oy) as f32,
                        rgb,
                    );
                }
                InkShape::Label { x, y, text } => {
                    draw_label_aa(screen_dc, font, pixels, w, h, x - ox, y - oy, text, rgb);
                }
            }
        }
        if count > 0 && avg_alpha < 0.999 {
            let scale = avg_alpha.clamp(0.0, 1.0);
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

    fn present(inner: &mut Inner) {
        if inner.destroyed || inner.strokes.is_empty() {
            return;
        }
        let [ox, oy] = inner.origin;
        let [w, h] = inner.size;
        let screen_dc = unsafe { GetDC(None) };
        if screen_dc.is_invalid() {
            eprintln!("ink: GetDC(None) failed");
            return;
        }
        if let Some(mut surf) = DibSurface::new(screen_dc, w, h) {
            render_strokes(
                screen_dc,
                inner.font,
                surf.pixels_mut(),
                ox,
                oy,
                w,
                h,
                &inner.strokes,
                Instant::now(),
            );
            let dst = POINT { x: ox, y: oy };
            let src_pt = POINT { x: 0, y: 0 };
            let sz = SIZE { cx: w, cy: h };
            let blend = BLENDFUNCTION {
                BlendOp: AC_SRC_OVER as u8,
                BlendFlags: 0,
                SourceConstantAlpha: 255,
                AlphaFormat: AC_SRC_ALPHA as u8,
            };
            let ulw = unsafe {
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
            if let Err(e) = ulw {
                eprintln!("ink: UpdateLayeredWindow failed: {}", e.message());
            }
        } else {
            eprintln!("ink: DibSurface::new({w}x{h}) failed");
        }
        unsafe {
            let _ = ReleaseDC(None, screen_dc);
        }
    }
}

#[cfg(not(windows))]
mod sys {
    use freefall_client_core::backend::InkCommand;

    pub(super) struct Canvas;
    impl Canvas {
        pub(super) fn new() -> Result<Self, String> {
            Err("ink: the ink overlay is only available on Windows".into())
        }
        pub(super) fn draw(&mut self, _cmd: InkCommand) {}
        pub(super) fn clear(&mut self) {}
        pub(super) fn pump(&mut self) {}
        pub(super) fn render_preview_bmp(
            &mut self,
            _path: &str,
            _crop: [i32; 4],
        ) -> Result<(), String> {
            Err("ink: preview only available on Windows".into())
        }
        pub(super) fn close(&mut self) {}
    }
}

#[cfg(test)]
mod tests {
    use std::time::Duration;

    use freefall_client_core::backend::InkShape;

    use super::*;

    #[test]
    fn avoids_transparent_key_color() {
        assert_ne!(colorref(safe_color([255, 0, 255])), KEY_COLOR);
        assert_eq!(safe_color([66, 133, 255]), [66, 133, 255]);
    }

    #[test]
    fn arrowhead_points_toward_target() {
        let pts = arrow_head_points(0, 0, 100, 0, 16.0);
        assert_eq!(pts[0], [100, 0]);
        assert!(pts[1][0] < 100 && pts[2][0] < 100);
        assert_eq!(pts[1][1], -pts[2][1]);
        assert_ne!(pts[1][1], 0);
    }

    #[test]
    fn label_pill_stays_inside_bounds() {
        let bounds = [0, 0, 1920, 1080];
        let p = label_pill_rect(1900, 1070, 120, 20, bounds);
        assert!(p[2] <= 1920 - 8);
        assert!(p[3] <= 1080);
        assert!(p[0] >= 8 && p[1] >= 8);
    }

    #[test]
    fn prune_expired_drops_old_strokes() {
        let now = Instant::now();
        let mut strokes = vec![
            Stroke {
                cmd: InkCommand {
                    shape: InkShape::Circle {
                        cx: 10,
                        cy: 10,
                        r: 5,
                    },
                    color: [0, 200, 100],
                    ttl_ms: 100,
                },
                created_at: now - Duration::from_millis(110),
                expires_at: now - Duration::from_millis(10),
            },
            Stroke {
                cmd: InkCommand {
                    shape: InkShape::Circle {
                        cx: 20,
                        cy: 20,
                        r: 5,
                    },
                    color: [0, 200, 100],
                    ttl_ms: 5000,
                },
                created_at: now,
                expires_at: now + Duration::from_secs(5),
            },
        ];
        assert!(prune_expired(&mut strokes, now));
        assert_eq!(strokes.len(), 1);
    }

    #[test]
    fn stroke_alpha_fades_in_and_out_smoothly() {
        let t0 = Instant::now();
        let end = t0 + Duration::from_millis(2_000);
        assert_eq!(stroke_alpha(t0, end, t0), 0.0);
        let mid_in = stroke_alpha(t0, end, t0 + Duration::from_millis(70));
        assert!(mid_in > 0.5 && mid_in < 1.0);
        assert_eq!(stroke_alpha(t0, end, t0 + Duration::from_millis(500)), 1.0);
        let mid_out = stroke_alpha(t0, end, end - Duration::from_millis(175));
        assert!(mid_out > 0.1 && mid_out < 0.4);
        assert_eq!(stroke_alpha(t0, end, end), 0.0);
    }

    #[test]
    fn pulse_phase_wraps_cleanly() {
        let t0 = Instant::now();
        assert_eq!(pulse_phase(t0, t0), 0.0);
        let half = pulse_phase(t0, t0 + Duration::from_millis(PULSE_PERIOD_MS / 2));
        assert!((half - 0.5).abs() < 0.01);
        assert_eq!(pulse_phase(t0, t0 + Duration::from_millis(PULSE_PERIOD_MS)), 0.0);
    }
}

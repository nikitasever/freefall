//! Transparent click-through on-screen ink layer for Guide mode and `ink.draw`.
//!
//! Draws circles, arrows, highlighted rectangles, and label pills directly over
//! the Windows desktop without ever stealing focus or intercepting mouse clicks
//! (`WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_TOPMOST | WS_EX_LAYERED |
//! WS_EX_NOACTIVATE`, colour-keyed on pure magenta `0x00FF_00FF`).

use std::time::Instant;

use freefall_client_core::backend::InkCommand;

use crate::overlay::{KEY_COLOR, OUTLINE, colorref, overlay_ex_style};

/// Default ink lifetime when the caller specifies 0.
pub(crate) const DEFAULT_TTL_MS: u64 = 5_000;
/// Timer interval while strokes are visible (prunes expired strokes).
pub(crate) const PRUNE_TICK_MS: u32 = 100;

#[derive(Debug, Clone)]
pub(crate) struct Stroke {
    pub(crate) cmd: InkCommand,
    pub(crate) expires_at: Instant,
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
        ANSI_CHARSET, BitBlt, CLEARTYPE_QUALITY, CLIP_DEFAULT_PRECIS, CreateCompatibleBitmap,
        CreateCompatibleDC, CreateFontW, CreatePen, CreateSolidBrush, DEFAULT_GUI_FONT, DeleteDC,
        DeleteObject, DrawTextW, DT_CENTER, DT_NOPREFIX, DT_SINGLELINE, DT_VCENTER, Ellipse,
        EndPaint, BeginPaint, FillRect, FW_BOLD, GetStockObject, GetTextExtentPoint32W, HBRUSH,
        HDC, HFONT, HGDIOBJ, InvalidateRect, LineTo, MoveToEx, NULL_BRUSH, OUT_DEFAULT_PRECIS,
        PAINTSTRUCT, PS_DASH, PS_SOLID, Polygon, RoundRect, SRCCOPY, SelectObject, SetBkMode,
        SetTextColor, TRANSPARENT,
    };
    use windows::Win32::System::LibraryLoader::GetModuleHandleW;
    use windows::Win32::UI::WindowsAndMessaging::{
        CREATESTRUCTW, CreateWindowExW, DefWindowProcW, DestroyWindow, DispatchMessageW,
        GWLP_USERDATA, GetClientRect, GetSystemMetrics, GetWindowLongPtrW, HWND_TOPMOST, IDC_ARROW,
        KillTimer, LWA_COLORKEY, LoadCursorW, MSG, PM_REMOVE, PeekMessageW, RegisterClassW,
        SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN, SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN,
        SWP_NOACTIVATE, SW_HIDE, SW_SHOWNOACTIVATE, SetLayeredWindowAttributes, SetTimer,
        SetWindowLongPtrW, SetWindowPos, ShowWindow, TranslateMessage, UnregisterClassW,
        WINDOW_EX_STYLE, WINDOW_STYLE, WM_DESTROY, WM_ERASEBKGND, WM_NCDESTROY, WM_NCCREATE,
        WM_PAINT, WM_TIMER, WNDCLASSW, WS_POPUP,
    };
    use windows::core::PCWSTR;

    use super::{
        DEFAULT_TTL_MS, KEY_COLOR, OUTLINE, PRUNE_TICK_MS, Stroke, arrow_head_points, colorref,
        label_pill_rect, overlay_ex_style, prune_expired, safe_color,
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

    struct Owned(HGDIOBJ);

    impl Owned {
        fn brush(color: COLORREF) -> Option<Self> {
            let b = unsafe { CreateSolidBrush(color) };
            (!b.is_invalid()).then_some(Self(HGDIOBJ(b.0)))
        }
        fn pen(style: windows::Win32::Graphics::Gdi::PEN_STYLE, width: i32, color: COLORREF) -> Option<Self> {
            let p = unsafe { CreatePen(style, width.max(1), color) };
            (!p.is_invalid()).then_some(Self(HGDIOBJ(p.0)))
        }
    }

    impl Drop for Owned {
        fn drop(&mut self) {
            unsafe {
                let _ = DeleteObject(self.0);
            }
        }
    }

    struct Buffer {
        dc: HDC,
        bitmap: HGDIOBJ,
        previous: HGDIOBJ,
    }

    impl Buffer {
        fn new(hdc: HDC, width: i32, height: i32) -> Option<Self> {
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
                Some(Self {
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
            if let Err(e) = unsafe {
                SetLayeredWindowAttributes(hwnd, COLORREF(KEY_COLOR), 0, LWA_COLORKEY)
            } {
                inner.close();
                return Err(format!("ink: color key: {}", e.message()));
            }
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
                let _ = InvalidateRect(Some(self.inner.hwnd), None, false);
            }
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
            while unsafe { PeekMessageW(&mut msg, Some(hwnd), 0, 0, PM_REMOVE) }.as_bool() {
                unsafe {
                    let _ = TranslateMessage(&msg);
                    DispatchMessageW(&msg);
                }
            }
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
                ANSI_CHARSET,
                OUT_DEFAULT_PRECIS,
                CLIP_DEFAULT_PRECIS,
                CLEARTYPE_QUALITY,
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
                paint(raw, hwnd);
                LRESULT(0)
            }
            WM_ERASEBKGND => LRESULT(1),
            WM_TIMER => {
                if wparam.0 == TIMER_ID {
                    let inner = unsafe { &mut *raw };
                    if prune_expired(&mut inner.strokes, Instant::now()) {
                        if inner.strokes.is_empty() {
                            stop_timer(inner);
                            if inner.visible {
                                unsafe {
                                    let _ = ShowWindow(hwnd, SW_HIDE);
                                }
                                inner.visible = false;
                            }
                        } else {
                            unsafe {
                                let _ = InvalidateRect(Some(hwnd), None, false);
                            }
                        }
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

    fn paint(raw: *mut Inner, hwnd: HWND) {
        let mut ps = PAINTSTRUCT::default();
        let hdc = unsafe { BeginPaint(hwnd, &mut ps) };
        if !hdc.is_invalid() {
            let mut rect = RECT::default();
            if unsafe { GetClientRect(hwnd, &mut rect) }.is_ok() {
                let w = rect.right - rect.left;
                let h = rect.bottom - rect.top;
                if let Some(buf) = Buffer::new(hdc, w, h) {
                    draw_scene(raw, buf.dc, w, h);
                    unsafe {
                        let _ = BitBlt(hdc, 0, 0, w, h, Some(buf.dc), 0, 0, SRCCOPY);
                    }
                } else {
                    draw_scene(raw, hdc, w, h);
                }
            }
            unsafe {
                let _ = EndPaint(hwnd, &ps);
            }
        }
    }

    fn draw_scene(raw: *mut Inner, dc: HDC, width: i32, height: i32) {
        let inner = unsafe { &*raw };
        let Some(key) = Owned::brush(COLORREF(KEY_COLOR)) else {
            return;
        };
        let ground = RECT {
            left: 0,
            top: 0,
            right: width,
            bottom: height,
        };
        unsafe {
            FillRect(dc, &ground, HBRUSH(key.0.0));
        }
        let ox = inner.origin[0];
        let oy = inner.origin[1];
        let null_brush = unsafe { GetStockObject(NULL_BRUSH) };

        for stroke in &inner.strokes {
            let col = COLORREF(colorref(stroke.cmd.color));
            let dark = COLORREF(colorref(OUTLINE));
            match &stroke.cmd.shape {
                InkShape::Circle { cx, cy, r } => {
                    let (lx, ly) = (cx - ox, cy - oy);
                    if let (Some(halo), Some(pen)) = (
                        Owned::pen(PS_SOLID, 6, dark),
                        Owned::pen(PS_SOLID, 3, col),
                    ) {
                        unsafe {
                            let old_b = SelectObject(dc, null_brush);
                            let old_p = SelectObject(dc, halo.0);
                            let _ = Ellipse(dc, lx - r, ly - r, lx + r, ly + r);
                            SelectObject(dc, pen.0);
                            let _ = Ellipse(dc, lx - r, ly - r, lx + r, ly + r);
                            SelectObject(dc, old_p);
                            SelectObject(dc, old_b);
                        }
                    }
                }
                InkShape::Rect {
                    x,
                    y,
                    w,
                    h,
                    dashed,
                } => {
                    let (lx, ly) = (x - ox, y - oy);
                    let style = if *dashed { PS_DASH } else { PS_SOLID };
                    if let (Some(halo), Some(pen)) =
                        (Owned::pen(style, 5, dark), Owned::pen(style, 3, col))
                    {
                        unsafe {
                            let old_b = SelectObject(dc, null_brush);
                            let old_p = SelectObject(dc, halo.0);
                            let _ = RoundRect(dc, lx, ly, lx + w, ly + h, 10, 10);
                            SelectObject(dc, pen.0);
                            let _ = RoundRect(dc, lx, ly, lx + w, ly + h, 10, 10);
                            SelectObject(dc, old_p);
                            SelectObject(dc, old_b);
                        }
                    }
                }
                InkShape::Arrow { x1, y1, x2, y2 } => {
                    let (ax, ay) = (x1 - ox, y1 - oy);
                    let (bx, by) = (x2 - ox, y2 - oy);
                    let pts = arrow_head_points(ax, ay, bx, by, 16.0);
                    let poly = [
                        POINT {
                            x: pts[0][0],
                            y: pts[0][1],
                        },
                        POINT {
                            x: pts[1][0],
                            y: pts[1][1],
                        },
                        POINT {
                            x: pts[2][0],
                            y: pts[2][1],
                        },
                    ];
                    if let (Some(halo), Some(pen), Some(fill)) = (
                        Owned::pen(PS_SOLID, 6, dark),
                        Owned::pen(PS_SOLID, 3, col),
                        Owned::brush(col),
                    ) {
                        unsafe {
                            let old_p = SelectObject(dc, halo.0);
                            let _ = MoveToEx(dc, ax, ay, None);
                            let _ = LineTo(dc, bx, by);
                            SelectObject(dc, pen.0);
                            let _ = MoveToEx(dc, ax, ay, None);
                            let _ = LineTo(dc, bx, by);
                            let old_b = SelectObject(dc, fill.0);
                            SelectObject(dc, halo.0);
                            let _ = Polygon(dc, &poly);
                            SelectObject(dc, pen.0);
                            let _ = Polygon(dc, &poly);
                            SelectObject(dc, old_p);
                            SelectObject(dc, old_b);
                        }
                    }
                }
                InkShape::Label { x, y, text } => {
                    if text.is_empty() {
                        continue;
                    }
                    let mut wtext = wide(text);
                    let len = (wtext.len().saturating_sub(1)) as i32;
                    let mut extent = SIZE::default();
                    unsafe {
                        let old_f = SelectObject(dc, HGDIOBJ(inner.font.0));
                        let _ = GetTextExtentPoint32W(dc, &wtext[..len as usize], &mut extent);
                        let rect = label_pill_rect(
                            x - ox,
                            y - oy,
                            extent.cx,
                            extent.cy,
                            [0, 0, width, height],
                        );
                        if let (Some(edge), Some(fill)) =
                            (Owned::pen(PS_SOLID, 2, dark), Owned::brush(col))
                        {
                            let old_p = SelectObject(dc, edge.0);
                            let old_b = SelectObject(dc, fill.0);
                            let r = (rect[3] - rect[1]).min(26);
                            let _ = RoundRect(dc, rect[0], rect[1], rect[2], rect[3], r, r);
                            SelectObject(dc, old_p);
                            SelectObject(dc, old_b);
                        }
                        SetBkMode(dc, TRANSPARENT);
                        SetTextColor(dc, COLORREF(colorref([250, 252, 255])));
                        let mut box_rect = RECT {
                            left: rect[0],
                            top: rect[1],
                            right: rect[2],
                            bottom: rect[3],
                        };
                        DrawTextW(
                            dc,
                            &mut wtext,
                            &mut box_rect,
                            DT_CENTER | DT_SINGLELINE | DT_VCENTER | DT_NOPREFIX,
                        );
                        SelectObject(dc, old_f);
                    }
                }
            }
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
                expires_at: now + Duration::from_secs(5),
            },
        ];
        assert!(prune_expired(&mut strokes, now));
        assert_eq!(strokes.len(), 1);
    }
}

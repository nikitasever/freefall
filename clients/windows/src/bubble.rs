//! Click-through multi-line speech bubble shown beside the on-screen companion
//! for `say` lines and live agent transcripts.

use crate::overlay::clamp_rect;

/// Default bubble lifetime before auto-hiding.
pub(crate) const BUBBLE_TTL_MS: u32 = 5_500;
/// Maximum bubble width at 96 dpi.
pub(crate) const MAX_BUBBLE_WIDTH: i32 = 360;
/// Gap between the companion center and the bubble edge.
pub(crate) const ANCHOR_GAP: i32 = 84;

pub(crate) fn clean_bubble_text(text: &str) -> String {
    let joined = text.split_whitespace().collect::<Vec<_>>().join(" ");
    let mut out: String = joined.chars().take(220).collect();
    if joined.chars().count() > 220 {
        out.push('…');
    }
    out
}

/// Place a `[w, h]` bubble beside companion center `(cx, cy)` inside `area`.
pub(crate) fn bubble_rect(cx: i32, cy: i32, w: i32, h: i32, area: [i32; 4]) -> [i32; 4] {
    let right_x = cx + ANCHOR_GAP;
    let x = if right_x + w <= area[2] - 8 {
        right_x
    } else {
        cx - ANCHOR_GAP - w
    };
    let y = cy - h / 2;
    clamp_rect([x, y, x + w, y + h], area)
}

pub struct SpeechBubble {
    sys: sys::Bubble,
}

impl SpeechBubble {
    pub fn new() -> Result<Self, String> {
        Ok(Self {
            sys: sys::Bubble::new()?,
        })
    }

    pub fn show(&mut self, text: &str, cx: i32, cy: i32) {
        self.sys.show(text, cx, cy);
    }

    pub fn move_near(&mut self, cx: i32, cy: i32) {
        self.sys.move_near(cx, cy);
    }

    pub fn hide(&mut self) {
        self.sys.hide();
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

    use windows::Win32::Foundation::{
        COLORREF, ERROR_CLASS_ALREADY_EXISTS, GetLastError, HINSTANCE, HWND, LPARAM, LRESULT,
        POINT, RECT, WPARAM,
    };
    use windows::Win32::Graphics::Gdi::{
        ANSI_CHARSET, BeginPaint, BitBlt, CLEARTYPE_QUALITY, CLIP_DEFAULT_PRECIS,
        CreateCompatibleBitmap, CreateCompatibleDC, CreateFontW, CreatePen, CreateSolidBrush,
        DEFAULT_GUI_FONT, DeleteDC, DeleteObject, DrawTextW, DT_CALCRECT, DT_LEFT, DT_NOPREFIX,
        DT_WORDBREAK, EndPaint, FillRect, FW_MEDIUM, GetDC, GetMonitorInfoW, GetStockObject,
        HBRUSH, HDC, HFONT, HGDIOBJ, InvalidateRect, MONITORINFO, MONITOR_DEFAULTTONEAREST,
        MonitorFromPoint, OUT_DEFAULT_PRECIS, PAINTSTRUCT, PS_SOLID, ReleaseDC, RoundRect, SRCCOPY,
        SelectObject, SetBkMode, SetTextColor, TRANSPARENT,
    };
    use windows::Win32::System::LibraryLoader::GetModuleHandleW;
    use windows::Win32::UI::HiDpi::GetDpiForWindow;
    use windows::Win32::UI::WindowsAndMessaging::{
        CREATESTRUCTW, CreateWindowExW, DefWindowProcW, DestroyWindow, DispatchMessageW,
        GWLP_USERDATA, GetClientRect, GetWindowLongPtrW, HWND_TOPMOST, IDC_ARROW, KillTimer,
        LWA_COLORKEY, LoadCursorW, MSG, PM_REMOVE, PeekMessageW, RegisterClassW, SWP_NOACTIVATE,
        SW_HIDE, SW_SHOWNOACTIVATE, SetLayeredWindowAttributes, SetTimer, SetWindowLongPtrW,
        SetWindowPos, ShowWindow, TranslateMessage, UnregisterClassW, WINDOW_EX_STYLE,
        WINDOW_STYLE, WM_DESTROY, WM_ERASEBKGND, WM_NCDESTROY, WM_NCCREATE, WM_PAINT, WM_TIMER,
        WNDCLASSW, WS_POPUP,
    };
    use windows::core::PCWSTR;

    use crate::overlay::{KEY_COLOR, colorref, exclude_from_capture, overlay_ex_style};

    use super::{BUBBLE_TTL_MS, MAX_BUBBLE_WIDTH, bubble_rect, clean_bubble_text};

    const CLASS_NAME: &str = "FreefallSpeechBubble";
    const TITLE: &str = "Freefall speech";
    const TIMER_ID: usize = 3;

    const SURFACE: [u8; 3] = [29, 31, 38];
    const ACCENT: [u8; 3] = [255, 98, 51];
    const TEXT_INK: [u8; 3] = [243, 244, 247];

    fn wide(text: &str) -> Vec<u16> {
        text.encode_utf16().chain(std::iter::once(0)).collect()
    }

    struct Owned(HGDIOBJ);
    impl Owned {
        fn brush(color: COLORREF) -> Option<Self> {
            let b = unsafe { CreateSolidBrush(color) };
            (!b.is_invalid()).then_some(Self(HGDIOBJ(b.0)))
        }
        fn pen(width: i32, color: COLORREF) -> Option<Self> {
            let p = unsafe { CreatePen(PS_SOLID, width.max(1), color) };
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
        text: String,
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

    pub(super) struct Bubble {
        inner: Box<Inner>,
    }

    impl Bubble {
        pub(super) fn new() -> Result<Self, String> {
            crate::wnd::dpi_aware();
            let module = unsafe { GetModuleHandleW(None) }
                .map_err(|e| format!("bubble: module handle: {}", e.message()))?;
            let instance = HINSTANCE(module.0);
            let registered = register_class(instance)?;
            let (font, font_owned) = create_font(96);
            let mut inner = Box::new(Inner {
                hwnd: HWND::default(),
                instance,
                registered,
                text: String::new(),
                size: [220, 48],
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
                    0,
                    0,
                    220,
                    48,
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
                    return Err(format!("bubble: create window: {}", e.message()));
                }
            };
            inner.hwnd = hwnd;
            if let Err(e) = unsafe {
                SetLayeredWindowAttributes(hwnd, COLORREF(KEY_COLOR), 0, LWA_COLORKEY)
            } {
                inner.close();
                return Err(format!("bubble: color key: {}", e.message()));
            }
            exclude_from_capture(hwnd);
            Ok(Self { inner })
        }

        pub(super) fn show(&mut self, text: &str, cx: i32, cy: i32) {
            if self.inner.destroyed {
                return;
            }
            let cleaned = clean_bubble_text(text);
            if cleaned.is_empty() {
                self.hide();
                return;
            }
            self.inner.text = cleaned;
            let dpi = unsafe { GetDpiForWindow(self.inner.hwnd) }.max(96);
            let [w, h] = measure_box(self.inner.hwnd, self.inner.font, &self.inner.text, dpi);
            self.inner.size = [w, h];
            self.position(cx, cy, w, h);
            unsafe {
                if !self.inner.visible {
                    let _ = ShowWindow(self.inner.hwnd, SW_SHOWNOACTIVATE);
                    self.inner.visible = true;
                }
                let _ = InvalidateRect(Some(self.inner.hwnd), None, false);
            }
            stop_timer(&mut self.inner);
            self.inner.timer =
                unsafe { SetTimer(Some(self.inner.hwnd), TIMER_ID, BUBBLE_TTL_MS, None) };
        }

        pub(super) fn move_near(&mut self, cx: i32, cy: i32) {
            if self.inner.destroyed || !self.inner.visible {
                return;
            }
            let [w, h] = self.inner.size;
            self.position(cx, cy, w, h);
        }

        fn position(&self, cx: i32, cy: i32, w: i32, h: i32) {
            let area = work_area_at(cx, cy);
            let [x, y, ..] = bubble_rect(cx, cy, w, h, area);
            unsafe {
                let _ = SetWindowPos(
                    self.inner.hwnd,
                    Some(HWND_TOPMOST),
                    x,
                    y,
                    w,
                    h,
                    SWP_NOACTIVATE,
                );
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

    impl Drop for Bubble {
        fn drop(&mut self) {
            self.inner.close();
        }
    }

    fn work_area_at(x: i32, y: i32) -> [i32; 4] {
        let monitor = unsafe { MonitorFromPoint(POINT { x, y }, MONITOR_DEFAULTTONEAREST) };
        let mut info = MONITORINFO {
            cbSize: std::mem::size_of::<MONITORINFO>() as u32,
            ..Default::default()
        };
        if unsafe { GetMonitorInfoW(monitor, &mut info) }.as_bool() {
            [
                info.rcWork.left,
                info.rcWork.top,
                info.rcWork.right,
                info.rcWork.bottom,
            ]
        } else {
            [0, 0, 1920, 1080]
        }
    }

    fn measure_box(hwnd: HWND, font: HFONT, text: &str, dpi: u32) -> [i32; 2] {
        let max_w = (MAX_BUBBLE_WIDTH * dpi as i32) / 96;
        let pad_x = (14 * dpi as i32) / 96;
        let pad_y = (10 * dpi as i32) / 96;
        let mut wtext = wide(text);
        let mut calc = RECT {
            left: 0,
            top: 0,
            right: (max_w - pad_x * 2).max(60),
            bottom: 0,
        };
        unsafe {
            let hdc = GetDC(Some(hwnd));
            if !hdc.is_invalid() {
                let old = SelectObject(hdc, HGDIOBJ(font.0));
                DrawTextW(
                    hdc,
                    &mut wtext,
                    &mut calc,
                    DT_CALCRECT | DT_WORDBREAK | DT_LEFT | DT_NOPREFIX,
                );
                SelectObject(hdc, old);
                let _ = ReleaseDC(Some(hwnd), hdc);
            }
        }
        [
            (calc.right + pad_x * 2).clamp(80, max_w),
            (calc.bottom + pad_y * 2).clamp(36, 260),
        ]
    }

    fn create_font(dpi: u32) -> (HFONT, bool) {
        let h = -((14 * dpi as i32) / 96).max(12);
        let face = wide("Segoe UI");
        let f = unsafe {
            CreateFontW(
                h,
                0,
                0,
                0,
                FW_MEDIUM.0 as i32,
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
                "bubble: register class: {}",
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
                    stop_timer(inner);
                    if inner.visible {
                        unsafe {
                            let _ = ShowWindow(hwnd, SW_HIDE);
                        }
                        inner.visible = false;
                    }
                }
                LRESULT(0)
            }
            WM_DESTROY => {
                let inner = unsafe { &mut *raw };
                stop_timer(inner);
                if inner.font_owned {
                    unsafe {
                        let _ = DeleteObject(HGDIOBJ(inner.font.0));
                    }
                    inner.font_owned = false;
                }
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
        let Some(bg) = Owned::brush(COLORREF(colorref(SURFACE))) else {
            return;
        };
        let Some(border) = Owned::pen(2, COLORREF(colorref(ACCENT))) else {
            return;
        };
        unsafe {
            let old_p = SelectObject(dc, border.0);
            let old_b = SelectObject(dc, bg.0);
            let _ = RoundRect(dc, 1, 1, width - 1, height - 1, 18, 18);
            SelectObject(dc, old_p);
            SelectObject(dc, old_b);
        }
        let mut wtext = wide(&inner.text);
        let mut box_rect = RECT {
            left: 14,
            top: 10,
            right: (width - 14).max(20),
            bottom: (height - 10).max(20),
        };
        unsafe {
            SetBkMode(dc, TRANSPARENT);
            SetTextColor(dc, COLORREF(colorref(TEXT_INK)));
            let old_f = SelectObject(dc, HGDIOBJ(inner.font.0));
            DrawTextW(
                dc,
                &mut wtext,
                &mut box_rect,
                DT_WORDBREAK | DT_LEFT | DT_NOPREFIX,
            );
            SelectObject(dc, old_f);
        }
    }
}

#[cfg(not(windows))]
mod sys {
    pub(super) struct Bubble;
    impl Bubble {
        pub(super) fn new() -> Result<Self, String> {
            Err("bubble: only available on Windows".into())
        }
        pub(super) fn show(&mut self, _text: &str, _cx: i32, _cy: i32) {}
        pub(super) fn move_near(&mut self, _cx: i32, _cy: i32) {}
        pub(super) fn hide(&mut self) {}
        pub(super) fn pump(&mut self) {}
        pub(super) fn close(&mut self) {}
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn bubble_truncates_long_text() {
        assert_eq!(clean_bubble_text("  hi   there "), "hi there");
        let long = "x".repeat(250);
        let out = clean_bubble_text(&long);
        assert!(out.ends_with('…'));
        assert_eq!(out.chars().count(), 221);
    }

    #[test]
    fn bubble_flips_left_near_right_edge() {
        let area = [0, 0, 1920, 1080];
        let right = bubble_rect(500, 300, 240, 60, area);
        assert_eq!(right[0], 500 + ANCHOR_GAP);
        let flipped = bubble_rect(1800, 300, 240, 60, area);
        assert_eq!(flipped[0], 1800 - ANCHOR_GAP - 240);
    }
}

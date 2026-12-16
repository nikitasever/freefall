//! The interactive confirmation pill: a small always-on-top window that asks
//! a human to Run or Cancel one risky command, instead of the client
//! auto-denying it.
//!
//! [`WinConfirmer`] implements [`Confirmer`]; a client enables it with
//! `ConfirmPolicy::Interactive(Box::new(WinConfirmer::new()))`. The window
//! carries the command summary from `confirm.request` plus the reason it
//! needs approval (wire v1 has no separate reason field, so the reason line
//! names the command and states that it needs approval), two buttons — Run
//! and Cancel — and a visible countdown.
//!
//! Deny is the safe default. Escape, the window close button, Cancel and the
//! countdown all close the dialog and answer deny, and so does any failure
//! to show the dialog at all: no display, a failed `CreateWindowExW`, a
//! broken message loop, or a panic. Only Run — the button or Enter —
//! approves. When the call returns, no window, timer, font or hook is left
//! behind on any exit path.
//!
//! Threading: `confirm` is called from the session pump and is safe to call
//! from any thread, including one with no window of its own. The window is
//! created and pumped on the calling thread, so the call blocks that thread
//! modally until the human decides or the countdown runs out — that is the
//! contract: do not call it from a thread that must keep servicing its own
//! window messages while the pill is open, because the modal loop dispatches
//! every message of that thread until it returns. COM is initialized for the
//! call (`CoInitializeEx`, multithreaded) and released again afterwards, the
//! way the other Windows backends set COM up. The process is made
//! per-monitor DPI aware, so the pill is sharp and correctly sized on a
//! scaled monitor, and it is placed near the foreground window when there is
//! one — else centred on the monitor with the cursor — always clamped fully
//! into that monitor's work area.
//!
//! The decision table, countdown arithmetic, placement and clamping are pure
//! functions tested headlessly (CI runs without a visible desktop); only the
//! `sys` module touches Win32.

use std::time::Duration;

use freefall_client_core::protocol::ConfirmRequest;
use freefall_client_core::safety::Confirmer;

// ---------------------------------------------------------------- decisions

/// How one dialog ended. Only [`Action::Run`] approves; every other path —
/// including "the dialog could not be shown at all" — denies.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum Action {
    /// The Run button, or Enter on it.
    Run,
    /// The Cancel button.
    Cancel,
    /// Escape.
    Escape,
    /// The window close button (or Alt+F4).
    Close,
    /// The countdown ran out.
    Timeout,
    /// The dialog could not be shown or answered.
    Failed,
}

/// The whole safety rule in one line: nothing but Run is approved.
pub(crate) fn approves(action: Action) -> bool {
    action == Action::Run
}

// ---------------------------------------------------------------- countdown

/// The shortest a confirmation may run: too fast to read denies nothing
/// faster than a human can react.
pub(crate) const MIN_TIMEOUT: Duration = Duration::from_secs(1);
/// The longest a confirmation may run.
pub(crate) const MAX_TIMEOUT: Duration = Duration::from_secs(3600);
/// The countdown used when the brain sends no usable one.
pub(crate) const DEFAULT_TIMEOUT: Duration = Duration::from_secs(30);

/// The countdown for one request: the brain's `countdown_s` when it is a
/// usable number, else `fallback` — always between [`MIN_TIMEOUT`] and
/// [`MAX_TIMEOUT`].
pub(crate) fn timeout_for(countdown_s: f64, fallback: Duration) -> Duration {
    if countdown_s.is_finite() && countdown_s > 0.0 {
        let seconds = countdown_s.clamp(MIN_TIMEOUT.as_secs_f64(), MAX_TIMEOUT.as_secs_f64());
        Duration::from_secs_f64(seconds)
    } else {
        fallback.clamp(MIN_TIMEOUT, MAX_TIMEOUT)
    }
}

/// Whole seconds still left, rounded up: 2.9 s left reads "3 s", never "2 s".
pub(crate) fn countdown_secs(remaining: Duration) -> u64 {
    if remaining.subsec_nanos() == 0 {
        remaining.as_secs()
    } else {
        remaining.as_secs() + 1
    }
}

/// The visible countdown line.
pub(crate) fn countdown_label(remaining_s: u64) -> String {
    format!("Auto-deny in {remaining_s} s")
}

// ---------------------------------------------------------------- placement

/// Move `rect` ([left, top, right, bottom]) so it lies fully inside `area`
/// (a monitor work area). A rect bigger than the area in an axis is shrunk
/// to the area and aligned to its start in that axis; otherwise the rect
/// only moves, never changes size.
pub(crate) fn clamp_to_work_area(rect: [i32; 4], area: [i32; 4]) -> [i32; 4] {
    let [al, at, ar, ab] = area;
    let (aw, ah) = (ar.saturating_sub(al).max(0), ab.saturating_sub(at).max(0));
    let width = rect[2].saturating_sub(rect[0]).clamp(0, aw);
    let height = rect[3].saturating_sub(rect[1]).clamp(0, ah);
    let x = rect[0].clamp(al, ar - width);
    let y = rect[1].clamp(at, ab - height);
    [x, y, x + width, y + height]
}

/// Where the pill goes: centred over `anchor` (the foreground window) when
/// there is one, else centred in `area` (the monitor work area) — and in
/// either case fully on screen. `size` is [width, height].
pub(crate) fn place(size: [i32; 2], anchor: Option<[i32; 4]>, area: [i32; 4]) -> [i32; 4] {
    let (width, height) = (size[0].max(0), size[1].max(0));
    let [cx, cy] = match anchor {
        Some([l, t, r, b]) => [l.saturating_add(r) / 2, t.saturating_add(b) / 2],
        None => [
            area[0].saturating_add(area[2]) / 2,
            area[1].saturating_add(area[3]) / 2,
        ],
    };
    let x = cx.saturating_sub(width / 2);
    let y = cy.saturating_sub(height / 2);
    clamp_to_work_area(
        [x, y, x.saturating_add(width), y.saturating_add(height)],
        area,
    )
}

// ---------------------------------------------------------------- body text

/// The body of the pill: what the command is, and why it needs approval.
/// Wire v1's `ConfirmRequest` has no separate reason field, so the reason
/// line names the command (`cmd_id`) and states that it needs approval.
pub(crate) fn body_lines(request: &ConfirmRequest) -> [String; 2] {
    let reason = match request.cmd_id.as_deref() {
        Some(id) => format!("Command {id} needs your approval before Freefall runs it."),
        None => "This command needs your approval before Freefall runs it.".to_string(),
    };
    [request.summary.clone(), reason]
}

// ---------------------------------------------------------------- confirmer

/// The Windows confirmation pill as a [`Confirmer`]: shows the dialog on the
/// calling thread and answers with the human's decision. Anything but Run
/// denies, including every failure to show the dialog (see the module docs
/// for the thread contract).
pub struct WinConfirmer {
    fallback: Duration,
}

impl WinConfirmer {
    /// A confirmer with the [`DEFAULT_TIMEOUT`] countdown for requests that
    /// bring none. Makes the process per-monitor DPI aware, as the other
    /// Windows backends do at startup.
    pub fn new() -> Self {
        crate::wnd::dpi_aware();
        WinConfirmer {
            fallback: DEFAULT_TIMEOUT,
        }
    }

    /// Like [`WinConfirmer::new`] with a different fallback countdown,
    /// clamped to [`MIN_TIMEOUT`]..=[`MAX_TIMEOUT`].
    pub fn with_timeout(fallback: Duration) -> Self {
        crate::wnd::dpi_aware();
        WinConfirmer {
            fallback: fallback.clamp(MIN_TIMEOUT, MAX_TIMEOUT),
        }
    }
}

impl Default for WinConfirmer {
    fn default() -> Self {
        Self::new()
    }
}

impl Confirmer for WinConfirmer {
    fn confirm(&mut self, request: &ConfirmRequest) -> bool {
        let timeout = timeout_for(request.countdown_s, self.fallback);
        // A panic while the dialog is up must still deny, never approve.
        let action = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            sys::run(request, timeout)
        }))
        .unwrap_or(Action::Failed);
        approves(action)
    }
}

// ---------------------------------------------------------------- the window

#[cfg(windows)]
mod sys {
    use std::ffi::c_void;
    use std::mem::size_of;
    use std::time::{Duration, Instant};

    use freefall_client_core::protocol::ConfirmRequest;
    use windows::Win32::Foundation::{
        ERROR_CLASS_ALREADY_EXISTS, GetLastError, HINSTANCE, HWND, LPARAM, LRESULT, POINT, RECT,
        WPARAM,
    };
    use windows::Win32::Graphics::Gdi::{
        COLOR_WINDOW, CreateFontIndirectW, DEFAULT_GUI_FONT, DeleteObject, DrawTextW, DT_CALCRECT,
        DT_NOPREFIX, DT_WORDBREAK, GetDC, GetMonitorInfoW, GetStockObject, GetSysColorBrush, HDC,
        HFONT, HGDIOBJ, HMONITOR, MONITORINFO, MONITOR_DEFAULTTONEAREST, MonitorFromPoint,
        MonitorFromWindow, ReleaseDC, SelectObject,
    };
    use windows::Win32::System::Com::{COINIT_MULTITHREADED, CoInitializeEx, CoUninitialize};
    use windows::Win32::System::LibraryLoader::GetModuleHandleW;
    use windows::Win32::UI::HiDpi::{GetDpiForSystem, GetDpiForWindow};
    use windows::Win32::UI::Input::KeyboardAndMouse::{SetFocus, VK_ESCAPE};
    use windows::Win32::UI::WindowsAndMessaging::{
        AdjustWindowRectEx, BS_DEFPUSHBUTTON, BS_PUSHBUTTON, CREATESTRUCTW, CW_USEDEFAULT,
        CreateWindowExW, DefWindowProcW, DestroyWindow, DispatchMessageW, GetClientRect,
        GetCursorPos, GetForegroundWindow, GetMessageW, GWLP_USERDATA, GetWindowLongPtrW,
        GetWindowRect, HMENU, HWND_TOPMOST, IDC_ARROW, IDCANCEL, IDOK, IsDialogMessageW, KillTimer,
        LoadCursorW, MSG, NONCLIENTMETRICSW, RegisterClassW, SendMessageW, SetForegroundWindow,
        SetTimer, SetWindowLongPtrW, SetWindowPos, SetWindowTextW, ShowWindow,
        SPI_GETNONCLIENTMETRICS, SWP_NOACTIVATE, SWP_NOZORDER, SW_SHOW, SystemParametersInfoW,
        TranslateMessage, WINDOW_EX_STYLE, WINDOW_STYLE, WM_CLOSE, WM_COMMAND, WM_DESTROY,
        WM_DPICHANGED, WM_KEYDOWN, WM_NCCREATE, WM_SETFONT, WM_TIMER, WNDCLASSW, WS_CAPTION,
        WS_CHILD, WS_EX_TOPMOST, WS_OVERLAPPED, WS_SYSMENU, WS_TABSTOP, WS_VISIBLE,
    };
    use windows::core::PCWSTR;

    use super::{
        Action, body_lines, clamp_to_work_area, countdown_label, countdown_secs, place,
    };

    /// Window class of the pill. Registered on first use and left registered
    /// for the process: a window class is not a handle or a hook.
    const CLASS_NAME: &str = "FreefallConfirmPill";
    const TITLE: &str = "Freefall — confirm";
    /// Timer id and tick of the countdown.
    const TIMER_ID: usize = 1;
    const TICK_MS: u32 = 250;

    const ID_RUN: usize = IDOK.0 as usize;
    const ID_CANCEL: usize = IDCANCEL.0 as usize;

    /// Show the pill and return how it ended. The window, its timer and its
    /// fonts are gone before this returns, on every exit path.
    pub(super) fn run(request: &ConfirmRequest, timeout: Duration) -> Action {
        let _com = ComGuard::init();
        show(request, timeout)
    }

    /// Initializes COM on the calling thread (as the other backends do) and
    /// uninitializes it again when this call owns the init.
    struct ComGuard {
        balance: bool,
    }

    impl ComGuard {
        fn init() -> Self {
            let hr = unsafe {
                // S_FALSE (already initialized) and RPC_E_CHANGED_MODE
                // (another apartment) both leave COM usable on this thread.
                CoInitializeEx(None, COINIT_MULTITHREADED)
            };
            ComGuard {
                balance: hr.0 >= 0,
            }
        }
    }

    impl Drop for ComGuard {
        fn drop(&mut self) {
            if self.balance {
                unsafe { CoUninitialize() };
            }
        }
    }

    /// Everything the window procedure needs, owned by [`show`] for as long
    /// as the window exists.
    struct Dialog {
        hwnd: HWND,
        children: Children,
        fonts: Fonts,
        /// Summary, reason and the current countdown line.
        texts: [String; 3],
        deadline: Instant,
        timer: usize,
        finished: bool,
        destroyed: bool,
        action: Action,
    }

    #[derive(Default)]
    struct Children {
        summary: HWND,
        reason: HWND,
        countdown: HWND,
        run_btn: HWND,
        cancel_btn: HWND,
    }

    struct Fonts {
        normal: HFONT,
        bold: HFONT,
        /// False for stock fonts, which are never deleted.
        owned: bool,
    }

    impl Dialog {
        fn new(request: &ConfirmRequest, timeout: Duration) -> Self {
            let [summary, reason] = body_lines(request);
            Dialog {
                hwnd: HWND::default(),
                children: Children::default(),
                fonts: Fonts {
                    normal: HFONT::default(),
                    bold: HFONT::default(),
                    owned: false,
                },
                texts: [summary, reason, countdown_text(timeout)],
                deadline: Instant::now() + timeout,
                timer: 0,
                finished: false,
                destroyed: false,
                action: Action::Failed,
            }
        }
    }

    /// The countdown line: how long is left, and what the keys do.
    ///
    /// Approving takes a deliberate act (the mouse, or Alt+R). Enter and Esc
    /// both cancel, so the shortcut reflex can only ever decline.
    fn countdown_text(remaining: Duration) -> String {
        format!(
            "{} · Enter or Esc cancels · Alt+R runs",
            countdown_label(countdown_secs(remaining))
        )
    }

    /// Base layout at 96 dpi, scaled for the window's own dpi.
    struct Metrics {
        margin: i32,
        gap: i32,
        /// Client width.
        width: i32,
        btn_w: i32,
        btn_h: i32,
    }

    fn metrics(dpi: u32) -> Metrics {
        let px = |base: i32| (base * dpi as i32 + 48) / 96;
        Metrics {
            margin: px(20),
            gap: px(8),
            width: px(420),
            btn_w: px(104),
            btn_h: px(34),
        }
    }

    /// One measured layout of the dialog contents.
    struct Layout {
        m: Metrics,
        text_w: i32,
        countdown_w: i32,
        summary_h: i32,
        reason_h: i32,
        countdown_h: i32,
        row_h: i32,
        /// Client height that fits everything.
        client_h: i32,
    }

    /// Measure the three text blocks at `dpi`. None when there is no display
    /// context to measure with.
    fn measure_layout(dialog: &Dialog, dpi: u32) -> Option<Layout> {
        let m = metrics(dpi);
        let text_w = m.width - 2 * m.margin;
        let countdown_w = text_w - 2 * m.btn_w - 2 * m.gap;
        let hdc = unsafe { GetDC(Some(dialog.hwnd)) };
        if hdc.is_invalid() {
            return None;
        }
        let summary_h = measure(hdc, dialog.fonts.bold, &dialog.texts[0], text_w);
        let reason_h = measure(hdc, dialog.fonts.normal, &dialog.texts[1], text_w);
        let countdown_h = measure(hdc, dialog.fonts.normal, &dialog.texts[2], countdown_w);
        unsafe {
            let _ = ReleaseDC(Some(dialog.hwnd), hdc);
        }
        let row_h = countdown_h.max(m.btn_h);
        let client_h = 2 * m.margin + summary_h + reason_h + 2 * m.gap + row_h;
        Some(Layout {
            m,
            text_w,
            countdown_w,
            summary_h,
            reason_h,
            countdown_h,
            row_h,
            client_h,
        })
    }

    /// Height `text` needs in a `width`-wide column with `font`, word
    /// wrapping included (DrawText with DT_CALCRECT).
    fn measure(hdc: HDC, font: HFONT, text: &str, width: i32) -> i32 {
        let mut buffer: Vec<u16> = text.encode_utf16().collect();
        if buffer.is_empty() {
            buffer.push(u16::from(b' '));
        }
        let mut rect = RECT {
            left: 0,
            top: 0,
            right: width,
            bottom: 0,
        };
        unsafe {
            let previous = SelectObject(hdc, HGDIOBJ(font.0));
            DrawTextW(
                hdc,
                &mut buffer,
                &mut rect,
                DT_CALCRECT | DT_WORDBREAK | DT_NOPREFIX,
            );
            SelectObject(hdc, previous);
        }
        rect.bottom.max(0)
    }

    /// Place the children in the client area: texts at the top, the
    /// countdown and the buttons on one row at the bottom.
    fn apply_layout(dialog: &mut Dialog, dpi: u32) {
        let mut client = RECT::default();
        if unsafe { GetClientRect(dialog.hwnd, &mut client) }.is_err() {
            return;
        }
        let Some(layout) = measure_layout(dialog, dpi) else {
            return;
        };
        let (w, h) = (client.right - client.left, client.bottom - client.top);
        let m = layout.m;
        move_size(
            dialog.children.summary,
            m.margin,
            m.margin,
            layout.text_w,
            layout.summary_h,
        );
        move_size(
            dialog.children.reason,
            m.margin,
            m.margin + layout.summary_h + m.gap,
            layout.text_w,
            layout.reason_h,
        );
        let row_y = h - m.margin - layout.row_h;
        move_size(
            dialog.children.countdown,
            m.margin,
            row_y + (layout.row_h - layout.countdown_h) / 2,
            layout.countdown_w,
            layout.countdown_h,
        );
        let btn_y = row_y + (layout.row_h - m.btn_h) / 2;
        move_size(
            dialog.children.run_btn,
            w - m.margin - 2 * m.btn_w - m.gap,
            btn_y,
            m.btn_w,
            m.btn_h,
        );
        move_size(
            dialog.children.cancel_btn,
            w - m.margin - m.btn_w,
            btn_y,
            m.btn_w,
            m.btn_h,
        );
    }

    fn move_size(window: HWND, x: i32, y: i32, width: i32, height: i32) {
        unsafe {
            let _ = SetWindowPos(
                window,
                None,
                x,
                y,
                width.max(0),
                height.max(0),
                SWP_NOZORDER | SWP_NOACTIVATE,
            );
        }
    }

    fn window_style() -> WINDOW_STYLE {
        WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU
    }

    fn static_style() -> WINDOW_STYLE {
        // SS_LEFT (0) is the default static text style.
        WS_CHILD | WS_VISIBLE
    }

    fn button_style(default: bool) -> WINDOW_STYLE {
        let extra = if default {
            BS_DEFPUSHBUTTON
        } else {
            BS_PUSHBUTTON
        } as u32;
        WINDOW_STYLE((WS_CHILD | WS_VISIBLE | WS_TABSTOP).0 | extra)
    }

    fn create_children(instance: HINSTANCE, dialog: &Dialog) -> Result<Children, ()> {
        let parent = dialog.hwnd;
        let (bold, normal) = (dialog.fonts.bold, dialog.fonts.normal);
        let summary = child(
            instance,
            parent,
            "STATIC",
            &dialog.texts[0],
            static_style(),
            0,
            bold,
        )?;
        let reason = child(
            instance,
            parent,
            "STATIC",
            &dialog.texts[1],
            static_style(),
            0,
            normal,
        )?;
        let countdown = child(
            instance,
            parent,
            "STATIC",
            &dialog.texts[2],
            static_style(),
            0,
            normal,
        )?;
        let run_btn = child(
            instance,
            parent,
            "BUTTON",
            "&Run",
            button_style(false),
            ID_RUN,
            bold,
        )?;
        let cancel_btn = child(
            instance,
            parent,
            "BUTTON",
            "&Cancel",
            button_style(true),
            ID_CANCEL,
            normal,
        )?;
        Ok(Children {
            summary,
            reason,
            countdown,
            run_btn,
            cancel_btn,
        })
    }

    fn child(
        instance: HINSTANCE,
        parent: HWND,
        class: &str,
        text: &str,
        style: WINDOW_STYLE,
        id: usize,
        font: HFONT,
    ) -> Result<HWND, ()> {
        let class = wide(class);
        let text = wide(text);
        let window = unsafe {
            CreateWindowExW(
                WINDOW_EX_STYLE(0),
                PCWSTR(class.as_ptr()),
                PCWSTR(text.as_ptr()),
                style,
                0,
                0,
                10,
                10,
                Some(parent),
                Some(HMENU(id as *mut c_void)),
                Some(instance),
                None,
            )
        }
        .map_err(|_| ())?;
        set_font(window, font);
        Ok(window)
    }

    fn set_font(window: HWND, font: HFONT) {
        unsafe {
            let _ = SendMessageW(
                window,
                WM_SETFONT,
                Some(WPARAM(font.0 as usize)),
                Some(LPARAM(1)),
            );
        }
    }

    fn delete_fonts(dialog: &mut Dialog) {
        if dialog.fonts.owned {
            unsafe {
                let _ = DeleteObject(HGDIOBJ(dialog.fonts.normal.0));
                let _ = DeleteObject(HGDIOBJ(dialog.fonts.bold.0));
            }
            dialog.fonts.owned = false;
        }
    }

    /// The system message font at `dpi` (and its bold twin). Falls back to
    /// the stock GUI font when the system has none; stock fonts are never
    /// deleted.
    fn create_fonts(dpi: u32) -> Fonts {
        let normal = message_font(dpi, false);
        let bold = message_font(dpi, true);
        if let (Some(normal), Some(bold)) = (normal, bold) {
            return Fonts {
                normal,
                bold,
                owned: true,
            };
        }
        if let Some(font) = normal {
            let _ = unsafe { DeleteObject(HGDIOBJ(font.0)) };
        }
        if let Some(font) = bold {
            let _ = unsafe { DeleteObject(HGDIOBJ(font.0)) };
        }
        let stock = unsafe { GetStockObject(DEFAULT_GUI_FONT) };
        Fonts {
            normal: HFONT(stock.0),
            bold: HFONT(stock.0),
            owned: false,
        }
    }

    fn message_font(dpi: u32, bold: bool) -> Option<HFONT> {
        unsafe {
            let mut settings = NONCLIENTMETRICSW {
                cbSize: size_of::<NONCLIENTMETRICSW>() as u32,
                ..Default::default()
            };
            SystemParametersInfoW(
                SPI_GETNONCLIENTMETRICS,
                settings.cbSize,
                Some(&mut settings as *mut NONCLIENTMETRICSW as *mut c_void),
                Default::default(),
            )
            .ok()?;
            let mut font = settings.lfMessageFont;
            let system_dpi = GetDpiForSystem().max(1);
            font.lfHeight = font.lfHeight * dpi as i32 / system_dpi as i32;
            if bold {
                font.lfWeight = 700; // FW_BOLD
            }
            let font = CreateFontIndirectW(&font);
            (!font.is_invalid()).then_some(font)
        }
    }

    fn window_dpi(hwnd: HWND) -> u32 {
        let dpi = unsafe { GetDpiForWindow(hwnd) };
        if dpi == 0 {
            96
        } else {
            dpi
        }
    }

    fn replace_fonts(dialog: &mut Dialog, dpi: u32) {
        delete_fonts(dialog);
        dialog.fonts = create_fonts(dpi);
        set_font(dialog.children.summary, dialog.fonts.bold);
        set_font(dialog.children.reason, dialog.fonts.normal);
        set_font(dialog.children.countdown, dialog.fonts.normal);
        set_font(dialog.children.run_btn, dialog.fonts.bold);
        set_font(dialog.children.cancel_btn, dialog.fonts.normal);
    }

    fn wide(text: &str) -> Vec<u16> {
        text.encode_utf16().chain(std::iter::once(0)).collect()
    }

    fn register_class(instance: HINSTANCE) -> Result<(), ()> {
        let class = wide(CLASS_NAME);
        let cursor = unsafe { LoadCursorW(None, IDC_ARROW) }.unwrap_or_default();
        let class_info = WNDCLASSW {
            lpfnWndProc: Some(wnd_proc),
            hInstance: instance,
            hCursor: cursor,
            hbrBackground: unsafe { GetSysColorBrush(COLOR_WINDOW) },
            lpszClassName: PCWSTR(class.as_ptr()),
            ..Default::default()
        };
        if unsafe { RegisterClassW(&class_info) } == 0
            && unsafe { GetLastError() } != ERROR_CLASS_ALREADY_EXISTS
        {
            return Err(());
        }
        Ok(())
    }

    /// The work area (monitor bounds minus the taskbar) of the monitor with
    /// the foreground window, else of the monitor with the cursor, plus the
    /// foreground window's rect as the anchor to place the pill near.
    fn placement_area() -> Option<([i32; 4], Option<[i32; 4]>)> {
        unsafe {
            let anchor = GetForegroundWindow();
            let monitor = if !anchor.is_invalid() {
                MonitorFromWindow(anchor, MONITOR_DEFAULTTONEAREST)
            } else {
                let mut cursor = POINT::default();
                GetCursorPos(&mut cursor).ok()?;
                MonitorFromPoint(cursor, MONITOR_DEFAULTTONEAREST)
            };
            let work = work_area(monitor)?;
            let anchor_rect = if anchor.is_invalid() {
                None
            } else {
                let mut rect = RECT::default();
                (GetWindowRect(anchor, &mut rect).is_ok()
                    && rect.right > rect.left
                    && rect.bottom > rect.top)
                    .then_some([rect.left, rect.top, rect.right, rect.bottom])
            };
            Some((work, anchor_rect))
        }
    }

    fn work_area(monitor: HMONITOR) -> Option<[i32; 4]> {
        let mut info = MONITORINFO {
            cbSize: size_of::<MONITORINFO>() as u32,
            ..Default::default()
        };
        if !unsafe { GetMonitorInfoW(monitor, &mut info) }.as_bool() {
            return None;
        }
        let work = info.rcWork;
        Some([work.left, work.top, work.right, work.bottom])
    }

    /// Pull the window back into its monitor's work area.
    fn clamp_window(hwnd: HWND) {
        let mut rect = RECT::default();
        if unsafe { GetWindowRect(hwnd, &mut rect) }.is_err() {
            return;
        }
        let monitor = unsafe { MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST) };
        let Some(work) = work_area(monitor) else {
            return;
        };
        let [l, t, r, b] = clamp_to_work_area([rect.left, rect.top, rect.right, rect.bottom], work);
        unsafe {
            let _ = SetWindowPos(hwnd, None, l, t, r - l, b - t, SWP_NOZORDER | SWP_NOACTIVATE);
        }
    }

    fn create_window(instance: HINSTANCE, raw: *mut Dialog) -> Result<HWND, ()> {
        let class = wide(CLASS_NAME);
        let title = wide(TITLE);
        let provisional = metrics(96);
        unsafe {
            CreateWindowExW(
                WS_EX_TOPMOST,
                PCWSTR(class.as_ptr()),
                PCWSTR(title.as_ptr()),
                window_style(),
                CW_USEDEFAULT,
                CW_USEDEFAULT,
                provisional.width,
                provisional.width / 2,
                None,
                None,
                Some(instance),
                Some(raw as *const c_void),
            )
        }
        .map_err(|_| ())
    }

    fn show(request: &ConfirmRequest, timeout: Duration) -> Action {
        let Ok(module) = (unsafe { GetModuleHandleW(None) }) else {
            return Action::Failed;
        };
        let instance = HINSTANCE(module.0);
        if register_class(instance).is_err() {
            return Action::Failed;
        }
        let mut dialog = Box::new(Dialog::new(request, timeout));
        let raw: *mut Dialog = &mut *dialog;
        let Ok(hwnd) = create_window(instance, raw) else {
            return Action::Failed;
        };
        // From here on the guard owns the window: every exit path — early
        // error, decision, message loop failure or panic — destroys it.
        let guard = DestroyGuard { hwnd, raw };

        let dpi = window_dpi(hwnd);
        dialog.fonts = create_fonts(dpi);
        let Some(layout) = measure_layout(&dialog, dpi) else {
            return Action::Failed;
        };
        let Some((work, anchor)) = placement_area() else {
            return Action::Failed;
        };
        // Size the window so the text fits, then place it fully on screen.
        let mut outer = RECT {
            left: 0,
            top: 0,
            right: layout.m.width,
            bottom: layout.client_h,
        };
        if unsafe { AdjustWindowRectEx(&mut outer, window_style(), false, WS_EX_TOPMOST) }.is_err() {
            return Action::Failed;
        }
        let [l, t, r, b] = place(
            [outer.right - outer.left, outer.bottom - outer.top],
            anchor,
            work,
        );
        unsafe {
            let _ = SetWindowPos(hwnd, Some(HWND_TOPMOST), l, t, r - l, b - t, SWP_NOACTIVATE);
        }
        let Ok(children) = create_children(instance, &dialog) else {
            return Action::Failed;
        };
        dialog.children = children;
        apply_layout(&mut dialog, dpi);

        let timer = unsafe { SetTimer(Some(hwnd), TIMER_ID, TICK_MS, None) };
        if timer == 0 {
            return Action::Failed;
        }
        dialog.timer = timer;

        unsafe {
            let _ = ShowWindow(hwnd, SW_SHOW);
            let _ = SetForegroundWindow(hwnd);
            // Focus the safe choice: a stray Enter must never approve a risky
            // command, so the default button is Cancel and it holds the focus.
            let _ = SetFocus(Some(dialog.children.cancel_btn));
        }

        pump(raw, hwnd);

        drop(guard);
        dialog.action
    }

    /// The modal loop: every message this thread receives goes through here
    /// until the human decides, the countdown runs out, or the window goes
    /// away. Returns as soon as the dialog closes.
    fn pump(raw: *mut Dialog, hwnd: HWND) {
        let mut msg = MSG::default();
        loop {
            let result = unsafe { GetMessageW(&mut msg, None, 0, 0) };
            if result.0 == 0 {
                return; // WM_QUIT: nothing was approved
            }
            if result.0 == -1 {
                return; // the message loop broke: nothing was approved
            }
            if msg.message == WM_KEYDOWN && msg.wParam.0 == usize::from(VK_ESCAPE.0) {
                finish(raw, hwnd, Action::Escape);
                return;
            }
            if !unsafe { IsDialogMessageW(hwnd, &msg) }.as_bool() {
                unsafe {
                    let _ = TranslateMessage(&msg);
                    DispatchMessageW(&msg);
                }
            }
            let dialog = unsafe { &*raw };
            if dialog.finished || dialog.destroyed {
                return;
            }
        }
    }

    /// Record the decision and close the window. Only the first decision
    /// counts; closing is what ends the modal loop.
    fn finish(raw: *mut Dialog, hwnd: HWND, action: Action) {
        let dialog = unsafe { &mut *raw };
        if dialog.finished || dialog.destroyed {
            return;
        }
        dialog.finished = true;
        dialog.action = action;
        let _ = unsafe { DestroyWindow(hwnd) };
    }

    fn tick(raw: *mut Dialog, hwnd: HWND) {
        let dialog = unsafe { &mut *raw };
        let remaining = dialog.deadline.saturating_duration_since(Instant::now());
        if remaining.is_zero() {
            finish(raw, hwnd, Action::Timeout);
            return;
        }
        dialog.texts[2] = countdown_text(remaining);
        let text = wide(&dialog.texts[2]);
        let _ = unsafe { SetWindowTextW(dialog.children.countdown, PCWSTR(text.as_ptr())) };
    }

    /// The monitor moved the window to another dpi: take the suggested rect,
    /// rebuild the fonts and re-lay out the children at the new scale.
    fn dpi_changed(raw: *mut Dialog, hwnd: HWND, wparam: WPARAM, lparam: LPARAM) {
        let suggested = unsafe { &*(lparam.0 as *const RECT) };
        unsafe {
            let _ = SetWindowPos(
                hwnd,
                None,
                suggested.left,
                suggested.top,
                suggested.right - suggested.left,
                suggested.bottom - suggested.top,
                SWP_NOZORDER | SWP_NOACTIVATE,
            );
        }
        let dialog = unsafe { &mut *raw };
        replace_fonts(dialog, (wparam.0 as u32).clamp(48, 768));
        apply_layout(dialog, window_dpi(hwnd));
        clamp_window(hwnd);
    }

    /// The window is gone: kill the timer and release the fonts.
    fn cleanup(raw: *mut Dialog) {
        let dialog = unsafe { &mut *raw };
        if dialog.timer != 0 {
            let _ = unsafe { KillTimer(Some(dialog.hwnd), dialog.timer) };
            dialog.timer = 0;
        }
        delete_fonts(dialog);
        dialog.destroyed = true;
    }

    /// Destroys the window on every exit path, including an unwinding one,
    /// so a panic cannot leave the pill behind.
    struct DestroyGuard {
        hwnd: HWND,
        raw: *mut Dialog,
    }

    impl Drop for DestroyGuard {
        fn drop(&mut self) {
            let dialog = unsafe { &mut *self.raw };
            if !dialog.destroyed {
                // Left without a decision: nothing was approved.
                dialog.finished = true;
                dialog.action = Action::Failed;
                let _ = unsafe { DestroyWindow(self.hwnd) };
            }
        }
    }

    unsafe extern "system" fn wnd_proc(
        hwnd: HWND,
        msg: u32,
        wparam: WPARAM,
        lparam: LPARAM,
    ) -> LRESULT {
        if msg == WM_NCCREATE {
            let create = unsafe { &*(lparam.0 as *const CREATESTRUCTW) };
            let raw = create.lpCreateParams as *mut Dialog;
            unsafe {
                SetWindowLongPtrW(hwnd, GWLP_USERDATA, raw as isize);
                (*raw).hwnd = hwnd;
            }
            return LRESULT(1);
        }
        let raw = unsafe { GetWindowLongPtrW(hwnd, GWLP_USERDATA) } as *mut Dialog;
        if raw.is_null() {
            return unsafe { DefWindowProcW(hwnd, msg, wparam, lparam) };
        }
        match msg {
            WM_COMMAND => {
                match wparam.0 & 0xFFFF {
                    ID_RUN => finish(raw, hwnd, Action::Run),
                    ID_CANCEL => finish(raw, hwnd, Action::Cancel),
                    _ => {}
                }
                LRESULT(0)
            }
            WM_TIMER => {
                if wparam.0 == unsafe { (*raw).timer } {
                    tick(raw, hwnd);
                }
                LRESULT(0)
            }
            WM_CLOSE => {
                finish(raw, hwnd, Action::Close);
                LRESULT(0)
            }
            WM_DPICHANGED => {
                dpi_changed(raw, hwnd, wparam, lparam);
                LRESULT(0)
            }
            WM_DESTROY => {
                cleanup(raw);
                LRESULT(0)
            }
            _ => unsafe { DefWindowProcW(hwnd, msg, wparam, lparam) },
        }
    }
}

#[cfg(not(windows))]
mod sys {
    use std::time::Duration;

    use freefall_client_core::protocol::ConfirmRequest;

    use super::Action;

    /// No Windows, no dialog to show: deny.
    pub(super) fn run(_request: &ConfirmRequest, _timeout: Duration) -> Action {
        Action::Failed
    }
}

// ---------------------------------------------------------------- tests

#[cfg(test)]
mod tests {
    use super::*;

    fn request() -> ConfirmRequest {
        ConfirmRequest {
            confirm_id: "k1".into(),
            cmd_id: Some("c1".into()),
            summary: "press return (send)".into(),
            countdown_s: 60.0,
        }
    }

    #[test]
    fn only_run_approves_and_every_other_path_denies() {
        assert!(approves(Action::Run));
        for action in [
            Action::Cancel,
            Action::Escape,
            Action::Close,
            Action::Timeout,
            Action::Failed,
        ] {
            assert!(!approves(action), "{action:?} must deny");
        }
    }

    #[test]
    fn the_countdown_rounds_up_and_reads_clearly() {
        assert_eq!(countdown_secs(Duration::ZERO), 0);
        assert_eq!(countdown_secs(Duration::from_millis(1)), 1);
        assert_eq!(countdown_secs(Duration::from_millis(29_500)), 30);
        assert_eq!(countdown_secs(Duration::from_secs(30)), 30);
        assert_eq!(countdown_label(30), "Auto-deny in 30 s");
        assert_eq!(countdown_label(0), "Auto-deny in 0 s");
    }

    #[test]
    fn the_timeout_is_the_brains_within_sane_bounds() {
        let fallback = DEFAULT_TIMEOUT;
        assert_eq!(timeout_for(60.0, fallback), Duration::from_secs(60));
        assert_eq!(timeout_for(2.5, fallback), Duration::from_millis(2_500));
        // No usable countdown from the brain: the fallback.
        assert_eq!(timeout_for(0.0, fallback), fallback);
        assert_eq!(timeout_for(-3.0, fallback), fallback);
        assert_eq!(timeout_for(f64::NAN, fallback), fallback);
        assert_eq!(timeout_for(f64::INFINITY, fallback), fallback);
        // Too fast to read, or absurdly long: the sane bounds.
        assert_eq!(timeout_for(0.2, fallback), MIN_TIMEOUT);
        assert_eq!(timeout_for(100_000.0, fallback), MAX_TIMEOUT);
        assert_eq!(timeout_for(0.0, Duration::ZERO), MIN_TIMEOUT);
    }

    #[test]
    fn rects_stay_inside_the_work_area() {
        let work = [0, 0, 1920, 1040];
        // Only moves; size never changes.
        assert_eq!(
            clamp_to_work_area([1800, 900, 2000, 1100], work),
            [1720, 840, 1920, 1040]
        );
        assert_eq!(
            clamp_to_work_area([-50, -50, 150, 150], work),
            [0, 0, 200, 200]
        );
        assert_eq!(
            clamp_to_work_area([100, 100, 500, 400], work),
            [100, 100, 500, 400],
            "already inside"
        );
        // Bigger than the work area in both axes: shrunk and aligned.
        assert_eq!(
            clamp_to_work_area([500, 500, 3000, 2000], work),
            [0, 0, 1920, 1040]
        );
        // A monitor with a negative origin.
        let work = [-1920, 0, -1, 1040];
        assert_eq!(
            clamp_to_work_area([-100, 100, 100, 300], work),
            [-201, 100, -1, 300]
        );
    }

    #[test]
    fn the_pill_sits_near_the_foreground_window_and_fully_on_screen() {
        let work = [0, 0, 1920, 1040];
        // No foreground window: centred in the work area.
        assert_eq!(place([400, 200], None, work), [760, 420, 1160, 620]);
        // A foreground window: centred over it.
        assert_eq!(
            place([400, 200], Some([100, 100, 500, 400]), work),
            [100, 150, 500, 350]
        );
        // An anchor at the screen edge: the pill moves fully on screen.
        assert_eq!(
            place([400, 200], Some([1600, 900, 1900, 1030]), work),
            [1520, 840, 1920, 1040]
        );
    }

    #[test]
    fn the_body_names_the_command_and_the_reason() {
        let [summary, reason] = body_lines(&request());
        assert_eq!(summary, "press return (send)");
        assert_eq!(
            reason,
            "Command c1 needs your approval before Freefall runs it."
        );
        let [summary, reason] = body_lines(&ConfirmRequest {
            cmd_id: None,
            ..request()
        });
        assert_eq!(summary, "press return (send)");
        assert_eq!(
            reason,
            "This command needs your approval before Freefall runs it."
        );
    }
}

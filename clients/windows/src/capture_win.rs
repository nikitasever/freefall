//! Windows.Graphics.Capture frames for monitors and target-owned windows.
//! Private frames are composed from the target's windows onto a black canvas;
//! the desktop is never used as a fallback.

use std::cell::RefCell;
use std::collections::HashMap;
use std::ffi::c_void;
use std::mem::size_of;
use std::ptr;
use std::sync::{Arc, Condvar, Mutex};
use std::time::{Duration, Instant};

use freefall_client_core::backend::{Capture, Frame};
use freefall_client_core::privacy::{CapturePlan, WindowInfo};
use freefall_client_core::protocol::DisplayInfo;
use windows::Foundation::TypedEventHandler;
use windows::Graphics::Capture::{
    Direct3D11CaptureFrame, Direct3D11CaptureFramePool, GraphicsCaptureAccessKind,
    GraphicsCaptureItem, GraphicsCaptureSession,
};
use windows::Graphics::DirectX::Direct3D11::IDirect3DDevice;
use windows::Graphics::DirectX::DirectXPixelFormat;
use windows::Graphics::SizeInt32;
use windows::Win32::Foundation::{HGLOBAL, LPARAM, RECT};
use windows::Win32::Graphics::Direct3D::{D3D_DRIVER_TYPE_HARDWARE, D3D_FEATURE_LEVEL};
use windows::Win32::Graphics::Direct3D11::{
    D3D11_CPU_ACCESS_READ, D3D11_CREATE_DEVICE_BGRA_SUPPORT, D3D11_MAP_READ,
    D3D11_MAPPED_SUBRESOURCE, D3D11_SDK_VERSION, D3D11_TEXTURE2D_DESC, D3D11_USAGE_STAGING,
    D3D11CreateDevice, ID3D11Device, ID3D11DeviceContext, ID3D11Texture2D,
};
use windows::Win32::Graphics::Dxgi::Common::{DXGI_FORMAT_B8G8R8A8_UNORM, DXGI_SAMPLE_DESC};
use windows::Win32::Graphics::Gdi::{
    EnumDisplayMonitors, GetMonitorInfoW, HDC, HMONITOR, MONITORINFO,
};
use windows::Win32::Graphics::Imaging::{
    CLSID_WICImagingFactory, GUID_ContainerFormatJpeg, GUID_WICPixelFormat24bppBGR,
    IWICImagingFactory, WICBitmapEncoderNoCache,
};
use windows::Win32::System::Com::StructuredStorage::CreateStreamOnHGlobal;
use windows::Win32::System::Com::{
    CLSCTX_INPROC_SERVER, COINIT_MULTITHREADED, CoCreateInstance, CoInitializeEx, STATFLAG_NONAME,
    STATSTG, STREAM_SEEK_SET,
};
use windows::Win32::System::WinRT::Direct3D11::{
    CreateDirect3D11DeviceFromDXGIDevice, IDirect3DDxgiInterfaceAccess,
};
use windows::Win32::System::WinRT::Graphics::Capture::IGraphicsCaptureItemInterop;
use windows::Win32::System::WinRT::RoGetActivationFactory;
use windows::core::{BOOL, GUID, HRESULT, HSTRING, IUnknown, Interface, factory};

use crate::{capture::composite, wnd};

const MAX_PIXELS: u64 = 64_000_000;
const FRAME_TIMEOUT: Duration = Duration::from_secs(5);

/// Fast sampled FNV-1a checksum over BGRA pixels (stride 8 pixels = ~0.15 ms @ 1080p).
/// Lets unchanged static frames reuse cached JPEG bytes without re-running WIC encoding.
fn frame_digest(bgra: &[u8]) -> u64 {
    let mut hash: u64 = 0xcbf29ce484222325;
    let step = 32; // 8 BGRA pixels
    let mut i = 0;
    while i + 4 <= bgra.len() {
        let word = u32::from_ne_bytes([bgra[i], bgra[i + 1], bgra[i + 2], bgra[i + 3]]);
        hash ^= u64::from(word);
        hash = hash.wrapping_mul(0x100000001b3);
        i += step;
    }
    hash ^= bgra.len() as u64;
    hash.wrapping_mul(0x100000001b3)
}

#[derive(Clone, Copy)]
struct Monitor {
    handle: HMONITOR,
    bounds: [i32; 4],
}

unsafe extern "system" fn collect_monitor(
    monitor: HMONITOR,
    _dc: HDC,
    _rect: *mut RECT,
    data: LPARAM,
) -> BOOL {
    let monitors = unsafe { &mut *(data.0 as *mut Vec<Monitor>) };
    let mut info = MONITORINFO {
        cbSize: size_of::<MONITORINFO>() as u32,
        ..Default::default()
    };
    if unsafe { GetMonitorInfoW(monitor, &mut info) }.as_bool() {
        let r = info.rcMonitor;
        monitors.push(Monitor {
            handle: monitor,
            bounds: [r.left, r.top, r.right, r.bottom],
        });
    }
    BOOL(1)
}

fn monitors() -> Vec<Monitor> {
    let mut out = Vec::new();
    unsafe {
        let _ = EnumDisplayMonitors(
            None,
            None,
            Some(collect_monitor),
            LPARAM(&mut out as *mut Vec<Monitor> as isize),
        );
    }
    out
}

fn valid_monitors() -> Vec<Monitor> {
    monitors()
        .into_iter()
        .filter(|m| m.bounds[2] > m.bounds[0] && m.bounds[3] > m.bounds[1])
        .collect()
}

fn bounds(monitor: Monitor) -> [f64; 4] {
    let [l, t, r, b] = monitor.bounds;
    [
        f64::from(l),
        f64::from(t),
        f64::from(r - l),
        f64::from(b - t),
    ]
}

fn checked_size(width: f64, height: f64) -> Result<(u32, u32), String> {
    if !width.is_finite() || !height.is_finite() || width < 1.0 || height < 1.0 {
        return Err("capture: invalid frame dimensions".into());
    }
    let width = width.round() as u64;
    let height = height.round() as u64;
    if width > u64::from(u32::MAX)
        || height > u64::from(u32::MAX)
        || width
            .checked_mul(height)
            .is_none_or(|pixels| pixels > MAX_PIXELS)
    {
        return Err("capture: frame exceeds the pixel limit".into());
    }
    Ok((width as u32, height as u32))
}

fn hr(context: &str, error: windows::core::Error) -> String {
    format!("capture: {context}: {}", error.message())
}

/// Request Windows Graphics Capture borderless access via raw WinRT COM so
/// we don't need to add `Security_Authorization_AppCapabilityAccess` and
/// recompile the `windows` crate. Returns `true` when `Allowed (4)`.
fn request_borderless_capture() -> bool {
    const CLASS_NAME: &str = "Windows.Graphics.Capture.GraphicsCaptureAccess";
    const IID_STATICS: GUID = GUID::from_u128(0x743ed370_06ec_5040_a58a_901f0f757095);
    const IID_ASYNC_INFO: GUID = GUID::from_u128(0x00000036_0000_0000_c000_000000000046);
    const STATUS_STARTED: i32 = 0;
    const STATUS_COMPLETED: i32 = 1;
    const ACCESS_ALLOWED: i32 = 4;

    unsafe {
        let class = HSTRING::from(CLASS_NAME);
        let Ok(factory_unk) = RoGetActivationFactory::<IUnknown>(&class) else {
            eprintln!("capture: GraphicsCaptureAccess factory unavailable");
            return false;
        };
        let mut raw_factory: *mut c_void = ptr::null_mut();
        if factory_unk.query(&IID_STATICS, &mut raw_factory).is_err() || raw_factory.is_null() {
            eprintln!("capture: IGraphicsCaptureAccessStatics unavailable");
            return false;
        }
        let statics = IUnknown::from_raw(raw_factory);
        let vtbl = *(statics.as_raw() as *const *const usize);
        let request_fn: unsafe extern "system" fn(
            *mut c_void,
            GraphicsCaptureAccessKind,
            *mut *mut c_void,
        ) -> HRESULT = std::mem::transmute(*vtbl.add(6));
        let mut raw_op: *mut c_void = ptr::null_mut();
        let res = request_fn(statics.as_raw(), GraphicsCaptureAccessKind::Borderless, &mut raw_op);
        if res.is_err() || raw_op.is_null() {
            eprintln!("capture: RequestAccessAsync(Borderless) failed: {}", res.message());
            return false;
        }
        let op = IUnknown::from_raw(raw_op);
        let mut raw_info: *mut c_void = ptr::null_mut();
        if op.query(&IID_ASYNC_INFO, &mut raw_info).is_err() || raw_info.is_null() {
            eprintln!("capture: borderless IAsyncInfo unavailable");
            return false;
        }
        let info = IUnknown::from_raw(raw_info);
        let info_vtbl = *(info.as_raw() as *const *const usize);
        let status_fn: unsafe extern "system" fn(*mut c_void, *mut i32) -> HRESULT =
            std::mem::transmute(*info_vtbl.add(7));
        let close_fn: unsafe extern "system" fn(*mut c_void) -> HRESULT =
            std::mem::transmute(*info_vtbl.add(10));
        let deadline = Instant::now() + Duration::from_secs(2);
        let mut status: i32 = STATUS_STARTED;
        loop {
            let sres = status_fn(info.as_raw(), &mut status);
            if sres.is_err() || status != STATUS_STARTED || Instant::now() >= deadline {
                break;
            }
            std::thread::sleep(Duration::from_millis(5));
        }
        if status != STATUS_COMPLETED {
            let _ = close_fn(info.as_raw());
            eprintln!("capture: borderless access did not complete (status={status})");
            return false;
        }
        let op_vtbl = *(op.as_raw() as *const *const usize);
        let get_results_fn: unsafe extern "system" fn(*mut c_void, *mut i32) -> HRESULT =
            std::mem::transmute(*op_vtbl.add(8));
        let mut access_status: i32 = 0;
        let rres = get_results_fn(op.as_raw(), &mut access_status);
        let _ = close_fn(info.as_raw());
        if rres.is_err() {
            eprintln!("capture: borderless GetResults failed: {}", rres.message());
            return false;
        }
        if access_status != ACCESS_ALLOWED {
            eprintln!("capture: borderless access denied (status={access_status})");
            return false;
        }
        true
    }
}

fn disable_capture_border(session: &GraphicsCaptureSession, borderless_allowed: bool) {
    if !borderless_allowed {
        return;
    }
    if let Err(error) = session.SetIsBorderRequired(false) {
        eprintln!("capture: SetIsBorderRequired(false) failed: {}", error.message());
    }
}

fn read_frame(
    device: &ID3D11Device,
    context: &ID3D11DeviceContext,
    frame: Direct3D11CaptureFrame,
    width: u32,
    height: u32,
) -> Result<(u32, u32, Vec<u8>), String> {
    let surface = frame.Surface().map_err(|e| hr("get captured surface", e))?;
    let access: IDirect3DDxgiInterfaceAccess = surface
        .cast()
        .map_err(|e| hr("query captured surface", e))?;
    let texture: ID3D11Texture2D =
        unsafe { access.GetInterface() }.map_err(|e| hr("get captured D3D texture", e))?;
    let mut desc = D3D11_TEXTURE2D_DESC::default();
    unsafe { texture.GetDesc(&mut desc) };
    if desc.Width != width || desc.Height != height || desc.Format != DXGI_FORMAT_B8G8R8A8_UNORM {
        return Err("capture: unexpected Windows.Graphics.Capture surface format or size".into());
    }
    let staging_desc = D3D11_TEXTURE2D_DESC {
        Width: width,
        Height: height,
        MipLevels: 1,
        ArraySize: 1,
        Format: DXGI_FORMAT_B8G8R8A8_UNORM,
        SampleDesc: DXGI_SAMPLE_DESC {
            Count: 1,
            Quality: 0,
        },
        Usage: D3D11_USAGE_STAGING,
        BindFlags: 0,
        CPUAccessFlags: D3D11_CPU_ACCESS_READ.0 as u32,
        MiscFlags: 0,
    };
    let mut staging = None;
    unsafe { device.CreateTexture2D(&staging_desc, None, Some(&mut staging)) }
        .map_err(|e| hr("create readback texture", e))?;
    let staging = staging.ok_or("capture: D3D11 returned no readback texture")?;
    unsafe { context.CopyResource(&staging, &texture) };
    let mut mapped = D3D11_MAPPED_SUBRESOURCE::default();
    unsafe { context.Map(&staging, 0, D3D11_MAP_READ, 0, Some(&mut mapped)) }
        .map_err(|e| hr("map readback texture", e))?;
    let result = (|| {
        let stride = (width as usize)
            .checked_mul(4)
            .ok_or("capture: frame stride overflow")?;
        if (mapped.RowPitch as usize) < stride || mapped.pData.is_null() {
            return Err("capture: invalid D3D11 readback layout".into());
        }
        let mut pixels = vec![0u8; stride * height as usize];
        for row in 0..height as usize {
            unsafe {
                ptr::copy_nonoverlapping(
                    (mapped.pData as *const u8).add(row * mapped.RowPitch as usize),
                    pixels.as_mut_ptr().add(row * stride),
                    stride,
                );
            }
        }
        Ok(pixels)
    })();
    unsafe { context.Unmap(&staging, 0) };
    frame.Close().map_err(|e| hr("close captured frame", e))?;
    result.map(|pixels| (width, height, pixels))
}

fn wait_for_frame(
    pool: &Direct3D11CaptureFramePool,
    signal: &Arc<(Mutex<bool>, Condvar)>,
    timeout: Duration,
) -> Result<Direct3D11CaptureFrame, String> {
    let deadline = Instant::now() + timeout;
    let mut last_frame_error = None;
    loop {
        let (ready, wake) = &**signal;
        let guard = ready
            .lock()
            .map_err(|_| "capture: frame wait lock poisoned")?;
        let remaining = deadline.saturating_duration_since(Instant::now());
        if remaining.is_zero() {
            let message = last_frame_error.unwrap_or_else(|| {
                "timed out waiting for a Windows.Graphics.Capture frame".into()
            });
            return Err(format!("capture: {message}"));
        }
        let (mut ready, wait) = wake
            .wait_timeout_while(guard, remaining, |ready| !*ready)
            .map_err(|_| "capture: frame wait lock poisoned")?;
        if wait.timed_out() && !*ready {
            let message = last_frame_error.unwrap_or_else(|| {
                "timed out waiting for a Windows.Graphics.Capture frame".into()
            });
            return Err(format!("capture: {message}"));
        }
        *ready = false;
        drop(ready);
        match pool.TryGetNextFrame() {
            Ok(frame) => return Ok(frame),
            Err(error) if Instant::now() < deadline => {
                last_frame_error = Some(hr("get captured frame", error));
                continue;
            }
            Err(error) => return Err(hr("get captured frame", error)),
        }
    }
}

/// Persistent WGC session for a monitor so Windows never tears down/restarts
/// capture (and never flashes the screen border) on every frame poll.
struct MonitorCapture {
    item: GraphicsCaptureItem,
    pool: Direct3D11CaptureFramePool,
    session: GraphicsCaptureSession,
    token: i64,
    signal: Arc<(Mutex<bool>, Condvar)>,
    width: u32,
    height: u32,
    last: Option<(u32, u32, Vec<u8>)>,
}

impl MonitorCapture {
    fn start(
        winrt_device: &IDirect3DDevice,
        item: GraphicsCaptureItem,
        borderless_allowed: bool,
    ) -> Result<Self, String> {
        let size = item.Size().map_err(|e| hr("read capture item size", e))?;
        let (width, height) = checked_size(f64::from(size.Width), f64::from(size.Height))?;
        let pool = Direct3D11CaptureFramePool::CreateFreeThreaded(
            winrt_device,
            DirectXPixelFormat::B8G8R8A8UIntNormalized,
            2,
            SizeInt32 {
                Width: width as i32,
                Height: height as i32,
            },
        )
        .map_err(|e| hr("create frame pool", e))?;
        let session = pool
            .CreateCaptureSession(&item)
            .map_err(|e| hr("create capture session", e))?;
        disable_capture_border(&session, borderless_allowed);
        let signal = Arc::new((Mutex::new(false), Condvar::new()));
        let callback_signal = Arc::clone(&signal);
        let handler = TypedEventHandler::new(move |_, _| {
            let (ready, wake) = &*callback_signal;
            if let Ok(mut ready) = ready.lock() {
                *ready = true;
                wake.notify_one();
            }
            Ok(())
        });
        let token = pool
            .FrameArrived(&handler)
            .map_err(|e| hr("subscribe to frame arrival", e))?;
        if let Err(e) = session.StartCapture() {
            let _ = pool.RemoveFrameArrived(token);
            let _ = session.Close();
            let _ = pool.Close();
            return Err(hr("start capture", e));
        }
        Ok(Self {
            item,
            pool,
            session,
            token,
            signal,
            width,
            height,
            last: None,
        })
    }

    fn size_matches(&self) -> bool {
        let Ok(size) = self.item.Size() else {
            return false;
        };
        checked_size(f64::from(size.Width), f64::from(size.Height))
            .is_ok_and(|(w, h)| w == self.width && h == self.height)
    }

    fn latest_frame(&self) -> Option<Direct3D11CaptureFrame> {
        let mut latest = None;
        while let Ok(frame) = self.pool.TryGetNextFrame() {
            if let Some(prev) = latest.replace(frame) {
                let _ = prev.Close();
            }
        }
        if latest.is_some()
            && let Ok(mut ready) = self.signal.0.lock()
        {
            *ready = false;
        }
        latest
    }
}

impl Drop for MonitorCapture {
    fn drop(&mut self) {
        let _ = self.pool.RemoveFrameArrived(self.token);
        let _ = self.session.Close();
        let _ = self.pool.Close();
    }
}

pub struct WindowsCapture {
    device: ID3D11Device,
    context: ID3D11DeviceContext,
    winrt_device: IDirect3DDevice,
    wic: IWICImagingFactory,
    monitors: Vec<Monitor>,
    window_snapshot: RefCell<Vec<wnd::Window>>,
    borderless_allowed: bool,
    monitor_sessions: HashMap<isize, MonitorCapture>,
    last_encoded: Option<(u32, u32, Option<freefall_client_core::privacy::TargetBinding>, u64, Vec<u8>)>,
}

impl WindowsCapture {
    pub fn new() -> Result<Self, String> {
        wnd::dpi_aware();
        let monitors = valid_monitors();
        if monitors.is_empty() {
            return Err("capture: Windows reported no displays".into());
        }
        unsafe {
            let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
        }
        if !GraphicsCaptureSession::IsSupported()
            .map_err(|e| hr("check Windows.Graphics.Capture", e))?
        {
            return Err(
                "capture: Windows.Graphics.Capture is not supported on this Windows version".into(),
            );
        }
        unsafe {
            let mut device = None;
            let mut context = None;
            D3D11CreateDevice(
                None,
                D3D_DRIVER_TYPE_HARDWARE,
                Default::default(),
                D3D11_CREATE_DEVICE_BGRA_SUPPORT,
                None::<&[D3D_FEATURE_LEVEL]>,
                D3D11_SDK_VERSION,
                Some(&mut device),
                None,
                Some(&mut context),
            )
            .map_err(|e| hr("create D3D11 device", e))?;
            let device = device.ok_or("capture: D3D11 returned no device")?;
            let context = context.ok_or("capture: D3D11 returned no immediate context")?;
            let dxgi = device
                .cast::<windows::Win32::Graphics::Dxgi::IDXGIDevice>()
                .map_err(|e| hr("query DXGI device", e))?;
            let winrt_device = CreateDirect3D11DeviceFromDXGIDevice(&dxgi)
                .and_then(|d| d.cast::<IDirect3DDevice>())
                .map_err(|e| hr("create WinRT D3D device", e))?;
            let wic = CoCreateInstance(&CLSID_WICImagingFactory, None, CLSCTX_INPROC_SERVER)
                .map_err(|e| hr("create WIC factory", e))?;
            let borderless_allowed = request_borderless_capture();
            Ok(Self {
                device,
                context,
                winrt_device,
                wic,
                monitors,
                window_snapshot: RefCell::new(Vec::new()),
                borderless_allowed,
                monitor_sessions: HashMap::new(),
                last_encoded: None,
            })
        }
    }

    fn item_for_window(&self, hwnd: isize) -> Result<GraphicsCaptureItem, String> {
        unsafe {
            factory::<GraphicsCaptureItem, IGraphicsCaptureItemInterop>()
                .and_then(|interop| {
                    interop.CreateForWindow(windows::Win32::Foundation::HWND(hwnd as *mut c_void))
                })
                .map_err(|e| hr("create window capture item", e))
        }
    }

    fn item_for_monitor(&self, monitor: HMONITOR) -> Result<GraphicsCaptureItem, String> {
        unsafe {
            factory::<GraphicsCaptureItem, IGraphicsCaptureItemInterop>()
                .and_then(|interop| interop.CreateForMonitor(monitor))
                .map_err(|e| hr("create monitor capture item", e))
        }
    }

    fn capture_monitor(&mut self, monitor: HMONITOR) -> Result<(u32, u32, Vec<u8>), String> {
        let key = monitor.0 as isize;
        let stale = self
            .monitor_sessions
            .get(&key)
            .is_some_and(|mc| !mc.size_matches());
        if stale {
            self.monitor_sessions.remove(&key);
        }
        if !self.monitor_sessions.contains_key(&key) {
            let item = self.item_for_monitor(monitor)?;
            let mc = MonitorCapture::start(&self.winrt_device, item, self.borderless_allowed)?;
            self.monitor_sessions.insert(key, mc);
        }
        let result = {
            let mc = self
                .monitor_sessions
                .get_mut(&key)
                .ok_or("capture: monitor session missing")?;
            if let Some(frame) = mc.latest_frame() {
                let data = read_frame(&self.device, &self.context, frame, mc.width, mc.height)?;
                mc.last = Some(data.clone());
                Ok(data)
            } else if let Some(cached) = mc.last.clone() {
                Ok(cached)
            } else {
                let frame = wait_for_frame(&mc.pool, &mc.signal, FRAME_TIMEOUT)?;
                let data = read_frame(&self.device, &self.context, frame, mc.width, mc.height)?;
                mc.last = Some(data.clone());
                Ok(data)
            }
        };
        if result.is_err() {
            self.monitor_sessions.remove(&key);
        }
        result
    }

    fn capture_item(&self, item: &GraphicsCaptureItem) -> Result<(u32, u32, Vec<u8>), String> {
        let size = item.Size().map_err(|e| hr("read capture item size", e))?;
        let (width, height) = checked_size(f64::from(size.Width), f64::from(size.Height))?;
        let pool = Direct3D11CaptureFramePool::CreateFreeThreaded(
            &self.winrt_device,
            DirectXPixelFormat::B8G8R8A8UIntNormalized,
            2,
            SizeInt32 {
                Width: width as i32,
                Height: height as i32,
            },
        )
        .map_err(|e| hr("create frame pool", e))?;
        let session = pool
            .CreateCaptureSession(item)
            .map_err(|e| hr("create capture session", e))?;
        disable_capture_border(&session, self.borderless_allowed);
        let signal = Arc::new((Mutex::new(false), Condvar::new()));
        let callback_signal = Arc::clone(&signal);
        let handler = TypedEventHandler::new(move |_, _| {
            let (ready, wake) = &*callback_signal;
            if let Ok(mut ready) = ready.lock() {
                *ready = true;
                wake.notify_one();
            }
            Ok(())
        });
        let token = pool
            .FrameArrived(&handler)
            .map_err(|e| hr("subscribe to frame arrival", e))?;
        if let Err(error) = session.StartCapture() {
            let _ = pool.RemoveFrameArrived(token);
            let _ = session.Close();
            let _ = pool.Close();
            return Err(hr("start capture", error));
        }
        let frame = wait_for_frame(&pool, &signal, FRAME_TIMEOUT);
        let _ = pool.RemoveFrameArrived(token);
        let _ = session.Close();
        let _ = pool.Close();
        read_frame(&self.device, &self.context, frame?, width, height)
    }

    fn jpeg(&self, width: u32, height: u32, bgra: &[u8]) -> Result<Vec<u8>, String> {
        unsafe {
            let pixel_count = (width as usize)
                .checked_mul(height as usize)
                .ok_or("capture: JPEG pixel count overflow")?;
            if bgra.len()
                != pixel_count
                    .checked_mul(4)
                    .ok_or("capture: JPEG input size overflow")?
            {
                return Err("capture: invalid BGRA buffer length".into());
            }
            let mut bgr = Vec::with_capacity(pixel_count * 3);
            for pixel in bgra.chunks_exact(4) {
                bgr.extend_from_slice(&pixel[..3]);
            }
            let stream = CreateStreamOnHGlobal(HGLOBAL::default(), true)
                .map_err(|e| hr("create JPEG stream", e))?;
            let encoder = self
                .wic
                .CreateEncoder(&GUID_ContainerFormatJpeg, ptr::null())
                .map_err(|e| hr("create JPEG encoder", e))?;
            encoder
                .Initialize(&stream, WICBitmapEncoderNoCache)
                .map_err(|e| hr("initialize JPEG encoder", e))?;
            let mut frame = None;
            let mut options = None;
            encoder
                .CreateNewFrame(&mut frame, &mut options)
                .map_err(|e| hr("create JPEG frame", e))?;
            let frame = frame.ok_or("capture: WIC returned no JPEG frame")?;
            frame
                .Initialize(options.as_ref())
                .map_err(|e| hr("initialize JPEG frame", e))?;
            frame
                .SetSize(width, height)
                .map_err(|e| hr("set JPEG dimensions", e))?;
            let mut format = GUID_WICPixelFormat24bppBGR;
            frame
                .SetPixelFormat(&mut format)
                .map_err(|e| hr("set JPEG pixel format", e))?;
            if format != GUID_WICPixelFormat24bppBGR {
                return Err("capture: WIC refused the BGR pixel format".into());
            }
            frame
                .WritePixels(
                    height,
                    width
                        .checked_mul(3)
                        .ok_or("capture: JPEG stride overflow")?,
                    &bgr,
                )
                .map_err(|e| hr("write JPEG pixels", e))?;
            frame.Commit().map_err(|e| hr("commit JPEG frame", e))?;
            encoder.Commit().map_err(|e| hr("commit JPEG", e))?;
            let mut stat = STATSTG::default();
            stream
                .Stat(&mut stat, STATFLAG_NONAME)
                .map_err(|e| hr("size JPEG", e))?;
            let size: usize = stat
                .cbSize
                .try_into()
                .map_err(|_| "capture: JPEG size overflow")?;
            if size == 0 || size > 256 * 1024 * 1024 {
                return Err("capture: invalid JPEG output size".into());
            }
            stream
                .Seek(0, STREAM_SEEK_SET, None)
                .map_err(|e| hr("rewind JPEG stream", e))?;
            let mut bytes = vec![0u8; size];
            let mut read = 0u32;
            stream
                .Read(bytes.as_mut_ptr().cast(), size as u32, Some(&mut read))
                .ok()
                .map_err(|e| hr("read JPEG stream", e))?;
            if read as usize != size {
                return Err("capture: incomplete JPEG output".into());
            }
            Ok(bytes)
        }
    }
}

impl Capture for WindowsCapture {
    fn displays(&self) -> Vec<DisplayInfo> {
        self.monitors
            .iter()
            .copied()
            .enumerate()
            .map(|(i, m)| {
                let [x, y, width, height] = bounds(m);
                DisplayInfo {
                    id: i as u32 + 1,
                    width_pt: width,
                    height_pt: height,
                    scale: 1.0,
                    origin: [x, y],
                }
            })
            .collect()
    }

    fn display_bounds(&self, display: u32) -> Option<[f64; 4]> {
        self.monitors
            .get(display.checked_sub(1)? as usize)
            .copied()
            .map(bounds)
    }

    fn windows(&self) -> Vec<WindowInfo> {
        let snapshot = wnd::list();
        let info = snapshot.iter().map(|w| w.info.clone()).collect();
        *self.window_snapshot.borrow_mut() = snapshot;
        info
    }

    fn grab(&mut self, display: u32, plan: &CapturePlan) -> Result<Frame, String> {
        let monitor = self
            .monitors
            .get(
                display
                    .checked_sub(1)
                    .ok_or("capture: invalid display id")? as usize,
            )
            .copied()
            .ok_or("capture: unknown display")?;
        let (width, height) = checked_size(plan.region[2], plan.region[3])?;
        let stride = (width as usize)
            .checked_mul(4)
            .ok_or("capture: frame stride overflow")?;
        let mut canvas = vec![
            0u8;
            stride
                .checked_mul(height as usize)
                .ok_or("capture: frame allocation overflow")?
        ];
        let owner = if plan.keep.is_none() {
            let (source_width, source_height, source) = self.capture_monitor(monitor.handle)?;
            let [x, y, w, h] = bounds(monitor);
            composite(
                &mut canvas,
                [width, height],
                plan.region,
                &source,
                [source_width, source_height],
                [x, y, w, h],
            )?;
            None
        } else {
            let windows = self.window_snapshot.borrow().clone();
            let mut captured_owner = None;
            let keep = plan
                .keep
                .as_deref()
                .ok_or("capture: private frame has no keep regions")?;
            let target = plan
                .target
                .ok_or("capture: private frame has no target binding")?;
            for w in windows.iter().rev().filter(|w| {
                w.info.on_screen
                    && crate::capture::kept_window(
                        w.info.owner,
                        w.info.rect,
                        target,
                        bounds(monitor),
                        keep,
                    )
            }) {
                if let Some(binding) = captured_owner
                    && binding != w.info.owner
                {
                    return Err(
                        "capture: private frame resolved to multiple process instances".into(),
                    );
                }
                captured_owner = Some(w.info.owner);
                let (source_width, source_height, source) =
                    self.capture_item(&self.item_for_window(w.hwnd)?)?;
                composite(
                    &mut canvas,
                    [width, height],
                    plan.region,
                    &source,
                    [source_width, source_height],
                    w.info.rect,
                )?;
            }
            Some(captured_owner.ok_or("capture: no matching target window")?)
        };
        let digest = frame_digest(&canvas);
        let jpeg = match &self.last_encoded {
            Some((cw, ch, co, cd, cached))
                if *cw == width && *ch == height && *co == owner && *cd == digest =>
            {
                cached.clone()
            }
            _ => {
                let encoded = self.jpeg(width, height, &canvas)?;
                self.last_encoded = Some((width, height, owner, digest, encoded.clone()));
                encoded
            }
        };
        Ok(Frame {
            jpeg,
            width,
            height,
            owner,
        })
    }
}

//! Live microphone capture through WASAPI.
//!
//! The default input device is opened in *shared* mode in the format the audio
//! engine already mixes, so nothing is claimed exclusively and other
//! applications keep working. Each captured buffer is downmixed to mono and the
//! whole recording is resampled once, through the same `freefall_client_core`
//! path a WAV file takes, so microphone and file input are indistinguishable to
//! the brain.
//!
//! Nothing here writes audio to disk or sends it anywhere: [`VoiceIn::record`]
//! hands the samples to the caller and stops. Callers that need to decide when
//! to stop themselves — push-to-talk, for example — use [`open_default`], a
//! streaming handle that drains whatever the engine has buffered and releases
//! the device on [`MicStream::close`] or drop.

use std::time::{Duration, Instant};

use windows::Win32::Foundation::PROPERTYKEY;
use windows::Win32::Media::Audio::{
    AUDCLNT_BUFFERFLAGS_SILENT, AUDCLNT_SHAREMODE_SHARED, DEVICE_STATE_ACTIVE,
    IAudioCaptureClient, IAudioClient, IMMDevice, IMMDeviceEnumerator, MMDeviceEnumerator,
    WAVEFORMATEX, eCapture, eConsole,
};
use windows::Win32::System::Com::StructuredStorage::PROPVARIANT;
use windows::Win32::System::Com::{
    CLSCTX_INPROC_SERVER, COINIT_MULTITHREADED, CoCreateInstance, CoInitializeEx, CoTaskMemFree,
    STGM_READ,
};
use windows::Win32::System::Variant::VT_LPWSTR;
use windows::core::GUID;

use freefall_client_core::audio;
use freefall_client_core::backend::{VoiceCapture, VoiceIn, VoiceStream};

/// Longest single recording, matching the brain's own audio limit.
pub const MAX_RECORD_SECONDS: u32 = 120;
/// Shortest useful request: enough for one sentence, too short for an accident.
pub const MIN_RECORD_SECONDS: u32 = 1;

const POLL_INTERVAL: Duration = Duration::from_millis(10);
const WAVE_FORMAT_PCM_TAG: u16 = 1;
const WAVE_FORMAT_IEEE_FLOAT_TAG: u16 = 3;
const WAVE_FORMAT_EXTENSIBLE: u16 = 0xFFFE;
/// `KSDATAFORMAT_SUBTYPE_PCM` and `KSDATAFORMAT_SUBTYPE_IEEE_FLOAT`, the two
/// sub-formats a shared-mode mix can carry.
const SUBTYPE_PCM: u128 = 0x0000_0001_0000_0010_8000_00aa_0038_9b71;
const SUBTYPE_IEEE_FLOAT: u128 = 0x0000_0003_0000_0010_8000_00aa_0038_9b71;
/// `PKEY_Device_FriendlyName`, written out so this crate needs no extra
/// Windows feature just to name a device.
const PKEY_DEVICE_FRIENDLY_NAME: PROPERTYKEY = PROPERTYKEY {
    fmtid: GUID::from_u128(0xa45c254e_df1c_4efd_8020_67d146a850e0),
    pid: 14,
};
/// `E_NOTFOUND`: Windows reports this when no capture endpoint exists at all.
const E_NOTFOUND: i32 = 0x80070490u32 as i32;

/// The sample layout of one capture format.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SampleKind {
    /// 32-bit IEEE float, the usual shared-mode mix.
    Float32,
    /// 32-bit signed PCM.
    Pcm32,
    /// 24-bit signed PCM, packed into three bytes.
    Pcm24,
    /// 16-bit signed PCM.
    Pcm16,
}

impl SampleKind {
    fn bytes(self) -> usize {
        match self {
            Self::Float32 | Self::Pcm32 => 4,
            Self::Pcm24 => 3,
            Self::Pcm16 => 2,
        }
    }
}

/// What the device's mix format actually is, after the format tag is resolved.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SourceFormat {
    pub kind: SampleKind,
    pub channels: u16,
    pub rate: u32,
}

impl SourceFormat {
    fn frame_bytes(&self) -> usize {
        self.kind.bytes() * usize::from(self.channels)
    }
}

/// WASAPI capture of the machine's default input device.
#[derive(Debug, Default, Clone, Copy)]
pub struct WasapiMic;

impl WasapiMic {
    pub fn new() -> Self {
        Self
    }
}

impl VoiceIn for WasapiMic {
    fn name(&self) -> &'static str {
        "wasapi"
    }

    fn inputs(&self) -> Vec<String> {
        capture_devices()
            .map(|devices| devices.into_iter().map(|(name, _)| name).collect())
            .unwrap_or_default()
    }

    fn record(&mut self, seconds: u32) -> Result<VoiceCapture, String> {
        let seconds = seconds.clamp(MIN_RECORD_SECONDS, MAX_RECORD_SECONDS);
        let (label, device) = default_capture_device()?;
        record_from(&device, &label, seconds)
    }

    fn record_until_released(
        &mut self,
        key: u32,
        max_seconds: u32,
    ) -> Result<VoiceCapture, String> {
        crate::pushtotalk::capture_until_released(key, max_seconds)
    }

    fn open_stream(&mut self) -> Result<Box<dyn VoiceStream>, String> {
        let stream = open_default()?;
        Ok(Box::new(StreamingMic {
            stream,
            pending: Vec::new(),
        }))
    }
}

/// Live streaming wrapper around [`MicStream`] producing 24 kHz PCM16 mono chunks.
struct StreamingMic {
    stream: MicStream,
    pending: Vec<f32>,
}

impl VoiceStream for StreamingMic {
    fn pull_24k_pcm(&mut self) -> Result<Vec<u8>, String> {
        let pulled = self.stream.pull()?;
        if !pulled.is_empty() {
            self.pending.extend_from_slice(&pulled);
        }
        let rate = self.stream.format().rate;
        let min_samples = (rate as usize / 50).max(160); // ~20 ms
        if self.pending.len() < min_samples {
            return Ok(Vec::new());
        }
        let samples = std::mem::take(&mut self.pending);
        audio::f32_to_24k_mono(&samples, 1, rate)
    }
}

/// The default input device, with the name Windows shows in Sound settings.
fn default_capture_device() -> Result<(String, IMMDevice), String> {
    let enumerator = device_enumerator()?;
    let device = unsafe { enumerator.GetDefaultAudioEndpoint(eCapture, eConsole) }.map_err(
        |error| {
            if error.code().0 == E_NOTFOUND {
                "audio: no microphone is connected or enabled".into()
            } else {
                format!("audio: Windows has no default input device: {}", error.message())
            }
        },
    )?;
    Ok((device_label(&device), device))
}

/// Every active capture device, so a diagnostic can list what is available.
pub fn capture_devices() -> Result<Vec<(String, IMMDevice)>, String> {
    let enumerator = device_enumerator()?;
    let collection = unsafe { enumerator.EnumAudioEndpoints(eCapture, DEVICE_STATE_ACTIVE) }
        .map_err(|error| {
            format!(
                "audio: could not list the input devices: {}",
                error.message()
            )
        })?;
    let count = unsafe { collection.GetCount() }
        .map_err(|error| format!("audio: could not read the device list: {}", error.message()))?;
    let mut out = Vec::new();
    for index in 0..count {
        let device = unsafe { collection.Item(index) }.map_err(|error| {
            format!(
                "audio: input device {index} is unreadable: {}",
                error.message()
            )
        })?;
        out.push((device_label(&device), device));
    }
    Ok(out)
}

fn device_enumerator() -> Result<IMMDeviceEnumerator, String> {
    unsafe {
        let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
        let enumerator: IMMDeviceEnumerator =
            CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_INPROC_SERVER).map_err(|error| {
                format!("audio: Windows audio is unavailable: {}", error.message())
            })?;
        Ok(enumerator)
    }
}

/// The friendly name when the device publishes one, otherwise its endpoint id.
fn device_label(device: &IMMDevice) -> String {
    unsafe {
        let store = match device.OpenPropertyStore(STGM_READ) {
            Ok(store) => store,
            Err(_) => return endpoint_id(device),
        };
        let value = match store.GetValue(&PKEY_DEVICE_FRIENDLY_NAME) {
            Ok(value) => value,
            Err(_) => return endpoint_id(device),
        };
        match propvariant_string(&value) {
            Some(name) if !name.trim().is_empty() => name,
            _ => endpoint_id(device),
        }
    }
}

unsafe fn endpoint_id(device: &IMMDevice) -> String {
    match unsafe { device.GetId() } {
        Ok(id) => {
            let text = unsafe { id.to_string() }.unwrap_or_default();
            unsafe { CoTaskMemFree(Some(id.0.cast_const().cast())) };
            if text.is_empty() {
                "unknown input device".into()
            } else {
                text
            }
        }
        Err(_) => "unknown input device".into(),
    }
}

unsafe fn propvariant_string(value: &PROPVARIANT) -> Option<String> {
    // PROPVARIANT is a union of unions; the string pointer lives three levels in.
    let outer = &value.Anonymous;
    let inner = unsafe { &outer.Anonymous };
    if inner.vt.0 as i32 != VT_LPWSTR.0 as i32 {
        return None;
    }
    let pointer = unsafe { inner.Anonymous.pwszVal };
    if pointer.is_null() {
        return None;
    }
    unsafe { pointer.to_string() }.ok()
}

/// Interpret the mix format. `WAVEFORMATEXTENSIBLE` hides its real sample type
/// in a `SubFormat` GUID behind the `WAVE_FORMAT_EXTENSIBLE` tag.
fn source_format(raw: *const WAVEFORMATEX) -> Result<SourceFormat, String> {
    if raw.is_null() {
        return Err("audio: the microphone reported no mix format".into());
    }
    let header = unsafe { *raw };
    let mut tag = header.wFormatTag;
    if tag == WAVE_FORMAT_EXTENSIBLE {
        if header.cbSize < 22 {
            return Err("audio: the microphone reported a truncated extended format".into());
        }
        // WAVEFORMATEXTENSIBLE: SubFormat is the last 16 bytes, at offset 24.
        let base = raw.cast::<u8>();
        let sub = unsafe { base.add(24).cast::<GUID>().read_unaligned() };
        tag = match sub.to_u128() {
            SUBTYPE_PCM => WAVE_FORMAT_PCM_TAG,
            SUBTYPE_IEEE_FLOAT => WAVE_FORMAT_IEEE_FLOAT_TAG,
            other => return Err(format!("audio: unsupported microphone sub-format {other:032x}")),
        };
    }
    let kind = match (tag, header.wBitsPerSample) {
        (WAVE_FORMAT_IEEE_FLOAT_TAG, 32) => SampleKind::Float32,
        (WAVE_FORMAT_PCM_TAG, 32) => SampleKind::Pcm32,
        (WAVE_FORMAT_PCM_TAG, 24) => SampleKind::Pcm24,
        (WAVE_FORMAT_PCM_TAG, 16) => SampleKind::Pcm16,
        (tag, bits) => {
            return Err(format!(
                "audio: unsupported microphone format tag {tag} with {bits} bits per sample"
            ));
        }
    };
    let channels = header.nChannels;
    let rate = header.nSamplesPerSec;
    if !(1..=8).contains(&channels) {
        return Err(format!("audio: unsupported microphone channel count {channels}"));
    }
    if !(8_000..=192_000).contains(&rate) {
        return Err(format!("audio: unsupported microphone sample rate {rate}"));
    }
    let expected = u32::from(channels) * kind.bytes() as u32;
    if u32::from(header.nBlockAlign) != expected {
        return Err("audio: the microphone reported inconsistent block alignment".into());
    }
    Ok(SourceFormat {
        kind,
        channels,
        rate,
    })
}

/// Decode one interleaved capture buffer into normalised mono floats.
///
/// Kept separate from the COM plumbing so it can be tested without audio
/// hardware: a shared-mode buffer can be float or integer PCM, and every case
/// has to land in the same -1.0..=1.0 range before the shared resampler runs.
pub fn to_mono_f32(bytes: &[u8], format: SourceFormat) -> Result<Vec<f32>, String> {
    let frame = format.frame_bytes();
    if bytes.is_empty() || frame == 0 || bytes.len() % frame != 0 {
        return Err("audio: capture buffer is not a whole number of frames".into());
    }
    let frames = bytes.len() / frame;
    let mut out = Vec::with_capacity(frames);
    for index in 0..frames {
        let mut sum = 0.0f64;
        for channel in 0..usize::from(format.channels) {
            let at = index * frame + channel * format.kind.bytes();
            sum += f64::from(sample_at(bytes, at, format.kind));
        }
        out.push((sum / f64::from(format.channels)) as f32);
    }
    Ok(out)
}

fn sample_at(bytes: &[u8], at: usize, kind: SampleKind) -> f32 {
    let value = match kind {
        SampleKind::Float32 => {
            f32::from_le_bytes([bytes[at], bytes[at + 1], bytes[at + 2], bytes[at + 3]]) as f64
        }
        SampleKind::Pcm32 => {
            i32::from_le_bytes([bytes[at], bytes[at + 1], bytes[at + 2], bytes[at + 3]]) as f64
                / 2_147_483_648.0
        }
        SampleKind::Pcm24 => {
            // Three little-endian bytes, sign-extended into the 32-bit value.
            let raw = i32::from_le_bytes([bytes[at], bytes[at + 1], bytes[at + 2], 0]);
            let signed = if raw & 0x0080_0000 != 0 {
                raw - 0x0100_0000
            } else {
                raw
            };
            signed as f64 / 8_388_608.0
        }
        SampleKind::Pcm16 => i16::from_le_bytes([bytes[at], bytes[at + 1]]) as f64 / 32_768.0,
    };
    value as f32
}

/// Release the COM-allocated mix format even when a later step fails.
struct MixFormat(*mut WAVEFORMATEX);

impl Drop for MixFormat {
    fn drop(&mut self) {
        if !self.0.is_null() {
            unsafe { CoTaskMemFree(Some(self.0.cast_const().cast())) };
        }
    }
}

/// A live capture stream on the default input device's mix format.
///
/// Created by [`open_default`], drained with [`MicStream::pull`] and stopped
/// with [`MicStream::close`]. Dropping the stream also stops capture, so no
/// error path can leave the device running.
pub struct MicStream {
    client: IAudioClient,
    capture: IAudioCaptureClient,
    format: SourceFormat,
    label: String,
    /// Freed only after the client is released (fields drop in order).
    _mix: MixFormat,
    running: bool,
}

impl MicStream {
    /// Open `device` in shared mode and start capturing: engine-managed
    /// buffer, no event handle, nothing claimed exclusively. The caller polls
    /// with [`MicStream::pull`].
    fn open(device: &IMMDevice, label: &str) -> Result<MicStream, String> {
        unsafe {
            let client: IAudioClient =
                device.Activate(CLSCTX_INPROC_SERVER, None).map_err(|error| {
                    if error.code().0 == E_NOTFOUND {
                        "audio: no microphone is connected or enabled".into()
                    } else {
                        format!("audio: could not open the microphone: {}", error.message())
                    }
                })?;
            let mix = MixFormat(client.GetMixFormat().map_err(|error| {
                format!(
                    "audio: the microphone did not report a mix format: {}",
                    error.message()
                )
            })?);
            let format = source_format(mix.0)?;

            // Shared mode, engine-managed buffer, no event handle: the loop polls.
            client
                .Initialize(AUDCLNT_SHAREMODE_SHARED, 0, 0, 0, mix.0, None)
                .map_err(|error| {
                    format!(
                        "audio: the microphone refused shared-mode capture: {}",
                        error.message()
                    )
                })?;
            let capture: IAudioCaptureClient = client.GetService().map_err(|error| {
                format!(
                    "audio: the microphone has no capture stream: {}",
                    error.message()
                )
            })?;

            client.Start().map_err(|error| {
                format!("audio: could not start the microphone: {}", error.message())
            })?;

            Ok(MicStream {
                client,
                capture,
                format,
                label: label.to_string(),
                _mix: mix,
                running: true,
            })
        }
    }

    /// The friendly name of the device the samples come from.
    pub fn label(&self) -> &str {
        &self.label
    }

    /// The device's mix format; [`MicStream::pull`] returns samples at this
    /// rate and channel count has already been downmixed to mono.
    pub fn format(&self) -> SourceFormat {
        self.format
    }

    /// Drain every packet the audio engine has buffered since the last call,
    /// decoded to normalised mono floats at [`SourceFormat::rate`]. Returns an
    /// empty vector when nothing is buffered yet.
    pub fn pull(&mut self) -> Result<Vec<f32>, String> {
        unsafe {
            let mut mono = Vec::new();
            loop {
                let pending = self.capture.GetNextPacketSize().map_err(|error| {
                    format!("audio: the microphone stream stopped: {}", error.message())
                })?;
                if pending == 0 {
                    return Ok(mono);
                }
                for _ in 0..pending {
                    drain_packet(&self.capture, self.format, &mut mono)?;
                }
            }
        }
    }

    /// Stop capture and release the device. Dropping the stream does the
    /// same, so no exit path leaves it running.
    pub fn close(mut self) -> Result<(), String> {
        self.stop()
    }

    fn stop(&mut self) -> Result<(), String> {
        if !self.running {
            return Ok(());
        }
        self.running = false;
        unsafe { self.client.Stop() }.map_err(|error| {
            format!("audio: could not stop the microphone: {}", error.message())
        })
    }
}

impl Drop for MicStream {
    fn drop(&mut self) {
        let _ = self.stop();
    }
}

/// Open the default input device in shared mode and start capturing.
///
/// This is the streaming half of [`VoiceIn::record`]: the caller decides when
/// to stop by dropping or closing the stream.
pub fn open_default() -> Result<MicStream, String> {
    let (label, device) = default_capture_device()?;
    MicStream::open(&device, &label)
}

fn record_from(
    device: &IMMDevice,
    label: &str,
    seconds: u32,
) -> Result<VoiceCapture, String> {
    let mut stream = MicStream::open(device, label)?;
    let format = stream.format();
    let deadline = Instant::now() + Duration::from_secs(u64::from(seconds));
    let max_frames = format.rate as usize * seconds as usize;
    let mut mono: Vec<f32> = Vec::new();
    let mut failure: Option<String> = None;

    while Instant::now() < deadline && mono.len() < max_frames {
        let drained = match stream.pull() {
            Ok(drained) => drained,
            Err(error) => {
                failure = Some(error);
                break;
            }
        };
        if drained.is_empty() {
            std::thread::sleep(POLL_INTERVAL);
            continue;
        }
        mono.extend_from_slice(&drained);
    }

    // Stop before reading the result, so a later error cannot leak a stream.
    let _ = stream.close();
    if let Some(error) = failure {
        return Err(error);
    }
    if mono.is_empty() {
        return Err("audio: the microphone produced no audio".into());
    }
    mono.truncate(max_frames);

    let pcm = audio::f32_to_24k_mono(&mono, 1, format.rate)?;
    let (peak, rms) = levels(&mono);
    Ok(VoiceCapture {
        pcm,
        device: label.to_string(),
        source_rate: format.rate,
        source_channels: format.channels,
        peak,
        rms,
    })
}

/// Read and release one capture packet, appending its mono floats. `ReleaseBuffer`
/// runs exactly once per successful `GetBuffer`, which is what WASAPI requires:
/// the buffer is released before any decode error is reported.
unsafe fn drain_packet(
    capture: &IAudioCaptureClient,
    format: SourceFormat,
    mono: &mut Vec<f32>,
) -> Result<(), String> {
    unsafe {
        let mut data: *mut u8 = std::ptr::null_mut();
        let mut frames: u32 = 0;
        let mut flags: u32 = 0;
        let buffer = capture.GetBuffer(&mut data, &mut frames, &mut flags, None, None);
        if let Err(error) = buffer {
            return Err(format!(
                "audio: could not read the microphone stream: {}",
                error.message()
            ));
        }
        let decoded = decode_packet(data, frames, flags, format);
        let released = capture.ReleaseBuffer(frames);
        let decoded = decoded?;
        if let Err(error) = released {
            return Err(format!(
                "audio: could not return the microphone buffer: {}",
                error.message()
            ));
        }
        mono.extend_from_slice(&decoded);
        Ok(())
    }
}

/// Decode one `GetBuffer` result. Kept separate so the release ordering in
/// [`drain_packet`] is obvious: decoding cannot fail after the buffer is gone.
fn decode_packet(
    data: *mut u8,
    frames: u32,
    flags: u32,
    format: SourceFormat,
) -> Result<Vec<f32>, String> {
    let take = usize::try_from(frames).unwrap_or(0);
    if take == 0 {
        return Ok(Vec::new());
    }
    let silent = flags & AUDCLNT_BUFFERFLAGS_SILENT.0 as u32 != 0;
    if silent || data.is_null() {
        return Ok(vec![0.0f32; take]);
    }
    let bytes = take * format.frame_bytes();
    let slice = unsafe { std::slice::from_raw_parts(data, bytes) };
    to_mono_f32(slice, format)
}

/// Peak and RMS of normalised floats, rounded for printing.
pub(crate) fn levels(samples: &[f32]) -> (f32, f32) {
    if samples.is_empty() {
        return (0.0, 0.0);
    }
    let mut peak = 0.0f32;
    let mut sum = 0.0f64;
    for sample in samples {
        peak = peak.max(sample.abs());
        sum += f64::from(*sample) * f64::from(*sample);
    }
    (peak, (sum / samples.len() as f64).sqrt() as f32)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn format(kind: SampleKind, channels: u16, rate: u32) -> SourceFormat {
        SourceFormat {
            kind,
            channels,
            rate,
        }
    }

    #[test]
    fn float32_capture_is_downmixed_to_normalised_mono() {
        // Two stereo frames: (1.0, -1.0) and (0.5, 0.5).
        let mut bytes = Vec::new();
        for value in [1.0f32, -1.0, 0.5, 0.5] {
            bytes.extend_from_slice(&value.to_le_bytes());
        }
        let mono = to_mono_f32(&bytes, format(SampleKind::Float32, 2, 48_000)).unwrap();
        assert_eq!(mono, vec![0.0, 0.5]);
    }

    #[test]
    fn every_pcm_width_lands_in_the_same_range() {
        let mono16 = to_mono_f32(&16384i16.to_le_bytes(), format(SampleKind::Pcm16, 1, 48_000))
            .unwrap();
        assert!((mono16[0] - 0.5).abs() < 1e-4);

        // +0.5 and -1.0 as packed 24-bit little-endian samples.
        let mono24 = to_mono_f32(&[0x00, 0x00, 0x40], format(SampleKind::Pcm24, 1, 48_000))
            .unwrap();
        assert!((mono24[0] - 0.5).abs() < 1e-4);
        let low24 = to_mono_f32(&[0x00, 0x00, 0x80], format(SampleKind::Pcm24, 1, 48_000)).unwrap();
        assert!((low24[0] + 1.0).abs() < 1e-4);

        let mono32 =
            to_mono_f32(&1_073_741_824i32.to_le_bytes(), format(SampleKind::Pcm32, 1, 48_000))
                .unwrap();
        assert!((mono32[0] - 0.5).abs() < 1e-4);

        let full = to_mono_f32(&32767i16.to_le_bytes(), format(SampleKind::Pcm16, 1, 8_000))
            .unwrap();
        assert!(full[0] > 0.999);
    }

    #[test]
    fn short_or_odd_capture_buffers_are_refused() {
        assert!(to_mono_f32(&[0, 0], format(SampleKind::Pcm16, 2, 48_000)).is_err());
        assert!(to_mono_f32(&[], format(SampleKind::Pcm16, 1, 48_000)).is_err());
    }

    #[test]
    fn capture_buffers_convert_to_the_wire_format() {
        // A 48 kHz stereo float tone becomes 24 kHz mono through the shared path.
        let source = format(SampleKind::Float32, 2, 48_000);
        let mut bytes = Vec::new();
        for i in 0..480 {
            let value = (i as f32 * 0.01).sin();
            bytes.extend_from_slice(&value.to_le_bytes());
            bytes.extend_from_slice(&value.to_le_bytes());
        }
        let mono = to_mono_f32(&bytes, source).unwrap();
        let pcm = audio::f32_to_24k_mono(&mono, 1, source.rate).unwrap();
        assert_eq!(pcm.len(), 240 * 2);
        assert!(pcm.iter().any(|byte| *byte != 0));
    }

    #[test]
    fn levels_report_peak_and_rms() {
        // Peak is the largest sample; RMS is the quadratic mean, so two
        // full-scale samples out of four give sqrt(1/2), not 1/2.
        let (peak, rms) = levels(&[0.0, 1.0, -1.0, 0.0]);
        assert_eq!(peak, 1.0);
        assert!((rms - std::f32::consts::FRAC_1_SQRT_2).abs() < 1e-6);
        let (flat_peak, flat_rms) = levels(&[0.5, -0.5, 0.5, -0.5]);
        assert_eq!(flat_peak, 0.5);
        assert!((flat_rms - 0.5).abs() < 1e-6);
        assert_eq!(levels(&[]), (0.0, 0.0));
    }

    #[test]
    fn the_default_record_length_is_one_request_not_a_session() {
        const { assert!(MIN_RECORD_SECONDS >= 1) };
        const { assert!(MAX_RECORD_SECONDS <= audio::MAX_DURATION_SECONDS as u32) };
    }
}

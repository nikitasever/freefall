//! Live voice output on Windows via `winmm.dll` (`waveOut*`).
//!
//! Plays streamed 24 kHz 16-bit mono PCM chunks (`VoiceOut` binary frames)
//! through the system default audio output device, and flushes all queued
//! buffers immediately on barge-in (`waveOutReset`).

use freefall_client_core::backend::VoiceOut;

/// Expected wire audio format: 24 kHz, 16-bit signed PCM, mono.
pub const SAMPLE_RATE: u32 = 24_000;
pub const CHANNELS: u16 = 1;
pub const BITS_PER_SAMPLE: u16 = 16;

/// Ensure a PCM buffer is aligned to whole 16-bit mono samples and non-empty.
pub(crate) fn valid_pcm_chunk(pcm: &[u8]) -> bool {
    !pcm.is_empty() && pcm.len().trailing_zeros() >= 1
}

#[cfg(windows)]
mod sys {
    use std::collections::VecDeque;
    use std::ffi::c_void;
    use std::mem::size_of;

    use windows::Win32::Media::Audio::{
        CALLBACK_NULL, HWAVEOUT, WAVE_FORMAT_PCM, WAVE_MAPPER, WAVEFORMATEX, WAVEHDR, WHDR_DONE,
        waveOutClose, waveOutOpen, waveOutPrepareHeader, waveOutReset, waveOutUnprepareHeader,
        waveOutWrite,
    };

    use super::{BITS_PER_SAMPLE, CHANNELS, SAMPLE_RATE};

    struct QueuedBuffer {
        hdr: Box<WAVEHDR>,
        _data: Box<[u8]>,
    }

    pub(super) struct Player {
        handle: Option<HWAVEOUT>,
        queue: VecDeque<QueuedBuffer>,
    }

    impl Player {
        pub(super) fn new() -> Self {
            Self {
                handle: None,
                queue: VecDeque::new(),
            }
        }

        fn ensure_open(&mut self) -> Result<HWAVEOUT, String> {
            if let Some(h) = self.handle {
                return Ok(h);
            }
            let fmt = WAVEFORMATEX {
                wFormatTag: WAVE_FORMAT_PCM as u16,
                nChannels: CHANNELS,
                nSamplesPerSec: SAMPLE_RATE,
                nAvgBytesPerSec: SAMPLE_RATE * u32::from(CHANNELS) * u32::from(BITS_PER_SAMPLE / 8),
                nBlockAlign: CHANNELS * (BITS_PER_SAMPLE / 8),
                wBitsPerSample: BITS_PER_SAMPLE,
                cbSize: 0,
            };
            let mut hwo = HWAVEOUT::default();
            let rc = unsafe {
                waveOutOpen(
                    Some(&mut hwo),
                    WAVE_MAPPER,
                    &fmt,
                    None,
                    None,
                    CALLBACK_NULL,
                )
            };
            if rc != 0 {
                return Err(format!("voice_out: waveOutOpen failed with code {rc}"));
            }
            self.handle = Some(hwo);
            Ok(hwo)
        }

        fn reclaim_done(&mut self) {
            let Some(hwo) = self.handle else {
                return;
            };
            while let Some(front) = self.queue.front() {
                if front.hdr.dwFlags & WHDR_DONE == 0 {
                    break;
                }
                if let Some(mut done) = self.queue.pop_front() {
                    unsafe {
                        let _ = waveOutUnprepareHeader(
                            hwo,
                            &mut *done.hdr,
                            size_of::<WAVEHDR>() as u32,
                        );
                    }
                }
            }
        }

        pub(super) fn play(&mut self, pcm: &[u8]) -> Result<(), String> {
            if !super::valid_pcm_chunk(pcm) {
                return Ok(());
            }
            let hwo = self.ensure_open()?;
            self.reclaim_done();

            let mut data: Box<[u8]> = pcm.to_vec().into_boxed_slice();
            let ptr = data.as_mut_ptr();
            let len = u32::try_from(data.len()).map_err(|_| "voice_out: chunk too large")?;
            let mut hdr = Box::new(WAVEHDR {
                lpData: windows::core::PSTR(ptr),
                dwBufferLength: len,
                ..Default::default()
            });
            let hdr_size = size_of::<WAVEHDR>() as u32;
            let prep = unsafe { waveOutPrepareHeader(hwo, &mut *hdr, hdr_size) };
            if prep != 0 {
                return Err(format!(
                    "voice_out: waveOutPrepareHeader failed with code {prep}"
                ));
            }
            let wrote = unsafe { waveOutWrite(hwo, &mut *hdr, hdr_size) };
            if wrote != 0 {
                unsafe {
                    let _ = waveOutUnprepareHeader(hwo, &mut *hdr, hdr_size);
                }
                return Err(format!("voice_out: waveOutWrite failed with code {wrote}"));
            }
            self.queue.push_back(QueuedBuffer { hdr, _data: data });
            Ok(())
        }

        pub(super) fn playing(&mut self) -> bool {
            self.reclaim_done();
            !self.queue.is_empty()
        }

        pub(super) fn flush(&mut self) {
            let Some(hwo) = self.handle else {
                self.queue.clear();
                return;
            };
            unsafe {
                let _ = waveOutReset(hwo);
            }
            while let Some(mut buf) = self.queue.pop_front() {
                unsafe {
                    let _ = waveOutUnprepareHeader(
                        hwo,
                        &mut *buf.hdr,
                        size_of::<WAVEHDR>() as u32,
                    );
                }
            }
        }

        pub(super) fn close(&mut self) {
            self.flush();
            if let Some(hwo) = self.handle.take() {
                unsafe {
                    let _ = waveOutClose(hwo);
                }
            }
        }
    }

    impl Drop for Player {
        fn drop(&mut self) {
            self.close();
        }
    }

    // WAVEHDR holds a pointer to `_data` owned alongside it; Player is used
    // from one session thread.
    unsafe impl Send for Player where c_void: Sized {}
}

#[cfg(not(windows))]
mod sys {
    pub(super) struct Player;
    impl Player {
        pub(super) fn new() -> Self {
            Self
        }
        pub(super) fn play(&mut self, _pcm: &[u8]) -> Result<(), String> {
            Ok(())
        }
        pub(super) fn playing(&mut self) -> bool {
            false
        }
        pub(super) fn flush(&mut self) {}
    }
}

/// Windows PCM16 24 kHz mono streaming speaker.
pub struct WinVoiceOut {
    player: sys::Player,
    last_playing: Option<std::time::Instant>,
}

impl WinVoiceOut {
    pub fn new() -> Self {
        Self {
            player: sys::Player::new(),
            last_playing: None,
        }
    }
}

impl Default for WinVoiceOut {
    fn default() -> Self {
        Self::new()
    }
}

impl VoiceOut for WinVoiceOut {
    fn play_pcm(&mut self, pcm: &[u8]) -> Result<(), String> {
        self.player.play(pcm)
    }

    fn suppress_mic(&mut self) -> bool {
        // Cover short network gaps and the acoustic tail after waveOut finishes.
        if self.player.playing() {
            self.last_playing = Some(std::time::Instant::now());
            return true;
        }
        self.last_playing
            .is_some_and(|t| t.elapsed() < std::time::Duration::from_millis(220))
    }

    fn flush(&mut self) {
        self.last_playing = None;
        self.player.flush();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn validates_pcm16_chunks() {
        assert!(!valid_pcm_chunk(&[]));
        assert!(!valid_pcm_chunk(&[1]));
        assert!(!valid_pcm_chunk(&[1, 2, 3]));
        assert!(valid_pcm_chunk(&[0, 0]));
        assert!(valid_pcm_chunk(&[1, 2, 3, 4]));
    }
}

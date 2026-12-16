//! Local Windows text-to-speech (`ISpVoice` via COM SAPI) for `say` lines.
//!
//! Speaks short agent replies asynchronously with zero API keys and zero
//! network traffic, matching macOS `AVSpeechSynthesizer`, and stops speaking
//! immediately when the user interrupts (`Esc`) or starts a new line.

/// Clean and bound text handed to the speech synthesizer.
pub(crate) fn clean_speech_text(text: &str) -> String {
    let joined = text.split_whitespace().collect::<Vec<_>>().join(" ");
    joined.chars().take(400).collect()
}

#[cfg(windows)]
mod sys {
    use windows::Win32::Media::Speech::{
        ISpVoice, SPF_ASYNC, SPF_IS_NOT_XML, SPF_PURGEBEFORESPEAK, SpVoice,
    };
    use windows::Win32::System::Com::{
        CLSCTX_ALL, COINIT_MULTITHREADED, CoCreateInstance, CoInitializeEx,
    };
    use windows::core::PCWSTR;

    pub(super) struct Speaker {
        voice: Option<ISpVoice>,
        failed: bool,
    }

    impl Speaker {
        pub(super) fn new() -> Self {
            Self {
                voice: None,
                failed: false,
            }
        }

        fn ensure(&mut self) -> Option<&ISpVoice> {
            if self.voice.is_some() {
                return self.voice.as_ref();
            }
            if self.failed {
                return None;
            }
            unsafe {
                let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
                match CoCreateInstance::<_, ISpVoice>(&SpVoice, None, CLSCTX_ALL) {
                    Ok(v) => {
                        self.voice = Some(v);
                        self.voice.as_ref()
                    }
                    Err(_) => {
                        self.failed = true;
                        None
                    }
                }
            }
        }

        pub(super) fn speak(&mut self, text: &str) {
            let cleaned = super::clean_speech_text(text);
            if cleaned.is_empty() {
                return;
            }
            let Some(voice) = self.ensure() else {
                return;
            };
            let wide: Vec<u16> = cleaned.encode_utf16().chain(std::iter::once(0)).collect();
            let flags = (SPF_ASYNC.0 | SPF_PURGEBEFORESPEAK.0 | SPF_IS_NOT_XML.0) as u32;
            unsafe {
                let _ = voice.Speak(PCWSTR(wide.as_ptr()), flags, None);
            }
        }

        pub(super) fn stop(&mut self) {
            let Some(voice) = self.voice.as_ref() else {
                return;
            };
            let empty = [0u16];
            let flags = (SPF_ASYNC.0 | SPF_PURGEBEFORESPEAK.0 | SPF_IS_NOT_XML.0) as u32;
            unsafe {
                let _ = voice.Speak(PCWSTR(empty.as_ptr()), flags, None);
            }
        }
    }
}

#[cfg(not(windows))]
mod sys {
    pub(super) struct Speaker;
    impl Speaker {
        pub(super) fn new() -> Self {
            Self
        }
        pub(super) fn speak(&mut self, _text: &str) {}
        pub(super) fn stop(&mut self) {}
    }
}

/// Best-effort local Windows speaker for `say` replies.
pub struct WinSpeaker {
    sys: sys::Speaker,
    pub muted: bool,
}

impl WinSpeaker {
    pub fn new(muted: bool) -> Self {
        Self {
            sys: sys::Speaker::new(),
            muted,
        }
    }

    pub fn speak(&mut self, text: &str) {
        if !self.muted {
            self.sys.speak(text);
        }
    }

    pub fn stop(&mut self) {
        self.sys.stop();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn normalizes_and_bounds_speech_text() {
        assert_eq!(clean_speech_text("  hello   world \n "), "hello world");
        assert_eq!(clean_speech_text("a".repeat(500).as_str()).chars().count(), 400);
    }
}

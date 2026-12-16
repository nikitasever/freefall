//! Bounded WAV decoding and resampling for the native client's voice input.

use std::fs;
use std::path::Path;

const OUTPUT_RATE: u32 = 24_000;
const MAX_INPUT_BYTES: u64 = 48 * 1024 * 1024;
const MAX_DURATION_SECONDS: u64 = 120;
const MAX_OUTPUT_BYTES: usize = OUTPUT_RATE as usize * 2 * MAX_DURATION_SECONDS as usize;

pub fn load_wav(path: &Path) -> Result<Vec<u8>, String> {
    let metadata =
        fs::metadata(path).map_err(|error| format!("audio: could not read WAV file: {error}"))?;
    if metadata.len() > MAX_INPUT_BYTES {
        return Err("audio: WAV file exceeds the 48 MiB limit".into());
    }
    let bytes =
        fs::read(path).map_err(|error| format!("audio: could not read WAV file: {error}"))?;
    decode_wav(&bytes)
}

pub fn decode_wav(bytes: &[u8]) -> Result<Vec<u8>, String> {
    if bytes.len() < 12 || &bytes[..4] != b"RIFF" || &bytes[8..12] != b"WAVE" {
        return Err("audio: expected a RIFF/WAVE file".into());
    }
    let riff_size = u32::from_le_bytes(bytes[4..8].try_into().unwrap()) as usize;
    let end = riff_size
        .checked_add(8)
        .filter(|end| *end <= bytes.len() && *end >= 12)
        .ok_or("audio: invalid or truncated RIFF size")?;

    let mut format: Option<(u16, u32, u32, u16, u16, u16)> = None;
    let mut data: Option<&[u8]> = None;
    let mut offset = 12usize;
    while offset < end {
        if end - offset < 8 {
            return Err("audio: truncated WAV chunk header".into());
        }
        let chunk_size =
            u32::from_le_bytes(bytes[offset + 4..offset + 8].try_into().unwrap()) as usize;
        let chunk_start = offset + 8;
        let chunk_end = chunk_start
            .checked_add(chunk_size)
            .filter(|chunk_end| *chunk_end <= end)
            .ok_or("audio: truncated WAV chunk")?;
        match &bytes[offset..offset + 4] {
            b"fmt " => {
                if format.is_some() || chunk_size < 16 {
                    return Err("audio: invalid WAV format chunk".into());
                }
                let chunk = &bytes[chunk_start..chunk_end];
                format = Some((
                    u16::from_le_bytes(chunk[0..2].try_into().unwrap()),
                    u32::from_le_bytes(chunk[4..8].try_into().unwrap()),
                    u32::from_le_bytes(chunk[8..12].try_into().unwrap()),
                    u16::from_le_bytes(chunk[2..4].try_into().unwrap()),
                    u16::from_le_bytes(chunk[12..14].try_into().unwrap()),
                    u16::from_le_bytes(chunk[14..16].try_into().unwrap()),
                ));
            }
            b"data" => {
                if data.is_some() {
                    return Err("audio: multiple WAV data chunks are unsupported".into());
                }
                data = Some(&bytes[chunk_start..chunk_end]);
            }
            _ => {}
        }
        offset = chunk_end
            .checked_add(chunk_size & 1)
            .filter(|next| *next <= end)
            .ok_or("audio: truncated WAV padding")?;
    }

    let (encoding, sample_rate, byte_rate, channels, block_align, bits_per_sample) =
        format.ok_or("audio: WAV has no format chunk")?;
    let pcm = data.ok_or("audio: WAV has no data chunk")?;
    if encoding != 1 || !(channels == 1 || channels == 2) || bits_per_sample != 16 {
        return Err("audio: WAV must be uncompressed 16-bit mono or stereo PCM".into());
    }
    if !(8_000..=96_000).contains(&sample_rate) {
        return Err("audio: WAV sample rate must be between 8000 and 96000 Hz".into());
    }
    let expected_block_align = channels * 2;
    if block_align != expected_block_align
        || byte_rate != sample_rate * u32::from(expected_block_align)
    {
        return Err("audio: invalid WAV byte rate or block alignment".into());
    }
    let block_align = usize::from(block_align);
    if pcm.is_empty() || pcm.len() % block_align != 0 {
        return Err("audio: WAV has empty or misaligned PCM data".into());
    }
    let frames = pcm.len() / block_align;
    if frames as u64 > u64::from(sample_rate) * MAX_DURATION_SECONDS {
        return Err("audio: WAV duration exceeds 120 seconds".into());
    }

    let output_frames = (frames as u64 * u64::from(OUTPUT_RATE) + u64::from(sample_rate) / 2)
        / u64::from(sample_rate);
    let output_bytes = usize::try_from(output_frames)
        .ok()
        .and_then(|frames| frames.checked_mul(2))
        .filter(|size| *size > 0)
        .filter(|size| *size <= MAX_OUTPUT_BYTES)
        .ok_or("audio: resampled WAV exceeds the 120 second limit")?;
    let mut output = Vec::with_capacity(output_bytes);
    for output_index in 0..output_frames {
        let position = output_index * u64::from(sample_rate);
        let source_index = (position / u64::from(OUTPUT_RATE)) as usize;
        let remainder = position % u64::from(OUTPUT_RATE);
        let next_index = (source_index + 1).min(frames - 1);
        let current = mono_sample(pcm, source_index, channels);
        let next = mono_sample(pcm, next_index, channels);
        let interpolated = (i64::from(current) * i64::from(OUTPUT_RATE - remainder as u32)
            + i64::from(next) * i64::from(remainder as u32))
            / i64::from(OUTPUT_RATE);
        output.extend_from_slice(&(interpolated as i16).to_le_bytes());
    }
    Ok(output)
}

fn mono_sample(pcm: &[u8], frame: usize, channels: u16) -> i16 {
    let offset = frame * usize::from(channels) * 2;
    let first = i16::from_le_bytes([pcm[offset], pcm[offset + 1]]);
    if channels == 1 {
        return first;
    }
    let second = i16::from_le_bytes([pcm[offset + 2], pcm[offset + 3]]);
    ((i32::from(first) + i32::from(second)) / 2) as i16
}

#[cfg(test)]
mod tests {
    use super::*;

    fn wav(sample_rate: u32, channels: u16, samples: &[i16]) -> Vec<u8> {
        let data_len = (samples.len() * 2) as u32;
        let mut bytes = Vec::new();
        bytes.extend_from_slice(b"RIFF");
        bytes.extend_from_slice(&(36 + data_len).to_le_bytes());
        bytes.extend_from_slice(b"WAVEfmt ");
        bytes.extend_from_slice(&16u32.to_le_bytes());
        bytes.extend_from_slice(&1u16.to_le_bytes());
        bytes.extend_from_slice(&channels.to_le_bytes());
        bytes.extend_from_slice(&sample_rate.to_le_bytes());
        bytes.extend_from_slice(&(sample_rate * u32::from(channels) * 2).to_le_bytes());
        bytes.extend_from_slice(&(channels * 2).to_le_bytes());
        bytes.extend_from_slice(&16u16.to_le_bytes());
        bytes.extend_from_slice(b"data");
        bytes.extend_from_slice(&data_len.to_le_bytes());
        for sample in samples {
            bytes.extend_from_slice(&sample.to_le_bytes());
        }
        bytes
    }

    #[test]
    fn decodes_24khz_mono_pcm_without_changing_samples() {
        let input = wav(24_000, 1, &[0, 100, -100]);
        let output = decode_wav(&input).unwrap();
        assert_eq!(output, [0, 0, 100, 0, 156, 255]);
    }

    #[test]
    fn downmixes_stereo_and_resamples_to_24khz() {
        let input = wav(48_000, 2, &[100, 300, 500, 700, 900, 1100, 1300, 1500]);
        let output = decode_wav(&input).unwrap();
        assert_eq!(output, [200, 0, 232, 3]);
    }

    #[test]
    fn rejects_compressed_truncated_misaligned_and_overlong_audio() {
        assert!(decode_wav(b"RIFF").is_err());
        let mut compressed = wav(24_000, 1, &[1]);
        compressed[20..22].copy_from_slice(&3u16.to_le_bytes());
        assert!(decode_wav(&compressed).is_err());
        let mut truncated = wav(24_000, 1, &[1]);
        truncated.pop();
        assert!(decode_wav(&truncated).is_err());
        let mut misaligned = wav(24_000, 1, &[1]);
        misaligned[32..34].copy_from_slice(&4u16.to_le_bytes());
        assert!(decode_wav(&misaligned).is_err());
        let long = wav(8_000, 1, &vec![0; 8_000 * 121]);
        assert!(decode_wav(&long).is_err());
    }
}

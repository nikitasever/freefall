"""Streaming high-pass and adaptive soft noise gate for mono PCM16."""
import array
import math
import os


class MicFilter:
    def __init__(self, rate):
        self.alpha = math.exp(-2 * math.pi * 85 / rate)
        self.x = self.y = 0
        self.floor = 100.0
        self.gain = 1.0
        self.enabled = os.getenv("FREEFALL_DENOISE", "1") != "0"

    def process(self, pcm):
        if not self.enabled or not pcm or len(pcm) % 2:
            return pcm
        samples = array.array("h", pcm)
        clean = []
        for sample in samples:
            self.y = self.alpha * (self.y + sample - self.x)
            self.x = sample
            clean.append(self.y)
        rms = math.sqrt(sum(x*x for x in clean) / len(clean))
        # Track only low-level frames so sustained speech cannot raise the gate.
        if rms < 480:
            self.floor += (0.12 if rms < self.floor else 0.045) * (rms - self.floor)
        threshold = max(110, min(520, self.floor * 1.55))
        # Preserve soft Russian consonant onsets/codas (e.g. "ю", "б", "в") instead of hard-clipping them.
        target = min(1.0, max(0.28, (rms / threshold - 0.50) * 1.15))
        step = (target - self.gain) / (min(48, len(clean)) if target > self.gain else len(clean))
        for i, value in enumerate(clean):
            self.gain = min(target, self.gain + step) if step > 0 else max(target, self.gain + step)
            samples[i] = max(-32768, min(32767, round(value * self.gain)))
        return samples.tobytes()

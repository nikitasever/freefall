"""Streaming high-pass, adaptive soft noise gate, and echo-safe barge-in guard for mono PCM16."""
import array
import math
import os
import time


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


def _pcm_rms(pcm: bytes) -> float:
    if not pcm or len(pcm) < 2:
        return 0.0
    samples = array.array("h", pcm[: len(pcm) // 2 * 2])
    step = max(1, len(samples) // 160)
    sampled = samples[::step]
    if not sampled:
        return 0.0
    return math.sqrt(sum(x * x for x in sampled) / len(sampled))


class EchoGuard:
    """Reference-aware acoustic echo suppressor with double-talk barge-in detection.

    Tracks outgoing speaker PCM16 energy with an exponential reverberation tail,
    adaptively estimates speaker-to-mic coupling during echo-only frames, suppresses
    self-echo so the assistant never interrupts itself on speakers, and immediately
    opens full gain when sustained user double-talk (barge-in) is detected.
    """

    def __init__(
        self,
        rate: int = 24000,
        *,
        hangover_s: float = 0.24,
        suppression_floor: float = 0.06,
        double_talk_frames: int = 2,
    ):
        self.rate = max(8000, int(rate))
        self.hangover_s = max(0.05, float(hangover_s))
        self.suppression_floor = max(0.0, min(0.5, float(suppression_floor)))
        self.double_talk_frames = max(1, int(double_talk_frames))
        self.enabled = os.getenv("FREEFALL_ECHO_GUARD", "1") != "0"
        self.farend_rms: float = 0.0
        self.farend_until: float = -1e9
        self.coupling: float = 0.35
        self.gain: float = 1.0
        self._hot_frames: int = 0
        self.frames: int = 0
        self.suppressed: int = 0
        self.double_talk: int = 0
        self.last_double_talk: bool = False

    def feed_farend(self, pcm: bytes, now: float | None = None) -> None:
        if not pcm or len(pcm) < 2:
            return
        t = time.monotonic() if now is None else float(now)
        rms = _pcm_rms(pcm)
        dur = (len(pcm) // 2) / self.rate
        self.farend_rms = max(rms, self.farend_rms * 0.72)
        self.farend_until = max(self.farend_until, t + dur + self.hangover_s)

    def reset(self) -> None:
        self.farend_rms = 0.0
        self.farend_until = -1e9
        self.gain = 1.0
        self._hot_frames = 0
        self.last_double_talk = False

    def process(self, pcm: bytes, now: float | None = None) -> bytes:
        if not self.enabled or not pcm or len(pcm) % 2:
            return pcm
        t = time.monotonic() if now is None else float(now)
        self.frames += 1
        active = t <= self.farend_until and self.farend_rms > 60.0
        if not active:
            self.farend_rms *= 0.5
            self._hot_frames = 0
            self.last_double_talk = False
            self.gain = min(1.0, self.gain + 0.35)
            if self.gain >= 0.99:
                return pcm
            target = self.gain
        else:
            near_rms = _pcm_rms(pcm)
            expected_echo = self.farend_rms * self.coupling
            # Strong near-end speech well above expected speaker echo = real user barge-in.
            if near_rms > max(380.0, expected_echo * 1.75):
                self._hot_frames += 1
            else:
                self._hot_frames = 0
                if near_rms > 40.0 and self.farend_rms > 250.0:
                    est = max(0.08, min(0.85, near_rms / self.farend_rms))
                    self.coupling += 0.08 * (est - self.coupling)
            if self._hot_frames >= self.double_talk_frames:
                self.double_talk += 1
                self.last_double_talk = True
                target = 1.0
            else:
                self.last_double_talk = False
                if near_rms <= max(180.0, expected_echo * 1.45):
                    self.suppressed += 1
                    target = self.suppression_floor
                else:
                    target = max(self.suppression_floor, 0.35)
        samples = array.array("h", pcm)
        step = (target - self.gain) / max(1, min(64, len(samples)))
        for i, v in enumerate(samples):
            self.gain = min(target, self.gain + step) if step > 0 else max(target, self.gain + step)
            samples[i] = max(-32768, min(32767, round(v * self.gain)))
        return samples.tobytes()

    def snapshot(self) -> dict:
        return {
            "frames": self.frames,
            "suppressed": self.suppressed,
            "double_talk": self.double_talk,
            "coupling": round(self.coupling, 3),
        }

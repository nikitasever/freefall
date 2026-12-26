"""Display frame fencing and steering revisions (Skydive-grade stale command protection).

Two lightweight primitives:
- `FrameFence`: binds each dispatched action (`submission_id`) to the exact
  frame sequence (`seq`), capture timestamp (`pts`), and display it was planned
  against. Rejects actions whose source frame is from a different display,
  resized screen, or stale past `max_age_s` when newer frames have arrived.
- `SteeringState`: monotonic `revision` bumped whenever the user interrupts or
  redirects the agent (voice activity, new transcript turn, or typed follow-up).
  In-flight/queued actions stamped with an older revision are dropped cleanly
  as `stale_steering` instead of executing outdated clicks.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from io import BytesIO
from typing import Any

from PIL import Image

from ..commands import COORD_VERBS, ELEMENT_REF_VERBS


@dataclass(frozen=True)
class FenceEntry:
    submission_id: str
    seq: int
    pts: float
    display: Any
    width: int
    height: int


@dataclass(frozen=True)
class FenceVerdict:
    ok: bool
    reason: str = ""


class FrameFence:
    """Tracks submission -> frame bindings and rejects stale/mismatched targets."""

    def __init__(self, *, max_age_s: float = 1.5, history_limit: int = 128):
        self.max_age_s = max(0.1, float(max_age_s))
        self.history_limit = max(8, int(history_limit))
        self._submissions: OrderedDict[str, FenceEntry] = OrderedDict()
        self.rejected: int = 0

    def record(self, submission_id: str, frame: Any) -> FenceEntry | None:
        if not submission_id or frame is None:
            return None
        entry = FenceEntry(
            submission_id=str(submission_id),
            seq=int(getattr(frame, "seq", 0) or 0),
            pts=float(getattr(frame, "t", 0.0) or 0.0),
            display=frame.meta.get("display", 0) if getattr(frame, "meta", None) else 0,
            width=int(getattr(frame, "width", 0) or 0),
            height=int(getattr(frame, "height", 0) or 0),
        )
        self._submissions[entry.submission_id] = entry
        self._submissions.move_to_end(entry.submission_id)
        while len(self._submissions) > self.history_limit:
            self._submissions.popitem(last=False)
        return entry

    def get(self, submission_id: str) -> FenceEntry | None:
        return self._submissions.get(str(submission_id))

    def check(self, cmd: Any, frame: Any, latest: Any, now: float) -> FenceVerdict:
        """Validate that `cmd` planned on `frame` is still fresh relative to `latest`."""
        verb = getattr(cmd, "verb", "")
        if verb in ELEMENT_REF_VERBS:
            return FenceVerdict(True)
        if verb not in COORD_VERBS:
            return FenceVerdict(True)
        if frame is None:
            self.rejected += 1
            return FenceVerdict(False, "no_frame")
        if latest is None or latest is frame:
            return FenceVerdict(True)
        age = float(now) - float(getattr(frame, "t", now))
        if age <= self.max_age_s:
            return FenceVerdict(True)
        if (
            frame.width,
            frame.height,
            frame.meta.get("display") if getattr(frame, "meta", None) else None,
        ) != (
            latest.width,
            latest.height,
            latest.meta.get("display") if getattr(latest, "meta", None) else None,
        ):
            self.rejected += 1
            return FenceVerdict(False, "display_changed")
        if getattr(frame, "jpeg", None) == getattr(latest, "jpeg", None):
            return FenceVerdict(True)
        args = getattr(cmd, "args", {}) or {}
        x = args.get("x", args.get("x1"))
        y = args.get("y", args.get("y1"))
        if x is None or y is None:
            return FenceVerdict(True)
        u = args.get("x2", x)
        v = args.get("y2", y)
        box = (
            max(0, min(int(x), int(u)) - 8),
            max(0, min(int(y), int(v)) - 8),
            min(frame.width, max(int(x), int(u)) + 9),
            min(frame.height, max(int(y), int(v)) + 9),
        )
        if box[2] <= box[0] or box[3] <= box[1]:
            return FenceVerdict(True)
        try:
            with Image.open(BytesIO(frame.jpeg)) as im_a, Image.open(BytesIO(latest.jpeg)) as im_b:
                if im_a.crop(box).tobytes() != im_b.crop(box).tobytes():
                    self.rejected += 1
                    return FenceVerdict(False, "stale_target")
        except Exception:
            # Never silently execute on an unreadable frame pair when past max_age_s.
            self.rejected += 1
            return FenceVerdict(False, "frame_decode_error")
        return FenceVerdict(True)


class SteeringState:
    """Monotonic revision counter for cancelling outdated commands on user redirect."""

    def __init__(self) -> None:
        self.revision: int = 0
        self.dropped_stale: int = 0
        self.last_reason: str = ""
        self.soft_nacks: int = 0

    def bump(self, reason: str = "user_steering") -> int:
        self.revision += 1
        self.last_reason = str(reason)[:64]
        return self.revision

    def stamp(self) -> int:
        return self.revision

    def is_stale(self, stamped_rev: int | None) -> bool:
        if stamped_rev is None:
            return False
        if int(stamped_rev) != self.revision:
            self.dropped_stale += 1
            return True
        return False

    def snapshot(self) -> dict[str, Any]:
        return {
            "revision": self.revision,
            "dropped_stale": self.dropped_stale,
            "soft_nacks": self.soft_nacks,
            "last_reason": self.last_reason,
        }

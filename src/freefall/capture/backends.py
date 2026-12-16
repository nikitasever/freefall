"""Screen grab backends. Each returns a PIL image already at the target size.

- ScreenCaptureKit (macOS 14+): SCScreenshotManager with an SCContentFilter
  that can exclude apps by bundle id. The GPU scales to the target size, so a
  5K display costs about the same as a 1280 px one.
- mss: portable fallback (CGWindowListCreateImage on macOS). Scales on CPU.
"""
from __future__ import annotations

import sys
import threading
import time
from typing import Callable

from PIL import Image

from ..types import DisplayGeometry
from .gate import downscale, fit_size


class CaptureError(RuntimeError):
    pass


def _cgimage_to_pil(cgimage) -> Image.Image:
    import Quartz as Q

    w = Q.CGImageGetWidth(cgimage)
    h = Q.CGImageGetHeight(cgimage)
    bpr = Q.CGImageGetBytesPerRow(cgimage)
    data = Q.CGDataProviderCopyData(Q.CGImageGetDataProvider(cgimage))
    img = Image.frombuffer("RGBA", (w, h), bytes(data), "raw", "BGRA", bpr, 1)
    return img.convert("RGB")


def _wait(fn, timeout: float = 5.0):
    """Call an ObjC API that takes a completion handler; block for its result."""
    done = threading.Event()
    box: dict = {}

    def handler(*args):
        box["args"] = args
        done.set()

    fn(handler)
    if not done.wait(timeout):
        raise CaptureError("ScreenCaptureKit timed out")
    return box["args"]


class SCKBackend:
    name = "screencapturekit"

    def __init__(self, exclude_bundle_ids: list[str] | None = None, shows_cursor: bool = True):
        import ScreenCaptureKit  # noqa: F401  (import check)

        self.exclude = set(exclude_bundle_ids or [])
        self.shows_cursor = shows_cursor
        self._filter = None
        self._filter_display: int | None = None
        self._filter_at = 0.0

    def _content(self):
        import ScreenCaptureKit as SCK

        content, error = _wait(
            lambda h: SCK.SCShareableContent.getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_(
                False, True, h
            )
        )
        if content is None:
            raise CaptureError(f"no shareable content (Screen Recording permission?): {error}")
        return content

    def _get_filter(self, display: DisplayGeometry):
        import ScreenCaptureKit as SCK

        now = time.monotonic()
        if self._filter is not None and self._filter_display == display.display_id and now - self._filter_at < 5.0:
            return self._filter
        content = self._content()
        sc_display = next((d for d in content.displays() if int(d.displayID()) == display.display_id), None)
        if sc_display is None:
            raise CaptureError(f"display {display.display_id} not shareable")
        apps = [a for a in content.applications() if a.bundleIdentifier() in self.exclude]
        self._filter = SCK.SCContentFilter.alloc().initWithDisplay_excludingApplications_exceptingWindows_(
            sc_display, apps, []
        )
        self._filter_display = display.display_id
        self._filter_at = now
        return self._filter

    def grab(self, display: DisplayGeometry, max_edge: int) -> Image.Image:
        import ScreenCaptureKit as SCK

        filt = self._get_filter(display)
        w, h = fit_size(int(display.width_pt * display.scale), int(display.height_pt * display.scale), max_edge)
        cfg = SCK.SCStreamConfiguration.alloc().init()
        cfg.setWidth_(w)
        cfg.setHeight_(h)
        cfg.setShowsCursor_(self.shows_cursor)
        cfg.setScalesToFit_(True)
        image, error = _wait(
            lambda hnd: SCK.SCScreenshotManager.captureImageWithFilter_configuration_completionHandler_(filt, cfg, hnd)
        )
        if image is None:
            raise CaptureError(f"capture failed: {error}")
        return _cgimage_to_pil(image)


class MSSBackend:
    name = "mss"

    def __init__(
        self,
        region: dict | Callable[[], dict] | None = None,
        mask: Callable[[], list[tuple[int, int, int, int]]] | None = None,
    ) -> None:
        import mss

        # mss objects are thread-affine on Windows (capture runs on the
        # Capturer thread), so create one per grab instead of sharing it.
        self._mss = mss.MSS
        # Optional crop (capture/windows.py): an app's window rectangle in
        # virtual-screen pixels instead of the whole display. A callable is
        # re-resolved per grab so a window that moves or resizes stays in frame.
        self._region = region
        # Optional occlusion mask (capture/windows.py): screen rectangles that
        # paint over the crop because another app is on top of the target. They
        # are blacked out after the grab, so the model never sees another app's
        # pixels inside the target's frame. Re-read per grab for the same
        # reason; a stale list only over- or under-masks one frame.
        self._mask = mask

    def _current_region(self) -> dict | None:
        region = self._region
        if callable(region):
            region = region()
        return dict(region) if region else None

    def grab(self, display: DisplayGeometry, max_edge: int) -> Image.Image:
        region = self._current_region() or {
            "left": int(display.x),
            "top": int(display.y),
            "width": int(display.width_pt),
            "height": int(display.height_pt),
        }
        if region["width"] <= 0 or region["height"] <= 0:
            raise CaptureError("empty capture region")
        with self._mss() as sct:
            shot = sct.grab(region)
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        if self._mask is not None:
            self._apply_mask(img, region)
        return downscale(img, max_edge)

    def _apply_mask(self, img: Image.Image, region: dict) -> None:
        """Paint every occluder black, clipped to the captured rectangle."""
        rects = self._mask() if self._mask is not None else ()
        if not rects:
            return
        from PIL import ImageDraw

        draw = ImageDraw.Draw(img)
        r_left, r_top = region["left"], region["top"]
        r_right = r_left + region["width"]
        r_bottom = r_top + region["height"]
        for left, top, width, height in rects:
            # Intersect in screen space first: clamping the origin and then
            # re-deriving the far edge from the clamped origin would stretch
            # the rectangle past the occluder and blank part of the target.
            x0 = max(left, r_left)
            y0 = max(top, r_top)
            x1 = min(left + width, r_right)
            y1 = min(top + height, r_bottom)
            if x1 > x0 and y1 > y0:
                draw.rectangle(
                    [x0 - r_left, y0 - r_top, x1 - r_left - 1, y1 - r_top - 1],
                    fill=(0, 0, 0),
                )


def make_backend(prefer: str = "auto", exclude_bundle_ids: list[str] | None = None,
                 region: dict | Callable[[], dict] | None = None,
                 mask: Callable[[], list[tuple[int, int, int, int]]] | None = None):
    """Pick a grabber. `region` (Windows app capture) crops to one window's
    rectangle instead of the display; a callable is re-read per grab. `mask`
    black out the rectangles of windows layered over that crop."""
    errors = []
    if sys.platform == "win32":
        if exclude_bundle_ids:
            raise CaptureError("--exclude-app requires macOS. Windows captures the entire selected display.")
        if prefer in ("sck", "screencapturekit"):
            raise CaptureError("sck is macOS-only; use --capture-backend mss on Windows")
        if prefer == "auto":
            prefer = "mss"
        if prefer == "mss" and region:
            return MSSBackend(region=region, mask=mask)
    if prefer in ("auto", "sck", "screencapturekit"):
        try:
            return SCKBackend(exclude_bundle_ids)
        except Exception as exc:  # pyobjc missing or macOS < 14
            errors.append(f"sck: {exc}")
    if prefer in ("auto", "mss"):
        try:
            return MSSBackend()
        except Exception as exc:
            errors.append(f"mss: {exc}")
    raise CaptureError("; ".join(errors) or f"unknown capture backend {prefer}")

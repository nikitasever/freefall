"""Look for translation of existing content, not just a changed screenshot."""

import asyncio
from io import BytesIO

from PIL import Image, ImageChops


def _patch(frame, x, y, horizontal):
    w, h = frame.width, frame.height
    width, height = (w, min(h, 960)) if horizontal else (min(w, 960), h)
    left = min(max(0, x - width // 2), w - width)
    top = min(max(0, y - height // 2), h - height)
    with Image.open(BytesIO(frame.jpeg)) as image:
        patch = image.crop((left, top, left + width, top + height)).convert("L")
    if horizontal:
        patch = patch.transpose(Image.Transpose.TRANSPOSE)
    return patch.resize((96, 144), Image.Resampling.BILINEAR)


def _distance(a, b):
    return sum(i * n for i, n in enumerate(ImageChops.difference(a, b).histogram()))


def moved(before, after, x, y, dx, dy):
    if (before.width, before.height, before.meta.get("display")) != (
        after.width, after.height, after.meta.get("display")
    ) or before.jpeg == after.jpeg:
        return False
    horizontal = abs(dx) > abs(dy)
    try:
        a = _patch(before, x, y, horizontal)
        b = _patch(after, x, y, horizontal)
    except (OSError, ValueError):
        return False
    # Positive page deltas move visible content toward the top/left.
    if (dx if horizontal else dy) < 0:
        a, b = b, a
    # Require matching movement in separate strips to reject a cursor or a spinner.
    strips = []
    for left in (0, 32, 64):
        box = (left, 8, left + 32, 136)
        old, new = a.crop(box), b.crop(box)
        if _distance(old, new) > 32 * 128 * 3:
            strips.append((old, new))
    if len(strips) < 2:
        return False
    def score(reverse):
        best = 1.0
        for shift in range(1, 86):
            scores = []
            for old, new in strips:
                if reverse:
                    old, new = new, old
                target = new.crop((0, 0, 32, 128 - shift))
                baseline = _distance(old.crop((0, 0, 32, 128 - shift)), target)
                if baseline < target.width * target.height * 3:
                    continue
                aligned = _distance(old.crop((0, shift, 32, 128)), target)
                scores.append(aligned / baseline)
            if len(scores) >= 2:
                best = min(best, sorted(scores)[1])
        return best

    forward = score(False)
    return forward < 0.55 and forward + 0.06 < score(True)


async def verify(session, before, app, x, y, dx, dy):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 0.75
    seq = before.seq
    while loop.time() < deadline:
        after = await session.ring.wait_for(lambda f: f.seq > seq, deadline - loop.time())
        if after is None or session.state.get("frontmost_app") != app:
            return False
        seq = after.seq
        if await asyncio.to_thread(moved, before, after, x, y, dx, dy):
            return session.state.get("frontmost_app") == app
    return False

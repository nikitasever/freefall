"""Generate one PNG from a text request without capturing or controlling the desktop."""
import asyncio
import json
from pathlib import Path
import sys
import uuid
from preview_paint import render_plan
from freefall import paint
from freefall.config import load_config
from freefall.providers import get_provider


async def save_drawing(provider, text, directory):
    if not isinstance(text, str) or not text.strip() or len(text) > 4000:
        raise ValueError("Invalid drawing description")
    plan = await asyncio.wait_for(paint.generate(provider, text), timeout=120)
    image = render_plan(plan)
    directory.mkdir(parents=True, exist_ok=True)
    name = directory / ("Freefall-" + uuid.uuid4().hex + ".png")
    with name.open("xb") as file:
        image.save(file, format="PNG")
    return name


async def main():
    request = json.loads(sys.stdin.buffer.readline(65537).decode("utf-8-sig"))
    config = load_config()
    provider = get_provider(request["provider"], config)
    path = await save_drawing(provider, request["text"], Path(__file__).resolve().parents[1] / "Drawings")
    print(json.dumps({"type": "drawing", "file": path.name}), flush=True)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as exc:
        print(json.dumps({"type": "error", "message": "PNG generation failed: " + type(exc).__name__}), flush=True)
        sys.exit(1)

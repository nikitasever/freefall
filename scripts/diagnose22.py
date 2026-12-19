"""Local by default. Never record speech, capture the desktop or print credentials."""
import argparse
import asyncio
from importlib import import_module
import os
from pathlib import Path
import sys
import time


def microphone():
    import sounddevice as sd
    device = sd.query_devices(kind="input")
    rate = int(device["default_samplerate"])
    sd.check_input_settings(channels=1, samplerate=rate, dtype="int16")
    return f"default input supports mono at {rate} Hz (not recording)"


def dependencies():
    for name in ("freefall.talk21", "win32api", "comtypes", "psutil", "pypdfium2",
                 "playwright.async_api", "pptx", "docx", "openpyxl"):
        import_module(name)
    return "voice and background libraries available"


async def online():
    from freefall.config import load_config
    from freefall.providers import get_provider
    from freefall.types import Message
    config = load_config()
    spec = os.environ.get("FREEFALL_PROVIDER") or (
        "gemini:gemini-3.5-flash-lite" if has_gemini() else config.provider)
    provider = get_provider(spec, config)
    start = time.monotonic()
    async with asyncio.timeout(25):
        async for part in provider.stream([Message("user", "Reply OK")], max_tokens=32):
            if part.strip():
                return f"first text in {round((time.monotonic()-start)*1000)} ms"
    raise ValueError("Empty provider response")


def has_gemini():
    return bool(os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--online", action="store_true")
    args = parser.parse_args()
    print("Python", sys.version.split()[0])
    client = Path(__file__).resolve().parents[1] / "clients/target/release/freefall-windows.exe"
    print("Native client:", "present" if client.is_file() else "missing (Drive unavailable)")
    print("Gemini key:", "configured" if has_gemini() else "not set in environment")
    checks = [("Dependencies", dependencies), ("Microphone", microphone)]
    if args.online:
        checks.append(("Provider", lambda: asyncio.run(online())))
    else:
        print("API skipped. Use diagnose-v22.cmd -Online to send one test prompt.")
    failed = False
    for name, check in checks:
        try:
            print(name, "OK:", check())
        except Exception as exc:
            print(name, "FAILED:", type(exc).__name__)
            failed = True
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())

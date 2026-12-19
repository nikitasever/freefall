"""One Gemini Live audio check. Never connect a desktop or execute model output."""
import asyncio
import getpass
import os
from pathlib import Path
import sys
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from freefall.commands import Command, parse_line
from freefall.live.agent import LIVE_PROMPT, TOOLS
from freefall.live.gemini import GeminiLiveBackend


def expected(event):
    lines = event.args.get("lines")
    if isinstance(lines, str):
        lines = lines.splitlines()
    if event.name != "act" or not isinstance(lines, list) or len(lines) != 1 or not isinstance(lines[0], str):
        return False
    cmd = parse_line(lines[0])
    return (isinstance(cmd, Command) and cmd.verb == "open" and
            cmd.args["text"].strip().casefold() in {"notepad", "notepad.exe", "блокнот"})


async def probe(backend):
    with wave.open(str(Path(__file__).with_name("notepad-ru.wav")), "rb") as wav:
        if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (16000, 1, 2):
            raise ValueError("Expected 16 kHz mono PCM16")
        pcm = wav.readframes(wav.getnframes())
    try:
        print("Connecting to", backend.model, flush=True)
        await backend.connect(LIVE_PROMPT.replace("user's Mac", "user's Windows PC").replace("cmd+a", "ctrl+a"), TOOLS)
        print("Connected. Sending synthetic audio.", flush=True)
        for pos in range(0, len(pcm), 1280):
            await backend.send_audio(pcm[pos:pos+1280], 16000)
            await asyncio.sleep(0.04)
        await backend.session.send_audio_end()
        print("Audio sent. Waiting for Gemini.", flush=True)
        async for event in backend.events():
            if event.kind == "transcript_in":
                print("Transcript:", ascii(event.text))
            elif event.kind == "tool_call":
                print("Proposed only:", ascii(event.name), ascii(event.args)[:300])
                return expected(event)
            elif event.kind in {"error", "closed", "turn_complete"}:
                print(event.kind, ascii(event.text)[:100])
                break
        return False
    finally:
        await backend.close()


async def main():
    key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or getpass.getpass("Gemini API key: ")
    backend = GeminiLiveBackend(os.getenv("FREEFALL_LIVE_PROVIDER", "gemini-4-live").removeprefix("gemini-live:"), api_key=key)
    backend.config.max_reconnects = 0
    backend.config.enable_session_resumption = False
    try:
        return await asyncio.wait_for(probe(backend), 30)
    except Exception as exc:
        print(type(exc).__name__, getattr(getattr(exc, "response", None), "status_code", ""),
              ascii(str(exc).replace(key, "[redacted]"))[:180])
        return False


if __name__ == "__main__":
    ok = asyncio.run(main())
    print("PASS" if ok else "FAIL", "- no desktop actions executed")
    sys.exit(0 if ok else 1)

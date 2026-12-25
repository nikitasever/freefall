"""Receive processed 10 ms packets, interrupt independently of decoding."""
import asyncio,os
from array import array
from contextlib import aclosing
from pathlib import Path
from .sources import mic_chunks

EXE=Path(__file__).resolve().parents[3]/"native65"/"FreefallAudio65.exe"

class Onset:
    def __init__(self):
        self.floor=75.
        self.hot=self.cold=0
        self.active=False
    def feed(self,packet):
        if len(packet)!=320:raise ValueError("Expected 160 PCM16 samples")
        samples=array("h",packet)
        energy=(sum(x*x for x in samples)/160)**.5
        if energy>max(330,self.floor*3.2):
            self.hot+=1
            self.cold=0
            if self.hot>=2 and not self.active:
                self.active=True
                return True
        else:
            self.floor=.975*self.floor+.025*energy
            self.cold+=1
            self.hot=0
            if self.cold>=14:self.active=False
        return False

async def packets(reader,onset):
    vad=Onset()
    while True:
        try:pcm=await asyncio.wait_for(reader.readexactly(320),4)
        except (asyncio.IncompleteReadError,asyncio.TimeoutError) as exc:
            raise RuntimeError("AEC · audio stream stopped / аудиопоток остановлен") from exc
        if vad.feed(pcm):onset()
        yield pcm

async def stream(onset):
    proc=await asyncio.create_subprocess_exec(str(EXE),stdout=asyncio.subprocess.PIPE,
        stdin=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.DEVNULL,creationflags=0x08000000,limit=3200)
    try:
        async with aclosing(packets(proc.stdout,onset)) as source:
            async for pcm in source:yield pcm
    finally:
        if proc.returncode is None:
            try:proc.kill()
            except ProcessLookupError:pass
        await proc.communicate()

async def live(emit):
    if os.name!="nt" or os.getenv("FREEFALL_RAW_MIC")=="1":
        async with aclosing(mic_chunks()) as src:
            async for packet in src:yield packet
        return
    buf=bytearray()
    ready=False
    async with aclosing(stream(lambda:emit("barge65"))) as src:
        async for packet in src:
            if not ready:
                emit("aec65")
                ready=True
            buf.extend(packet)
            if len(buf)==960:
                yield bytes(buf),16000
                buf.clear()

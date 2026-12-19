"""Explicit opt-in Vosk WebSocket on this machine. Only final text enters the router."""
import asyncio
import json
import time
from contextlib import aclosing
from websockets.asyncio.client import connect
from ..voice_auto import Segmenter


async def decode(pieces,emit,connection=connect):
    parts=[]
    last=""
    async with connection("ws://127.0.0.1:2700",proxy=None,open_timeout=3,
                          close_timeout=.3,max_size=65536) as ws:
        # websockets can follow HTTP redirects during handshake. Check the actual
        # transport before sending the first byte of configuration or audio.
        if ws.remote_address[0]!="127.0.0.1" or ws.remote_address[1]!=2700:
            raise ValueError("Unexpected Vosk endpoint")
        await ws.send(json.dumps({"config":{"sample_rate":16000}}))
        while True:
            pcm=await pieces.get()
            await ws.send(pcm if pcm is not None else '{"eof" : 1}')
            data=json.loads(await asyncio.wait_for(ws.recv(),4))
            if "error" in data or (pcm is None and "text" not in data):
                raise ValueError("Incomplete Vosk answer")
            text=data.get("text","").strip()
            if text:
                parts.append(text)
            if pcm is None:
                return " ".join(parts)
            partial=data.get("partial","").strip()[:100]
            if partial and partial!=last:
                emit("partial355",text=partial)
                last=partial


async def capture(queue,chunks,emit,decoder=decode):
    from ..meter52 import Meter
    meter=Meter()
    segment=Segmenter(queue.end_frames)
    task=None
    talking=False
    try:
        async with aclosing(chunks) as stream:
            async for pcm,rate in stream:
                if rate!=16000:
                    raise ValueError("16 kHz PCM required")
                clip=segment.feed(pcm)
                if segment.speech and not talking:
                    emit("speech_start")
                    talking=True
                if getattr(queue,"meter52",False):
                    level=meter.feed(pcm)
                    if level is not None:emit("meter52",level=level)
                if segment.frames and not task:
                    pieces=asyncio.Queue(260)
                    pieces.put_nowait(b"".join(segment.frames))
                    task=asyncio.create_task(decoder(pieces,emit))
                    backlog=bytearray()
                    invalid=False
                elif task:
                    backlog.extend(pcm)
                    if len(backlog)>=3840 or not segment.frames:
                        if pieces.full() or segment.overflow:
                            invalid=True
                        elif not invalid:
                            pieces.put_nowait(bytes(backlog))
                        backlog.clear()
                if talking and not segment.speech and not segment.frames:
                    talking=False
                    emit("speech_end")
                    if not task:
                        continue
                    if not clip or invalid or pieces.full() or queue.full():
                        task.cancel()
                        await asyncio.gather(task,return_exceptions=True)
                        if clip is not None:
                            emit("error",message="Фраза слишком длинная или очередь заполнена.")
                    else:
                        pieces.put_nowait(None)
                        queue.put_nowait((task,time.perf_counter()))
                    task=None
    finally:
        if task:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)

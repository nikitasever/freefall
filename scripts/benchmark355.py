"""Offline measurements. No microphone, screen capture, desktop events or cloud."""
import asyncio,json,os,statistics,tempfile,time
from pathlib import Path
from types import SimpleNamespace
from PIL import Image
from freefall import autonomy29,gestures17,live32,objects31
from freefall.voice_auto import Segmenter


async def bench():
    try:
        from freefall.speed355 import profile
        frames=profile().silence
    except ImportError:
        frames=38
    seg=Segmenter(frames)
    for _ in range(20):
        seg.feed(b"\x33\x23"*480)
    for n in range(1,80):
        if seg.feed(bytes(960)):
            break
    async def verified(*a):
        return {"ok":True,"evidence":"ready"}
    old=gestures17.query
    gestures17.query=verified
    times=[]
    before=Image.new("RGB",(640,360))
    after=Image.new("RGB",before.size,"white")
    try:
        for i in range(7):
            start=time.perf_counter()
            await autonomy29.verify(None,("tab","A",""),before,lambda:(after,[]),lambda:None,lambda *a:None)
            times.append(1000*(time.perf_counter()-start))
    finally:
        gestures17.query=old
    durations=[]
    with tempfile.TemporaryDirectory() as temp:
        live=live32.Live(SimpleNamespace(notify=lambda *a,**kw:None),Path(temp))
        try:
            for _ in range(3):
                c=live.create()
                c.change(objects31.decode({"objects":[{"name":"дом","strokes":[f"line #116688 10 {y} 800 {y}" for y in range(10,70,10)]}]}))
                start=time.perf_counter()
                live.refresh(c)
                await live.timers[c.n]
                durations.append(1000*(time.perf_counter()-start))
                assert c.shown[1]==6
                assert (c.folder/"live.png").read_bytes()==objects31.png(objects31.render(c.items))
        finally:
            await live.close()
    print(json.dumps(dict(profile=os.environ.get("FREEFALL_SPEED","default"),end_silence_ms=n*30,
       ready_frame_ms=round(statistics.median(times),1),six_strokes_ms=round(statistics.median(durations),1))))


if __name__=="__main__":
    asyncio.run(bench())

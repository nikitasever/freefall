import asyncio
import json
from pathlib import Path
import pytest
from freefall import speed355 as speed,events355
from freefall.audio import vosk355
from freefall.voice_auto import Segmenter


@pytest.mark.parametrize("mode,n",[("economy",38),("balanced",23),("turbo",12)])
def test_end(monkeypatch,mode,n):
    monkeypatch.setenv("FREEFALL_SPEED",mode)
    seg=Segmenter(speed.profile().silence)
    voice=b"\x22\x33"*480
    blank=bytes(960)
    for x in [voice]*8+[blank]*(n-1)+[voice]*9+[blank]*(n-1):
        assert seg.feed(x) is None
    assert seg.feed(blank).count(voice)==17
    for delay,k in ((.055,5),(.1,10),(.2,6)):
        waits=speed.polls(delay,k)
        assert sum(waits)==pytest.approx(delay*k) and min(waits)>0
        if mode=="turbo":
            assert waits[0]<=.025


def test_event():
    async def case():
        signal=events355.Changes(1,2)
        signal.signal()
        signal.signal()
        await asyncio.wait_for(signal.wait(10),.3)
        assert not signal.pending.is_set()
        await signal.wait(.001)
    asyncio.run(case())


def test_vosk_wire():
    from websockets.asyncio.server import serve
    async def case():
        sent=[]
        partial=[]
        async def handler(ws):
            assert json.loads(await ws.recv())["config"]["sample_rate"]==16000
            async for data in ws:
                if isinstance(data,str):
                    assert data=='{"eof" : 1}'
                    await ws.send(json.dumps(dict(text="солнце")))
                    return
                sent.append(data)
                await ws.send(json.dumps(dict(partial="удали дом") if len(sent)==1 else dict(text="покажи")))
        class Local:
            def __init__(self,port):
                self.conn=vosk355.connect(f"ws://127.0.0.1:{port}",proxy=None)
            async def __aenter__(self):
                self.ws=await self.conn.__aenter__()
                self.remote_address=("127.0.0.1",2700)
                self.send,self.recv=self.ws.send,self.ws.recv
                return self
            async def __aexit__(self,*a):
                await self.conn.__aexit__(*a)
        async with serve(handler,"127.0.0.1",0) as srv:
            port=srv.sockets[0].getsockname()[1]
            q=asyncio.Queue()
            for item in (b"abc",b"123",None):
                q.put_nowait(item)
            text=await vosk355.decode(q,lambda k,**kw:partial.append((k,kw["text"])),lambda *a,**kw:Local(port))
            assert text=="покажи солнце" and sent==[b"abc",b"123"]
            assert partial==[("partial355","удали дом")]
    asyncio.run(case())


def test_stream_starts_early():
    async def case():
        q=asyncio.Queue(3)
        q.end_frames=12
        events=[]
        started=asyncio.Event()
        voice=b"\x11\x33"*480
        async def decoder(parts,emit):
            started.set()
            data=b""
            while (chunk:=await parts.get()) is not None:
                data+=chunk
            return data
        async def chunks():
            for _ in range(14):
                yield voice,16000
            await asyncio.wait_for(started.wait(),.3)
            for _ in range(12):
                yield bytes(960),16000
        await vosk355.capture(q,chunks(),lambda kind:events.append(kind),decoder)
        t,_=q.get_nowait()
        assert (await t).count(voice)==14
        assert events==["speech_start","speech_end"]
    asyncio.run(case())


def test_text_fast_path():
    root=Path(__file__).resolve().parents[1]
    src=(root/"scripts/freefall-windows.ps1").read_text()
    fn=src.split("function Start-Auto(")[1].split('scripts\\voice_auto.py')[0]
    assert fn.index("ConsentCheck")<fn.index("Send-Isolated @{type=\"unified\"; text=$typed355}")
    assert "Stop-BackgroundJobs" in fn and "4000" in fn

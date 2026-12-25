import asyncio
from types import SimpleNamespace
from pathlib import Path
import xml.etree.ElementTree as ET
import pytest
from freefall.audio import duplex65 as dsp
from freefall import flow64,isolated,marker27
ROOT=Path(__file__).resolve().parents[1]
def frame(value):
    return value.to_bytes(2,"little",signed=True)*160

def test_transient_and_rearm():
    gate=dsp.Onset()
    assert not gate.feed(frame(2200))
    assert not gate.feed(frame(0))
    assert not gate.feed(frame(1300))
    assert gate.feed(frame(1300))
    assert not any(gate.feed(frame(1300)) for _ in range(50))
    for _ in range(14):gate.feed(frame(0))
    assert not gate.feed(frame(1100))
    assert gate.feed(frame(1100))

def test_packetization():
    async def case():
        seen=[]
        reader=asyncio.StreamReader()
        reader.feed_data(frame(0)+frame(900)+frame(900))
        reader.feed_eof()
        out=[]
        with pytest.raises(RuntimeError):
            async for data in dsp.packets(reader,lambda:seen.append(len(out))):out.append(data)
        assert seen==[2] and len(out)==3
    asyncio.run(case())

def test_bad_packet():
    with pytest.raises(ValueError):dsp.Onset().feed(b'0')

def test_chat_interrupt(monkeypatch):
    async def case():
        log=[]
        async def mock(*a):
            await asyncio.sleep(10)
        monkeypatch.setattr(isolated,"ask",mock)
        session=SimpleNamespace(provider=True,office=SimpleNamespace(active={}),notify=lambda *a,**k:log.append(k))
        flow=flow64.Flow(session)
        assert flow.hear("Поток давай поговорим")
        assert flow.hear("Открой ворд")
        assert not flow.running
        await asyncio.sleep(0)
        flow.interrupt65()
        await asyncio.sleep(0)
        assert flow.answer.cancelled()
        assert flow.hear("А что дальше?")
        assert flow.hear("К задачам")
        assert not flow.hear("Запусти блокнот")
        assert not flow.chat65
        await flow.close()
    asyncio.run(case())

def test_binaries():
    assert dsp.EXE==ROOT/"native65"/"FreefallAudio65.exe"
    assert dsp.EXE.read_bytes()[:2]==b'MZ'
    assert len(set(marker27.COLORS))==8
    for kind in ("stroke","click","activity","target"):
        assert marker27.sprite(62,kind).getbbox()

def test_ribbon_xaml():
    text=(ROOT/"scripts/freefall-windows.ps1").read_text("utf-8-sig")
    start=text.index('<StackPanel x:Name="Orbit27"')
    stop=text.index('</StackPanel>',text.index('</Popup>',start))+len('</StackPanel>')
    xml=text[start:stop].replace('x:Name','Name')
    node=ET.fromstring(xml)
    assert node.find(".//*[@Name='Ribbon65']") is not None
    assert len(node.find(".//*[@Name='Pulse52']"))>=5

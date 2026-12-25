import ast,asyncio,hashlib,io,json,sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace as NS
from datetime import datetime,timezone
import pytest
from PIL import Image,ImageDraw
from freefall import limits66 as budget,office66 as office,studio62 as studio,atelier63 as art
from freefall.voice_auto import Clarify
import channel66,setup22,health66

@pytest.mark.parametrize("n,value",[(1,"A"),(26,"Z"),(27,"AA"),(60,"BH"),(16384,"XFD")])
def test_column(n,value):assert office.column(n)==value

def test_point_excel():
    sheet=NS(Name="Sheet")
    cell=NS(Row=3,Column=4,Top=80,Height=20,Left=10,Width=40,EntireRow=NS(Hidden=False),EntireColumn=NS(Hidden=False))
    pane=NS(VisibleRange=NS(Row=1,Column=1,Rows=NS(Count=12),Columns=NS(Count=4)),
            PointsToScreenPixelsX=lambda x:2*x-200,PointsToScreenPixelsY=lambda y:2*y)
    window=NS(ActiveSheet=sheet,Panes=NS(Count=1,Item=lambda i:pane),RangeFromPoint=lambda x,y:NS(Row=3,Column=4,Parent=sheet))
    assert office.excel_point(window,sheet,cell)==(-140,180)
    window.RangeFromPoint=lambda x,y:NS(Row=2,Column=4,Parent=sheet)
    assert office.excel_point(window,sheet,cell) is None
    cell.EntireRow.Hidden=True
    assert office.excel_point(window,sheet,cell) is None

def test_point_word(monkeypatch):
    monkeypatch.setitem(sys.modules,"pythoncom",NS(VT_BYREF=1,VT_I4=2))
    monkeypatch.setitem(sys.modules,"win32com",NS())
    monkeypatch.setitem(sys.modules,"win32com.client",NS(VARIANT=lambda *a:NS(value=0)))
    span=NS(Start=81,End=82,StoryType=1)
    seen=[]
    def fake_get_point(*a):
        seen.append(a)
        return (120,300,12,22)
    window=NS(GetPoint=fake_get_point,RangeFromPoint=lambda *a:span)
    assert office.word_point(window,span)==(126,311)
    assert seen==[(0,0,0,0,span)]
    window.RangeFromPoint=lambda *a:NS(Start=150,StoryType=1)
    assert office.word_point(window,span) is None

def test_ledger_concurrent(tmp_path):
    p=tmp_path/"budget"
    budget.usage(p,cap=8)
    def run(i):
        try:budget.usage(p,units=230);return 1
        except ValueError:return 0
    with ThreadPoolExecutor(12) as pool:assert sum(pool.map(run,range(40)))==8
    assert budget.usage(p)["output_ceiling"]==1840
    assert budget.usage(p,now=datetime(2099,1,1,tzinfo=timezone.utc))["calls"]==0
    assert budget.usage(p,cap=-1,units=20)["calls"]==9

def test_ledger_live_migration_and_tokens(tmp_path):
    import sqlite3
    from contextlib import closing
    p=tmp_path/"legacy_usage.sqlite"
    today=datetime(2026,12,25,10,0,tzinfo=timezone.utc)
    tomorrow=datetime(2026,12,26,10,0,tzinfo=timezone.utc)
    with closing(sqlite3.connect(p)) as db, db:
        db.execute("CREATE TABLE limits(id INTEGER PRIMARY KEY, cap INTEGER)")
        db.execute("INSERT INTO limits VALUES(1, 100)")
        db.execute("CREATE TABLE usage(day TEXT PRIMARY KEY, calls INTEGER, reserved INTEGER)")
        db.execute("INSERT INTO usage VALUES(?, 3, 512)",(today.date().isoformat(),))
    snap=budget.usage(p,now=today)
    assert snap["calls"]==3 and snap["output_ceiling"]==512 and snap["limit"]==100
    assert snap["live_calls"]==0 and snap["live_input_tokens"]==0 and snap["live_output_tokens"]==0
    r1=budget.record_live(input_tokens=1200,output_tokens=340,path=p,now=today)
    assert r1["live_calls"]==1 and r1["live_input_tokens"]==1200 and r1["live_output_tokens"]==340
    r2=budget.record_live(input_tokens=-50,output_tokens=60,path=p,now=today)
    assert r2["live_calls"]==2 and r2["live_input_tokens"]==1200 and r2["live_output_tokens"]==400
    snap2=budget.usage(p,now=today)
    assert snap2["calls"]==3 and snap2["live_calls"]==2 and snap2["live_input_tokens"]==1200 and snap2["live_output_tokens"]==400
    snap_next=budget.usage(p,now=tomorrow)
    assert snap_next["calls"]==0 and snap_next["live_calls"]==0 and snap_next["live_input_tokens"]==0 and snap_next["live_output_tokens"]==0

def test_live_agent_records_modality_tokens(tmp_path, monkeypatch):
    from freefall.live.agent import LiveAgent
    from freefall.live.base import LiveEvent, Usage
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(sys, "platform", "win32")
    class _Dummy:
        name="gemini-live:gemini-4-live"; model="gemini-4-live"; max_fps=1.0; audio_rate=16000; prefers_crops=False
    agent = LiveAgent(NS(), _Dummy(), None, None)
    ev = LiveEvent(kind="usage", usage=Usage(in_text=120, in_audio=300, in_image=500, out_text=80, out_audio=220))
    asyncio.run(agent._on_event(ev))
    snap = budget.usage()
    assert snap["live_calls"] == 1
    assert snap["live_input_tokens"] == 920
    assert snap["live_output_tokens"] == 300

def test_checkpoint(tmp_path,monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path))
    monkeypatch.setitem(sys.modules,"win32crypt",NS(CryptProtectData=lambda b,*a:b[::-1],CryptUnprotectData=lambda b,*a:("",b[::-1])))
    office.store("word",[10,11,12],["one","two","three"],1)
    job,binding,n=office.resume("word")
    assert binding==[10,11,12] and n==1
    assert office.reconcile(job["items"],n,["one","two"])==2
    with pytest.raises(Clarify):office.reconcile(job["items"],n,["new"])
    with pytest.raises(Clarify):office.reconcile(job["items"],n,["one","two","three"])
    written=[]
    gate=NS(resumed66=2,job=job,add=[],check=lambda:None,checkpoint66=lambda *a:None,mark66=lambda *a:None,rest=lambda:None)
    studio.write_items(gate,lambda:None,lambda n,v:written.append((n,v)),lambda x:None)
    assert written==[(2,"three")]

def test_bands():
    im=Image.new("RGB",(150,131),"white")
    target=Image.effect_noise(im.size,60).convert("RGB")
    pen=ImageDraw.Draw(im)
    for stage,color,lines in art.bands66(target,im):
        assert len(lines)<=150*32
        for line in lines:pen.line(line,fill=color)
    assert target.tobytes()==im.tobytes()

@pytest.mark.parametrize("address",["http://example.org","https://user:pass@example.org","https://example.org/#x","file:///tmp/source"])
def test_https(address):
    with pytest.raises(ValueError):channel66.url(address)

def test_update(tmp_path):
    root=tmp_path/"Updates"
    root.mkdir()
    (root/"source.txt").write_text("https://example.org/freefall")
    (tmp_path/"publisher53.pub").touch()
    state=dict(version=6601,auto=True)
    data=b"test payload"
    info=dict(build=6602,sha256=hashlib.sha256(data).hexdigest())
    calls=[]
    def fetch(url,timeout):
        calls.append(url)
        return io.BytesIO(json.dumps(info).encode() if url.endswith("json") else data)
    with pytest.raises(ValueError):channel66.refresh(tmp_path,state,setup22.check_signature,fetch)
    assert len(calls)==1 and not (root/"latest.json").exists()
    assert channel66.refresh(tmp_path,state,lambda *a:None,fetch)
    assert (root/"Freefall-6602.zip").read_bytes()==data
    info["build"]=6603
    info["sha256"]="0"*64
    with pytest.raises(ValueError):channel66.refresh(tmp_path,state,lambda *a:None,fetch)
    assert not (root/"Freefall-6603.zip").exists()
    assert json.loads((root/"latest.json").read_text())["build"]==6602

def test_broken_settings(tmp_path):
    setup22.commit(tmp_path,dict(current="first"))
    setup22.commit(tmp_path,dict(current="second"))
    (tmp_path/setup22.STATE).write_text("{")
    assert setup22.read_state(tmp_path)==dict(current="first")

def test_language(tmp_path,monkeypatch):
    monkeypatch.setattr(setup22,"HOME",tmp_path/"Freefall66")
    p=tmp_path/"Freefall/language.txt"
    p.parent.mkdir()
    for lang in ("ru","en"):
        p.write_text(lang)
        assert setup22.tr("ru","en")==lang

def test_fixed_localization(tmp_path,monkeypatch):
    from freefall import locale66
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path))
    p=tmp_path/"Freefall/language.txt"
    p.parent.mkdir()
    p.write_text("en")
    assert locale66.translate("Нет сохранённого шага.")=="No saved checkpoint."
    assert locale66.translate("Последнее поручение · Слушаю продолжение.")=="Last request · Слушаю продолжение."
    assert locale66.translate("Проверено записей · 12. Документ оставлен открытым без сохранения.").startswith("Verified entries · 12.")

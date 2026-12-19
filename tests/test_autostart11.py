import asyncio
from pathlib import Path
from types import SimpleNamespace as NS
import pytest
from freefall import autostart11 as auto
from freefall.providers.fake import FakeProvider
from freefall.voice_auto import Clarify


@pytest.fixture
def env(tmp_path,monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/"scripts"))
    monkeypatch.setattr(auto,"CONFIG",tmp_path/"launch.json")
    import unified_worker as u
    events,jobs=[],[]
    def report(kind,**kwargs):
        events.append(kwargs.get("message",""))
    async def hold(app,commands,notify):
        jobs.append((app,commands["autostart"]))
        await asyncio.Event().wait()
    s=u.Session(FakeProvider(),u.Journal(tmp_path,"fake",tmp_path),report,office=u.DirectPool(hold,report))
    return s,events,jobs


def test_parallel_speech(env,monkeypatch):
    import voice_auto
    s,events,jobs=env
    phrases=iter(["Фрифол, в фоне запиши дословно Встреча в пять, параллельно заполни B2 равно 42 и C2 равно 15, параллельно найди погоду в Москве.", "Подтверждаю."])
    class STT:
        async def transcribe(self,*args):
            return next(phrases)
    def forward(k,**kw):
        if k=="unified":
            s.accept(kw["text"])
    monkeypatch.setattr(voice_auto,"emit",forward)
    async def case():
        task=asyncio.create_task(s.consume())
        try:
            for n in range(2):
                await voice_auto.route({"unified":True},None,STT(),(b"pcm",16000))
                await s.pending.join()
                if not n:
                    assert not jobs and "DuckDuckGo" in events[-1]
            await asyncio.sleep(.02)
            assert set(s.office.active)=={"Word","Excel","browser"},events
            assert dict(jobs)["Excel"]["cells"]=={"B2":42,"C2":15}
            assert dict(jobs)["Word"]["text"]=="Встреча в пять"
            assert not s.provider.calls
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)
            await s.close(True)
    asyncio.run(case())


@pytest.mark.parametrize("phrase",["открой cmd и покажи элементы","открой браузер и найди пароль",
    "запусти Excel и заполни A1=2;A1=3","в фоне заполни B2=5 параллельно заполни C3=6",
    "открой Excel и заполни B1=5 параллельно запусти файл.exe","открой Word и удали файл"])
def test_refuse(env,phrase):
    s,events,jobs=env
    with pytest.raises(Clarify):
        asyncio.run(s.command(phrase))
    assert not jobs and not s.dialog.draft


@pytest.mark.parametrize("cause",["busy","expired","cancel"])
def test_no_partial_start(env,cause):
    s,_,jobs=env
    asyncio.run(s.command("Открой в фоне Word и напиши текст Зима и открой Excel и заполни B2=17."))
    assert len(s.dialog.draft.parts)==2
    if cause=="cancel":
        s.accept("отмена")
    else:
        if cause=="expired":
            s.dialog.draft.until=0
        else:
            s.office.active["Excel"]=None
        with pytest.raises(Clarify):
            asyncio.run(s.command("подтверждаю"))
    assert not jobs and not s.dialog.draft


def test_gui(env,monkeypatch):
    s,events,_=env
    monkeypatch.setattr(auto,"registered",lambda:{"редактор":{"path":"demo.exe","digest":"123"}})
    asyncio.run(s.command("Открой редактор и покажи элементы"))
    assert "фокус" in events[-1] and "demo.exe" in events[-1]
    assert s.dialog.draft.parts[0][1]["autostart"]["action"][0]=="list"


def test_abort_on_focus_or_disconnect(env):
    import auto_worker as w
    state=[10,True]
    guard=w.foreground_guard(lambda:state[1],lambda:state[0])
    state[0]=15
    with pytest.raises(Clarify):
        guard()
    state[:]=[10,False]
    with pytest.raises(Clarify):
        guard()


@pytest.mark.parametrize("word",[True,False])
def test_native_file(env,word,tmp_path):
    import auto_worker as w
    from docx import Document
    from openpyxl import Workbook
    calls=[]
    def save(filename,*args,**kw):
        if word:
            out=Document()
            out.add_paragraph(doc.Content.Text)
        else:
            out=Workbook()
            out.active["B2"]=cell.Value2
        out.save(filename)
    cell=NS()
    sheet=NS(Range=lambda name:cell,UsedRange=NS(Columns=NS(AutoFit=lambda:None)))
    doc=NS(Content=NS(),Worksheets=NS(Item=lambda i:sheet),SaveAs=save,SaveAs2=save,Close=calls.append)
    docs=NS(Count=0)
    def add(*a,**kw):
        docs.Count=1
        return doc
    docs.Add=add
    server=NS(Visible=False,Documents=docs,Workbooks=docs)
    spec=dict(app="Word" if word else "Excel",text="Пример",cells={"B2":123})
    dest=tmp_path/("result.docx" if word else "result.xlsx")
    w.edit(server,spec,None,dest,lambda:None,lambda d:True)
    w.verify(spec,None,dest)
    assert calls==[False]
    with pytest.raises(Clarify):
        w.edit(server,spec,None,dest,lambda:None,lambda d:True)
    assert calls==[False]

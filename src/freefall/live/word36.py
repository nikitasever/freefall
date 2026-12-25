"""Append-only Word actions for explicit Live Drive requests."""
import asyncio
import hashlib
import re
import uuid
from ..providers.base import Message


def route(t):
    if re.fullmatch(r"(?:(?:создай|открой) )?новый документ(?: в (?:word|ворде))?(?: создай| открой)?",t):
        return "word","new"
    if re.match(r"^(?:напиши|подготовь|создай|составь) (?:мне )?(?:полноценную |подробную )?статью(?: |$)",t):
        return "word","article"
    if re.match(r"^(?:расширь|дополни|продолжи|допиши) (?:эту )?(?:статью|текст|документ)(?: |$)",t) or (
            "статью" in t and "пиши больше" in t):
        return "word","extend"


def word_call(op,expected=None,text="",valid=lambda:True):
    import pythoncom
    from win32com.client import GetActiveObject,Dispatch
    pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
    try:
        try:
            app=GetActiveObject("Word.Application")
        except pythoncom.com_error:
            if op not in ("new","new_bound"):
                raise ValueError("Откройте нужный документ Word.")
            app=Dispatch("Word.Application")
        if not valid():
            raise ValueError("Команда остановлена.")
        if op in ("new","new_bound"):
            doc=app.Documents.Add()
            app.Visible=True
            doc.Activate()
            if doc.Windows.Item(1).Hwnd!=app.ActiveWindow.Hwnd:
                raise ValueError("Не удалось проверить новый документ.")
            if op=="new_bound":
                return doc.Windows.Item(1).Hwnd
            return "Создан новый документ Word."
        doc=app.ActiveDocument
        if doc.ReadOnly or doc.ProtectionType!=-1 or doc.TrackRevisions:
            raise ValueError("Документ защищён или включено отслеживание изменений.")
        before=doc.Content.Text
        token=(app.ActiveWindow.Hwnd,doc.FullName,hashlib.sha256(before.encode("utf8")).digest())
        if op=="snapshot":
            return token
        if expected!=token or not text or not valid():
            raise ValueError("Документ или команда изменились. Вставка отменена.")
        pos=doc.Content.End-1
        segment=text if op=="fragment" else ("\r" if pos else "")+text
        insertion=doc.Range(pos,pos)
        if app.ActiveWindow.Hwnd!=token[0] or doc.Content.Text!=before or not valid():
            raise ValueError("Документ изменился. Вставка отменена.")
        insertion.InsertAfter(segment)
        if doc.Content.Text!=before[:-1]+segment+before[-1:]:
            raise ValueError("Вставка отправлена, но результат не подтверждён. Проверьте Word.")
        return f"В Word добавлено {len(text.split())} слов. Исходный текст сохранён."
    finally:
        pythoncom.CoUninitialize()


async def article(cfg,request,topic,extend,on_chunk=None):
    from ..providers import get_provider
    provider=get_provider(cfg.provider,cfg)
    task="Напиши дополнительные разделы без повторения вступления" if extend else "Напиши полноценную статью с заголовком"
    system=task+" на русском, 650–900 слов, конкретные примеры, подзаголовки и вывод. Только текст для Word, без Markdown и без вымышленных источников."
    chunks=[]
    async for part in provider.stream([Message("system",system),Message("user",topic+"\n"+request)],max_tokens=5200):
        chunks.append(part)
        if on_chunk:
            on_chunk(part)
    text="\r".join(line.strip() for line in "".join(chunks).splitlines() if line.strip())
    if not 400<=len(text.split())<=1800:
        raise ValueError("Не удалось получить полноценный текст. Документ оставлен без изменений.")
    return text


async def perform(agent,op,request):
    s=agent.s
    turn=agent.turn36
    def valid():
        return (turn==agent.turn36 and not agent.closed and s.consent and not s.stopping
                and s.mode=="drive" and not s.target_app and not s.local and not s.guard_tripped()
                and not agent.pending_jobs and not (s.job and not s.job.done()))
    s.validate_mode(s.mode)
    async with agent.act_lock:
        if not valid():
            return {"ok":False,"error":"Word недоступен или рабочий стол занят."}
        token=None
        text=""
        summary="Создать новый документ Word"
        if op!="new":
            token=await asyncio.to_thread(word_call,"snapshot")
            previous=getattr(agent,"word_topic",None)
            topic=previous[1] if previous and previous[0]==token[:2] and op=="extend" else ""
            if op=="extend" and not topic and not re.search(r" (?:о|об|про|на тему) ",request,re.I):
                return {"ok":False,"error":"Уточните тему продолжения статьи."}
            text=await asyncio.wait_for(article(s.cfg,request,topic,op=="extend"),90)
            summary=f"Word: добавить {len(text.split())} слов в конец документа «{token[1].split(chr(92))[-1]}»"
        if not valid():
            return {"ok":False,"error":"Команда изменилась. Word оставлен без изменений."}
        if getattr(s,"confirmations",True):
            key=uuid.uuid4().hex
            approved=await s.request(key,"confirm.request",60,confirm_id=key,cmd_id=None,summary=summary,countdown_s=60)
            if approved is not True:
                return {"ok":False,"error":"Вставка или создание документа не подтверждены."}
        note=await asyncio.to_thread(word_call,op,token,text,valid)
        if op in ("article","extend") and not topic:
            agent.word_topic=(token[:2],request)
        return {"ok":True,"note":note}

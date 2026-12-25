"""Independent, bound Word and YouTube jobs for Unified."""
import asyncio
import hashlib
import re
import time
from . import apps59,desktop10
from .voice_auto import Clarify

ARTICLE=re.compile(r"(?:напиши|подготовь|составь) (?:мне )?(?:в (?:word|ворде) (?:полноценную )?статью|(?:полноценную )?статью в (?:word|ворде)) (?:про |о |об |на тему )(.+)",re.I)
SCROLL=re.compile(r"(?:прокрути|пролистай|листай|прокручивай) (?:ленту )?(youtube|ютуб|ютюб)(?: (вниз|вверх))?(?: ([1-5]) раз(?:а)?)?(?: в (?:microsoft )?edge)?",re.I)


def blank(hwnd):
    token=apps59.word_token(hwnd)
    if token[2]!=hashlib.sha256(b'\r').digest():
        raise Clarify("Для новой статьи нужен пустой документ Word.")
    return apps59.digest(token)


def handle_parallel(session,phrase,plain,pending,reset):
    phrase=re.sub(r"^(напиши|подготовь|составь) (?:мне )?((?:полноценную )?статью .+) в (?:word|ворде)$",
                  r"\1 в Word \2",phrase,flags=re.I)
    if plain=="пиши статью":
        reset(session)
        if not pending or pending[1]!="article" or pending[0]<time.monotonic():
            raise Clarify("Нет действующего предложения для Word.")
        _,_,app,binding,data=pending
        job=dict(kind="article",binding=binding,topic=data[0],expected=data[1],provider=session.provider_name)
    elif m:=ARTICLE.fullmatch(phrase):
        reset(session)
        if desktop10.SECRET.search(phrase) or not phrase.isprintable():
            raise Clarify("Не передаю конфиденциальные данные.")
        apps59.validate("article",m[1])
        targets=[t for t in desktop10.catalog() if t.app.lower()=="winword"]
        if len(targets)!=1:
            raise Clarify("Нужно одно видимое окно с пустым документом Word.")
        t=targets[0]
        try:
            expected=blank(t.hwnd)
        except ValueError as exc:
            raise Clarify(str(exc)) from exc
        session.preview59=(time.monotonic()+45,"article","winword.exe",[t.hwnd,t.pid,t.born],(m[1],expected))
        session.notify("notice",message=f"Передать тему «{m[1]}» Gemini и вставить статью в пустой документ Word? «Пиши статью» или «Отмена».")
        return True
    elif m:=SCROLL.fullmatch(plain):
        reset(session)
        from .live.intent36 import tab_title
        targets=[t for t in desktop10.catalog() if t.app.lower()=="msedge" and
                 tab_title(re.split(r" - Microsoft Edge| и ещ[её] | — ",t.title)[0],"YouTube")]
        if len(targets)!=1:
            raise Clarify("Нужна одна открытая страница YouTube в видимом окне Edge.")
        t=targets[0]
        app="msedge.exe"
        job=dict(kind="scroll",binding=[t.hwnd,t.pid,t.born],direction=m[2] or "вниз",count=int(m[3] or 1))
    else:
        return False
    session.office.dispatch_group({"Интерфейс/"+app:dict(work54=dict(parallel59=job))})
    return True


def run(job,alive,report):
    import pythoncom
    from .map58 import Reader
    from .gemini59 import check_window
    from .config import load_config
    from .live.word36 import word_call
    pythoncom.CoInitialize()
    try:
        binding=job["binding"]
        h=binding[0]
        kind=job["kind"]
        ui=Reader({"article":"winword.exe","scroll":"msedge.exe"}[kind],alive,h)
        check_window(ui,binding)
        if kind=="scroll":
            count=job["count"]
            if type(count) is not int or not 1<=count<=10:
                raise Clarify("Укажите от 1 до 10 прокруток.")
            apps59.validate("scroll",job["direction"])
            wait_ready(job,ui.guard)
            expected=apps59.page(ui,"YouTube")[2]
            for i in range(count):
                ui.guard()
                if i and job.get("sync"):
                    pause(ui.guard,1.3)
                result=apps59.scroll_page(ui,job["direction"],expected,"YouTube")
                report("running",f"{i+1}/{count} · {result}")
            return f"YouTube · подтверждено {count}/{count} · {result}"
        def valid():
            ui.guard()
            ui.win.guard(True)
            return True
        valid()
        if blank(h)!=job["expected"]:
            raise Clarify("Документ изменился.")
        config=load_config()
        config.provider=job["provider"]
        wait_ready(job,valid)
        token=apps59.word_token(h)
        if apps59.digest(token)!=job["expected"]:
            raise Clarify("Документ изменился до начала генерации.")
        stream=WordStream(token,valid,report,word_call)
        report("running","Начинаю потоковую запись в Word.")
        try:
            text=asyncio.run(asyncio.wait_for(generate(config,job["topic"],valid,report,stream),120))
            report("running","Word · поток Gemini завершён")
            return stream.finish(text)
        except Clarify:
            raise
        except (ValueError,TimeoutError) as exc:
            if stream.started:
                reason="Истекло время ожидания." if isinstance(exc,TimeoutError) else "Документ изменился или текст не прошёл проверку."
                raise Clarify(reason+" Частичная запись сохранена.") from exc
            raise
    except Clarify:
        raise
    except TimeoutError as exc:
        raise Clarify("Время подготовки статьи истекло.") from exc
    except ValueError as exc:
        raise Clarify("Ошибка проверки страницы." if job["kind"]=="scroll" else "Не удалось проверить документ или подготовить статью.") from exc
    finally:
        pythoncom.CoUninitialize()

async def generate(config,topic,valid,report,stream=None):
    from .live.word36 import article
    from .providers.base import ProviderError
    for attempt in range(3):
        if not valid():
            raise InterruptedError
        try:
            return await article(config,"Напиши статью по теме ниже.",topic,False,stream)
        except ProviderError as exc:
            if stream:
                if stream.started:
                    if any(code in str(exc) for code in ("UNAVAILABLE","HTTP 503","HTTP 502","HTTP 504")):
                        return await continue_article(config,topic,stream,report)
                    raise Clarify("Gemini прервал поток. Частичная статья осталась в Word.") from exc
                stream.buffer=""
            temporary=any(code in str(exc) for code in ("UNAVAILABLE","HTTP 503","HTTP 502","HTTP 504"))
            if not temporary or attempt==2:
                reason="временно недоступен" if temporary else "не вернул статью"
                raise Clarify(f"Gemini {reason}. Запись в Word не начиналась.") from exc
            report("running","Gemini временно недоступен. Повторяю подготовку статьи.")
            await asyncio.sleep(2**attempt)


def pause(guard,seconds):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        guard()
        time.sleep(min(.08,max(0,end-time.monotonic())))


def wait_ready(job,guard):
    if not job.get("sync"):
        return
    import win32event
    event=win32event.OpenEvent(0x100000,False,r"Local\FreefallReady-"+job["sync"])
    deadline=time.monotonic()+120
    while win32event.WaitForSingleObject(event,100)==258:
        guard()
        if time.monotonic()>deadline:
            break
    guard()


class WordStream:
    """Commit only complete words. Never regenerate after a write was attempted."""
    def __init__(self,token,valid,report,write):
        if token[2]!=hashlib.sha256(bytes([13])).digest():
            raise Clarify("Документ уже содержит текст.")
        self.token,self.valid,self.report,self.write=token,valid,report,write
        self.buffer=self.written=""
        self.started=False

    def __call__(self,part):
        if not self.valid():
            raise InterruptedError
        self.buffer+=part
        if len(self.buffer)>30000 or len(self.buffer.split())>1800:
            raise Clarify("Статья слишком длинная.")
        # Match word36.article normalization, keeping incomplete tokens for the next chunk.
        clean="\r".join(line.strip() for line in self.buffer.splitlines() if line.strip())
        if self.buffer and not self.buffer[-1].isspace():
            clean=re.sub(r"\S+$","",clean).rstrip()
        if clean and (not self.started or len(clean)-len(self.written)>=48 or "\n" in part):
            self.commit(clean)

    def commit(self,text):
        if not text.startswith(self.written):
            raise Clarify("Поток изменил уже записанный текст.")
        addition=text[len(self.written):]
        if not addition:
            return
        if not self.valid():
            raise InterruptedError
        self.started=True
        self.write("fragment",self.token,addition,self.valid)
        self.written=text
        self.token=(*self.token[:2],hashlib.sha256((text+"\r").encode("utf8")).digest())
        self.report("running",f"Word · слов в документе — {len(text.split())}")

    def finish(self,text):
        self.commit(text)
        if apps59.word_token(self.token[0])!=self.token:
            raise Clarify("Итоговый текст Word не совпадает с подготовленной статьёй.")
        return f"Word · проверено слов — {len(text.split())}."


def write_parts(token,text,valid,report,write):
    stream=WordStream(token,valid,report,write)
    parts=re.findall(r"\S+\s*",text)
    for start in range(0,len(parts),12):
        stream.commit("".join(parts[:start+12]))
    return stream.finish(text)


async def continue_article(config,topic,stream,report):
    from .providers import get_provider
    from .providers.base import Message,ProviderError
    prefix=stream.written
    if not prefix or not stream.valid() or apps59.word_token(stream.token[0])!=stream.token:
        raise Clarify("Продолжение отменено. Проверьте документ.")
    report("running","Gemini прервал поток. Запрашиваю продолжение без повторной вставки.")
    anchor=" ".join(prefix.split()[-12:])
    system=("Продолжи русскую статью до 650–900 слов суммарно. Начни с точной копии "
            "этой фразы, без кавычек, затем продолжи оборванное предложение и допиши статью. "
            "Без Markdown и повторного заголовка. Фраза: "+anchor)
    provider=get_provider(config.provider,config)
    out=""
    try:
        async for part in provider.stream([Message("system",system),Message("user",topic+"\n"+prefix)],max_tokens=5200):
            if not stream.valid():
                raise InterruptedError
            out+=part
    except ProviderError as exc:
        raise Clarify("Продолжение не получено. Частичная статья сохранена.") from exc
    return join_article(prefix,anchor,out)


def join_article(prefix,anchor,out):
    out=out.strip()
    if not out.startswith(anchor):
        raise Clarify("Не подтверждена граница продолжения. Текст сохранён.")
    tail=out[len(anchor):]
    if not tail or anchor in tail or tail[0].isalnum():
        raise Clarify("Продолжение не согласуется с текстом.")
    result=prefix+"\r".join(line.rstrip() for line in tail.splitlines() if line.strip())
    if not 400<=len(result.split())<=1800:
        raise Clarify("Продолжение не прошло проверку длины.")
    return result

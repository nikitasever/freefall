"""Incremental voice routing. Local executable selection stays outside generation."""
import asyncio,re,time
from collections import deque
from pathlib import Path
from difflib import SequenceMatcher
from . import launch64 as launch,studio62 as studio,desktop10
from .voice_auto import Clarify

WAKE=re.compile(r"^(?:поток|фри[ -]?фолл?|freefall|фри фол)[, :—]+",re.I)
VERB=r"открой|запусти|напиши|запиши|заполни|составь|подготовь|создай|нарисуй|изобрази|листай|прокручивай|пролистай|прокрути"
SPLIT=re.compile(r"(?:;|[, ]+(?:и |а )?(?:параллельно |одновременно )?(?=(?:"+VERB+r")\b))",re.I)
TAIL=re.compile(r"(?:\b(?:и|а|для|про|на|в|еще|ещё|затем|параллельно|одновременно|добавь|запиши|напиши|создай|текст|открой|запусти|нарисуй|подготовь|строку)|…|\.\.\.)$",re.I)
KINDS={"winword":"word","excel":"excel","mspaint":"paint","chrome":"browser","msedge":"browser","firefox":"browser"}
CONTROL={"пауза":"пауза","приостанови":"пауза","продолжай":"продолжи","продолжи":"продолжи","возобнови":"продолжи","останови":"отмени","отмени":"отмени","вверх":"вверх","вниз":"вниз","добавь":"добавь"}

def words(text):
    return " ".join(re.findall(r"[а-яa-z0-9]+",launch.norm(text)))

def split(text):
    parts=[p.strip(" ,.?!") for p in SPLIT.split(re.sub(r"^(?:параллельно|одновременно)[ ,]+","",text,flags=re.I))]
    if len(parts)>8 or any(not p for p in parts):raise Clarify("Разделите поручение на группы до восьми задач.")
    return parts

def rows(body):
    def value(x):
        x=x.strip()
        if re.fullmatch(r"-?\d{1,12}(?:[.,]\d{1,6})?",x):
            return float(x.replace(",",".")) if re.search("[,.]",x) else int(x)
        return x
    return [[value(x) for x in re.split(r"\s+столбец\s+|\s*\|\s*",row,flags=re.I)]
            for row in re.split(r"\s+(?:новая строка|следующая строка)\s+",body,flags=re.I)]

def parse(part):
    m=re.fullmatch("("+VERB+r")\s+(.+)",part,re.I)
    if not m:raise Clarify("Уточните действие для «"+part+"».")
    verb,body=m[1].casefold(),m[2].strip()
    if verb in ("открой","запусти"):return launch.name(body),None
    apps={app for app,aliases in launch.NAMES.items() for alias in (app,*aliases)
          if re.search(r"(?<!\w)"+re.escape(alias)+r"(?!\w)",launch.norm(re.split(r"\b(?:текст|дословно|строку|строки)\b",body,1,flags=re.I)[0]))}
    if not apps:
        if verb in ("нарисуй","изобрази"):apps={"mspaint"}
        elif verb in ("пролистай","прокрути","прокручивай","листай"):apps={"msedge"}
        elif re.search("таблиц",body,re.I):apps={"excel"}
        elif re.search("статью|отчет|отчёт|документ",body,re.I):apps={"winword"}
    if len(apps)!=1 or not apps<=KINDS.keys():raise Clarify("Назовите одно приложение для каждого действия.")
    app=next(iter(apps))
    kind=KINDS[app]
    if kind=="browser":
        if verb not in ("пролистай","прокрути","прокручивай","листай"):raise Clarify("Для браузера поддержана прокрутка.")
        digits={"один":1,"два":2,"три":3,"четыре":4,"пять":5,"шесть":6,"семь":7,"восемь":8,"девять":9,"десять":10}
        body=" ".join(str(digits.get(t.casefold(),t)) for t in body.split())
        count=re.search(r"\b(\d+)\b",body)
        steps=int(count[1]) if count else 12
        if not 1<=steps<=10000:raise Clarify("Укажите 1–10000 шагов.")
        return app,dict(kind=kind,app=app,direction="up" if "вверх" in body.lower() else "down",steps=steps)
    literal=re.search(r"\b(?:текст|дословно|строку|строки)\s*[:,]?\s+(.+)",body,re.I)
    if literal and kind in ("word","excel"):
        items=rows(literal[1]) if kind=="excel" else re.split(r"\s+новый абзац\s+",literal[1],flags=re.I)
        studio.validate(kind,items)
        return app,dict(kind=kind,items=items)
    if kind=="word" and verb=="запиши":
        arg=re.sub(r"^(?:в )?(?:ворд[е]?|word)\s+","",body,flags=re.I)
        if arg!=body:
            studio.validate(kind,[arg])
            return app,dict(kind=kind,items=[arg])
    return app,dict(kind=kind,request=part)

def requests(text):
    jobs=[]
    for part in split(text):
        if jobs:
            previous=jobs[-1][0]
            part=re.sub(r"\bв (?:н[её]м|ней)\b","в "+previous,part,count=1,flags=re.I)
        app,job=parse(part)
        if jobs and jobs[-1]==(app,None) and job:
            jobs.pop()
        jobs.append((app,job))
    return jobs

async def generate(provider,job):
    from .isolated import ask,unpack
    if not provider:raise Clarify("Для свободного содержания нужен подключённый провайдер. Локально продиктуйте текст или строки.")
    kind=job["kind"]
    shape={"word":"JSON array of finished Russian paragraphs. No newlines inside strings.",
           "excel":"JSON rectangular array of rows including a header. Strings and numbers only. No formulas.",
           "paint":"JSON array of 1-100 vector layers back to front. Canvas 1920x1080. Each object has type rectangle, ellipse, polygon or line, xy flat integer coordinates inside canvas (4 for bounds, 6+ for polygons), fill #RRGGBB and optional width 1-64."}[kind]
    raw=await asyncio.wait_for(ask(provider,"Create original content. Output ONLY "+shape,job["request"],5000),60)
    if len(raw)>100000:raise Clarify("Слишком большой ответ.")
    data=unpack(raw)
    if kind!="paint":
        studio.validate(kind,data)
        return dict(kind=kind,items=data)
    if not isinstance(data,list) or not 1<=len(data)<=100:raise Clarify("Нет корректного плана изображения.")
    for layer in data:
        if (not isinstance(layer,dict) or set(layer)-{"type","xy","fill","width"}
            or layer.get("type") not in ("rectangle","ellipse","polygon","line")
            or not re.fullmatch(r"#[a-fA-F0-9]{6}",str(layer.get("fill")))
            or type(layer.get("width",1))!=int or not 1<=layer.get("width",1)<=64):
            raise Clarify("Недопустимый слой.")
        xy=layer.get("xy")
        if (not isinstance(xy,list) or len(xy)%2 or not 4<=len(xy)<=1024
            or any(type(n)!=int or not 0<=n<(1920,1080)[i%2] for i,n in enumerate(xy))
            or (layer["type"]=="polygon" and len(xy)<6)
            or (layer["type"] in ("ellipse","rectangle") and (len(xy)!=4 or xy[0]>=xy[2] or xy[1]>=xy[3]))):
            raise Clarify("Недопустимые координаты.")
    return dict(kind=kind,size=[1920,1080],layers=data)

class Flow:
    def __init__(self,session,clock=time.monotonic):
        self.s=session
        self.clock=clock
        self.running={}
        self.echoes=deque(maxlen=8)
        self.pending=""
        self.until=self.context=0
        self.last=None
        self.history=deque(maxlen=8)
        self.dialog=deque(maxlen=4)
        self.answer=None
        self.chat65=False
        if not hasattr(session,"jobs62"):session.jobs62={}

    def notice(self,msg):
        from .locale66 import translate
        self.s.notify("notice",message=translate(msg))

    def spoken(self,text):
        self.echoes.append((self.clock(),words(text)))

    def echo(self,text):
        phrase=words(text)
        return any(self.clock()-stamp<10 and (phrase==old or
            len(phrase)>=12 and (phrase in old or SequenceMatcher(None,phrase,old).ratio()>.91))
            for stamp,old in self.echoes)

    async def perform(self,app,job,focus):
        try:
            if job and "request" in job:job=await generate(getattr(self.s,"provider",None),job)
            windows=await asyncio.to_thread(desktop10.catalog)
            path=None
            if not any(w.app.casefold()==app for w in windows):
                path=(await asyncio.to_thread(launch.installed)).get(app)
            target=await launch.ensure(app,focus,path,windows)
            if job:
                specs,tile=studio.prepare_jobs([job],Path.cwd(),False,[target])
                if launch.front()!=focus:raise Clarify("Фокус изменился до старта.")
                studio.start(self.s,specs,tile)
                rec=self.s.jobs62[max(self.s.jobs62)]
                msg=rec["key"]+" · передано исполнителю"
            else:msg=app+" · окно доступно"
        except asyncio.CancelledError:raise
        except Exception as exc:msg=app+" · "+(str(exc) if isinstance(exc,Clarify) else "Подготовка не подтверждена.")
        finally:self.running.pop(app,None)
        self.history.append(msg)
        self.notice(msg)

    def control(self,op,arg):
        app=self.last
        if op!="добавь" and arg:
            app=launch.name(arg)
        if op=="добавь":
            m=re.fullmatch(r"в (\S+) (.+)",arg,re.I)
            if m:app,arg=launch.name(m[1]),m[2]
        if not app:raise Clarify("Назовите приложение.")
        if op=="отмени" and app in self.running:
            self.running[app].cancel()
            self.notice("Подготовка остановлена. Уже открытое окно оставлено.")
            return
        matches=[r for r in self.s.jobs62.values() if r.get("spec",{}).get("target",{}).get("app","").casefold()==app]
        if len(matches)!=1:raise Clarify("Нужно одно активное задание в "+app+".")
        if op=="добавь" and app=="excel":
            import json
            data=rows(arg)
            if len(data)!=1:raise Clarify("Добавляйте по одной строке.")
            arg=json.dumps(data[0])
        studio.change(matches[0],op+" "+arg)
        self.last=app
        self.notice("Передано · "+matches[0]["key"])

    async def discuss(self,question):
        from .isolated import ask
        import json
        context=json.dumps(dict(turns=list(self.dialog),last=getattr(self,"previous",""),
                                status=studio.dashboard(self.s),question=question),ensure_ascii=False)
        try:
            reply=await asyncio.wait_for(ask(self.s.provider,
                "Отвечай кратко по-русски. Только разговор, без выполнения поручений. Не выдумывай результаты.",context,400),30)
            self.dialog.append((question[:600],reply[:900]))
            self.spoken(reply)
            self.s.notify("reply",message=reply,epoch=getattr(getattr(self.s,"talk",None),"epoch",0))
        except asyncio.CancelledError:raise
        except Exception:self.notice("Ответ недоступен. Исполнители продолжают работу.")

    def interrupt65(self):
        if self.answer and not self.answer.done():self.answer.cancel()

    def hear(self,text,partial=False):
        if len(text)>4000:raise Clarify("Слишком длинная реплика.")
        text=" ".join(text.split())
        now=self.clock()
        if not text:return False
        if self.echo(text):return True
        wake=WAKE.match(text)
        active=now<self.context
        if wake and self.answer and not self.answer.done():self.answer.cancel()
        if partial:
            if wake and hasattr(self.s,"talk"):self.s.talk.interrupt()
            return bool(wake)
        if now>=self.until:self.pending=""
        if not wake and self.chat65 and not self.pending:
            if launch.norm(text) in ("конец разговора","к задачам","end conversation"):
                self.interrupt65()
                self.chat65=False
                self.notice("К задачам / Task mode")
            else:
                self.interrupt65()
                self.answer=asyncio.create_task(self.discuss(text))
            return True
        if not wake and not self.pending and not active:return False
        body=text[wake.end():] if wake else text
        if wake:self.pending=""
        if self.pending:
            if launch.norm(body) in ("отбой","отмена","забудь","не надо"):
                self.pending=""
                self.notice("Незаконченное поручение снято.")
                return True
            if re.match(r"^(?:нет[, ]+|поправка[, ]+|лучше )",body,re.I):
                body=re.sub(r"^(?:нет[, ]+|поправка[, ]+|лучше )","",body,flags=re.I)
            else:body=self.pending+" "+body
            self.pending=""
        elif not wake and not re.fullmatch(r"(?:пауза|продолжай|продолжи|диспетчер|что я поручил|что я поручила|что было последним|как дела с задачами|что выполняется|что с задачами|вверх|вниз)",body.strip(" .!?"),re.I):
            return False
        if len(body)>4000:raise Clarify("Повторите короче.")
        if hasattr(self.s,"talk"):self.s.talk.interrupt()
        self.context=now+25
        needs_object=re.fullmatch(r"(?:напиши|запиши|заполни|нарисуй) (?:в )?(?:ворде?|word|экселе?|эксель|excel|paint|пейнте?)",launch.norm(body))
        if needs_object or TAIL.search(body.rstrip(",!? ")) or body.count("«")>body.count("»"):
            self.pending=body.rstrip("…., ")
            self.until=now+10
            self.notice("Слушаю продолжение.")
            return True
        low=launch.norm(body)
        if low in ("давай поговорим","начни разговор","режим разговора","start conversation"):
            if not getattr(self.s,"provider",None):
                self.notice("Нужен провайдер / Provider required")
                return True
            self.chat65=True
            self.notice("Режим беседы · команды со слова Поток / Chat · use Поток for commands")
            return True
        if low in ("конец разговора","к задачам","end conversation"):
            self.chat65=False
            self.notice("К задачам / Task mode")
            return True
        if low in ("отбой","забудь","отмена"):
            self.chat65=False
            self.context=0
            self.last=None
            self.previous=""
            self.dialog.clear()
            self.notice("Контекст сброшен. Задачи продолжаются.")
            return True
        if low in ("что выполняется","что с задачами","диспетчер","как дела с задачами","статус"):
            self.notice("\n".join([*(a+" · подготовка" for a in self.running),*list(self.history)[-3:],studio.dashboard(self.s)]))
            return True
        if low in ("что я поручил","что я поручила","что было последним","какая задача"):
            self.notice("Последнее поручение · "+getattr(self,"previous","пока нет задач"))
            return True
        if low.startswith(("вопрос ","объясни ","расскажи ")):
            if not getattr(self.s,"provider",None):self.notice("Для свободного диалога подключите провайдера.")
            else:self.answer=asyncio.create_task(self.discuss(body))
            return True
        if low.startswith(("восстанови ","resume ")):
            from .office66 import resume
            app=launch.name(low.split(" ",1)[1])
            if app in self.running:raise Clarify("Приложение уже занято.")
            job,binding,n=resume(KINDS.get(app))
            group,_=studio.prepare_jobs([job],Path.cwd(),False)
            if group[0]["binding"]!=binding:raise Clarify("Другое окно. Восстановление отменено.")
            group[0]["resume66"]=n
            studio.start(self.s,group,False)
            self.last=app
            self.notice("Проверяю сохранённый шаг.")
            return True
        if low=="приложения":
            self.notice(", ".join(launch.NAMES[k][0] for k in launch.installed()) or "Нет доступных путей.")
            return True
        op,_,arg=body.rstrip(".!?").partition(" ")
        if op.casefold() in CONTROL:
            self.control(CONTROL[op.casefold()],arg)
            return True
        if not re.match(r"^(?:"+VERB+r"|параллельно|одновременно)\b",low):
            self.notice("Разговорная реплика. Команд нет.")
            return True
        jobs=requests(body)
        apps=[a for a,_ in jobs]
        busy={r["spec"]["target"]["app"].casefold() for r in self.s.jobs62.values() if "target" in r.get("spec",{})}
        if len(set(apps))!=len(apps) or set(apps)&(busy|self.running.keys()) or len(jobs)+len(self.running)+len(self.s.office.active)>8:
            raise Clarify("Приложение уже занято или превышен лимит восьми задач.")
        if any(j and "request" in j for _,j in jobs) and not getattr(self.s,"provider",None):
            raise Clarify("Для создания нового содержания подключите провайдера. Диктовка текста и строк доступна локально.")
        focus=launch.front()
        for app,job in jobs:
            task=asyncio.create_task(self.perform(app,job,focus))
            self.running[app]=task
            def done(task,key=app):
                if self.running.get(key) is task:self.running.pop(key,None)
            task.add_done_callback(done)
        self.previous=body
        self.last=apps[0] if len(apps)==1 else None
        self.notice("Подготовка · "+", ".join(apps))
        return True

    async def close(self):
        tasks=list(self.running.values())
        if self.answer:tasks.append(self.answer)
        for task in tasks:task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)

def get(session):
    if not hasattr(session,"flow64"):session.flow64=Flow(session)
    return session.flow64

"""Independent creative runs with per-branch controls and atomic checkpoints."""
import asyncio
import base64
import json
import re
import uuid
from . import project25 as base
from .recovery import protect
from .talk21 import Conversation
from .voice_auto import Clarify

ACTION=re.compile(r"(пауза|приостанови|поставь на паузу|продолжи|возобнови|отмени|останови|измени|уточни|обсудим|статус)(?: задач[уаи])?(?: номер)? #?(\d+)(?:[, :—]+(.+))?",re.I)


class Gated:
    def __init__(self,provider,event,lanes,report):
        self.lanes,self.report=lanes,report
        self.provider=provider
        self.supports_images=getattr(provider,"supports_images",False)
        self.event=event

    async def stream(self,*args,**kw):
        while True:
            await self.event.wait()
            if self.lanes.locked():
                self.report("queued")
            async with self.lanes:
                if not self.event.is_set():
                    continue
                self.report("running")
                async with asyncio.timeout(150):
                    async for part in self.provider.stream(*args,**kw):
                        yield part
                break
        await self.event.wait()


class Run(base.Project):
    def __init__(self,manager):
        super().__init__(manager.s,manager.root)
        self.manager=manager
        self.ids={}
        self.events={}
        self.cache={}
        self.chats={}
        self.status={}
        self.uid=uuid.uuid4().hex[:12]
        self.finished=False

    def event(self,key,state,detail=""):
        self.status[key]=state
        self.s.notify("progress",number=self.ids[key],app=base.LABEL[key]+" · "+self.jobs[key][:26],
                      state=state,message=detail)

    async def ready(self):
        while any(not e.is_set() for e in self.events.values()):
            await asyncio.gather(*(e.wait() for e in self.events.values()))

    async def generate(self,key,text):
        gate=self.events[key]
        await gate.wait()
        if key not in self.cache:
            provider=Gated(self.s.provider,gate,self.manager.lanes,lambda state:self.event(key,state))
            if key=="speech":
                from .everyday30 import speech
                if "deck" in self.work:
                    from .continuity31 import narration
                    self.event(key,"waiting","Жду утверждённые тексты слайдов.")
                    rows=await asyncio.shield(self.work["deck"])
                    value=await narration(provider,text,rows)
                else:
                    value=await speech(provider,text)
            elif key=="art":
                value=await base.artwork(provider,text,self.report)
            else:
                value=await base.outline(provider,text)
            if self.work.get(key) is not asyncio.current_task():
                raise asyncio.CancelledError
            self.cache[key]=value
            self.manager.save()
        await gate.wait()
        self.event(key,"waiting","Этап проверен. Жду сборку проекта.")
        return self.cache[key]

    def schedule(self):
        for key,text in self.jobs.items():
            if key in self.work:
                continue
            if key not in self.ids:
                self.manager.seq+=1
                self.ids[key]=self.manager.seq
            if key not in self.events:
                self.events[key]=asyncio.Event()
                self.events[key].set()
                self.chats[key]=Conversation(self.s)
            if key=="deck" and self.linked:
                text=self.jobs["art"]+" "+text
            self.event(key,"running" if self.events[key].is_set() else "paused",text)
            self.work[key]=asyncio.create_task(self.generate(key,text))
        self.task=asyncio.create_task(self.finish(dict(self.work)))
        self.manager.save()

    def report(self,message):
        super().report(message)
        if message.startswith(("Готово ·","Остановлено ·")):
            ok=message.startswith("Готово")
            self.finished=True
            for key in self.jobs:
                self.event(key,"done" if ok else "failed",message)
            self.manager.save()

    def cancel_one(self,key):
        self.task.cancel()
        self.work.pop(key).cancel()
        self.event(key,"cancelled")
        self.chats.pop(key).forget()
        self.events.pop(key)
        self.ids.pop(key)
        self.cache.pop(key,None)
        old=self.jobs.pop(key)
        if self.jobs:
            if key=="deck" and "speech" in self.work:
                self.work.pop("speech").cancel()
                self.cache.pop("speech",None)
            if key=="art" and self.linked and "deck" in self.jobs:
                self.jobs["deck"]=old+" "+self.jobs["deck"]
            if key!="speech":
                self.linked=False
            self.schedule()
        else:
            self.finished=True
            self.manager.save()

    def control(self,text):
        if not self.active():
            return False
        if re.fullmatch(r"(?:отмени|останови|стоп) проект",text,re.I):
            for key in list(self.jobs):
                self.cancel_one(key)
            return True
        return super().control(text)

    def record(self):
        cache=dict(self.cache)
        if "art" in cache:
            cache["art"]={k:base64.b64encode(v).decode("ascii") for k,v in cache["art"].items()}
        return dict(uid=self.uid,jobs=self.jobs,ids=self.ids,cache=cache,linked=bool(self.linked),
                    paused=[k for k,e in self.events.items() if not e.is_set()],
                    turns={k:list(c.turns) for k,c in self.chats.items()})


class Tasks:
    def __init__(self,s,root):
        self.s,self.root=s,root
        self.lanes=asyncio.Semaphore(6)
        self.runs=[]
        self.discussed=None
        self.seq=60000
        self.path=s.journal.path.with_suffix(".projects26")
        self.pending=self.path.exists()
        self.closing=False
        if self.pending:
            s.notify("notice",message="Есть проекты. Скажите «Восстанови проекты» или «Забудь проекты».")

    def __getattr__(self,name):
        if self.runs:
            return getattr(self.runs[-1],name)
        raise AttributeError(name)

    def active(self):
        return any(r.active() for r in self.runs)

    def items(self):
        return [(r,k,n) for r in self.runs if r.active() for k,n in r.ids.items()]

    @property
    def state(self):
        return ", ".join(f"#{n} {base.LABEL[k]} ({r.status[k]})" for r,k,n in self.items())

    def start(self,text):
        if text.lower().rstrip(".!?")=="/project":
            return Run(self).start(text)
        if re.match(r"^(?:одновременно|отдельно|параллельные проекты)[ ,:]+(?:"+base.DRAW+"|"+base.DECK+")",text,re.I):
            parts=re.split(r"[,;]?\s+(?:и )?параллельно[, ]+|\s*;\s*",re.sub(r"^(?:одновременно|отдельно|параллельные проекты)[ ,:]+","",text,flags=re.I),flags=re.I)
            plans=[base.parse("проект "+part) for part in parts]
            if not all(plans) or len(self.items())+sum(map(len,plans))>18:
                raise Clarify("Назовите рисунки или презентации отдельно. Всего до 18 частей проектов.")
            for plan in plans:
                if "deck" in plan:
                    base.slide_count(plan["deck"])
            for part in parts:
                self.start("проект "+part)
            return True
        jobs=base.parse(text)
        if not jobs:
            return False
        if self.pending:
            raise Clarify("Скажите «Восстанови проекты» или «Забудь проекты».")
        if len(self.items())+len(jobs)>18:
            raise Clarify("Уже заняты места. До 18 частей проектов в очереди.")
        if "deck" in jobs:
            base.slide_count(jobs["deck"])
        self.runs=[r for r in self.runs if r.active()]
        r=Run(self)
        self.runs.append(r)
        return r.start(text)

    def save(self):
        if self.pending or self.closing:
            return
        temp=self.path.with_suffix(".tmp26")
        try:
            rows=[r.record() for r in self.runs if r.jobs and not r.finished]
            if not rows:
                self.path.unlink(missing_ok=True)
                return
            raw=json.dumps([self.s.journal.profile,rows],ensure_ascii=False).encode()
            temp.write_bytes(protect(raw))
            temp.replace(self.path)
        except Exception:
            self.s.notify("error",message="Не удалось сохранить проекты.")
        finally:
            temp.unlink(missing_ok=True)

    def restore(self):
        if not self.pending:
            raise Clarify("Нет сохранённых проектов.")
        profile,rows=json.loads(protect(self.path.read_bytes(),True))
        if profile!=self.s.journal.profile:
            raise Clarify("Для восстановления выберите прежнего провайдера.")
        runs=[]
        ids=set()
        for row in rows:
            r=Run(self)
            r.uid=row["uid"]
            if not re.fullmatch("[a-f0-9]{12}",r.uid):
                raise Clarify("Неверный номер проекта.")
            if (self.root/("project-"+r.uid)).exists():
                continue
            r.jobs,r.ids,r.cache,r.linked=(row[k] for k in ("jobs","ids","cache","linked"))
            if not set(r.jobs)<=set(base.LABEL) or set(r.jobs)!=set(r.ids):
                raise Clarify("Неверный список задач.")
            if "art" in r.cache:
                r.cache["art"]={k:base64.b64decode(v,validate=True) for k,v in r.cache["art"].items()
                                if k in ("drawing.svg","drawing.png","drawing.ora")}
            for k,n in r.ids.items():
                if type(n)!=int or n<=60000 or n in ids or len(ids)>=18:
                    raise Clarify("Неверная очередь.")
                ids.add(n)
                r.chats[k]=Conversation(self.s)
                r.chats[k].turns.extend(row["turns"].get(k,[]))
                r.events[k]=asyncio.Event()
                if k not in row["paused"]:
                    r.events[k].set()
            runs.append(r)
        self.pending=False
        self.runs=runs
        self.seq=max(ids,default=60000)
        self.closing=True
        for r in runs:
            r.schedule()
        self.closing=False
        self.save()

    def interrupt(self):
        for r in self.runs:
            for c in r.chats.values():
                c.interrupt()

    def control(self,text):
        low=text.casefold()
        if low in ("к задачам","/tasks","забудь разговор","/forget-chat","/forget-all","конец разговора","заверши разговор"):
            self.discussed=None
        if self.discussed and not self.s.dialog.draft and re.match(r"^(?:а почему|а как|а что|а если|а можно|расскажи подробнее|поясни)\b",low):
            if any(n==self.discussed for _,_,n in self.items()):
                return self.control(f"обсудим задачу {self.discussed}, {text}")
            self.discussed=None
        if low in ("забудь разговор","/forget-chat","/forget-all"):
            for r in self.runs:
                for c in r.chats.values():
                    c.forget()
            self.save()
            return False
        if low in ("восстанови проекты","/projects-resume"):
            self.restore()
            return True
        if low in ("забудь проекты","/projects-discard") and self.pending:
            self.path.unlink(missing_ok=True)
            self.pending=False
            return True
        text=re.sub(r"^(.*?задач[уаи] (?:номер )?60) (\d{3})\b",r"\1\2",text,count=1,flags=re.I)
        m=ACTION.fullmatch(text)
        if m:
            op,n,body=m[1].casefold(),int(m[2]),m[3]
            if n<60001:
                if n in self.s.files.entries and op in ("пауза","приостанови","поставь на паузу","продолжи","возобнови"):
                    self.s.files.pause_one(n,op in ("продолжи","возобнови"))
                    return True
                return False
            matches=[(r,k) for r,k,i in self.items() if n==i]
            if not matches:
                raise Clarify("Нет активной задачи с этим номером.")
            r,key=matches[0]
            if op in ("отмени","останови"):
                r.cancel_one(key)
            elif op in ("измени","уточни"):
                if not body:
                    raise Clarify("Назовите поправку.")
                r.control("измени "+{"art":"рисунок","deck":"презентацию","speech":"речь"}[key]+", "+body)
            elif op=="обсудим":
                if not body or base.SECRET.search(body):
                    raise Clarify("Уточните вопрос без секретных данных.")
                self.discussed=n
                c=r.chats[key]
                c.interrupt()
                c.epoch=self.s.talk.epoch
                question=f"Задача {n} · {r.jobs[key]} · {r.status[key]}. Вопрос: {body}"
                c.task=asyncio.create_task(c.answer(question,c.serial))
                c.task.add_done_callback(lambda _:self.save())
            elif op=="статус":
                self.s.talk.say(f"{n} · {r.jobs[key]} · {r.status[key]}")
            elif op in ("продолжи","возобнови"):
                r.events[key].set()
                r.event(key,"waiting" if key in r.cache else "running")
            else:
                r.events[key].clear()
                r.event(key,"paused")
            self.save()
            return True
        discussion=re.fullmatch(r"(?:обсудим|расскажи про) (рисунок|презентацию|речь|текст выступления)[, :—]+(.+)",text,re.I)
        if discussion:
            name=discussion[1].lower()
            key="art" if name=="рисунок" else "deck" if name=="презентацию" else "speech"
            ids=[n for _,k,n in self.items() if k==key]
            if len(ids)!=1:
                raise Clarify("Назовите номер активной задачи.")
            return self.control(f"обсудим задачу {ids[0]}, {discussion[2]}")
        text=re.sub(r"^добавь (?:к рисунку|на рисунок|в рисунок) +", "измени рисунок, добавь ",text,flags=re.I)
        low=text.casefold()
        if re.match(r"^(?:(?:отмени|останови|стоп) проект$|(?:измени|переделай|уточни|добавь в|в) (?:рисун|презентац|речь|текст выступления))",low):
            matches=[r for r in self.runs if r.active() and (low.endswith(" проект") or
                     ("art" if re.match(r"^\w+ (?:в )?рисун",low) else "speech" if re.match(r"^\w+ (?:в )?(?:речь|текст выступления)",low) else "deck") in r.jobs)]
            if len(matches)>1:
                raise Clarify("Уточните номер задачи. Скажите «Статус».")
            if matches:
                return matches[0].control(text)
        return False

    async def close(self):
        self.interrupt()
        self.save()
        self.closing=True
        for r in self.runs:
            await r.close()
            for c in r.chats.values():
                await c.close()

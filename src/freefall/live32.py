"""Non-activating live drawing sessions, shared by speech and text."""
import asyncio
import json
import re
import uuid
from . import isolated,objects31 as art
from .voice_auto import Clarify
from .speed355 import profile


def write(path,data):
    temp=path.with_name(uuid.uuid4().hex+".tmp")
    try:
        with temp.open("xb") as f:
            f.write(data)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


class Canvas:
    def __init__(self,n,folder):
        self.n,self.folder=n,folder
        self.items,self.undo,self.redo=[],[],[]
        self.rev,self.next=0,1
        self.shown={}
        self.high=self.paused=False

    def save(self):
        state={k:v for k,v in vars(self).items() if k!="folder"}
        write(self.folder/"state.json",json.dumps(state,ensure_ascii=False,separators=(",",":")).encode())

    @classmethod
    def load(cls,path):
        if path.is_symlink() or path.parent.is_symlink() or path.stat().st_size>16000000:
            raise ValueError
        data=json.loads(path.read_bytes())
        c=cls(data["n"],path.parent)
        if type(c.n)!=int or not 70001<=c.n<=79999:
            raise ValueError
        c.items=art.validate(data["items"])
        c.undo,c.redo=([art.validate(x) for x in data[k][-10:]] for k in ("undo","redo"))
        c.next=max(int(data["next"]),1+max((o["id"] for a in [c.items,*c.undo,*c.redo] for o in a),default=0))
        c.high,c.paused=bool(data["high"]),bool(data["paused"])
        c.shown={o["id"]:max(0,int(data["shown"].get(str(o["id"]),0))) for o in c.items}
        return c

    def change(self,items,mode="edit"):
        art.validate(items)
        old=vars(self).copy()
        if mode=="undo":
            self.undo=self.undo[:-1]
            self.redo=self.redo[-9:]+[self.items]
        elif mode=="redo":
            self.redo=self.redo[:-1]
            self.undo=self.undo[-9:]+[self.items]
        else:
            self.undo=self.undo[-9:]+[self.items]
            self.redo=[]
        self.items=items
        self.next=max(self.next,max((o["id"] for o in items),default=0)+1)
        self.rev+=1
        self.shown={o["id"]:self.shown.get(o["id"],len(o["lines"]) if mode!="edit" else 0) for o in items}
        try:
            self.save()
        except Exception:
            vars(self).update(old)
            raise

    def frame(self):
        return [dict(o,lines=o["lines"][:self.shown[o["id"]]]) for o in self.items]

    def advance(self):
        for o in self.items:
            if self.shown[o["id"]]<len(o["lines"]):
                self.shown[o["id"]]+=1
                return True
        return False


def next_canvas(ready,windows,streak):
    preferred=streak<2
    return next((n for n in ready if bool(windows[n].high)==preferred),ready[0])


class Live:
    def __init__(self,session,root):
        self.s,self.root=session,root
        self.open={}
        self.current=None
        self.waiting={}
        self.running={}
        self.timers={}
        self.seq=70000
        self.inflight={}
        self.priority_streak=0
        self.render_slots=asyncio.Semaphore(profile().renders)

    def say(self,msg):
        self.s.notify("notice",message=msg)

    def preview(self,c):
        self.s.notify("scene32" if c is self.current else "thumb34",number=c.n,path="Results/"+c.folder.name+"/live.png")

    def refresh(self,c):
        if c.n in self.timers:
            self.timers.pop(c.n).cancel()
        async def draw():
            rev=c.rev
            image=None
            delta=c.frame()
            while self.open.get(c.n) is c and rev==c.rev:
                started=asyncio.get_running_loop().time()
                async with self.render_slots:
                    image,data=await asyncio.to_thread(art.next_frame,image,delta)
                if rev!=c.rev or self.open.get(c.n) is not c:
                    return
                for attempt in range(5):
                    try:
                        write(c.folder/"live.png",data)
                        break
                    except PermissionError:
                        if attempt==4:
                            raise
                        await asyncio.sleep(.04)
                self.preview(c)
                if c.paused or all(c.shown[o["id"]]>=len(o["lines"]) for o in c.items):
                    c.save()
                    return
                # Frame period includes rendering and atomic publication.
                interval=profile().priority_frame if c.high else profile().frame
                await asyncio.sleep(max(0,started+interval-asyncio.get_running_loop().time()))
                # Append only if no higher layer covers this line.
                changed=next(o for o in c.items if c.shown[o["id"]]<len(o["lines"]))
                c.advance()
                line=changed["lines"][c.shown[changed["id"]]-1]
                if any(c.shown[o["id"]] for o in c.items[c.items.index(changed)+1:]):
                    image=None
                    delta=c.frame()
                else:
                    delta=[{"lines":[line]}]
        self.timers[c.n]=asyncio.create_task(self.guard(draw))

    async def guard(self,job):
        try:
            await job()
        except Clarify as e:
            self.say(str(e))
        except Exception as e:
            self.say("Ошибка холста · "+type(e).__name__+". Проверьте доступ к Results и формат ответа модели.")

    def queue(self,c,kind,goal,target=None):
        if c.n in self.waiting or c.n in self.running:
            raise Clarify("Запрос уже в работе. Локальные правки доступны.")
        if art.SECRET.search(goal):
            raise Clarify("Уберите секретные данные из описания.")
        self.waiting[c.n]=(c,c.rev,kind,goal,target)
        self.say(f"Холст {c.n} · запрос к модели")
        self.pump()

    def pump(self):
        while len(self.running)<profile().lanes:
            ready=[n for n in self.waiting if not self.open[n].paused]
            if not ready:
                return
            # After two priority starts, give the oldest ordinary canvas a turn.
            n=next_canvas(ready,self.open,self.priority_streak)
            self.priority_streak=self.priority_streak+1 if self.open[n].high else 0
            args=self.waiting.pop(n)
            task=asyncio.create_task(self.run(*args))
            self.running[n]=task
            task.add_done_callback(lambda t,k=n:self.finished(k,t))

    def finished(self,n,t):
        if self.running.get(n) is t:
            del self.running[n]
            self.pump()

    async def run(self,*args):
        await self.guard(lambda:self.generate(*args))

    async def request(self,prompt,goal):
        key=(prompt,goal)
        entry=self.inflight.get(key)
        if entry is None:
            task=asyncio.create_task(asyncio.wait_for(isolated.ask(self.s.provider,prompt,goal,tokens=4800),90))
            entry=self.inflight[key]=[task,0]
        entry[1]+=1
        try:
            return await asyncio.shield(entry[0])
        finally:
            entry[1]-=1
            if not entry[1]:
                del self.inflight[key]
                if not entry[0].done():
                    entry[0].cancel()
                    await asyncio.gather(entry[0],return_exceptions=True)

    async def generate(self,c,rev,kind,goal,target):
        prompt=art.FORMAT
        if kind=="import":
            prompt='Group numbered strokes into objects in back-to-front order. Use every ID exactly once. Only JSON {"groups":[{"name":"дом","aliases":["домик"],"ids":[1,2]}]}. Russian names and grammatical aliases.'
            goal=json.dumps([[o["id"],o["lines"]] for o in target])
            if len(goal)>55000:
                raise Clarify("Слишком большой рисунок для группировки.")
        elif kind in ("replace","refine"):
            prompt+=" Return exactly one replacement object."
            if kind=="refine":
                obj=next(o for o in c.items if o["id"]==target)
                geometry=json.dumps(obj,ensure_ascii=False)
                if len(geometry)>30000:
                    raise Clarify("Объект слишком сложный для уточнения. Используйте замену.")
                prompt+=" Modify only this object, preserve its Russian name, aliases and unrequested features. Original polylines: "+geometry
        elif kind=="add":
            prompt+=" Return ONLY new objects. Existing names and bounding boxes: "+str([(o["name"],art.bounds(o)) for o in c.items])
        raw=await self.request(prompt,goal)
        if self.open.get(c.n) is not c or rev!=c.rev:
            self.say(f"Холст {c.n} уже изменился. Устаревший ответ отброшен.")
            return
        data=isolated.unpack(raw)
        if kind=="import":
            items=art.regroup(target,data["groups"])
        else:
            new=art.decode(data,c.next)
            if kind in ("replace","refine"):
                if len(new)!=1:
                    raise Clarify("Для замены нужен один объект.")
                if kind=="refine":
                    old=next(o for o in c.items if o["id"]==target)
                    new[0].update(name=old["name"],aliases=old["aliases"])
                items=[art.replace(o,new[0]) if o["id"]==target else o for o in c.items]
            else:
                items=c.items+new
        c.change(items)
        self.refresh(c)
        self.say(f"Холст {c.n} · "+art.listing(items))

    def saved(self):
        for path in sorted(self.root.glob("scene-????????????/state.json"),key=lambda p:p.stat().st_mtime,reverse=True):
            if re.fullmatch("scene-[a-f0-9]{12}",path.parent.name):
                try:
                    yield Canvas.load(path)
                except Exception:
                    self.say("Не прочитан "+path.parent.name)

    def create(self):
        if len(self.open)>=6:
            raise Clarify("Уже открыто шесть холстов.")
        if self.seq==70000:
            self.seq=max((c.n for c in self.saved()),default=70000)
        self.seq+=1
        c=Canvas(self.seq,self.root/("scene-"+uuid.uuid4().hex[:12]))
        c.folder.mkdir(parents=True)
        self.open[c.n]=self.current=c
        c.save()
        self.refresh(c)
        return c

    def drop(self,n):
        c=self.open.pop(n)
        self.s.notify("thumb34",number=n,path="")
        self.s.mem33.history.pop(c,None)
        self.waiting.pop(n,None)
        for pool in (self.running,self.timers):
            if n in pool:
                pool[n].cancel()
        if self.current is c:
            self.current=next(iter(self.open.values()),None)
            if self.current:
                self.refresh(self.current)
            else:
                self.s.notify("scene32",path="")
        c.save()

    async def close(self):
        tasks=list(self.running.values())+list(self.timers.values())
        self.waiting.clear()
        for task in tasks:
            task.cancel()
        for c in self.open.values():
            try:
                c.save()
            except OSError:
                self.say("Не удалось сохранить "+str(c.n))
        self.open.clear()
        self.current=None
        await asyncio.gather(*tasks,return_exceptions=True)

    def status(self):
        return " · ".join(f"{c.n} {len(c.items)} об." + (" ↑" if c.high else "")+(" пауза" if c.paused else "") for c in self.open.values())

    def handle(self,text):
        t=art.norm(text)
        if t in ("/scene","живой холст"):
            self.say(art.HELP)
        elif m:=re.fullmatch(r"(?:нарисуй на живом холсте|живой холст[, ]+нарисуй)[:, ]+(.+)",t):
            self.queue(self.create(),"new",m[1])
        elif m:=re.fullmatch(r"импортируй рисунок (\d+)",t):
            from . import continuity31 as old
            token=getattr(self.s.office,"tokens31",{}).get(int(m[1]))
            if not token or not old.file(token).exists():
                raise Clarify("Нет контрольной точки этого активного рисунка.")
            lines=art.traces(old.read(old.file(token)))
            self.queue(self.create(),"import","",lines)
        elif t=="импортируй последний рисунок":
            paths=[p for p in self.root.glob("project-*/drawing.svg") if not p.parent.is_symlink() and not p.is_symlink()]
            if not paths:
                raise Clarify("Не найден Results/project-*/drawing.svg.")
            lines=art.imported(max(paths,key=lambda p:p.stat().st_mtime))
            self.queue(self.create(),"import","",lines)
        elif m:=re.fullmatch(r"восстанови холст(?:ы| (\d+))",t):
            for c in self.saved():
                if len(self.open)>=6:
                    break
                if c.n not in self.open and (not m[1] or int(m[1])==c.n):
                    self.open[c.n]=c
                    self.current=self.current or c
                    self.refresh(c)
            self.say(self.status() or "Нет сохранённых холстов.")
        elif t=="покажи холсты":
            self.say(self.status() or "Нет открытых холстов.")
        elif m:=re.fullmatch(r"(выбери холст|приоритет холста|закрой холст|приостанови холст|продолжи холст|отмени задачу) (7\d{4})(?: (высокий|обычный))?",t):
            c=self.open.get(int(m[2]))
            if not c:
                raise Clarify("Холст не открыт.")
            if m[1] in ("закрой холст","отмени задачу"):
                self.drop(c.n)
                self.say("Холст закрыт. Копия сохранена.")
                return True
            if m[1]=="приоритет холста":
                if not m[3]:
                    raise Clarify("Высокий или обычный?")
                c.high=m[3]=="высокий"
            elif m[1]=="выбери холст":
                self.current=c
            else:
                c.paused=m[1]=="приостанови холст"
            c.save()
            self.refresh(c)
            self.pump()
            self.say(f"Холст {c.n} · "+art.listing(c.items))
        else:
            c=self.current
            if m:=re.fullmatch(r"(?:на холсте|холст) (\d+)[, ]+(.+)",t):
                c=self.open.get(int(m[1]))
                if not c:
                    raise Clarify("Холст не открыт.")
                t=m[2]
            elif c and (m:=re.fullmatch(r"(?:измени|сделай) (.+?)(?:[, ]+)(.+)",t)):
                labels=[art.norm(x) for o in c.items for x in [o["name"],*o["aliases"]]]
                if not any(t.split(" ",1)[1].startswith(x+d) for x in labels+["объект","слой"] for d in (" ",",")):
                    return False
            elif re.match(r"добавь (?:в |к |на |рисунок |текст |презентацию |речь )",t):
                return False
            elif not c or not re.match(r"^(объекты холста|сохрани холст|отмени правку|верни правку|удали|убери|сотри|поверни|перемести|сдвинь|передвинь|подвинь|увеличь|уменьши|перекрась|покрась|помести|перенеси|замени|добавь)\b",t):
                return False
            self.action(c,t)
        return True

    def action(self,c,t):
        if t=="объекты холста":
            self.say(f"Холст {c.n} · "+art.listing(c.items))
            return
        if t=="сохрани холст":
            folder=c.folder/("version-"+uuid.uuid4().hex[:12])
            folder.mkdir()
            art.export(c.items,folder)
            write(folder/"drawing.png",art.png(art.render(c.items)))
            self.say("Снимок всего плана · Results/"+c.folder.name+"/"+folder.name)
            return
        if t.startswith("измени "):
            request=t[7:]
            labels={art.norm(x) for o in c.items for x in [o["name"],*o["aliases"]]}
            labels.update(f"объект {o['id']}" for o in c.items)
            labels.update("объект "+art.WORDS[o["id"]] for o in c.items if o["id"]<len(art.WORDS))
            label=max((x for x in labels if any(request.startswith(x+d) for d in (" ",",",":","—"))),key=len,default="")
            goal=request[len(label):].lstrip(" ,:—")
            if not label or not goal:
                raise Clarify("Например, «Измени дом, добавь мансарду».")
            self.queue(c,"refine",goal,art.lookup(c.items,label)["id"])
            return
        if m:=re.fullmatch("замени (.+?) на (.+)",t):
            self.queue(c,"replace",m[2],art.lookup(c.items,m[1])["id"])
            return
        if t.startswith("добавь "):
            self.queue(c,"add",t[7:])
            return
        if t in ("отмени правку","верни правку"):
            undo=t.startswith("отмени")
            stack=c.undo if undo else c.redo
            if not stack:
                raise Clarify("Нет такой правки.")
            c.change(stack[-1],"undo" if undo else "redo")
        else:
            c.change(art.edit(c.items,t))
            self.s.mem33.note(c,[t])
        self.refresh(c)
        self.say(f"Холст {c.n} · "+art.listing(c.items))

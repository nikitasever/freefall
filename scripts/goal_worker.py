"""Unified session adapter and local output store. Application bindings are pinned during preview."""
import asyncio
import apps15
import hashlib
import json
from pathlib import Path
import re
import tempfile
import time
import uuid

from freefall.dialog9 import Draft, CONFIRM
from freefall.learn20 import digest, SECRET
from freefall import visual16, gestures17
from freefall.goals13 import HELP, PLAN, Mission, preview, structured, validate
from freefall.speech10 import WAKE, clean
from freefall.voice_auto import Clarify
from isolated_worker import ROOT, search, write_office


class Store:
    async def window(self,i,log):
        item=self.bindings[i]
        result=await apps15.window(item,lambda line:log(f"Окно {item['name']} · {line}"))
        if "visual" in item:
            log(f"Окно {item['name']} · {result}")
        return result

    async def publish(self,i,tool,body,log):
        if self.native and tool in ("document","spreadsheet"):
            async with self.locks.setdefault(tool,asyncio.Lock()):
                await apps15.publish(self,i,tool,body,log)
        else:
            await apps15.publish(self,i,tool,body,log)

    def __init__(self,path,native=False,bindings=None):
        self.native=native
        self.bindings=bindings or {}
        self.locks={}
        self.file_only=set()
        self.path=path
        self.files={}
        self.digests={}

    async def search(self,query):
        return await search("browser",query)

    def check_file(self,i):
        path=self.files[i]
        if (path.is_symlink() or not path.is_file() or
                hashlib.sha256(path.read_bytes()).hexdigest()!=self.digests[i]):
            raise Clarify(f"Файл шага {i} изменён извне. Работа остановлена.")

    def discard(self,i):
        if i in self.files:
            self.check_file(i)
            self.files.pop(i).unlink()
            del self.digests[i]

    def verify(self,i,tool,body):
        if not body.strip():
            raise Clarify("Нет данных для сохранения.")
        if tool=="analysis":
            return
        suffix={"document":".docx","spreadsheet":".xlsx"}.get(tool,".txt")
        dest=self.path/f"{i:02}-{tool}{suffix}"
        with tempfile.TemporaryDirectory(dir=self.path) as scratch:
            tmp=Path(scratch)/dest.name
            if tool=="document":
                from docx import Document
                write_office(tmp,body)
                expected=[line.removeprefix("# ") for line in body.splitlines()]
                if [p.text for p in Document(tmp).paragraphs]!=expected:
                    raise Clarify("Не совпадает текст DOCX.")
            elif tool=="spreadsheet":
                from openpyxl import load_workbook
                write_office(tmp,body)
                wb=load_workbook(tmp,read_only=True)
                try:
                    if not any(c.value is not None and str(c.value).strip() for row in wb.active for c in row):
                        raise Clarify("В таблице нет значений.")
                finally:
                    wb.close()
            else:
                tmp.write_text(body,encoding="utf-8-sig")
                if tmp.read_text(encoding="utf-8-sig")!=body.replace("\r\n","\n").replace("\r","\n"):
                    raise Clarify("Не совпадает текст TXT.")
            if dest.exists() or dest.is_symlink():
                raise Clarify("Итоговый файл уже существует.")
            digest=hashlib.sha256(tmp.read_bytes()).hexdigest()
            tmp.rename(dest)
            self.digests[i]=digest
            self.files[i]=dest


class Goals:
    def __init__(self,session,root=ROOT):
        self.s=session
        self.root=root
        self.planning=None
        self.task=self.mission=None
        self.number=50000
        self.bindings={}

    def active(self):
        return self.task is not None and not self.task.done()

    def status(self):
        m=self.mission
        return f"#{self.number} · цель · готово {len(m.done)}/{len(m.steps)}, выполняются {sorted(m.running)}"

    def cancel(self):
        if self.planning:
            self.planning.cancel()
            return
        if not self.active():
            raise Clarify("Нет активной цели.")
        self.task.cancel()

    async def close(self):
        if self.active():
            self.cancel()
        if self.task:
            await asyncio.gather(self.task,return_exceptions=True)

    def progress(self,state,message):
        self.s.notify("progress",number=self.number,app="Цель",state=state,message=message)

    async def handle(self,raw):
        text=clean(re.sub("^"+WAKE,"",raw,flags=re.I))
        dialog=self.s.dialog
        change=re.fullmatch(r"(?:измени|уточни) (?:общий план|план проекта)[, :—]+(.+)",text,re.I)
        if change:
            if self.active() and not self.mission.store.native and not self.mission.store.bindings:
                original=self.mission.goal
                if SECRET.search(change[1]) or len(original)+len(change[1])>3900:
                    raise Clarify("Исключите секретные данные или сократите поправку.")
                await self.close()
                dialog.say("Старый план остановлен. Уже записанные файлы сохранены отдельно.")
            elif not self.active() and dialog.draft and dialog.draft.mode=="goal13" and not dialog.draft.app and not self.bindings:
                original=dialog.draft.goal
                if SECRET.search(change[1]) or len(original)+len(change[1])>3900:
                    raise Clarify("Исключите секретные данные или сократите поправку.")
            else:
                raise Clarify("Нужен общий план без операций в окнах.")
            text="Моя цель — "+original+". Уточнение пользователя: "+change[1]
        if text.lower().rstrip(".!?") in ("/visual","визуально","покажи зрение"):
            dialog.draft=None
            dialog.say(visual16.HELP+" Пример — Визуально в окне два перетащи 120 90 в 330 180. "+visual16.NOTICE)
            return True
        if text.lower().rstrip(".!?") in ("/agent","покажи агента","агент"):
            dialog.draft=None
            dialog.say("Моя цель в приложениях — в окне два прочитай поле Итог, подготовь Word и Excel. Модель получит названия зарегистрированных программ. "+apps15.RISK)
            return True
        if text.lower().rstrip(".!?") in ("/goal","покажи планировщик","автоплан"):
            dialog.draft=None
            dialog.say(HELP)
            return True
        d=dialog.draft
        if d and d.mode=="goal13":
            dialog.draft=None
            if re.fullmatch(CONFIRM,text.rstrip(".!?"),re.I):
                if time.monotonic()>=d.until or self.active():
                    raise Clarify("Повторите цель.")
                native=d.app=="native"
                if (native or self.bindings) and self.s.office.active:
                    raise Clarify("Дождитесь завершения текущих операций с окнами.")
                apps15.recheck(self.s,self.bindings)
                self.root.mkdir(exist_ok=True,parents=True)
                path=self.root/("goal-"+uuid.uuid4().hex[:12])
                path.mkdir()
                self.number+=1
                self.mission=Mission(self.s.provider,d.goal,dict(d.parts),Store(path,native,self.bindings),
                                     lambda line:self.progress("running",line))
                self.progress("queued","Results/"+path.name)
                self.mission.learn_key=getattr(self,"plan_key",None) if not d.app else None
                self.mission.learn_epoch=getattr(getattr(self.s,"library",None),"epoch",None)
                self.task=asyncio.create_task(self.run(path))
                number=self.number
                def cancelled(t):
                    if t.cancelled():
                        self.s.notify("progress",number=number,app="Цель",state="cancelled",
                                      message="Остановлено. Промежуточные файлы в Results/"+path.name)
                self.task.add_done_callback(cancelled)
                return True
        visual=re.fullmatch(r"(?:/visual|визуально|визуальная цель)[ ,:—–-]+(.+)",text,re.I)
        if visual:
            dialog.draft=None
            if self.active():
                raise Clarify("Дождитесь завершения текущей цели.")
            goal=visual[1].strip()
            steps,self.bindings=visual16.plan(self.s,goal)
            apps15.resolve(self.bindings,self.s)
            notice=visual16.NOTICE
            if any(x.get("gesture") for x in self.bindings.values()):
                notice="Снимки выбранных окон получит Provider. Возможна плата за API. "+gestures17.NOTICE
            if any(x.get("visual","").lower().startswith("автономно ") for x in self.bindings.values()):
                notice="До 96 шагов и 36 жестов на окно без отдельных подтверждений. Кадры и подписи получит Provider. Возможны расходы API, ошибочные действия и смена фокуса. Только тестовые данные."
            if any("target" not in x for x in self.bindings.values()):
                notice+=" Запуск программы может перехватить фокус."
            dialog.draft=Draft("goal13","visual",goal,time.monotonic()+120,parts=tuple(steps.items()))
            dialog.say(preview(steps)+"\n"+apps15.describe(steps,False,self.bindings)+"\n"+
                notice+" «Подтверждаю» или «Отмена» за 2 минуты.")
            return True
        native=bool(re.match(r"(?:/agent|моя цель в приложениях|агент)[ ,:—–-]",text,re.I))
        m=re.fullmatch(r"(?:/agent|моя цель в приложениях|агент|/goal|моя цель|автоплан|спланируй и выполни|выполни цель)[ ,:—–-]+(.+)",text,re.I|re.S)
        if not m:
            return False
        dialog.draft=None
        if self.active():
            raise Clarify("Одна автономная цель за раз. Скажите «Статус» или «Останови цель».")
        goal=m[1].strip()
        if not goal:
            raise Clarify(HELP)
        self.plan_key=None
        library=getattr(self.s,"library",None)
        if library and not native and not SECRET.search(goal):
            self.plan_key=digest(goal,getattr(self.s,"provider_name",""))
        saved=library.get("goal",self.plan_key) if self.plan_key else None
        if not saved:
            dialog.say("Составляю план с настроенной моделью…")
        allowed=apps15.targets(self.s,goal) if native else {}
        prompt=PLAN if not native else PLAN.replace("No GUI, existing files","No arbitrary GUI or existing files")+apps15.EXTRA
        async def make():
            if saved:
                try:
                    cached=validate(saved)
                    if all(s.tool not in ("search","window") for s in cached.values()):
                        library.hit("goal",self.plan_key)
                        dialog.say("Использую проверенный план. Сверьте его перед запуском.")
                        return cached,{}
                except Clarify:
                    library.write("goal",self.plan_key,None)
            data=dict(goal=goal)
            if native:
                data["targets"]=list(allowed)
                data["required_targets"]=[k for k,v in allowed.items() if not v.get("optional")]
            for attempt in range(2):
                try:
                    steps=validate(await structured(self.s.provider,prompt,data),native=native)
                    return steps,apps15.bind(steps,allowed,goal)
                except Clarify as exc:
                    if attempt:
                        raise
                    data["validation_issue"]=str(exc)
                    dialog.say("Перестраиваю некорректный план…")
        self.planning=asyncio.create_task(make())
        try:
            steps,self.bindings=await self.planning
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                raise
            dialog.say("Планирование остановлено.")
            return True
        finally:
            self.planning=None
        apps15.resolve(self.bindings,self.s)
        dialog.draft=Draft("goal13","native" if native else "",goal,time.monotonic()+120,parts=tuple(steps.items()))
        dialog.say("Цель · "+goal+"\n"+preview(steps)+"\n"+apps15.describe(steps,native,self.bindings)+
            ("\n"+apps15.RISK if native else "")+
            "\nМодель получит данные шагов, поиск — показанные запросы. Возможна плата за API. "
            "До трёх попыток, операции в окнах однократны. «Подтверждаю» или «Отмена» за 2 минуты.")
        return True

    async def run(self,path):
        m=self.mission
        state="cancelled"
        message="Выполнение прервано."
        try:
            await asyncio.wait_for(m.run(),900)
            for i in m.store.files:
                m.store.check_file(i)
            state="done"
            message="Проверка пройдена."
        except Exception as exc:
            state="failed"
            message="Итог не подтверждён. "+(str(exc) if isinstance(exc,Clarify) else type(exc).__name__)
        finally:
            files=[p.name for _,p in sorted(m.store.files.items())]
            report=dict(goal=m.goal,plan=preview(m.steps),state=state,message=message,
                        files=files,sha256=m.store.digests,history=m.history)
            try:
                (path/"plan.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
            except OSError:
                message+=" Не удалось сохранить журнал."
        key=getattr(m,"learn_key",None)
        if key and self.s.library.epoch==m.learn_epoch:
            if state=="done" and not m.repairs:
                self.s.library.remember_goal(key,m.steps)
            elif state=="failed" or m.repairs:
                self.s.library.write("goal",key,None)
        self.progress(state,message+" Results/"+path.name+" · "+", ".join(files))

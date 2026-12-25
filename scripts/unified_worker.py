"""One ordered conversation for file jobs and explicit edits in open Office windows."""
import asyncio
import json
import re
import sys
import threading

from freefall.learn20 import Library, NAME, safe_jobs, digest, SECRET
from direct_worker import DirectPool
from freefall.memory9 import Preferences
from freefall.speech10 import DesktopConversation, WAKE, clean
from freefall.native9 import parse_local
from freefall.dialog9 import NAMES, infer_visual
from freefall.dialog9 import Dialogue, CONFIRM, ABORT, NAMES
from isolated_worker import ROOT, execute
from voice_auto import CANCEL, CONTROL, emit
from freefall.config import load_config
from freefall.isolated import Pool, plan
from freefall.providers import get_provider
from freefall.recovery import Journal
from freefall.voice_auto import Clarify, worker_error

OFFICE = r"(?:word|ворд|excel|эксель|powerpoint|пауэрпоинт)"
EDIT = re.compile(r"(?:запиши|впиши|добавь) в (?:открыт\w+ )?(?:ячейку )?([a-z]{1,3}\d+) (?:в )?(?:excel|эксель)[,:]? (.+)", re.I)
WORD = re.compile(r"добавь в (?:открытый )?(?:word|ворд) (?:текст|абзац)[,:]? (.+)", re.I)
TITLE = re.compile(r"(?:впиши|запиши) (?:в )?заголовок слайда (\d+) (?:в )?(?:powerpoint|пауэрпоинт)[,:]? (.+)", re.I)
TARGETS = {"таблицу":"spreadsheet", "документ":"document", "заметку":"notes",
           "рисунок":"png", "pdf":"pdf", "расчёт":"calculator", "расчет":"calculator"}
TARGET = "|".join(TARGETS)
CHANGE = re.compile(rf"(уточни|измени|переделай|лучше|добавь)(?: (?:в )?({TARGET}))?[, :—]+(.+)", re.I)
HALT = re.compile(rf"(?:отмени|останови) ({TARGET})[.!?]*", re.I)
QUESTION = "Уточните действие. Например, «добавь в Word текст Добрый день» или «создай новый документ»."


def office_command(text):
    # No generated text may reach Direct. Only explicit user-provided literals.
    for pattern, fmt in ((EDIT, "Excel {}: {}"), (WORD, "Word: {}"), (TITLE, "PowerPoint {}: {}")):
        m = pattern.fullmatch(text)
        if m:
            if re.search(r"[;\r\n]|\bпараллельно\b", text, re.I):
                raise Clarify(QUESTION)
            return fmt.format(*m.groups())
    if re.match(OFFICE + r"\b", text, re.I):
        for part in re.split(r"[;\r\n]+|\s+параллельно\s+", text, flags=re.I):
            if not re.fullmatch(OFFICE + r"(?:\s+status|\s+статус|(?:\s+(?:[a-z]+\d+|\d+))?\s+текст\s+.+)", part.strip(), re.I):
                raise Clarify("Для буквальной записи используйте «Excel B2 текст 42» или «PowerPoint 1 текст План».")
        return text
    return None


def number(value):
    return int(value) if value.isdigit() else "ноль один два три четыре пять шесть".split().index(value.lower())


class Session:
    def __init__(self, provider, journal, notify=emit, runner=execute, office=None):
        self.provider, self.journal, self.notify = provider, journal, notify
        self.office = office or DirectPool(notify=notify)
        from freefall.act.motion54 import Fleet
        self.fleet54=Fleet(self)
        self.office.seq = 10000
        from freefall.talk21 import Conversation
        self.talk=Conversation(self)
        self.memory = Preferences(journal.path.parent)
        self.dialog = Dialogue(self.office, notify, memory=self.memory)
        self.desktop = DesktopConversation(self.dialog)
        self.provider_name = getattr(provider, 'name', '')
        from goal_worker import Goals
        self.goals=Goals(self)
        from freefall.tasks26 import Tasks as Project
        self.project=Project(self,ROOT)
        from freefall.live32 import Live
        self.scenes=Live(self,ROOT)
        self.pending = asyncio.Queue(12)
        self.library=Library(journal.path.parent)
        from freefall.memory33 import Memory
        self.mem33=Memory(self)
        from freefall.adapt51 import Adaptive
        self.adaptive=Adaptive(self.library)
        self.sources51={}
        self.used51={}
        from freefall.economy53 import Shared
        self.shared53=Shared(lambda:self.adaptive.event("merged53"))
        self.learning={}
        self.completed_jobs={}
        self.plans = {}
        self.recent = {}
        self.planning = False

        async def run(job, context):
            entry = next(e for e in self.files.entries.values() if e.job is job)
            def progress(message):
                notify("progress", number=entry.number, app=job["app"], state="running", message=message)
            options = {}
            if runner is execute:
                options = dict(style=self.memory.values.get("стиль"), economy=self.memory.values.get("режим")=="экономный")
                from freefall.adapt51 import style
                self.used51.pop(entry.number,None)
                if job["app"] in ("notes","document","pdf") and not options["style"] and not style(job["text"]) and "дословно" not in job["text"].lower():
                    key=job["app"]+".style"
                    value=self.adaptive.get(key)
                    if value:
                        options["style"]=value
                        self.used51[entry.number]=(key,value)
            from freefall.economy53 import current
            token=current.set(self.shared53 if options.get("economy") and job["app"] in ("notes","document","pdf","spreadsheet") else None)
            try:
                return await runner(provider, job, context, open_apps=False,
                                    output_id=entry.output_id, progress=progress, **options)
            finally:current.reset(token)
        def progress(kind, **fields):
            n=fields.get("number")
            if fields.get("state") in ("failed","cancelled"):self.used51.pop(n,None)
            if fields.get("state") in ("failed","cancelled","done") and n in self.learning:
                group=self.learning.pop(n)
                if fields["state"]=="failed":group["failed"]=True
                if fields["state"]!="done" or self.files.entries[n].job!=group["original"][n]:
                    group["invalid"]=True
                    self.plans.pop(group["key"],None)
                    self.library.write("plan",group["key"],None)
                group["pending"].discard(n)
                if not group["pending"]:
                    result="fail" if group["failed"] else "changed" if group["invalid"] else "ok"
                    self.adaptive.event(group["source"]+"."+result)
                if not group["pending"] and not group["invalid"]:
                    self.library.remember_plan(group["key"],group["text"],list(group["original"].values()))
            if fields.get("state") == "done":
                item = self.files.entries[fields["number"]]
                if n in self.used51:
                    k,v=self.used51.pop(n)
                    self.adaptive.used({k:v})
                if item.job["app"] in ("notes","document","pdf") and "дословно" not in item.job["text"].lower():
                    from freefall.adapt51 import style
                    from freefall.desktop10 import SECRET
                    value=style(item.job["text"])
                    if value and not SECRET.search(item.job["text"]):
                        self.adaptive.observe({item.job["app"]+".style":value})
                if not item.deps and safe_jobs([item.job]):
                    self.completed_jobs[item.number]=dict(item.job)
                    if len(self.completed_jobs)>24:
                        self.completed_jobs.pop(next(iter(self.completed_jobs)))
                if item.job["app"] in ("notes","document","spreadsheet","pdf") and len(item.result) <= 6000:
                    self.recent[item.number] = (item.job.copy(), item.result)
                    if len(self.recent) > 8:
                        self.recent.pop(next(iter(self.recent)))
            notify(kind, **fields)
        self.files = Pool(run, progress)
        self.files.checkpoint = journal.save

    def target(self, label=None, num=None):
        candidates = [e for e in self.files.entries.values()
                      if e.state in ("running", "queued") and (num is None or e.number == num)
                      and (not label or e.job["app"] == TARGETS[label.lower()])]
        if len(candidates) != 1:
            raise Clarify("Нет однозначной активной задачи. Назовите её номер.")
        return candidates[0]

    def cancel(self, num):
        if num in self.fleet54.active:
            self.fleet54.active[num][1].change("stop")
            return
        self.dialog.draft = None
        if num in self.scenes.open:
            self.scenes.drop(num)
            return
        if num>=60001 and self.project.control(f"отмени задачу {num}"):
            return
        if self.goals.active() and num==self.goals.number:
            self.goals.cancel()
        elif num in self.files.entries:
            self.files.cancel(num)
        elif any(n == num for n, _ in self.office.active.values()):
            self.office.cancel(num)
        else:
            raise Clarify("Задача уже завершена или номер не найден.")

    def plan_key(self,text):
        return digest(self.provider_name,text)

    async def make_plan(self, text):
        import time
        key=self.plan_key(text)
        def source(method):
            if len(self.sources51)>=40:self.sources51.pop(next(iter(self.sources51)))
            self.sources51[key]=method
            self.adaptive.event(method)
            if method in ("cache","saved") and not re.match(r"^(запиши дословно|посчитай|вычисли|calculate)\b",text,re.I):
                self.adaptive.event("skipped")
        hit=self.plans.get(key)
        if hit and time.monotonic()-hit[0]<180:
            self.notify("notice",message="Использован недавний план. Результат будет создан заново.")
            source("cache")
            return [dict(j,after=list(j["after"])) for j in hit[1]]
        known=self.library.restore(key,text)
        if known:
            self.notify("notice",message="Успешный план из памяти · пропущено планирование")
            source("saved")
            return known
        from freefall.adapt51 import counter
        calls=[0]
        token=counter.set(calls)
        try:
            jobs=await asyncio.wait_for(plan(self.provider,text),45)
        finally:
            counter.reset(token)
            if calls[0]:self.adaptive.event("calls",calls[0])
        source("fresh" if calls[0] else "local")
        if len(self.plans)>=12:
            self.plans.pop(next(iter(self.plans)))
        self.plans[key]=(time.monotonic(),[dict(j,after=list(j["after"])) for j in jobs])
        return jobs

    def track(self,text,jobs):
        if not safe_jobs(jobs):
            return
        start=self.files.seq-len(jobs)+1
        original={start+i:dict(job,after=list(job["after"])) for i,job in enumerate(jobs)}
        group=dict(original=original,source=self.sources51.pop(self.plan_key(text),"local"),failed=False,key=self.plan_key(text),text=text,pending=set(original),invalid=False)
        for n in original:
            self.learning[n]=group

    def local33(self,text):
        reply=self.adaptive.handle(text) or self.mem33.handle(text)
        if reply is not None:
            self.dialog.draft=None
            self.notify("notice",message=reply)
            return True
        return self.scenes.handle(text)

    def skill(self,text):
        lib=self.library
        tab=lib.tab_rule(text)
        if tab:
            return tab
        if text.lower() in ("/skills","покажи сценарии"):
            return lib.summary()
        if text in ("/learn-off","/learn-on","/forget-skills"):
            self.mem33.history.clear()
            self.mem33.suggested.clear()
            self.learning.clear()
            self.completed_jobs.clear()
            self.plans.clear()
            lib.reset({"/learn-off":"off","/learn-on":"on","/forget-skills":"clear"}[text])
            return lib.summary()
        save=re.fullmatch(rf"(запомни|исправь) сценарий ({NAME}?) по задаче (\d+)",text,re.I)
        use=re.fullmatch(rf"(повтори|забудь|покажи) сценарий ({NAME})",text,re.I)
        if not save and not use:
            if re.match(r"^(запомни|исправь|повтори|забудь|покажи) сценарий\b",text,re.I):
                raise Clarify("Пример — Запомни сценарий Отчёт по задаче 1")
            return
        verb,name=(save or use).groups()[:2]
        name=name.strip()
        key=digest(name.casefold())
        value=lib.get("recipe",key)
        if save:
            job=self.completed_jobs.get(int(save[3]))
            if not job or SECRET.search(name):
                raise Clarify("Нужна завершённая отдельная файловая задача текущей сессии без секретов.")
            if bool(value)!=(verb.lower()=="исправь"):
                raise Clarify("Для нового сценария скажите «Запомни», для существующего — «Исправь».")
            if not lib.write("recipe",key,dict(name=name,job=job)):
                raise Clarify("Обучение отключено или запись недоступна.")
            return "Запомнил сценарий "+name
        if not value or not safe_jobs([value["job"]]) or value["job"]["after"]:
            raise Clarify("Сценарий недоступен.")
        if verb.lower()=="забудь":
            lib.write("recipe",key,None)
            return "Сценарий удалён."
        if verb.lower()=="покажи":
            return name+" · "+value["job"]["text"]
        if not self.files.seq and self.journal.path.exists():
            raise Clarify("Сначала /restore или /discard.")
        if self.files.seq>=9999:
            raise Clarify("Начните новую сессию.")
        self.files.submit([value["job"]])
        lib.hit("recipe",key)
        return "Повторяю "+name+" с сохранёнными уточнениями в новом файле."

    async def command(self, text):
        if not 1 <= len(text) <= 4000:
            raise Clarify(QUESTION)
        if text == "/forget-all":
            self.talk.forget()
            self.skill("/forget-skills")
            self.recent.clear()
        phrase=clean(re.sub("^"+WAKE,"",text,flags=re.I))
        from freefall import control49
        if control49.handle(self,phrase):return
        from freefall import content48
        if content48.handle(self,phrase):return
        from freefall import resume42
        if resume42.command(self,phrase):return
        from freefall import design39
        if design39.handle(self,phrase):return
        from freefall import pipeline40
        if pipeline40.handle(self,phrase):return
        from freefall import agents39
        if agents39.handle(self,phrase):return
        from freefall import ide38
        if ide38.handle(self,phrase):
            return
        from freefall.file36 import classify
        item=classify(phrase)
        if item and item[0]=="bundle":
            from freefall.desktop10 import SECRET
            if not item[1] or SECRET.search(phrase):
                raise Clarify("Назовите тему проекта без секретных данных.")
            self.dialog.draft=None
            self.office.dispatch_group({f"Office/{self.office.seq+1}":dict(bundle38=item[1],provider=self.provider_name)})
            return
        from freefall.live.intent36 import route, SITES
        choice=route(phrase)
        if choice and (choice[0]=="scroll" or (choice[0]=="open" and choice[1] in SITES)):
            raise Clarify("Для вкладок и прокрутки выберите «Управление», затем включите «Разговор».")
        if self.local33(phrase):
            return
        reply=self.skill(phrase.rstrip(".!?"))
        if reply:
            self.dialog.draft=None
            self.notify("notice",message=reply)
            return
        if re.fullmatch(r"обработай (?:фото|фотографии)(?: из папки)?[, ]+(?:убери фон[, ]+улучши освещение[, ]+)?и (?:подготовь|создай|сделай) презентацию[.!?]*",phrase,re.I):
            text="/photos "+str(ROOT.parent/"Photos")
        if text.startswith("/"):
            self.dialog.draft = None
        if text in ("/restore", "/discard"):
            if self.files.seq or not self.journal.path.exists():
                raise Clarify("Нет очереди для восстановления в новой сессии.")
            if text == "/restore":
                self.journal.restore(self.files)
            else:
                self.journal.clear()
                self.notify("notice", message="Очередь удалена.")
            return
        if text in ("/memory","/forget-all"):
            await self.dialog.handle(text,self.provider_name)
            return
        if not self.files.seq and self.journal.path.exists():
            raise Clarify("Есть незавершённые задания. Введите /restore или /discard.")
        if re.match(r"^/(?:photos|photoshop|detect|web|blender)(?: |$)",text):
            if self.goals.active():
                raise Clarify("Дождитесь завершения активной цели.")
            from freefall.studio19 import parse
            task=parse(text)
            self.office.dispatch({task[0].capitalize():dict(studio=task)})
            return
        autonomous=re.fullmatch(r"(?:самостоятельно|выполни самостоятельно)[ ,:—]+(.+)",phrase,re.I)
        if autonomous:
            phrase=autonomous[1]
            text="Моя цель — "+phrase
        from freefall import continuity31
        if continuity31.command(self,phrase) or continuity31.addition(self,phrase):
            return
        from freefall import layout26,workspace27
        from freefall.everyday30 import detail_command
        if detail_command(self,phrase):
            return
        if workspace27.control(self,phrase.rstrip(".!?")):
            return
        from freefall.everyday30 import natural
        shortcut=natural(phrase)
        if shortcut:
            phrase=shortcut
        if workspace27.handle(self,phrase.rstrip(".!?")):
            return
        if layout26.handle(self,phrase.rstrip(".!?")):
            return
        if self.project.control(phrase.rstrip(".!?")) or self.project.start(phrase):
            return
        if await self.goals.handle(text):
            return
        if self.goals.active() and (self.goals.mission.store.native or self.goals.mission.store.bindings) and re.fullmatch(
                CONFIRM,text.strip().rstrip(".!?"),re.I) and self.dialog.draft:
            self.dialog.draft=None
            raise Clarify("Дождитесь завершения цели в приложениях.")
        from freefall import parallel23
        if parallel23.handle(self,phrase):
            return
        from freefall import autostart11
        if autostart11.handle(self.dialog,text,self.provider_name):
            return
        # Known utilities and file requests work with a wake word, too.
        spoken = clean(re.sub("^"+WAKE,"",text,flags=re.I))
        if re.match(r"^(?:посчитай|вычисли|создай (?:документ|таблицу|заметку)|запиши дословно|нарисуй|запомни|забудь|покажи память|измени цель|уточни цель|измени задачу|повтори задачу|новая версия задачи)\b",spoken,re.I):
            text=spoken
        if await self.desktop.handle(text, self.provider, self.provider_name):
            return
        wake = re.fullmatch(r"(?:фрифолл?|фри фолл?|freefall)[, :—]+(.+)",text,re.I)
        if wake:
            phrase = wake[1].strip()
            self.dialog.draft=None
            if re.match(r"(?:проверяй|найди|следи|ищи|анализируй окно|наблюдай за окном|заполни|создай слои)\b", phrase,re.I):
                if await self.dialog.handle(phrase,self.provider_name):
                    return
            proposal=await infer_visual(self.provider,phrase)
            self.dialog.propose(*proposal)
            return
        if await self.dialog.handle(text, self.provider_name):
            return
        copy = re.fullmatch(r"новая версия задачи (?:номер )?#?(\d{1,4})[.,: —]+(.+)", text, re.I)
        if copy:
            if int(copy[1]) not in self.recent:
                raise Clarify("Короткий результат этой задачи недоступен в текущей сессии.")
            job, previous = self.recent[int(copy[1])]
            request = "Создай новую версию по предыдущему результату. Изменения пользователя: " + copy[2]
            if len(request)>4000 or self.files.seq >= 9999:
                raise Clarify("Слишком длинная команда или сессия.")
            self.files.submit([dict(job, text=request, after=[])], prior=previous)
            return
        if re.match("новая версия",text,re.I):
            raise Clarify("Например, «Новая версия задачи 1, сократи вдвое».")
        if text.startswith("/"):
            from freefall.vision8 import request
            app,spec=request(text)
            self.dialog.start(app, spec, self.provider_name)
            return
        local = parse_local(text,NAMES)
        if local:
            app,command = local
            self.office.dispatch({app:command})
            return
        from freefall.windows7 import parse_window
        window = parse_window(text)
        if window:
            app, command = window
            key = app + ("/watch" if command[0]=="watch" else "")
            self.office.dispatch({key: {"window":command}})
            return
        direct = office_command(text)
        if direct:
            self.office.submit(direct)
            return
        control = CONTROL.fullmatch(text)
        change = CHANGE.fullmatch(text)
        if control:
            verb, value, body = control.groups()
            num = number(value)
            if verb.lower() in ("повтори", "retry") and not body:
                self.files.retry(num)
                return
            entry = self.target(num=num)
            if not body or verb.lower() in ("повтори", "retry"):
                raise Clarify("Уточните изменение или назовите только номер для повтора.")
            replace = verb.lower() in ("замени", "replace")
        elif change:
            if re.search(r"\b" + OFFICE + r"\b", text, re.I) or re.match(r"измени зада",text,re.I):
                raise Clarify(QUESTION)
            verb, label, body = change.groups()
            entry = self.target(label)
            replace = False
            if verb.lower() in ("добавь","лучше"):
                body = verb + " " + body
        else:
            if re.match(r"(отмени|останови|измени|замени|повтори|уточни|лучше|переделай|добавь|retry|replace|/)", text, re.I):
                raise Clarify(QUESTION)
            jobs = await self.make_plan(text)
            if self.files.seq + len(jobs) >= 10000:
                raise Clarify("Начните новую сессию.")
            self.files.submit(jobs)
            self.track(text,jobs)
            return
        if not replace:
            self.amend(entry,body)
        else:
            jobs=await self.make_plan(body)
            self.files.revise(entry.number,jobs)

    def amend(self,entry,body):
        if entry.job["app"] not in ("notes","document","spreadsheet","pdf","png"):
            raise Clarify("Для полного изменения используйте «замени задачу номер …».")
        source=entry.replacement or entry.job
        body=source["text"]+"\nУточнение пользователя с приоритетом над предыдущими требованиями: "+body
        if len(body)>4000:
            raise Clarify("Слишком длинное уточнение. Замените задание целиком.")
        job=dict(source,text=body,after=[])
        if entry.replacement is not None:
            entry.replacement=dict(job,after=entry.job["after"])
            self.files.save()
        else:
            self.files.revise(entry.number,[job])

    def accept(self, text):
        if hasattr(self,"flow64") and self.flow64.echo(text):return
        # Do not let a queued confirmation authorize a preview that was not shown yet.
        self.project.interrupt()
        self.talk.interrupt()
        if len(text)>4000:
            raise Clarify("Сократите запрос.")
        from freefall import flow64
        if (re.match(r"^поток[, :—]",text,re.I) or (hasattr(self,"flow64") and not re.match(WAKE,text,re.I))) and flow64.get(self).hear(text):return
        plain54=re.sub("^"+WAKE,"",text.strip(),flags=re.I)
        from freefall import work54
        from freefall import gemini59
        from freefall import route60
        if route60.handle(self,plain54):return
        if gemini59.handle(self,plain54):return
        if work54.handle(self,plain54):return
        if self.fleet54.handle(plain54):return
        from freefall import control49
        if control49.handle(self,re.sub("^"+WAKE,"",text.strip(),flags=re.I)):return
        from freefall import content48
        if content48.handle(self,re.sub("^"+WAKE,"",text.strip(),flags=re.I)):return
        from freefall import resume42
        if resume42.command(self,re.sub("^"+WAKE,"",text.strip(),flags=re.I)):
            return
        from freefall import ide38
        if ide38.handle(self,re.sub("^"+WAKE,"",text.strip(),flags=re.I)):
            return
        if self.local33(re.sub("^"+WAKE,"",text.strip(),flags=re.I)):
            return
        from freefall import workspace27
        from freefall.everyday30 import detail_command
        from freefall.continuity31 import addition
        if addition(self,re.sub("^"+WAKE,"",text.strip(),flags=re.I)):
            return
        if detail_command(self,re.sub("^"+WAKE,"",text.strip(),flags=re.I)):
            return
        if workspace27.control(self,re.sub("^"+WAKE,"",text.strip(),flags=re.I).rstrip(".!?")):
            return
        if self.project.control(re.sub("^"+WAKE,"",text.strip(),flags=re.I).rstrip(".!?")):
            return
        text=self.talk.handle(text.strip())
        if not text:
            return
        without_wake = re.sub("^"+WAKE, "", text, flags=re.I)
        if re.fullmatch(CONFIRM+"|"+ABORT+"|статус|что сейчас делаешь|какие задачи выполняются",without_wake.rstrip(".!?"),re.I):
            text = without_wake
        plain = text.strip().rstrip(".!?").strip()
        if re.fullmatch(CONFIRM, plain, re.I) and (
            self.planning or not self.pending.empty() or self.dialog.draft is None
        ):
            raise Clarify("Дождитесь предварительного просмотра и повторите подтверждение.")
        stop = re.fullmatch(r"останови анализ (?:в )?(\w+)", plain, re.I)
        if stop:
            app = NAMES.get(stop[1].lower()) or next((key for key in self.dialog.active if key.casefold()==stop[1].casefold()),None)
            self.dialog.draft = None
            self.office.cancel(self.dialog.current(app)[0])
            return
        if re.fullmatch(ABORT, plain, re.I) and self.dialog.draft:
            self.dialog.draft = None
            self.notify("notice", message="Запрос отменён.")
            return
        if re.fullmatch(r"(останови|отмени|стоп) (?:мою )?цель[.!?]*",without_wake,re.I):
            if self.dialog.draft and self.dialog.draft.mode=="goal13":
                self.dialog.draft=None
                self.notify("notice",message="Цель отменена.")
            else:
                self.goals.cancel()
            return
        # Cancellation and status bypass slow planning.
        if re.fullmatch(r"(статус|что сейчас делаешь|какие задачи выполняются)[.!?]*", text, re.I):
            rows = [f"#{e.number} {e.job['app']} ({e.state})" for e in self.files.entries.values()]
            rows.extend(f"#{n} {app}" for app,(n,_) in self.office.active.items())
            if self.goals.active():
                rows.append(self.goals.status())
            if self.scenes.open:
                rows.append("Холсты · "+self.scenes.status())
            if self.project.active():
                rows.append("Проект · "+self.project.state)
            if self.pending.qsize() or self.planning:
                rows.append("Обрабатываю команды")
            self.talk.say(", ".join(rows) or "Активных задач нет.")
            return
        cancel = CANCEL.fullmatch(text)
        halt = HALT.fullmatch(text)
        if cancel:
            self.cancel(number(cancel[1]))
        elif halt:
            self.cancel(self.target(halt[1]).number)
        elif self.pending.full():
            raise Clarify("Очередь заполнена.")
        else:
            self.pending.put_nowait(text)

    async def consume(self):
        while True:
            text = await self.pending.get()
            try:
                self.planning = True
                await self.command(text)
            except Exception as exc:
                self.notify("error", message=worker_error(exc))
            finally:
                self.planning = False
                self.pending.task_done()

    async def close(self, stop):
        if hasattr(self,"flow64"):await self.flow64.close()
        from freefall import gemini59
        gemini59.reset(self)
        self.files.checkpoint = None
        tasks = [e.task for e in self.files.entries.values() if e.task]
        self.files.cancel()
        await self.scenes.close()
        await self.project.close()
        await self.talk.close()
        await self.goals.close()
        if stop:
            from freefall.restart43 import suspend
            for key in getattr(self.office,"points43",{}).values():suspend(key)
        await self.fleet54.close()
        await self.office.close()
        await asyncio.gather(*tasks, return_exceptions=True)
        if stop and self.files.seq:
            self.journal.clear()
        self.journal.close()


async def main():
    from freefall._win32 import ensure_dpi_aware
    ensure_dpi_aware()
    loop = asyncio.get_running_loop()
    queue = asyncio.Queue()
    def read():
        for line in sys.stdin.buffer:
            loop.call_soon_threadsafe(queue.put_nowait, line)
            try:
                message=json.loads(line.decode("utf-8-sig"))
            except (ValueError,RecursionError):
                continue
            if isinstance(message,dict) and message.get("type")=="stop":
                return
        loop.call_soon_threadsafe(queue.put_nowait, None)
    reader=threading.Thread(target=read, daemon=True)
    reader.start()
    session = None
    stop = False
    try:
        while (line := await queue.get()) is not None:
            try:
                request = json.loads(line.decode("utf-8-sig"))
                kind = request["type"]
                if kind == "stop":
                    stop = True
                    break
                if kind=="warm355":
                    # Load parsers while listening. Do not initialize a provider,
                    # acquire a journal or dispatch any task until a final request.
                    from freefall import live32,memory33,workspace27,everyday30,continuity31
                    continue
                if kind=="spoken64" and session:
                    from freefall.flow64 import get
                    get(session).spoken(str(request.get("text",""))[:3000])
                    continue
                if kind=="interrupt" and session:
                    if hasattr(session,"flow64"):session.flow64.interrupt65()
                    session.project.interrupt()
                    session.talk.interrupt()
                    continue
                if kind == "cancel" and session:
                    session.cancel(request["number"])
                elif kind == "unified":
                    if not session:
                        name = request["provider"]
                        session = Session(get_provider(name, load_config()), Journal(ROOT, name))
                        session.provider_name=name
                        worker = asyncio.create_task(session.consume())
                    if request["provider"] != name:
                        raise Clarify("Сначала остановите сессию.")
                    session.talk.epoch=request.get("epoch",0)
                    session.accept(request["text"].strip())
            except Exception as exc:
                emit("error", message=worker_error(exc))
    finally:
        if stop:
            reader.join(timeout=2)
        if session:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
            await session.close(stop)


if __name__ == "__main__":
    asyncio.run(main())

"""Bounded conversation. Assistant output can only become speech or text."""
import asyncio
from collections import deque
import re
import time
from .types import Message
from .speech10 import WAKE
from .voice_auto import Clarify

TAIL = re.compile(r"(?:\b(?:и|или|для|по|про|с|из|на|за|о|в|к|чтобы|затем|который|потом|насчёт|если|добавь|создай|подготовь|напиши|сделай|измени|расскажи|объясни|сравни)|\.\.\.|…|[,—:])$",re.I)
FRESH = re.compile(r"^(?:/|(?:стоп|отмен\w*|останови|новая команда|начни заново|подтверждаю|не подтверждаю|статус|поручение|к задачам|давай поговорим|повтори сценарий|запомни|забудь|покажи окна|визуально|открой|запусти|фрифолл?|freefall)\b)",re.I)
TYPES={"document":"документ","spreadsheet":"таблица","notes":"заметка","pdf":"PDF","png":"рисунок"}


class Fragments:
    def __init__(self,clock=time.monotonic):
        self.clock=clock
        self.clear()

    def clear(self):
        self.text=""
        self.until=0
        self.parts=0

    def add(self,text):
        text=text.strip()
        reset=re.fullmatch("сначала|начни заново|сбрось фразу",text.rstrip(".!?"),re.I)
        if not text or reset or self.clock()>=self.until or FRESH.match(text) or re.match(r"^(?:вопрос|обсудим задачу|замолчи|помолчи|прерви ответ|не надо|режим разговора)\b",text,re.I):
            self.clear()
        if reset:
            return ""
        if self.text and re.match(r"^(?:поправка|я имел в виду|я имела в виду)[, :—]+",text,re.I):
            self.clear()
            text=re.sub(r"^(?:поправка|я имел в виду|я имела в виду)[, :—]+","",text,flags=re.I)
        if self.text:
            if re.match(r"^(?:нет[, ]+|лучше |точнее )",text,re.I):
                text=re.sub(r"^(?:нет[, ]+|лучше |точнее )","",text,flags=re.I)
            text=self.text+" "+text
        if self.parts>=4 or len(text)>4000:
            self.clear()
            raise Clarify("Слишком длинная фраза. Начните заново.")
        cleaned=text.rstrip(" .!?") if not text.endswith("...") else text
        stem=re.sub("^"+WAKE,"",text,flags=re.I)
        if (not FRESH.match(stem) or re.match(r"^(?:поручение|визуально)[, :—]+",stem,re.I)) and (
                re.search(r"\b(?:а в|а во|а|для того чтобы|потому что|то есть|хочу чтобы|в задачах? \d+ и \d+|в задаче \d+|в таблице|в документе|в заметке|в обеих|в тех же задачах|э+|эм+)$",cleaned,re.I) or TAIL.search(cleaned) or text.count("«")>text.count("»") or text.count('"')%2):
            self.text=re.sub(r"\s+(?:э+|эм+)$","",cleaned.rstrip("… ."),flags=re.I)
            self.until=self.clock()+12
            self.parts+=1
            return None
        self.clear()
        return text


class Conversation:
    def __init__(self,session):
        from .dialog50 import Follow
        self.follow=Follow()
        self.s=session
        self.chat=False
        self.turns=deque(maxlen=6)
        self.contexts={None:self.turns}
        self.task=None
        self.epoch=0
        self.choice=None
        self.serial=0
        self.partial=None

    def interrupt(self):
        if self.partial:
            question,spoken=self.partial
            self.turns.append((question,spoken[:1800]+" [ответ прерван]"))
            self.partial=None
        self.serial+=1
        if self.task and not self.task.done():
            self.task.cancel()

    def forget(self):
        self.follow.reset()
        self.interrupt()
        self.turns=deque(maxlen=6)
        self.contexts={None:self.turns}
        self.choice=None
        self.chat=False

    def say(self,text):
        self.s.notify("reply",message=text,epoch=self.epoch)

    async def close(self):
        self.forget()
        if self.task:
            await asyncio.gather(self.task,return_exceptions=True)

    async def answer(self,question,serial):
        from .adapt51 import style as detect
        profile=getattr(self.s,"adaptive",None)
        explicit=detect(question) if not question.startswith("{") else None
        preferred=self.s.memory.values.get("стиль")
        learned=profile.get("chat.style") if profile and not (preferred or explicit) else None
        style=explicit or preferred or learned or "кратко"
        prompt=("Веди разговор на языке пользователя. Стиль ответа — "+style+
                ". Ты отвечаешь только словами. Не утверждай, что выполнил операцию или видишь экран. "
                "Не выдумывай результаты работы. Чтобы дать команду, пользователь может сказать «Поручение» перед ней.")
        messages=[Message("system",prompt)]
        economy = self.s.memory.values.get("режим") == "экономный"
        history = list(self.turns)[-3:] if economy else self.turns
        for q,a in history:
            messages.extend([Message("user",q),Message("assistant",a)])
        messages.append(Message("user",question))
        started = time.monotonic()
        first = True

        def send(text):
            nonlocal first
            if first:
                first = False
                self.s.notify("reply",message=text,epoch=self.epoch,
                              first_ms=round((time.monotonic()-started)*1000))
            else:
                self.say(text)

        self.partial=(question[:1200],"")
        answer=""
        chunk=""
        try:
            async with asyncio.timeout(45):
                async for delta in self.s.provider.stream(messages,max_tokens=260 if economy else 450):
                    if serial!=self.serial:
                        return
                    chunk+=delta
                    answer+=delta
                    # A stream delta can end halfway through a word.
                    limit = 90 if first else 180
                    while len(chunk) > limit:
                        split = chunk.rfind(" ", 0, limit + 1)
                        if split <= 0:
                            split = chunk.find(" ", limit)
                        if split < 0:
                            break
                        part, chunk = chunk[:split], chunk[split+1:]
                        if part.strip():
                            self.partial=(question[:1200], answer[:len(answer)-len(chunk)])
                            send(part.strip())
                        limit = 180
                    if re.search(r"[.!?…]\s*$",chunk):
                        self.partial=(question[:1200],answer)
                        send(chunk.strip())
                        chunk=""
            if serial!=self.serial:
                return
            self.partial=None
            if chunk.strip():
                send(chunk.strip())
            if answer.strip():
                self.turns.append((question[:1200],answer[:1800]))
                if profile and explicit:profile.observe({"chat.style":explicit})
                if profile and learned:profile.used({"chat.style":learned})
            else:
                self.say("Не получил ответ. Повторите вопрос.")
        except Exception:
            if serial==self.serial:
                self.partial=None
                self.say("Не удалось получить ответ. Проверьте Provider.")

    def revise(self,ids,body):
        if not ids:
            raise Clarify("Нет подходящей активной файловой задачи.")
        if len(ids)>1:
            self.choice=(ids,body,time.monotonic()+30)
            self.say("Какую задачу изменить? Назовите номер. "+", ".join(
                f"{n} — {TYPES[self.s.files.entries[n].job['app']]}" for n in ids))
            return
        n=ids[0]
        entry=self.s.target(num=n)
        # Reuse the same revision path as numbered file corrections.
        self.s.amend(entry,body)
        self.follow.last=(n,)
        self.follow.until=self.follow.clock()+60
        self.say(f"Уточнение принято для задачи {n}.")

    def handle(self,text):
        plain=re.sub("^"+WAKE,"",text,flags=re.I).rstrip(".!?").strip()
        low=plain.casefold()
        if low in ("давай поговорим","начни разговор","режим разговора","/talk"):
            self.chat=True
            self.s.dialog.draft=None
            self.say("Слушаю. Чтобы дать задачу, скажите «Поручение». Для выхода скажите «К задачам».")
            return None
        if low in ("к задачам","заверши разговор","конец разговора","/tasks"):
            self.chat=False
            self.turns=self.contexts[None]
            self.say("Слушаю команды.")
            return None
        if low in ("забудь разговор","/forget-chat"):
            self.forget()
            self.say("Контекст беседы очищен.")
            return None
        if low in ("тише","замолчи","прерви ответ","помолчи"):
            return None
        if self.follow.handle(self,plain):return None
        self.choice,choice=None,self.choice
        if choice and time.monotonic()<choice[2]:
            pick=re.fullmatch(r"(?:(?:номер|задача|задачу) )?(\d+|один|два|три|четыре|пять|шесть)",low)
            if pick:
                n=int(pick[1]) if pick[1].isdigit() else "ноль один два три четыре пять шесть".split().index(pick[1])
                if n not in choice[0]:
                    raise Clarify("Этот номер не входил в список.")
                self.revise([n],choice[1])
                return None
            if low in ("отмена","не надо","забудь"):
                self.say("Уточнение отменено.")
                return None
        forced=re.fullmatch(r"поручение[, :—]+(.+)",re.sub("^"+WAKE,"",text,flags=re.I),re.I)
        if forced:
            text=forced[1].strip()
            if text.startswith("/"):
                raise Clarify("Служебные команды вводите текстом.")
            plain=text.rstrip(".!?").strip()
        discuss=re.fullmatch(r"обсудим задачу (\d+)[, :—]+(.+)",plain,re.I)
        if discuss and not self.s.dialog.draft:
            n=int(discuss[1])
            entry=self.s.files.entries.get(n)
            job=(entry.replacement or entry.job) if entry else self.s.completed_jobs.get(n)
            if not job or job["app"] not in TYPES:
                raise Clarify("Назовите номер файловой задачи этой сессии.")
            from .desktop10 import SECRET
            if SECRET.search(job["text"]):
                raise Clarify("Не передаю конфиденциальную задачу в беседу.")
            import json
            self.turns=self.contexts.setdefault(n,deque(maxlen=6))
            data=json.dumps(dict(task=job["text"][:1500],question=discuss[2]),ensure_ascii=False)
            self.chat=True
            self.task=asyncio.create_task(self.answer(data,self.serial))
            return None
        question=re.fullmatch(r"(?:вопрос|скажи мне)[, :—]+(.+)",re.sub("^"+WAKE,"",text,flags=re.I),re.I)
        control=re.match(r"^(?:/|(?:отмени|останови|статус|подтверждаю|отмена|запомни|забудь|что сейчас делаешь|какие задачи выполняются|измени задачу|уточни задачу|в таблице|в документе|в заметке|измени таблицу|измени документ|измени заметку|измени цель|уточни цель|измени общий план|уточни общий план|поправка|исправь сценарий|повтори сценарий)\b)",plain,re.I)
        if self.chat and not question and not self.s.dialog.draft:
            from .everyday30 import natural
            if not text.endswith("?") and (natural(plain) or re.match(r"^(?:нарисуй|подготовь презентацию|составь текст выступления|напиши речь)\b",plain,re.I)):
                control=True
        if not forced and not self.s.dialog.draft and (question or self.chat and not control):
            self.task=asyncio.create_task(self.answer(self.s.memory.correct(question[1] if question else text),self.serial))
            return None
        if self.s.dialog.draft:
            return text
        revision=re.fullmatch(r"(?:нет[, ]+(?:лучше )?|давай лучше |точнее[, ]+|вместо этого |сделай (?:его|её|ее|это) |добавь (?:туда|в него|в неё) )(.+)",plain,re.I)
        labeled=re.fullmatch(r"(?:в таблице|в документе|в заметке|в рисунке|в pdf)[, :—]+(.+)",plain,re.I)
        if revision or labeled:
            app=None
            if labeled:
                app={"таблице":"spreadsheet","документе":"document","заметке":"notes","рисунке":"png","pdf":"pdf"}[plain.split()[1].rstrip(",:").lower()]
            candidates=[e.number for e in self.s.files.entries.values() if e.state in ("queued","running")
                        and e.job["app"] in TYPES and (not app or e.job["app"]==app)]
            if candidates:
                if not app and (self.s.office.active or self.s.goals.active() or self.s.planning):
                    raise Clarify("Укажите номер файловой задачи.")
                self.revise(candidates,plain)
                return None
            if not self.s.planning and self.s.pending.empty():
                raise Clarify("Нет активной задачи. Для готового файла скажите «Новая версия задачи» и номер.")
            return "Уточни "+plain if not app else "Измени "+{"document":"документ","spreadsheet":"таблицу","notes":"заметку","png":"рисунок","pdf":"pdf"}[app]+", "+plain
        return text

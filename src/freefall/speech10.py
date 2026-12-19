"""Voice and text routing to open windows. Model proposals never contain handles or code."""
import asyncio
from dataclasses import asdict
import re
import time
from . import desktop10, steps12
from .dialog9 import Draft, CONFIRM, ABORT, NAMES
from .windows7 import EXES
from .isolated import ask, unpack
from .voice_auto import Clarify

WINDOWS = r"(?:/windows|(?:покажи|перечисли|назови) (?:все |доступные |открытые )?(?:окна|приложения)|какие окна открыты)"
WAKE = r"(?:фрифолл?|фри фолл?|freefall)[, :—]+"
NUMBERS = "ноль один два три четыре пять шесть семь восемь девять десять".split()
NUMBER = r"(?:\d{1,3}|" + "|".join(NUMBERS[1:]) + ")"
APP = {a:EXES[b] for a,b in NAMES.items()}
APP.update({"блокнот":"notepad","блокноте":"notepad","калькулятор":"calculatorapp",
            "калькуляторе":"calculatorapp","проводник":"explorer","проводнике":"explorer",
            "пейнт":"mspaint","пейнте":"mspaint","paint":"mspaint","телеграм":"telegram","телеграме":"telegram"})
LABELS={"monitor":"Наблюдать и передавать кадры модели до остановки","list":"Перечислить элементы","read":"Прочитать","write":"Заполнить пустое поле",
        "scroll":"Прокрутить","check":"Флажок","inspect":"Отправить снимок окна модели"}
UNSAFE=re.compile(r"\b(?:не|если|отмени|отмена|удали|отправь|оплати|закрой|запусти|купи|нажми|заплати|войти|delete|send|pay|click|close|cancel|not)\b",re.I)
PROMPT="""Map an explicit request to one or more independent open-window actions.
Return ONLY a JSON array with objects {"app":"","op":"","label":"","value":""}.
app = exact program name as spoken or window number as spoken, or "" only for an
already selected window. No guessing. label = exact control name copied from user,
or "" for unnamed field/scroll area. op is one of list (list accessible controls),
read (named text control), write (fill empty input with verbatim user text),
check (checkbox with value включить or выключить), scroll (value вверх or вниз),
monitor (only if explicitly asked to keep watching, value is verbatim goal),
inspect (send one image to answer the user's question, value is verbatim question).
For other actions value must be "". Copy labels and literal values exactly, never
generate text. One action per application. Reject ambiguous, conditional, destructive,
sending, purchasing or unsupported requests with []. No shell, keys, button invocation,
application launch or steps depending on another action."""


def clean(text):
    return re.sub(r"^(?:пожалуйста|можешь|можно|будь добр)[, ]+", "",text.strip(),flags=re.I).strip()


def present(s):
    return " ".join(s.split())[:90]


def local_action(body):
    body=clean(body).strip(", ")
    if re.fullmatch(r"(?:покажи|перечисли|назови) (?:доступные )?(?:элементы|поля|элементы управления)",body,re.I):
        return "list","",""
    m=re.fullmatch(r"(?:прочитай|покажи значение) (?:поле |текст |поля )?(.+)",body,re.I)
    if m:
        return "read",m[1],""
    m=re.fullmatch(r"(?:прокрути|пролистай|листай)(?: (.+?))? (?:немного )?(вниз|вверх)",body,re.I)
    if m:
        return "scroll",m[1] or "",m[2].lower()
    m=re.fullmatch(r"(?:заполни|впиши в|введи в|запиши в) (?:пустое )?поле(?: (.*?))?(?:\s*[:=]\s*|\s+текст(?:ом)?\s+)(.+)",body,re.I)
    if m:
        return "write",m[1] or "",m[2]
    m=re.fullmatch(r"(включи|выключи|поставь|сними) (?:флажок|галочку) (.+)",body,re.I)
    if m:
        return "check",m[2],"включить" if m[1].lower() in ("включи","поставь") else "выключить"
    m=re.fullmatch(r"(?:наблюдай|следи|проверяй|отслеживай)[, ]+(.+)",body,re.I)
    if m:
        return "monitor","",m[1]
    m=re.fullmatch(r"(?:посмотри|проверь|оцени|объясни|скажи)[, ]+(.+)",body,re.I)
    if m:
        return "inspect","",m[1]
    return None


def validate(phrase,op,label,value):
    if not all(isinstance(s,str) for s in (op,label,value)) or op not in LABELS:
        raise Clarify("В фоне это действие недоступно.")
    if len(label)>120 or len(value)>1000 or any(ord(c)<32 for c in label+value):
        raise Clarify("Уточните краткое название и однострочное значение.")
    if label and label not in phrase or desktop10.SECRET.search(label+" "+value):
        raise Clarify("Укажите безопасное поле и точное значение.")
    if (op in ("read","check") and not label.strip() or op in ("list","inspect","monitor") and label
            or op in ("list","read") and value):
        raise Clarify("Уточните название элемента.")
    if op in ("write","inspect","monitor") and (not value.strip() or value not in phrase):
        raise Clarify("Нужно дословное значение из команды.")
    if op=="monitor" and not re.search(r"\b(наблюдай|следи|проверяй|отслеживай|мониторь|наблюдать|отслеживать)\b",phrase,re.I):
        raise Clarify("Для постоянного анализа явно попросите наблюдать за окном.")
    if op=="scroll" and value not in ("вверх","вниз"):
        raise Clarify("Укажите направление.")
    if op=="check" and value not in ("включить","выключить"):
        raise Clarify("Укажите требуемое состояние.")
    if op=="write" and not re.search(r"\b(введи|впиши|заполни|запиши|вставь|внести|ввести|вписать|вставить|ввод|заполнить|type|write|fill)\b",phrase,re.I):
        raise Clarify("Для ввода явно попросите заполнить поле.")
    if op=="check":
        positive = r"включи|поставь|отметь|включить"
        negative = r"выключи|сними|убери|выключить"
        if not re.search(r"\b(?:"+ (positive if value=="включить" else negative) +r")\b",phrase,re.I):
            raise Clarify("Уточните состояние флажка.")


class DesktopConversation:
    def __init__(self, dialog, catalog=None, clock=time.monotonic):
        self.dialog=dialog
        self.catalog=catalog or desktop10.catalog
        self.clock=clock
        self.index=[]
        self.selected=None
        self.expiry=0

    def choose(self, name, live):
        key=name.strip().casefold()
        if not key or key in ("там","здесь","нём","нем"):
            matches=[w for w in live if w==self.selected]
        elif re.fullmatch(NUMBER,key):
            number=int(key) if key.isdigit() else NUMBERS.index(key)
            if self.clock()>=self.expiry or not 1<=number<=len(self.index):
                raise Clarify("Скажите «Покажи окна» и уточните номер.")
            matches=[w for w in live if w==self.index[number-1]]
        else:
            stem=APP.get(key,key.removesuffix(".exe"))
            matches=[w for w in live if w.app.casefold()==stem.casefold()]
        if len(matches)!=1:
            raise Clarify("Нет однозначного окна. Скажите «Покажи окна», затем «Выбери окно 2».")
        return matches[0]

    def proposal(self, actions, provider):
        groups={}
        lines=[]
        for w,op,label,value in actions:
            if op=="inspect" and not re.search(r"\S",value):
                raise Clarify("Уточните вопрос об окне.")
            if w.pid in [item["desktop"]["target"]["pid"] for item in groups.values()]:
                raise Clarify("Дайте по одному заданию на процесс.")
            key=next((k for k,v in EXES.items() if v.lower()==w.app.lower()),w.app)
            if key in groups:
                raise Clarify("Укажите разные приложения для параллельной работы.")
            pace=self.dialog.memory.values.get("режим","обычный") if self.dialog.memory else "обычный"
            groups[key]=dict(desktop=dict(target=asdict(w),op=op,label=label,value=value,provider=provider,pace=pace))
            if op=="steps":
                lines.append(f"{key} [{w.pid}] «{present(w.title)}»\n"+steps12.preview(value))
                continue
            lines.append(f"{key} [{w.pid}] «{present(w.title)}» · {LABELS[op]} · {label} {value}")
        if not 1<=len(groups)<=6 or len(groups)+len(self.dialog.pool.active)>6:
            raise Clarify("Укажите от одного до шести действий в разных приложениях.")
        self.dialog.draft=Draft("desktop","","",self.clock()+60,parts=tuple(groups.items()))
        self.dialog.say("\n".join(lines)+"\nПроверьте цель. «Подтверждаю» или «Отмена» в течение минуты.")

    async def handle(self, raw, provider, provider_name):
        wake=bool(re.match(WAKE,raw,re.I))
        phrase=clean(re.sub("^"+WAKE,"",raw,flags=re.I)).rstrip(".!?").strip()
        d=self.dialog.draft
        if d and d.mode=="desktop" and re.fullmatch(CONFIRM,raw.strip().rstrip(".!?"),re.I):
            self.dialog.draft=None
            if self.clock()>=d.until:
                raise Clarify("Подтверждение устарело.")
            live=self.catalog()
            groups=dict(d.parts)
            if len(groups)+len(self.dialog.pool.active)>6:
                raise Clarify("Сейчас недостаточно свободных мест. Повторите после завершения задач.")
            for key,cmd in groups.items():
                target=desktop10.Target(**cmd["desktop"]["target"])
                if target not in live or key in self.dialog.pool.active or key+"/watch" in self.dialog.pool.active:
                    raise Clarify("Окно изменилось или занято. Группа не запущена.")
            self.dialog.pool.dispatch(groups)
            for key,cmd in groups.items():
                if cmd["desktop"]["op"]=="monitor" and key in self.dialog.pool.active:
                    self.dialog.active[key]=(self.dialog.pool.active[key][0],"monitor")
            return True
        if phrase.lower() in ("/steps","покажи сценарии","покажи шаги"):
            self.dialog.draft=None
            self.dialog.say(steps12.HELP)
            return True
        if re.fullmatch(WINDOWS,phrase,re.I):
            self.dialog.draft=None
            self.index=self.catalog()[:60]
            self.expiry=self.clock()+180
            self.dialog.say("\n".join(f"{i}. {w.app} · {present(w.title)}" for i,w in enumerate(self.index,1))
                            or "Нет доступных видимых окон.")
            return True
        if re.fullmatch(r"(?:забудь|сбрось|отвяжи) окно",phrase,re.I):
            self.dialog.draft=self.selected=None
            self.dialog.say("Выбор окна сброшен.")
            return True
        pick=re.fullmatch(r"(?:выбери|запомни|работай с) (?:окно|окном|приложение|приложением) (?:номер )?(.+)",phrase,re.I)
        if pick:
            self.dialog.draft=self.selected=None
            self.selected=self.choose(pick[1],self.catalog())
            self.dialog.say(f"Выбрано до конца сессии · {self.selected.app} · {present(self.selected.title)}")
            return True
        if d and d.mode=="desktop" and re.match(r"(?:нет|правка|поправка|лучше)[, :—]",phrase,re.I):
            self.dialog.draft=None
            if len(d.parts)!=1 or self.clock()>=d.until:
                raise Clarify("Повторите всю команду.")
            spec=d.parts[0][1]["desktop"]
            if spec["op"] not in ("write","inspect","monitor"):
                raise Clarify("Назовите действие заново.")
            value=re.sub(r"^(?:нет|правка|поправка|лучше)[, :—]+","",phrase,flags=re.I)
            if not value.strip() or UNSAFE.search(value) or desktop10.SECRET.search(value) or len(value)>1000:
                raise Clarify("Уточните действие заново.")
            target=desktop10.Target(**spec["target"])
            self.proposal([(target,spec["op"],spec["label"],value)],provider_name)
            return True
        if raw.startswith("/") or re.fullmatch(ABORT+"|"+CONFIRM,phrase,re.I):
            return False
        # A specific window marker, an explicitly selected window, or a named running app.
        explicit=re.search(r"\b(?:в окне|окно номер|в приложении|для окна)\s+",phrase,re.I)
        focused=self.selected and (wake or steps12.special(phrase) or local_action(phrase) or re.match("там[, ]",phrase,re.I))
        generic=re.search(r"\b(?:вкладку|узел|ветку|пункт списка|форму|поле|флажок|галочку|элементы|поля)\b",phrase,re.I)
        possible = re.search(r"\b(?:прокрути|пролистай|листай|посмотри|проверь|оцени|объясни|прочитай|покажи|впиши|введи|что видно|что написано|следи|проверяй|наблюдай|отслеживай)\b",phrase,re.I)
        if re.match(r"(?:запиши дословно|запомни|забудь|добавь в (?:Word|ворд) текст|создай (?:документ|заметку))\b",phrase,re.I):
            return False
        if not (explicit or focused or wake or generic or possible):
            return False
        if not explicit and not generic and any(re.search(r"(?<!\w)"+re.escape(k)+r"(?!\w)",phrase,re.I) for k in NAMES):
            return False
        live=self.catalog()
        if not self.selected and not explicit and re.fullmatch(r"(?:покажи|назови|перечисли) (?:элементы|поля)",phrase,re.I):
            raise Clarify("Сначала скажите «Покажи окна» и выберите окно по номеру.")
        if not live and not (explicit or focused):
            if generic:
                raise Clarify("Нет доступного окна. Скажите «Покажи окна».")
            return False
        aliases=set(APP)|{w.app.casefold() for w in live}
        alias="|".join(re.escape(a) for a in sorted(aliases,key=len,reverse=True))
        boundary=rf"(?<!\w)(?:(?:в окне|окно номер|в приложении|для окна)\s+(?:номер )?({NUMBER}|{alias})|(?:в|для)\s+({alias})|там)(?!\w)"
        if not (explicit or focused or re.search(boundary,phrase,re.I)):
            if generic:
                raise Clarify("Выберите окно по номеру или назовите его в команде.")
            return False
        self.dialog.draft=None
        if UNSAFE.search(phrase) or desktop10.SECRET.search(phrase):
            raise Clarify("Нужна однозначная команда без секретов, отрицаний и внешних действий.")
        fragments=re.split(r"[,;]?\s+(?:и\s+)?параллельно[, ]+",phrase,flags=re.I)
        if len(fragments)>6:
            raise Clarify("До шести окон одновременно.")
        actions=[]
        mentioned = [m[1] or m[2] or "" for m in re.finditer(boundary,phrase,re.I)]
        if len(mentioned)>len(fragments):
            raise Clarify("Назовите одно окно для каждого действия. Разделяйте задания словом «параллельно».")
        for part in fragments:
            match=re.search(boundary,part,re.I)
            name=(match[1] or match[2] or "") if match else ""
            if not match and re.search(r"\b(?:в окне|в приложении|для окна|окно номер)\b",part,re.I):
                raise Clarify("Скажите «Покажи окна» и укажите номер нужного окна.")
            body=(part[:match.start()].strip(", ")+" "+part[match.end():].strip(", ")).strip() if match else part
            if steps12.special(body):
                actions.append((self.choose(name,live),"steps","",steps12.parse(body)))
                continue
            cmd=local_action(body)
            if not cmd or (not match and not self.selected):
                actions=[]
                break
            validate(part,*cmd)
            actions.append((self.choose(name,live),*cmd))
        if not actions:
            if any(steps12.special(p) or re.search(r"\b(?:вкладку|форму|пункт списка|ветку|узел)\b",p,re.I) for p in fragments):
                raise Clarify(steps12.HELP)
            try:
                items=unpack(await asyncio.wait_for(ask(provider,PROMPT,phrase,1200),20))
            except (TimeoutError,TypeError,ValueError):
                items=[]
            if not isinstance(items,list) or not 1<=len(items)<=6:
                raise Clarify("Уточните задачу. Например, «В окне 2 покажи элементы».")
            if len(items)!=len(fragments):
                raise Clarify("Повторите задания по одному или разделите словом «параллельно».")
            for part,item in zip(fragments,items):
                if not isinstance(item,dict) or set(item)!={"app","op","label","value"}:
                    raise Clarify("Не удалось проверить предложение модели.")
                name=item["app"]
                anchor=re.search(boundary,part,re.I)
                expected=(anchor[1] or anchor[2] or "") if anchor else ""
                if not isinstance(name,str) or name.strip().casefold()!=expected.casefold():
                    raise Clarify("Укажите приложение явно.")
                cmd=item["op"],item["label"],item["value"]
                validate(part,*cmd)
                actions.append((self.choose(name,live),*cmd))
        self.proposal(actions,provider_name)
        return True

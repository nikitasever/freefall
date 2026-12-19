"""Local two-turn visual requests, shared by speech and text in Unified."""
import asyncio
import re
import time
from dataclasses import dataclass

from .vision8 import request
from .voice_auto import Clarify
from .windows7 import EXES

NAMES = {k.lower(): k for k in EXES}
for app, forms in {
    "Chrome": "хром хроме", "Edge": "эдж эдже", "Firefox": "фаерфокс файрфокс файрфоксе",
    "Excel": "эксель экселе эксэль эксэле", "Word": "ворд ворде",
    "PowerPoint": "пауэрпоинт пауэрпоинте", "Photoshop": "фотошоп фотошопе",
    "Illustrator": "иллюстратор иллюстраторе",
}.items():
    NAMES.update(dict.fromkeys(forms.split(), app))
INTENTS = [
    ("vision", r"следи(?: за окном)?|проверяй|анализируй окно|наблюдай за окном"),
    ("seek", r"найди на странице|ищи на странице|найди раздел|найди"),
    ("fill", r"заполни(?: ячейки)?"),
    ("layers", r"(?:создай|добавь) слои"),
]
CONFIRM = r"подтверждаю(?: анализ)?"
ABORT = r"отмена|отмени запрос|отмени уточнение|не подтверждаю"
NOTE = "Кадры окна будут передаваться провайдеру. Возможна плата. Скажите «подтверждаю» или «отмена»."


@dataclass
class Draft:
    mode: str
    app: str
    goal: str
    until: float
    replace: int | None = None
    parts: tuple = ()


def normalize(mode, goal):
    if mode == "fill":
        parts = re.split(r"\s*(?:[,;]|\bи\b)\s*", goal, flags=re.I)
        cells = []
        for part in parts:
            m = re.fullmatch(r"(?:ячейк[ау]\s+)?([a-z]{1,3})\s*(\d+)(?:\s*[:=]\s*|\s+(?:(?:равно|значение)\s+)?)(-?\d{1,14})", part, re.I)
            if not m:
                raise Clarify("Назовите адрес латиницей и число. Например, B2 равно 42 и C2 равно 15.")
            cells.append(f"{m[1].upper()}{m[2]}={m[3]}")
        return ";".join(cells)
    if mode == "layers":
        return ";".join(re.split(r"\s*(?:[,;]|\bи\b)\s*", goal, flags=re.I))
    return goal


class Dialogue:
    def __init__(self, pool, notify, clock=time.monotonic, memory=None):
        self.memory = memory
        self.correction = None
        self.pool, self.notify, self.clock = pool, notify, clock
        self.draft = None
        self.active = {}

    def say(self, message):
        self.notify("notice", message=message)

    def start(self, app, spec, provider):
        if app in self.pool.active:
            raise Clarify(f"{app} уже занят. Остановите задачу или уточните цель.")
        if self.memory:
            spec = dict(spec, pace=self.memory.values.get("режим","обычный"))
        self.pool.dispatch({app: dict(vision=spec, provider=provider)})
        if app in self.pool.active:
            self.active[app] = (self.pool.active[app][0], spec["mode"])

    def current(self, app):
        live = self.pool.active.get(app)
        item = self.active.get(app)
        if live and item and live[0] == item[0] and not live[1].done() and not live[1].cancelling():
            return item
        raise Clarify("Нет активного визуального задания для этого окна.")

    def propose(self, mode, app, goal, replace=None, *, literal=False):
        self.draft = None
        if goal:
            if self.memory and not literal and mode in ("seek","vision"):
                goal = self.memory.correct(goal)
            goal = normalize(mode, goal)
            _, spec = request(f"/{mode} {app} {goal}")
            description = dict(vision="Наблюдать", seek="Искать прокруткой",
                               fill="Заполнить пустые ячейки", layers="Создать слои")[spec["mode"]]
            self.say(f"{description} · {app} · {goal}. {NOTE}")
        else:
            self.say(f"{app} — уточните цель в течение минуты. Начните со слова «цель».")
        self.draft = Draft(mode, app, goal, self.clock()+60, replace)

    async def handle(self, raw, provider):
        text = raw.strip().rstrip(".!?").strip()
        if self.memory:
            last = self.correction
            reply = self.memory.command(raw,NAMES,last[:2] if last and last[2]>self.clock() else None)
            if reply:
                if raw=="/forget-all":
                    self.draft=self.correction=None
                self.say(reply)
                return True
        draft, self.draft = self.draft, None
        if re.fullmatch(ABORT, text, re.I):
            self.say("Запрос отменён." if draft else "Нет ожидающего запроса.")
            return True
        edit = re.fullmatch(r"(?:цель|поправка|правка)[, :—]+(.+)", text, re.I)
        if edit or re.fullmatch(CONFIRM, text, re.I):
            if not draft or self.clock() >= draft.until:
                raise Clarify("Нет свежего запроса. Повторите команду.")
            if draft.mode=="group":
                if edit:
                    raise Clarify("Для изменения повторите всю группу.")
                if any(app in self.pool.active for app,_ in draft.parts):
                    raise Clarify("Одно из приложений занято. Группа не запущена.")
                for app,spec in draft.parts:
                    self.start(app,spec,provider)
                return True
            if edit:
                self.propose(draft.mode, draft.app, edit[1], draft.replace, literal=True)
                if draft.goal and draft.mode in ("vision","seek"):
                    self.correction = (draft.goal,edit[1],self.clock()+60)
                return True
            if not draft.goal:
                raise Clarify("Цель не указана. Повторите команду.")
            app, spec = request(f"/{draft.mode} {draft.app} {draft.goal}")
            if draft.replace is not None:
                if self.current(app)[0] != draft.replace:
                    raise Clarify("Задание изменилось. Повторите уточнение.")
                task = self.pool.active[app][1]
                self.pool.cancel(draft.replace)
                await asyncio.gather(task, return_exceptions=True)
                await asyncio.sleep(0)
            self.start(app, spec, provider)
            return True
        if draft and self.clock()<draft.until and draft.mode in ("vision","seek"):
            follow=re.fullmatch(r"(?:нет[, ]+|лучше |вместо этого )(.+)",text,re.I)
            if follow:
                self.propose(draft.mode,draft.app,follow[1],draft.replace,literal=True)
                if draft.goal:
                    self.correction=(draft.goal,follow[1],self.clock()+60)
                return True
        m = re.fullmatch(r"(останови анализ|измени цель|уточни цель) (?:в )?(\w+)(?:[, :—]+(.+))?", text, re.I)
        if m:
            app = NAMES.get(m[2].lower())
            number, mode = self.current(app)
            if m[1].lower().startswith("останови"):
                if m[3]:
                    raise Clarify("Укажите только название приложения.")
                self.pool.cancel(number)
            elif mode in ("vision","seek"):
                self.propose(mode, app, re.sub(r"^на +","",m[3] or "",flags=re.I), number)
            else:
                raise Clarify("Остановите запись и проверьте уже выполненные изменения.")
            return True
        parts = re.split(r"[,;]?\s+(?:и\s+)?параллельно[, ]+",text,flags=re.I)
        first = self.intent(parts[0])
        if not first:
            return False
        if len(parts)==1:
            self.propose(*first)
            return True
        if len(parts)>6:
            raise Clarify("До шести окон в одной группе.")
        ready=[]
        lines=[]
        for part in parts:
            intent=self.intent(part)
            if not intent or not intent[2]:
                raise Clarify("Укажите действие, окно и цель отдельно для каждой части.")
            mode, app, goal = intent
            if self.memory and mode in ("seek","vision"):
                goal=self.memory.correct(goal)
            goal=normalize(mode,goal)
            _,spec=request(f"/{mode} {app} {goal}")
            if any(a==app for a,_ in ready):
                raise Clarify("В группе разрешена одна команда на приложение.")
            ready.append((app,spec))
            lines.append(f"/{mode} {app} {goal}")
        self.draft=Draft("group","","",self.clock()+60,parts=tuple(ready))
        self.say(" · ".join(lines)+". "+NOTE)
        return True

    def intent(self, text):
        if self.memory:
            default=self.memory.values.get("браузер")
            match=re.fullmatch(r"(?:найди|ищи) на странице(?:[, :—]+(.+))?",text,re.I)
            if match and default and not re.match(r"(?:(?:в|за) )?(?:"+"|".join(NAMES)+r")\b",match[1] or "",re.I):
                return "seek",default,match[1] or ""
        for mode, pattern in INTENTS:
            m = re.fullmatch(rf"(?:{pattern})\s+(?:(?:в|за)\s+)?(\w+)(?:[, :—]+(.+))?", text, re.I)
            if not m:
                continue
            app = NAMES.get(m[1].lower())
            if not app:
                if mode=="seek" and not re.match("найди на странице|ищи на странице", text, re.I):
                    return None
                raise Clarify("Назовите поддерживаемое окно, например Chrome или Excel.")
            goal = m[2] or ""
            if mode == "layers":
                goal = re.sub(r"^слои\s+", "", goal, flags=re.I)
            if mode == "seek":
                goal = re.sub(r"^на странице\s+", "", goal, flags=re.I)
            return mode, app, goal
        return None


async def infer_visual(provider, phrase):
    """Free-form, wake-word-only fallback. Only a read/seek proposal may leave it."""
    from .isolated import ask, unpack
    from .windows7 import BROWSERS
    candidates = {NAMES[token] for token in re.findall(r"\w+",phrase.lower()) if token in NAMES}
    if len(candidates)!=1 or re.search(r"\b(не|если|отмени|стоп|запиши|заполни|удали|отправь)\b",phrase,re.I):
        raise Clarify("Назовите одно открытое приложение и цель наблюдения или поиска.")
    app=candidates.pop()
    prompt="""Classify ONE explicit request to monitor an already open window (vision)
or find text by scrolling within an already open web page (seek). Return JSON only
{"mode":"vision","goal":"exact continuous quote of the user's goal"}. Preserve language
and wording. No edits, external actions, web searches, conditional commands or multiple tasks.
Return {} if ambiguous, unrelated, unsupported, or the user did not request that action."""
    try:
        result=unpack(await asyncio.wait_for(ask(provider,prompt,phrase,350),15))
    except (ValueError,TypeError,TimeoutError):
        result={}
    if isinstance(result,dict) and set(result)=={"mode","goal"}:
        mode,goal=result["mode"],result["goal"]
        if (mode=="vision" or (mode=="seek" and app in BROWSERS)) and isinstance(goal,str) and 2<=len(goal.strip())<=800 and goal in phrase:
            return mode,app,goal.strip()
    raise Clarify("Не удалось однозначно определить цель. Например, «Найди в Хроме тарифы».")

"""Local launch grammar. A model never chooses an executable or its arguments."""
import hashlib
import json
import os
from pathlib import Path
import re
import time

from .desktop10 import BLOCKED
from .dialog9 import CONFIRM, Draft, normalize
from .isolated import check
from .speech10 import WAKE, clean, local_action, validate
from .vision8 import request
from .voice_auto import Clarify

ALIASES = {"word":"Word","ворд":"Word","excel":"Excel","эксель":"Excel",
           "chrome":"chrome","хром":"chrome","edge":"edge","эдж":"edge","браузер":"browser"}
PREFIX = r"(?:в фоне|в фоновом режиме|фоном|автозапуск)"
OPEN = r"(?:открой|запусти)"
HELP = ("В фоне создай документ о весне, параллельно заполни B2 равно 42, "
        "параллельно найди прогноз погоды. Доступны Word, Excel, Edge или Chrome при наличии.")
CONFIG = Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / "Freefall" / "launch-v11.json"


def registered():
    if not CONFIG.exists():
        return {}
    data = json.loads(CONFIG.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or set(data).intersection(ALIASES):
        raise Clarify("Проверьте launch-v11.json.")
    return data


def pin(path):
    p = Path(path).resolve(strict=True)
    roots = [Path(os.environ[k]).resolve() for k in ("ProgramFiles","ProgramFiles(x86)") if os.getenv(k)]
    if (os.name != "nt" or not any(p.is_relative_to(r) for r in roots)
            or p.suffix.lower() != ".exe" or p.drive.startswith("\\")
            or p.stem.lower() in BLOCKED | {"python","pythonw","wscript","cscript","mshta","rundll32","bash"}):
        raise Clarify("Выберите доверенную обычную программу из Program Files.")
    with p.open("rb") as f:
        return dict(path=str(p), digest=hashlib.file_digest(f,"sha256").hexdigest())


def parse(part, custom, provider):
    part = re.sub("^"+OPEN+r"\s+", "", part.strip(" ,;"), flags=re.I)
    part = re.sub("^"+PREFIX+r"[, ]+", "", part, flags=re.I)
    part = re.sub("^"+OPEN+r"\s+", "", part, flags=re.I)
    match = re.fullmatch(r"(?:в )?([\w-]+)(?:[, :]+(?:и )?(.*))?",part,re.I)
    name = match[1].lower() if match else ""
    if name in custom:
        goal = match[2] or "покажи элементы"
        from . import steps12
        from .everyday30 import SEARCH
        if re.fullmatch(SEARCH,goal,re.I):
            from . import visual16,gestures17
            if gestures17.DENY.search(goal):
                raise Clarify("Уточните безопасную цель навигации.")
            if visual16.policy(goal):
                raise Clarify("Для запуска доступна только навигация.")
            return "UI "+name,dict(kind="gui",pin=custom[name],provider=provider,
                                   action=("visual16","","автономно "+goal))
        if steps12.special(goal):
            return "UI "+name,dict(kind="gui",pin=custom[name],action=("steps","",steps12.parse(goal)))
        action = local_action(goal)
        if not action or action[0] not in ("list","read","write","scroll","check"):
            raise Clarify("Уточните действие, например «покажи элементы».")
        validate(goal,*action)
        return "UI "+name, dict(kind="gui",pin=custom[name],action=action)
    app = ALIASES.get(name)
    goal = (match[2] or "") if app else part
    if not app:
        for pattern, target in [(r"(?:создай|составь|подготовь|напиши) (?:документ|письмо|отч[её]т|заявление)|запиши дословно","Word"),
                                (r"(?:создай|составь|подготовь) таблицу|заполни","Excel"),
                                (r"найди|поищи|загугли","browser")]:
            if re.match(pattern_group(pattern),goal,re.I):
                app=target
                break
    if not goal or not app:
        raise Clarify(HELP)
    if app in ("browser","edge","chrome"):
        m=re.fullmatch(r"(?:найди|поищи|загугли|ищи)(?: в интернете)?[, :]+(.+)",goal,re.I)
        if not m:
            raise Clarify("Укажите поисковый запрос после «найди».")
        check([dict(text=goal,app=app,query=m[1],after=[])])
        return app,dict(kind="web",app=app,query=m[1])
    if app=="Excel" and re.match(r"(?:заполни |ячейк[ау] |[a-z]{1,3}\s*\d)",goal,re.I):
        args=re.sub(r"^заполни (?:ячейки )?","",goal.rstrip(".!?"),flags=re.I)
        _,spec=request("/fill Excel "+normalize("fill",args))
        return app,dict(kind="cells",app=app,cells={c:int(v) for _,c,v in spec["items"].values()})
    literal=re.fullmatch(r"(?:напиши текст|запиши(?: дословно)?|напиши дословно|текст)[,: ]+(.+)",goal,re.I)
    if app=="Word" and literal:
        return app,dict(kind="literal",app=app,text=literal[1])
    if not re.match(r"(?:напиши|подготовь|составь|создай|сделай)\s+\S",goal,re.I):
        raise Clarify(HELP)
    return app,dict(kind="generate",app=app,text=goal,provider=provider)


def pattern_group(pattern):
    return "(?:"+pattern+r")\b"


def handle(dialog,raw,provider):
    text=clean(re.sub("^"+WAKE,"",raw,flags=re.I))
    d=dialog.draft
    if d and d.mode=="autostart" and re.fullmatch(CONFIRM,text.rstrip(".!?"),re.I):
        dialog.draft=None
        groups=dict(d.parts)
        if time.monotonic()>d.until:
            raise Clarify("Подтверждение устарело. Повторите поручение.")
        if groups.keys() & dialog.pool.active.keys() or len(groups)+len(dialog.pool.active)>6:
            raise Clarify("Приложение занято или достигнут предел шести задач. Ничего не запущено.")
        dialog.pool.dispatch(groups)
        return True
    if text.rstrip(".!?").lower() in ("/apps","покажи автозапуск","автозапуск"):
        dialog.draft=None
        dialog.say(HELP+" Дополнительные программы: "+(", ".join(registered()) or "нет"))
        return True
    if re.match(r"открой вкладку\b",text,re.I) or not re.match(pattern_group(PREFIX+"|"+OPEN),text,re.I):
        return False
    dialog.draft=None
    text=re.sub("^"+PREFIX+r"[, :]+","",text,flags=re.I)
    text=re.sub("^"+OPEN+r" "+PREFIX+r"[, ]+", "открой ",text,flags=re.I)
    parts=re.split(r"[,;]?\s+(?:и |а )?параллельно[, ]+|[,;]?\s+(?:и |а )?(?="+OPEN+r" (?!вкладку ))",text,flags=re.I)
    groups={}
    lines=[]
    custom=registered()
    for part in parts:
        key,spec=parse(part,custom,provider)
        if key in groups or len(groups)>=6 or (spec["kind"]=="gui" and any(
                x["autostart"].get("pin")==spec["pin"] for x in groups.values())):
            raise Clarify("До шести разных программ, одно поручение на каждую.")
        groups[key]={"autostart":spec}
        info={"generate":"текст получит Provider, возможна плата","web":"запрос получит DuckDuckGo",
              "cells":"новый XLSX","literal":"новый DOCX"}.get(spec["kind"])
        if not info:
            info=spec["pin"]["path"]+" — может перехватить фокус!"
        if spec.get("action",[""])[0]=="visual16":
            info+=" Провайдер получит снимки и подписи. До 96 циклов и 36 жестов."
        if spec.get("action",[""])[0]=="steps":
            from .steps12 import preview
            part=preview(spec["action"][2])
        lines.append(f"{key} ({info}) — {part}")
    dialog.draft=Draft("autostart","","",time.monotonic()+60,parts=tuple(groups.items()))
    dialog.say("Запустить параллельно? "+" | ".join(lines)+" Скажите «подтверждаю» за 60 с или «отмена».")
    return True

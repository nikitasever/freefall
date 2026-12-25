"""Small deterministic Russian command grammar for Studio, shared with speech."""
import re
from pathlib import Path
from .voice_auto import Clarify
from . import studio62 as studio
from .atelier63 import scene

ALIASES={"paint":r"paint|пейнт\w*|рисунок|рисование","word":r"word|ворд\w*|статью","excel":r"excel|эксел\w*|таблицу","browser":r"браузер\w*|сайт\w*|эдж|edge|chrome|хром\w*|firefox|страниц\w*"}
def match(kind,text):
    return re.search(r"\b(?:"+ALIASES[kind]+r")\b",text,re.I)

def article(topic):
    if re.search("ветер|ветр|парус",topic,re.I):
        return [topic.capitalize(),"Полоса ряби на гладкой воде показывает приближение порыва. Мелкие волны меняют отражение неба, и вода кажется темнее.",
                "Сравните движение ряби с флагом на берегу. За мысом направление ветра может отличаться от наблюдаемого на открытой воде.",
                "Отметьте время, силу и направление ветра. Перед выходом на воду сверьтесь с прогнозом и штормовыми предупреждениями."]
    if re.search("проект|планирован",topic,re.I):
        return [topic.capitalize(),"План проекта начинается с проверяемого результата. Например, для учебного сайта это опубликованная страница, которую однокурсник может открыть с телефона.",
                "Назначьте ответственного за каждую часть работы. До начала разработки согласуйте содержание и срок первого показа.",
                "Оставьте один день на проверку ссылок и исправление замечаний. После публикации запишите, что заняло больше времени, чем ожидалось."]
    raise Clarify("Локальные темы статьи — ветер и планирование проекта. Для своего текста скажите «напиши в Word текст …».")

def plan(text):
    jobs=[]
    text=re.sub(r"^(?:параллельно|одновременно)[, ]+","",text,flags=re.I)
    parts=re.split(r"\s*(?:;|,?\s+(?:а\s+)?(?:параллельно|одновременно|и еще|и ещё)\s+|(?:,\s*(?:и\s+)?|\s+и\s+)(?=напиши|подготовь|создай|заполни|прокручивай|пролистай|листай|нарисуй))\s*",text,flags=re.I)
    for part in parts:
        t=part.strip(" ,.!?").lower()
        if re.match("нарисуй|рисуй|изобрази",t):
            if not re.search("маяк|море|морск|дом|зим|снегов|горн|пейзаж",t):raise Clarify("Выберите маяк, дом в горах или снеговика.")
            job=scene(t,"png" if re.search("png|пнг",t) else "paint")
        elif re.match("напиши|подготовь|создай",t) and match("word",t):
            body=re.search(r"\bтекст\s+(.+)",part,re.I)
            topic=re.search(r"\b(?:про|о|об|на тему)\s+(.+)",t)
            items=[body[1]] if body else article(topic[1] if topic else "Планирование проекта")
            job=dict(kind="word",items=items,delay=1)
        elif re.match("заполни|создай|подготовь|составь",t) and match("excel",t):
            if not re.search("бюджет|расход",t):raise Clarify("Укажите «пример бюджета» для Excel.")
            job=dict(kind="excel",items=[["Пример расходов","Количество","Цена","Сумма"],["Бумага",2,350,700],["Печать",30,10,300],["Папки",5,80,400]],delay=1)
        elif re.match("прокручивай|пролистай|листай|прокрути|просматривай",t) and match("browser",t):
            n=re.search(r"\b(\d+)\b",t)
            app="chrome" if re.search("chrome|хром",t) else "firefox" if "firefox" in t else "msedge"
            job=dict(kind="browser",app=app,direction="up" if "вверх" in t else "down",steps=int(n[1]) if n else 12,delay=.65)
        else:raise Clarify("Не разобрал поручение «"+part+"». Группа не запущена.")
        jobs.append(job)
    return jobs

def handle(session,text):
    m=re.fullmatch(r"студия[, ]+(.+)",text.strip().rstrip(".!?"),re.I)
    if not m or m[1][0].isdigit() or m[1].startswith('"'):return False
    t=m[1].strip()
    if t.lower()=="диспетчер":return studio.handle(session,"Диспетчер")
    control=re.fullmatch(r"(приостанови|пауза|продолжи|возобнови|останови|отмени|вверх|вниз|добавь)\s+(?:в )?(\S+)(?:\s+(.+))?",t,re.I)
    if control:
        records=[r for r in getattr(session,"jobs62",{}).values() if "spec" in r and r["spec"]["job"]["kind"] in ALIASES and match(r["spec"]["job"]["kind"],control[2])]
        if len(records)!=1:raise Clarify("Нужно одно активное задание этого типа.")
        op=control[1].lower()
        arg=control[3] or ""
        if op=="добавь" and records[0]["spec"]["job"]["kind"]=="excel":
            import json
            row=re.fullmatch(r"(.+?)\s+(\d{1,5})\s+(\d{1,6})",arg)
            if not row:raise Clarify("Назовите товар, количество и цену.")
            arg=json.dumps([row[1],int(row[2]),int(row[3]),int(row[2])*int(row[3])])
        studio.change(records[0],op+" "+arg)
        session.notify("notice",message="Изменение передано · "+records[0]["key"])
        return True
    if not re.match(r"(параллельно|одновременно|нарисуй|рисуй|изобрази|напиши|подготовь|создай|заполни|составь|прокручивай|пролистай|листай|прокрути|просматривай)\b",t,re.I):return False
    for key in ("preview59","preview60","preview61","preview62"):
        if hasattr(session,key):setattr(session,key,None)
    jobs=plan(t)
    specs,tile=studio.prepare_jobs(jobs,Path.cwd(),False)
    if not hasattr(session,"jobs62"):session.jobs62={}
    studio.start(session,specs,tile)
    session.notify("notice",message=studio.dashboard(session))
    return True

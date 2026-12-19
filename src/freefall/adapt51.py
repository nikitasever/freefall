"""Finite, editable local preferences. No task text or document contents in these tables."""
import json,re,sqlite3
from contextlib import contextmanager
from contextvars import ContextVar
from .voice_auto import Clarify

counter=ContextVar("planner51",default=None)
STYLES={"кратко":r"кратко|короче|сократи|покороче","подробно":r"подробнее|подробно|развернуто|развёрнуто","списком":r"списком|по пунктам|пунктами"}
def style(text):
    options=[(m.start(),v) for v,pattern in STYLES.items() for m in re.finditer(r"\b(?:"+pattern+r")\b",text,re.I)]
    if not options:return None
    pos,value=max(options)
    return None if re.search(r"\b(?:не|без)\s+$",text[:pos],re.I) else value

def valid(key,value):
    from .art48 import PALETTES
    if key in ("notes.style","document.style","pdf.style","chat.style"):return isinstance(value,str) and value in STYLES
    if key.startswith("office.") and key.split(".")[1] in PALETTES:
        field=key.split(".")[-1]
        if field=="theme":return isinstance(value,str) and value in PALETTES
        if field=="font":return value in ("Arial","Times New Roman","Calibri","Cambria","Liberation Serif")
        if field in ("size","spacing"):
            return type(value) in (float,int) and (10<=value<=16 if field=="size" else 1<=value<=2)
    return False

class Adaptive:
    def __init__(self,lib=None):
        if lib is None:
            from .learn20 import Library
            lib=Library()
        self.lib=lib

    @contextmanager
    def db(self):
        with self.lib.db() as c:
            yield c if self.lib.enabled(c) else None

    def observe(self,values):
        try:
            with self.db() as db:
                if db is None:return
                for k,v in values.items():
                    if not valid(k,v):continue
                    db.execute("""INSERT INTO rules51 VALUES(?,?,1,0,0)
                    ON CONFLICT(k) DO UPDATE SET streak=CASE WHEN v=excluded.v THEN min(streak+1,9999) ELSE 1 END,
                    v=excluded.v WHERE pinned=0""",(k,json.dumps(v,ensure_ascii=False)))
        except (OSError,sqlite3.Error):pass

    def rows(self):
        try:
            with self.db() as db:
                if db is None:return []
                rows=[]
                for k,val,n,p,h in db.execute("SELECT * FROM rules51 ORDER BY k"):
                    v=json.loads(val)
                    if valid(k,v):rows.append((k,v,n,p,h))
                return rows
        except (sqlite3.Error,ValueError,TypeError):return []

    def get(self,key):
        for k,v,n,p,h in self.rows():
            if k==key and (p or n>=3):return v

    def used(self,values):
        try:
            with self.db() as db:
                if db is not None:
                    for k,v in values.items():
                        db.execute("UPDATE rules51 SET hits=hits+1 WHERE k=? AND v=?",(k,json.dumps(v,ensure_ascii=False)))
        except sqlite3.Error:pass

    def edit(self,key,value=None):
        with self.db() as db:
            if db is None:raise Clarify("Обучение отключено.")
            if value is None:
                result=db.execute("DELETE FROM rules51 WHERE k=?",(key,))
            else:
                if not valid(key,value):raise Clarify("Недопустимое значение правила.")
                result=db.execute("UPDATE rules51 SET v=?,pinned=1,streak=0,hits=0 WHERE k=?",(json.dumps(value,ensure_ascii=False),key))
            if not result.rowcount:raise Clarify("Правило не найдено.")

    def event(self,key,delta=1):
        try:
            with self.db() as db:
                if db is not None:
                    db.execute("INSERT INTO stats51 VALUES(?,?) ON CONFLICT(k) DO UPDATE SET n=n+excluded.n",(key,delta))
        except sqlite3.Error:pass

    def stats(self):
        try:
            with self.db() as db:return dict(db.execute("SELECT * FROM stats51")) if db is not None else {}
        except sqlite3.Error:return {}

    def summary(self):
        s=self.stats()
        lines=[f"Вызовов планировщика {s.get('calls',0)}. Повторно использовано планов из памяти {s.get('saved',0)}, из кэша {s.get('cache',0)}. Пропущено обращений к планировщику для повторных запросов {s.get('skipped',0)}."]
        lines[0]+=f" Объединено одновременных запросов генерации {s.get('merged53',0)}."
        for source,label in (("fresh","Новый план"),("saved","Память"),("cache","Кэш"),("local","Локально")):
            lines.append(f"{label} · успешно {s.get(source+'.ok',0)}, неудачно {s.get(source+'.fail',0)}, изменено или отменено {s.get(source+'.changed',0)}")
        for k,v,n,p,h in self.rows():
            status="закреплено" if p else "активно" if n>=3 else f"наблюдение {n}/3"
            lines.append(f"{k} = {v} · {status} · применено {h}")
        return "\n".join(lines)

    def project(self,data,rules,mode):
        from .art48 import choose
        key="office."+choose(data["title"])+"."
        used={}
        explicit={}
        for field in ("theme","font","size","spacing"):
            if field!="theme" and not (mode in ("degree","course") or (mode=="all" and data["sections"])):continue
            k=key+field
            if field=="theme" and data.get("_explicit51"):explicit[k]=data[field]
            elif field in data.get("rules",{}):explicit[k]=rules[field]
            elif (v:=self.get(k)) is not None:
                used[k]=v
                if field=="theme":data[field]=v
                else:rules[field]=v
        return explicit,used

    def handle(self,text):
        if text.lower().rstrip(".!?") in ("покажи привычки","статистика обучения","/memory51"):return self.summary()
        m=re.fullmatch(r"(удали|закрепи) правило ([\w.]+)(?: (.+))?",text,re.I)
        if not m:return None
        verb,key,v=m.groups()
        if verb.lower()=="удали" and not v:self.edit(key)
        elif verb.lower()=="закрепи" and v:
            if key.endswith((".size",".spacing")):
                try:v=float(v.replace(",","."))
                except ValueError:raise Clarify("Укажите число.")
            self.edit(key,v)
        else:raise Clarify("Укажите ключ и значение для закрепления или только ключ для удаления.")
        return "Память обновлена."

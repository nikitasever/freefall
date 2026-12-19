"""User-scoped successful plans and guarded UIA routes, shared by worker processes."""
import hashlib
import json
import os
import re
import sqlite3
import time
from contextlib import contextmanager, closing
from pathlib import Path

from .desktop10 import SECRET
from .isolated import check
from .recovery import protect
from .voice_auto import Clarify

FILES = {"notes", "document", "spreadsheet", "pdf", "png"}
LIMIT = {"chain":40,"phrase":60,"template":20,"tab":60,"goal":50, "plan":100, "route":300, "recipe":50}
NAME = r"[\w][\w -]{0,47}"


def digest(*parts):
    return hashlib.sha256(json.dumps(parts,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()


def safe_jobs(jobs):
    return all(j["app"] in FILES and not SECRET.search(j["text"]) for j in check(jobs))


class Library:
    def __init__(self, directory=None):
        base = directory or Path(os.environ.get("LOCALAPPDATA") or Path.home()/".local/state")/"Freefall"
        self.path = Path(base)/"learn-v20.sqlite"
        self.error = False
        self.epoch = None
        try:
            self.path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
            with self.db() as c:
                c.execute("CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY,epoch INTEGER,enabled INTEGER)")
                c.execute("INSERT OR IGNORE INTO settings VALUES(1,0,1)")
                c.execute("CREATE TABLE IF NOT EXISTS skills(kind TEXT,k TEXT,data BLOB,stamp INTEGER,hits INTEGER,PRIMARY KEY(kind,k))")
                c.execute("CREATE TABLE IF NOT EXISTS rules51(k TEXT PRIMARY KEY,v TEXT,streak INTEGER,pinned INTEGER,hits INTEGER)")
                c.execute("CREATE TABLE IF NOT EXISTS stats51(k TEXT PRIMARY KEY,n INTEGER)")
                self.epoch = c.execute("SELECT epoch FROM settings").fetchone()[0]
        except (OSError,sqlite3.Error):
            self.error = True

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path,timeout=2)) as c, c:
            c.execute("PRAGMA secure_delete=ON")
            c.execute("BEGIN IMMEDIATE")
            yield c

    def enabled(self,c):
        return c.execute("SELECT epoch,enabled FROM settings").fetchone()==(self.epoch,1)

    def reset(self,mode):
        with self.db() as c:
            if mode=="clear":
                c.execute("DELETE FROM skills")
                c.execute("DELETE FROM rules51")
                c.execute("DELETE FROM stats51")
            else:
                c.execute("UPDATE settings SET enabled=?",(int(mode=="on"),))
            c.execute("UPDATE settings SET epoch=epoch+1")
            self.epoch=c.execute("SELECT epoch FROM settings").fetchone()[0]

    def get(self,kind,key):
        if self.error:
            return None
        try:
            with self.db() as c:
                if not self.enabled(c):
                    return None
                row=c.execute("SELECT data FROM skills WHERE kind=? AND k=?",(kind,key)).fetchone()
                if row:
                    tag,value=json.loads(protect(row[0],decrypt=True))
                    if tag==digest(kind,key):
                        return value
        except (OSError,sqlite3.Error,ValueError,TypeError,RecursionError):
            return None

    def write(self,kind,key,value):
        if self.error:
            return False
        try:
            with self.db() as c:
                if not self.enabled(c):
                    return False
                if value is None:
                    return bool(c.execute("DELETE FROM skills WHERE kind=? AND k=?",(kind,key)).rowcount)
                blob=protect(json.dumps([digest(kind,key),value],ensure_ascii=False).encode())
                c.execute("""INSERT INTO skills VALUES(?,?,?,?,0) ON CONFLICT(kind,k)
                    DO UPDATE SET data=excluded.data,stamp=excluded.stamp""",(kind,key,blob,time.time_ns()))
                c.execute("DELETE FROM skills WHERE rowid IN (SELECT rowid FROM skills WHERE kind=? ORDER BY stamp DESC LIMIT -1 OFFSET ?)",(kind,LIMIT[kind]))
                return True
        except (OSError,sqlite3.Error):
            return False

    def hit(self,kind,key):
        try:
            with self.db() as c:
                c.execute("UPDATE skills SET hits=hits+1 WHERE kind=? AND k=?",(kind,key))
        except sqlite3.Error:
            pass

    def summary(self):
        if self.error:
            raise Clarify("Локальная память недоступна.")
        with self.db() as c:
            counts=dict(c.execute("SELECT kind,count(*) FROM skills GROUP BY kind"))
            hits=c.execute("SELECT coalesce(sum(hits),0) FROM skills").fetchone()[0]
            enabled=self.enabled(c)
            keys=list(c.execute("SELECT k FROM skills WHERE kind='recipe' ORDER BY stamp DESC"))
        names=[value["name"] for key, in keys if (value:=self.get("recipe",key))]
        return ("Обучение включено" if enabled else "Обучение выключено")+(
            f" · Планов {counts.get('plan',0)+counts.get('goal',0)} · Маршрутов {counts.get('route',0)}"
            f" · Поправок вкладок {counts.get('tab',0)} · Повторных шагов {hits} · Сценариев {len(keys)} · "+", ".join(names))

    def tab_rule(self,text):
        match=re.fullmatch(r"(запомни вкладку (.{1,70})|забудь вкладку|покажи вкладку) для ([\w.+ ()-]{1,72}?) при цели (.{1,500})",text,re.I)
        if not match:
            if re.match(r"(запомни|забудь|покажи) вкладку\b",text,re.I):
                raise Clarify("Пример — Запомни вкладку Данные для Excel при цели Найди отчёт")
            return
        verb,label,app,goal=match.groups()
        key=tab_key(app,goal)
        if SECRET.search(text):
            raise Clarify("Не сохраняю конфиденциальную поправку.")
        if label:
            if not self.write("tab",key,label.strip()):
                raise Clarify("Проверьте доступность памяти и режим обучения.")
            return "Для этой цели начну с вкладки "+label
        if verb.lower().startswith("забудь"):
            return "Поправка удалена." if self.write("tab",key,None) else "Поправка не найдена."
        return self.get("tab",key) or "Поправка не найдена."

    def remember_goal(self,key,steps):
        if all(step.tool in FILES | {"slides","calculator"} and not SECRET.search(step.task)
               for step in steps.values()):
            self.write("goal",key,{"steps":[vars(step) for step in steps.values()]})

    def remember_plan(self,key,text,jobs):
        # Positions into a future identical request, never store the transcript.
        if not safe_jobs(jobs) or text.lower().startswith("запиши дословно"):
            return
        pos=0
        parts=[]
        for j in jobs:
            start=text.find(j["text"],pos)
            if start<0:
                return
            pos=start+len(j["text"])
            parts.append([j["app"],start,pos,j["after"]])
        self.write("plan",key,parts)

    def restore(self,key,text):
        parts=self.get("plan",key)
        if not parts:
            return
        try:
            jobs=[dict(app=app,text=text[a:b],after=deps,query="") for app,a,b,deps in parts]
            if safe_jobs(jobs):
                self.hit("plan",key)
                return jobs
        except (ValueError,TypeError,KeyError):
            pass


def tab_key(app,goal):
    clean=re.sub(r"^автономно +","",goal.strip(),flags=re.I)
    return digest(app.casefold().removesuffix(".exe"),clean.rstrip(".!?").casefold())


class Route:
    """Only exact, unambiguous navigation options may bypass a decision call."""
    def __init__(self,library,identity,goal,app=""):
        self.lib=library
        self.tab=library.get("tab",tab_key(app,goal)) if app else None
        self.key=digest(identity,goal,self.tab)
        self.old=library.get("route",self.key) or {}
        self.new={}
        self.prefix=[]
        self.hits=0
        self.flex={}
        self.disabled=bool(SECRET.search(goal))

    def state(self,rows,choices,size):
        tree=sorted((r.kind,r.label) for r in rows)
        state=digest(self.prefix,size,tree,sorted(choices))
        # A visual client rehashes state with pixels. It never uses this fallback.
        if not self.disabled and not any(SECRET.search(r.label or "") for r in rows):
            self.flex[state]=digest("uia33",self.prefix,tree,sorted(choices))
        return state

    def pick(self,state,choices):
        if self.disabled:
            return None
        if self.tab and not self.prefix:
            matches=[i for i,c in enumerate(choices,1)
                     if c[0]=="tab" and c[1].casefold()==self.tab.casefold()]
            return matches[0] if len(matches)==1 else None
        wanted=self.old.get(state)
        resized=not wanted and state in self.flex
        if resized:
            wanted=self.old.get(self.flex[state])
        matches=[i for i,c in enumerate(choices,1)
                 if c[0] in (("tab","expand") if resized else ("tab","expand","scroll")) and digest(c)==wanted]
        return matches[0] if len(matches)==1 else None

    def record(self,state,action,reused,verified=False):
        if action[0] in ("tab","expand") or (verified and action[0]=="scroll"):
            self.new[state]=digest(action)
            if state in self.flex and action[0] in ("tab","expand"):
                self.new[self.flex[state]]=digest(action)
            self.hits+=int(reused)
        self.prefix.append(digest(action))

    def finish(self):
        if not self.disabled and self.new and self.lib.write("route",self.key,self.new):
            for _ in range(self.hits):
                self.lib.hit("route",self.key)


def route_for(target,goal):
    import psutil
    try:
        process=psutil.Process(target["pid"])
        path=Path(process.exe())
        return Route(Library(),(str(path).casefold(),path.stat().st_mtime_ns),goal,target["app"])
    except (OSError,psutil.Error):
        return None

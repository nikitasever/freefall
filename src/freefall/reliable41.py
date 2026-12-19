"""Recoverable Drive creation jobs. Only non-interactive file operations are eligible."""
import asyncio, json, os, re, sqlite3, uuid, hashlib, time
from contextlib import contextmanager,closing
from pathlib import Path
from .voice_auto import Clarify
from .recovery import protect

DELAYS=(1,3,8,20)
def temporary(exc):
    if isinstance(exc,(ConnectionError,TimeoutError)):return True
    code=getattr(getattr(exc,"response",None),"status_code",None)
    if code is None:code=getattr(exc,"status_code",None)
    if code is not None:return code in (408,429,500,502,503,504)
    if type(exc).__name__ in ("ConnectError","ConnectTimeout","ReadTimeout","ReadError","RemoteProtocolError","ServerDisconnectedError","ClientConnectorError"):return True
    return type(exc).__name__=="ProviderError" and bool(re.search(r"\b(429|503|502|504|UNAVAILABLE|DEADLINE_EXCEEDED|RESOURCE_EXHAUSTED)\b",str(exc)))

class Journal:
    def __init__(self,root,provider):
        import psutil
        home=Path(os.environ.get("LOCALAPPDATA") or Path.home()/".local/state")/"Freefall"
        home.mkdir(parents=True,exist_ok=True,mode=0o700)
        key=hashlib.sha256((str(root.resolve())+"\0"+provider).encode()).hexdigest()[:24]
        self.path=home/("queue41-"+key+".sqlite")
        self.owner=uuid.uuid4().hex
        self.born=psutil.Process().create_time()
        with self.db() as c:
            c.execute("CREATE TABLE IF NOT EXISTS queue(token TEXT PRIMARY KEY, payload BLOB, owner TEXT,pid INTEGER,born REAL, stamp INTEGER)")
    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path,timeout=3)) as c,c:
            c.execute("PRAGMA secure_delete=ON")
            c.execute("BEGIN IMMEDIATE")
            yield c
    def add(self,text):
        token=uuid.uuid4().hex
        with self.db() as c:
            c.execute("INSERT INTO queue VALUES(?,?,?,?,?,?)",(token,protect(json.dumps([token,text]).encode()),self.owner,os.getpid(),self.born,time.time_ns()))
        return token
    def finish(self,token,keep=False):
        with self.db() as c:
            c.execute(("UPDATE queue SET owner=NULL WHERE" if keep else "DELETE FROM queue WHERE")+" token=? AND owner=?",(token,self.owner))
    def pending(self,claim=0,discard=False):
        import psutil
        from .file36 import classify
        rows=[]
        with self.db() as c:
            for token,payload,owner,pid,born in c.execute("SELECT token,payload,owner,pid,born FROM queue ORDER BY stamp").fetchall():
                if owner:
                    try:
                        if psutil.Process(pid).create_time()==born:continue
                    except psutil.NoSuchProcess:pass
                    except psutil.Error:continue
                if discard:
                    c.execute("DELETE FROM queue WHERE token=?",(token,))
                    rows.append(token)
                    continue
                stored,text=json.loads(protect(payload,True))
                if not re.fullmatch("[0-9a-f]{32}",token) or token!=stored or not isinstance(text,str) or not classify(text):
                    raise Clarify("Повреждён журнал файлов.")
                if claim:
                    c.execute("UPDATE queue SET owner=?,pid=?,born=? WHERE token=?",(self.owner,os.getpid(),self.born,token))
                rows.append((token,text))
                if claim and len(rows)>=claim:break
        return rows

def attach(session,provider):
    from .file36 import ROOT
    if provider not in session.journals41:
        session.journals41[provider]=Journal(ROOT,provider)
    return session.journals41[provider]

def enqueue(s,text,provider,key=None,token=None):
    from .file36 import run
    journal=attach(s,provider)
    token=token or journal.add(text)
    try:
        t=s.tasks.get(key) if key else s.tasks.add(text)
        s.stopped.discard(t.id)
        s.tokens41[t.id]=(journal,token)
        s.file_jobs[t.id]=asyncio.create_task(run(s,t,provider))
        return t
    except Exception:
        journal.finish(token,True)
        raise

def release(s,key,keep=False):
    item=s.tokens41.pop(key,None)
    if item:item[0].finish(item[1],keep or s.disconnect41)

async def control(s,text):
    if not isinstance(text,str) or s.mode!="drive" or s.local or s.stopping or s.isolated_background or s.target_app or not s.consent or s.guard_tripped():return False
    command=text.strip().rstrip(".!?").casefold()
    if command not in ("очередь файлов","восстанови файлы","забудь очередь файлов"):return False
    provider=s.cfg.provider
    journal=attach(s,provider)
    if command=="восстанови файлы":
        free=32-len(s.file_jobs)
        if free<=0:raise ValueError("File queue full")
        items=journal.pending(claim=free)
        for token,title in items:enqueue(s,title,provider,token=token)
        message=f"Возвращено в очередь · {len(items)}"
    elif command=="забудь очередь файлов":
        message=f"Убрано из журнала · {len(journal.pending(discard=True))}"
    else:
        message=f"В работе · {len(s.file_jobs)}. Доступно для восстановления · {len(journal.pending())}"
    await s.label(message)
    await s.publish_tasks()
    return True

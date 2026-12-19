"""Per-client local handoff. No command execution or repository access."""
import os,re,sqlite3
from pathlib import Path
from contextlib import closing
from .recovery import protect
from .voice_auto import Clarify
from .desktop10 import SECRET

NAMES={"codex":"codex","кодекс":"codex","antigravity":"antigravity","антигравити":"antigravity","claude code":"claude","claude":"claude","клод":"claude","клод код":"claude","ide":"ide"}

def exchange(op,client="",number=0,text=""):
    home=Path(os.environ.get("LOCALAPPDATA") or Path.home()/".local/state")/"Freefall"
    home.mkdir(parents=True,exist_ok=True,mode=0o700)
    if len(text)>4000 or SECRET.search(text):
        raise Clarify("Исключите секретные данные и ограничьте текст до 4000 знаков.")
    with closing(sqlite3.connect(home/"handoff38.sqlite",timeout=4)) as db,db:
        db.execute("CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY AUTOINCREMENT,client TEXT,task BLOB,reply BLOB)")
        if op=="send":
            return db.execute("INSERT INTO jobs(client,task) VALUES(?,?)",(client,protect(text.encode()))).lastrowid
        if op=="list":
            return [dict(id=i,request=protect(body,True).decode()) for i,body in db.execute("SELECT id,task FROM jobs WHERE client=? AND reply IS NULL ORDER BY id LIMIT 20",(client,))]
        if op=="answer" and text.strip():
            if db.execute("UPDATE jobs SET reply=? WHERE id=? AND client=? AND reply IS NULL",(protect(text.encode()),number,client)).rowcount:
                return "Ответ сохранён"
        if op=="remove" and db.execute("DELETE FROM jobs WHERE id=?",(number,)).rowcount:
            return "Поручение удалено"
        if op=="status":
            row=db.execute("SELECT client,reply FROM jobs WHERE id=?",(number,)).fetchone()
            if row:
                return row[0]+" · "+(protect(row[1],True).decode() if row[1] else "Ожидает ответа")
        raise Clarify("Проверьте номер и состояние поручения.")

def handle(session,text):
    match=re.fullmatch(r"(?:передай|поручи|отправь задачу) (?:в )?("+ "|".join(sorted(NAMES,key=len,reverse=True))+r")[ ,:—]+(.+)",text,re.I)
    if match:
        name=NAMES[match[1].casefold()]
        n=exchange("send",name,text=match[2])
        result=f"Поручение IDE {n} записано для {name}. В клиенте вызовите freefall_inbox."
    else:
        match=re.fullmatch(r"(ответ|статус|удали) (?:ide|иде|среды) (?:номер )?(\d+)[.!?]*",text,re.I)
        if not match:return False
        result=exchange("remove" if match[1].lower()=="удали" else "status",number=int(match[2]))
    session.dialog.draft=None
    session.dialog.say(result)
    return True

"""One shared, atomic UTC-day limit per Windows user. No prompt or key logging."""
import os,sqlite3
from pathlib import Path
from contextlib import closing
from datetime import datetime,timezone
from urllib.parse import urlsplit

def location():
    return Path(os.environ.get("LOCALAPPDATA",Path.home()))/"Freefall"/"usage66.sqlite"

def usage(path=None,*,cap=None,units=None,now=None):
    path=path or location()
    path.parent.mkdir(parents=True,exist_ok=True)
    date=(now or datetime.now(timezone.utc)).date().isoformat()
    with closing(sqlite3.connect(path,timeout=5)) as db,db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS limits(id INTEGER PRIMARY KEY,cap INTEGER)")
        db.execute("INSERT OR IGNORE INTO limits VALUES(1,-1)")
        db.execute("CREATE TABLE IF NOT EXISTS usage(day TEXT PRIMARY KEY, calls INTEGER, reserved INTEGER)")
        if cap is not None:
            if type(cap)!=int or not -1<=cap<=1000000:raise ValueError("Invalid daily limit")
            db.execute("UPDATE limits SET cap=? WHERE id=1",(cap,))
        maximum=db.execute("SELECT cap FROM limits WHERE id=1").fetchone()[0]
        db.execute("INSERT OR IGNORE INTO usage VALUES(?,0,0)",(date,))
        calls,tokens=db.execute("SELECT calls,reserved FROM usage WHERE day=?",(date,)).fetchone()
        if units is not None:
            if 0<=maximum<=calls:raise ValueError("Дневной лимит API исчерпан / Daily API request limit reached")
            calls+=1
            tokens+=max(0,int(units or 0))
            db.execute("UPDATE usage SET calls=?,reserved=? WHERE day=?",(calls,tokens,date))
        return dict(day=date,calls=calls,limit=maximum,output_ceiling=tokens)

async def reserve(url,body):
    if os.name!="nt" or urlsplit(str(url)).hostname in ("localhost","127.0.0.1","::1"):return
    import asyncio
    from .providers.base import ProviderError
    tokens=body.get("max_tokens") or body.get("max_output_tokens") or body.get("max_completion_tokens") or (body.get("generationConfig") or {}).get("maxOutputTokens",0)
    try:await asyncio.to_thread(usage,units=tokens or 0)
    except ValueError as exc:raise ProviderError(str(exc)) from exc
    except (OSError,sqlite3.Error) as exc:raise ProviderError("API · счётчик недоступен / usage ledger unavailable") from exc

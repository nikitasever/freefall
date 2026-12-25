"""Optional signed release feed. Never trust a key supplied by the feed."""
import hashlib,json,os,time,uuid
from urllib.parse import urlsplit
from urllib.request import build_opener,HTTPRedirectHandler

class Direct(HTTPRedirectHandler):
    def redirect_request(self,*args):raise ValueError("Update redirects disabled")

def url(value):
    parts=urlsplit(value)
    if (parts.scheme!="https" or not parts.hostname or parts.username is not None or
            parts.query or parts.fragment or "\\" in value or any(ord(c)<=32 for c in value)):
        raise ValueError("HTTPS · укажите каталог без параметров / enter a folder URL without parameters")
    return value.rstrip("/")

def source(home):
    path=home/"Updates"/"source.txt"
    return url(path.read_text("utf8").strip()) if path.is_file() else None

def refresh(home,state,verify,opener=None):
    if not state.get("auto"):return False
    base=source(home)
    if not base:return False
    if not (home/"publisher53.pub").is_file():raise ValueError("Missing publisher key")
    channel=home/"Updates"
    fetch=opener or build_opener(Direct()).open
    with fetch(base+"/latest.json",timeout=5) as response:
        body=response.read(8193)
    if len(body)>8192:raise ValueError("Oversized metadata")
    info=json.loads(body)
    build=info["build"]
    if type(build)!=int or build<=state["version"]:return False
    verify(home,info)
    filename=f"Freefall-{build}.zip"
    stage=channel/(uuid.uuid4().hex+".part")
    notice=stage.with_suffix(".json")
    try:
        h=hashlib.sha256()
        start=time.monotonic()
        with fetch(base+"/"+filename,timeout=12) as response,stage.open("xb") as out:
            while block:=response.read(1024*1024):
                if out.tell()+len(block)>200000000 or time.monotonic()-start>180:raise ValueError("Update limit exceeded")
                h.update(block)
                out.write(block)
            out.flush()
            os.fsync(out.fileno())
        if h.hexdigest()!=info["sha256"]:raise ValueError("SHA-256 mismatch")
        notice.write_bytes(body)
        stage.replace(channel/filename)
        notice.replace(channel/"latest.json")
        return True
    finally:
        stage.unlink(missing_ok=True)
        notice.unlink(missing_ok=True)

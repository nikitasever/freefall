"""Window-bound checkpoints. A pending effect is never replayed."""
import hashlib,json,os,re,uuid
from pathlib import Path
from contextlib import contextmanager
from .recovery import protect
from .proof46 import possible
from .voice_auto import Clarify

BASE=Path(__file__).resolve().parents[2]/"Results"/".windows42"
OPS={"steps","visual16","monitor","list","read","write","scroll","check","tools25","inspect"}

@contextmanager
def lock(key):
    if not re.fullmatch("[0-9a-f]{12}",key):
        raise Clarify("Некорректный номер.")
    BASE.mkdir(mode=0o700,parents=True,exist_ok=True)
    # A stable lock stripe survives atomic replacement and process death.
    with (BASE/("lock-"+key)).open("a+b") as f:
        f.seek(0)
        try:
            if os.name=="nt":
                import msvcrt
                msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as exc:
            raise Clarify("Задача занята. Повторите позже.") from exc
        yield

def load(key):
    d=json.loads(protect((BASE/(key+".state")).read_bytes(),True))
    if d["key"]!=key or d["spec"]["op"] not in OPS:
        raise Clarify("Повреждённая запись.")
    return d

def digest(image):
    return hashlib.sha256(repr(image.size).encode()+image.tobytes()).hexdigest()

class Point:
    def __init__(self,key,spec,resuming):
        self.path=BASE/(key+".state")
        self.data=load(key) if resuming else dict(key=key,spec=spec,progress={},pending=False,frame=None)
        if self.data["spec"]!=spec or (self.data["pending"] and not possible(self.data)):
            raise Clarify("Действие не подтверждено. Проверьте окно вручную.")
        if resuming and not self.data["frame"] and spec["op"]!="monitor":
            raise Clarify("Нет подтверждённого кадра окна.")
        if not resuming:
            from .restart43 import enroll
            enroll(self.data)
            self.save()

    def save(self):
        tmp=self.path.with_suffix(".tmp")
        try:
            with tmp.open("wb") as stream:
                stream.write(protect(json.dumps(self.data,ensure_ascii=False).encode()))
                stream.flush()
                os.fsync(stream.fileno())
            tmp.replace(self.path)
        finally:
            tmp.unlink(missing_ok=True)

    def start(self,image):
        mark=digest(image)
        if self.data["frame"] and mark!=self.data["frame"]:
            raise Clarify("Содержимое окна изменилось. Продолжение остановлено.")
        if not self.data["frame"]:
            self.data["frame"]=mark
            self.save()
        return self.data["progress"]

    def before(self):
        self.data["pending"]=True
        self.save()

    def commit(self,image,**progress):
        self.data.pop("proof46",None)
        self.data.update(frame=digest(image),pending=False,progress=progress)
        self.save()

def run(spec,connected,report,execute):
    from .desktop10 import SECRET
    if spec["op"] not in OPS or SECRET.search(json.dumps(spec,ensure_ascii=False)):
        return execute(spec,connected,report)
    spec=dict(spec)
    old=spec.pop("resume42",None)
    auto=spec.pop("automatic43",False)
    key=old or uuid.uuid4().hex[:12]
    window=hashlib.sha256(str(spec["target"]["hwnd"]).encode()).hexdigest()[:12]
    with lock(window),lock(key):
        if auto:
            from .restart43 import verify,stopped,generation
            data=load(key)
            verify(data,spec)
            point=Point(key,data["spec"],True)
            point.data["spec"]=spec
            parent=connected
            def connected():
                return parent() and generation()==data["generation43"] and not stopped(key).exists()
        else:
            point=Point(key,spec,bool(old))
        def relay(*args,**kw):return report(*args,**kw)
        relay.point42=point
        relay.connected42=connected
        report("running","Контрольная точка "+key)
        try:
            result=execute(spec,connected,relay)
        finally:
            if not old and not point.data["frame"] and spec["op"]!="monitor":
                point.path.unlink(missing_ok=True)
        point.path.unlink(missing_ok=True)
        return result

def command(session,text):
    from .drafts46 import command as draft_command
    if draft_command(session,text):return True
    from .studio45 import command as studio_command
    if studio_command(session,text):return True
    from .office44 import command as office_command
    if office_command(session,text):return True
    text=text.casefold().strip().rstrip(".!?")
    from .restart43 import command as control
    if control(session,text):return True
    if text=="задачи окон":
        lines=[]
        for path in sorted(BASE.glob("*.state"),key=lambda p:p.name):
            try:
                d=load(path.stem)
                s=d["spec"]
                status="проверить вручную" if (d["pending"] and not possible(d)) or (not d["frame"] and s["op"]!="monitor") else "шагов "+str(d["progress"].get("count",0))
                lines.append(f'{path.stem} · {s["target"]["app"]} · {s["op"]} · {status}')
            except Exception:
                lines.append(path.stem+" · ошибка чтения")
        session.notify("notice",message="\n".join(lines) or "Нет сохранённых задач окон.")
        return True
    match=re.fullmatch(r"(продолжи|забудь) задачу окна ([a-f0-9]{12})",text)
    if not match:return False
    verb,key=match.groups()
    with lock(key):
        path=BASE/(key+".state")
        if not path.is_file():raise Clarify("Запись не найдена.")
        if verb=="забудь":
            path.unlink()
            session.notify("notice",message="Контрольная точка удалена.")
            return True
        d=load(key)
        if (d["pending"] and not possible(d)) or (not d["frame"] and d["spec"]["op"]!="monitor"):raise Clarify("Неизвестен результат последнего действия. Проверьте окно вручную.")
        spec=d["spec"]
        from .desktop10 import catalog,Target
        t=Target(**spec["target"])
        if t not in catalog():raise Clarify("Исходное окно недоступно или изменилось.")
        if spec.get("provider") and spec["provider"]!=session.provider_name:
            raise Clarify("Выберите исходного провайдера.")
        session.office.dispatch_group({f"{t.app}/{t.hwnd}":dict(desktop=dict(spec,resume42=key))})
    return True

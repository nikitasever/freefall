"""One independent Git snapshot per explicitly approved local CLI task."""
import asyncio, json, os, re, shutil, subprocess, time, uuid, zipfile, stat, hashlib
from pathlib import Path
from .voice_auto import Clarify
from .desktop10 import SECRET
from .dialog9 import Draft,CONFIRM
CONFIG=Path(os.environ.get("LOCALAPPDATA") or Path.home()/".local/state")/"Freefall"/"agents39.json"
ROOT=Path(__file__).resolve().parents[2]/"Results"
AGENTS={"codex":"codex","кодекс":"codex","claude":"claude","claude code":"claude","клод":"claude"}
FLAGS=getattr(subprocess,"CREATE_NO_WINDOW",0)

def git(folder,*args):
    return subprocess.check_output(["git","-C",str(folder),*args],stderr=subprocess.DEVNULL,timeout=60,creationflags=FLAGS).decode().strip()

def profile():
    try:
        cfg=json.loads(CONFIG.read_text("utf8"))
        cfg["commit"]=git(cfg["repo"],"rev-parse","--verify","HEAD")
        return cfg
    except (OSError,ValueError,KeyError,subprocess.SubprocessError) as exc:
        raise Clarify("Запустите configure-agents.cmd и выберите Git-проект с коммитом.") from exc

def handle(s,text):
    d=s.dialog.draft if re.fullmatch(CONFIRM,text.rstrip(".!?"),re.I) else None
    if d and d.mode=="agents39":
        s.dialog.draft=None
        cfg,groups=d.parts
        if d.until<time.monotonic() or profile()!=cfg:
            raise Clarify("Настройки или коммит изменились. Повторите поручение.")
        s.office.dispatch_group(groups)
        return True
    m=re.fullmatch(r"(?:запусти агентов|запусти агента|агент разработки)[ ,:—]+(.+)",text,re.I)
    if not m:return False
    s.dialog.draft=None
    cfg=profile()
    available=[k for k in ("codex","claude") if cfg.get(k)]
    parts=re.split(r"[,;]?\s+(?:и )?параллельно[, ]+",m[1],flags=re.I)
    if not available or len(parts)>6:raise Clarify("Настройте агентов. Максимум шесть задач.")
    groups={}
    preview=[]
    for i,part in enumerate(parts):
        name=re.fullmatch(r"(codex|кодекс|claude code|claude|клод)[ ,:—]+(.+)",part,re.I)
        client=AGENTS[name[1].lower()] if name else available[i%len(available)]
        goal=name[2] if name else part
        if client not in available or SECRET.search(goal) or not goal.strip():
            raise Clarify("Проверьте доступность агента и исключите секреты.")
        groups[f"{client}/{s.office.seq+i+1}"]={"agent39":dict(cfg=cfg,client=client,goal=goal)}
        preview.append(client+" · "+goal)
    s.dialog.draft=Draft("agents39","",text,time.monotonic()+60,parts=(cfg,groups))
    tests="Будут запущены unittest из изменённой копии на этом компьютере." if cfg.get("python") else "Без запуска тестового кода."
    s.dialog.say("\n".join(preview)+f"\nКопии {cfg['repo']} @ {cfg['commit'][:10]}. CLI может отправлять код провайдеру и расходовать лимит. {tests} Подтверждаю или Отмена.")
    return True

def snapshot(cfg,folder):
    with zipfile.ZipFile(folder.parent/"source.zip") as z:
        if len(z.infolist())>25000 or sum(i.file_size for i in z.infolist())>500_000_000:
            raise Clarify("Слишком большой проект.")
        for item in z.infolist():
            parts=item.filename.rstrip("/").split("/")
            if any(not p or p in (".","..",".git") or ":" in p or "\\" in p or p.endswith((" ",".")) or Path(p).is_reserved() for p in parts) or stat.S_ISLNK(item.external_attr>>16):
                raise Clarify("Недопустимый путь в архиве Git.")
            if item.is_dir():continue
            dest=folder.joinpath(*parts)
            dest.parent.mkdir(parents=True,exist_ok=True)
            with z.open(item) as src,dest.open("xb") as dst:shutil.copyfileobj(src,dst)

def inventory(root):
    data={}
    for p in root.rglob("*"):
        if p.is_symlink() or getattr(p,"is_junction",lambda:False)() or not p.resolve().is_relative_to(root.resolve()):
            raise Clarify("Обнаружена ссылка за пределы проекта.")
        if p.is_file() and "__pycache__" not in p.parts:
            with p.open("rb") as f:data[p.relative_to(root).as_posix()]=hashlib.file_digest(f,"sha256").hexdigest()
    return data

async def process(args,cwd,timeout,stdin=None,progress=None):
    proc=await asyncio.create_subprocess_exec(*args,cwd=cwd,stdin=asyncio.subprocess.PIPE if stdin else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.STDOUT,limit=4000000,creationflags=FLAGS,start_new_session=os.name!="nt")
    output=""
    events=0
    failed=False
    try:
        async with asyncio.timeout(timeout):
            if stdin:
                proc.stdin.write(stdin.encode())
                await proc.stdin.drain()
                proc.stdin.close()
            while line:=await proc.stdout.readline():
                row=line.decode("utf8","replace")
                if not progress:
                    output=(output+row)[-12000:]
                    continue
                try:event=json.loads(row)
                except ValueError:continue
                if not isinstance(event,dict):continue
                events+=1
                kind=event.get("type")
                if events==1 or events%5==0:progress("running",f"Получено событий агента · {events}")
                if kind=="turn.failed" or event.get("is_error"):failed=True
                item=event.get("item") or {}
                if kind=="item.completed" and item.get("type")=="agent_message":output=item.get("text","")
                if kind=="result":output=event.get("result","")
            code=await proc.wait()
            if code or failed or (progress and not output.strip()):
                raise Clarify(f"Нет подтверждения результата CLI (код {code}). "+("" if progress else output[-400:]))
            return output[:16000]
    finally:
        if proc.returncode is None:
            if os.name=="nt":
                killer=await asyncio.create_subprocess_exec("taskkill.exe","/PID",str(proc.pid),"/T","/F",creationflags=FLAGS,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                await killer.wait()
            else:
                import signal
                try:os.killpg(proc.pid,signal.SIGKILL)
                except ProcessLookupError:pass
            await proc.wait()

async def execute(spec,report,root=ROOT):
    cfg,client=spec["cfg"],spec["client"]
    job=root/("dev-"+client+"-"+uuid.uuid4().hex[:12])
    folder=job/"project"
    folder.mkdir(parents=True)
    try:
        report("running","Копирую зафиксированную версию проекта.")
        archive=job/"source.zip"
        await process(["git","-C",cfg["repo"],"archive","--format=zip","-o",str(archive),cfg["commit"]],job,75)
        await asyncio.to_thread(snapshot,cfg,folder)
        archive.unlink()
        before=await asyncio.to_thread(inventory,folder)
        args=([cfg[client],"exec","--skip-git-repo-check","--sandbox","workspace-write","--json","-"] if client=="codex"
              else [cfg[client],"-p","--permission-mode","acceptEdits","--allowedTools","Read,Edit,Write,Glob,Grep","--output-format","stream-json","--verbose"])
        task="Work only in the current copy. No publishing or external changes. Report changed files and limitations. Task: "+spec["goal"]
        answer=await process(args,folder,900,task,report)
        report("running","Сверяю изменения и синтаксис Python.")
        after=await asyncio.to_thread(inventory,folder)
        changed=sorted(k for k in before.keys()|after.keys() if before.get(k)!=after.get(k))
        for k in changed:
            if k.endswith(".py") and k in after:compile((folder/k).read_bytes(),k,"exec")
        summary=f"Commit {cfg['commit']}\n"+answer+"\n\nИзменения\n"+"\n".join(changed)
        (job/"summary.txt").write_text(summary,"utf8")
        verdict="Тесты не запускались"
        if cfg.get("python"):
            report("running","Выполняю unittest в копии проекта.")
            log=await process([cfg["python"],"-m","unittest","discover"],folder,180)
            (job/"tests.txt").write_text(log,"utf8")
            if not re.search(r"Ran [1-9]\d* tests? in ",log):raise Clarify("Тесты не найдены.")
            verdict="unittest пройден"
        report("done",f"{verdict} · изменений {len(changed)} · Results/{job.name}")
        return True
    except asyncio.CancelledError:raise
    except Exception as exc:
        report("failed",(str(exc) if isinstance(exc,Clarify) else type(exc).__name__)+" · Results/"+job.name)
        return False

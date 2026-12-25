"""No native Freefall client. One disposable process per Office application."""
import asyncio
import json
import os
from pathlib import Path
import sys
import threading

from freefall.direct import office, parse
from freefall.voice_auto import Clarify


def emit(kind, **fields):
    if kind=="progress" and "message" in fields and fields.get("state") in ("failed","done"):
        from freefall.locale66 import translate
        fields["message"]=translate(fields["message"])
    print(json.dumps(dict(type=kind, **fields)), flush=True)


def child():
    try:
        req = json.loads(sys.stdin.buffer.readline())
        from freefall._win32 import ensure_dpi_aware
        ensure_dpi_aware()
        from freefall import marker27
        marker27.number=req.get("number",0)
        import msvcrt
        import win32pipe
        def connected():
            # Parent keeps its end open until cancellation or completion.
            try:
                win32pipe.PeekNamedPipe(msvcrt.get_osfhandle(sys.stdin.fileno()), 0)
                return True
            except Exception:
                return False
        def report(state, msg):
            emit("progress", state=state, message=msg)
        if isinstance(req["commands"],dict) and "work54" in req["commands"]:
            from freefall.work54 import run
            message=run(**req["commands"]["work54"],alive=connected,report=report)
        elif isinstance(req["commands"],dict) and "control49" in req["commands"]:
            from freefall.control49 import run
            message=run(**req["commands"]["control49"],alive=connected,report=report)
        elif isinstance(req["commands"],dict) and "content48" in req["commands"]:
            from freefall.content48 import generate
            path=generate(**req["commands"]["content48"],connected=connected,report=report)
            message="Проверено · Results/"+path.name
        elif isinstance(req["commands"],dict) and "bundle38" in req["commands"]:
            from freefall.report38 import generate
            from freefall.config import load_config
            from freefall.providers import get_provider
            provider=get_provider(req["commands"]["provider"],load_config())
            report("running","Готовлю общую структуру отчёта, слайдов и плана.")
            message=asyncio.run(generate(provider,req["commands"]["bundle38"],Path(__file__).resolve().parents[1]/"Results",connected))
        elif isinstance(req["commands"],dict) and "fresh31" in req["commands"]:
            from freefall.continuity31 import launch_new
            message=launch_new(req["commands"]["fresh31"],connected,report)
        elif isinstance(req["commands"],dict) and "studio" in req["commands"]:
            from freefall.studio19 import run
            message=run(req["commands"]["studio"],connected,report)
        elif isinstance(req["commands"],dict) and "autostart" in req["commands"]:
            from auto_worker import run
            message=run(req["commands"]["autostart"],connected,report)
        elif isinstance(req["commands"],dict) and "art24" in req["commands"]:
            from freefall.editor24 import run
            message=run(req["commands"]["art24"],connected,report)
        elif isinstance(req["commands"],dict) and ("note27" in req["commands"] or req["commands"].get("desktop",{}).get("op")=="notes27"):
            from freefall.workspace27 import note
            message=note(req["commands"].get("note27") or req["commands"]["desktop"],connected,report)
        elif isinstance(req["commands"],dict) and "desktop" in req["commands"]:
            from freefall.desktop10 import run
            from freefall import resume42
            message=resume42.run(req["commands"]["desktop"],connected,report,run)
        elif isinstance(req["commands"],dict) and "vision" in req["commands"]:
            from freefall.vision8 import run
            from freefall.providers import get_provider
            from freefall.config import load_config
            provider=get_provider(req["commands"]["provider"],load_config())
            message=asyncio.run(run(req["app"],req["commands"]["vision"],provider,connected,report))
        elif isinstance(req["commands"], dict):
            from freefall.windows7 import run_window
            message=run_window(req["app"].split("/")[0],req["commands"]["window"],connected,report)
        else:
            office(req["app"], req["commands"], report, connected)
            ops = [cmd[0] for cmd in req["commands"]]
            message = "Чтение завершено." if all(op in ("words","paragraph","slide","sheets","sum","read","status") for op in ops) else "Готово. Файл не сохранён автоматически."
        emit("progress", state="done", message=message)
    except Exception as exc:
        msg = str(exc) if isinstance(exc, Clarify) else "Операция недоступна. Проверьте окно и результат. " + type(exc).__name__
        emit("progress", state="failed", message=msg)


async def launch(app, commands, report):
    proc = await asyncio.create_subprocess_exec(sys.executable, "-X", "utf8", str(Path(__file__).resolve()),
        "--child", stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        creationflags=0x08000000 if os.name == "nt" else 0)
    try:
        proc.stdin.write((json.dumps(dict(app=app, commands=commands,number=getattr(report,"number",0)))+"\n").encode())
        await proc.stdin.drain()
        if isinstance(commands,dict) and any(k in (commands.get("work54") or {}) for k in ("plan61","studio62")):
            from freefall.plan61 import supervised
            try:await supervised(proc,report)
            except Clarify as error:report("failed",str(error))
            return
        while line := await proc.stdout.readline():
            event = json.loads(line)
            report(event["state"], event["message"])
            if event["state"] in ("done","failed"):
                return
        raise RuntimeError("Worker closed")
    finally:
        proc.stdin.close()
        if isinstance(commands,dict) and ("work54" in commands or "control49" in commands or "content48" in commands or "bundle38" in commands or "fresh31" in commands or "note27" in commands or "autostart" in commands or "studio" in commands or "desktop" in commands):
            try:
                await asyncio.wait_for(proc.wait(),2)
            except asyncio.TimeoutError:
                pass
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        await proc.wait()


class DirectPool:
    def __init__(self, execute=launch, notify=emit):
        self.execute, self.notify = execute, notify
        self.active = {}
        self.deliveries40={}
        self.seq = 0
        self.windows = {}
        self.paint_events = {}
        self.details30 = {}
        self.tokens31 = {}
        self.points43 = {}

    def submit(self, text):
        self.dispatch(parse(text))

    def dispatch_group(self,groups):
        if not groups or len(groups)+len(self.active)>(8 if all(isinstance(v,dict) and "studio62" in v.get("work54",{}) for v in groups.values()) else 6):
            raise Clarify("Лимит — шесть фоновых задач.")
        if self.active.keys() & groups.keys():
            raise Clarify("Задача уже выполняется.")
        targets=[cmd["desktop"]["target"] for cmd in groups.values() if "desktop" in cmd]
        if len(set(t["hwnd"] for t in targets))!=len(targets):
            raise Clarify("Назовите разные окна.")
        for t in targets:
            if t["hwnd"] in self.windows.values() or any(
                    k not in self.windows and k.split("/")[0].casefold() in
                    (t["app"].casefold(),{"mspaint":"paint","winword":"word","powerpnt":"powerpoint"}.get(t["app"].casefold(),""))
                    for k in self.active):
                raise Clarify("Окно занято. Группа не запущена.")
        self.dispatch(groups)

    def dispatch(self, groups):
        for app, commands in groups.items():
            window=commands.get("desktop",{}).get("target",{}) if isinstance(commands,dict) else {}
            if isinstance(commands,dict) and isinstance(commands.get("work54"),dict):
                binding = (commands["work54"].get("studio62") or commands["work54"].get("plan61") or commands["work54"].get("route60") or commands["work54"].get("map58") or commands["work54"].get("parallel59") or {}).get("binding")
                if binding:
                    window = {"hwnd":binding[0]}
            if app in self.active or (window and window["hwnd"] in self.windows.values()):
                self.notify("error", message=f"{app} уже занят. Повторите после завершения.")
                continue
            self.seq += 1
            number = self.seq
            paint=commands.get("desktop",commands.get("fresh31",{})) if isinstance(commands,dict) else {}
            if os.name=="nt" and (paint.get("op")=="paint23" or (isinstance(commands,dict) and "fresh31" in commands and paint["app"]!="notepad")):
                import uuid,win32event
                name="Local\\Freefall-"+uuid.uuid4().hex
                self.paint_events[number]=win32event.CreateEvent(None,True,False,name)
                from freefall.everyday30 import DETAILS
                self.details30[number]=[win32event.CreateEvent(None,False,False,name+"-"+str(i)) for i in range(len(DETAILS))]
                paint["event27"]=name
                self.tokens31[number]=paint.setdefault("token31",uuid.uuid4().hex)
            self.notify("progress", number=number, app=app, state="queued", message="")
            if window:
                self.windows[app]=window["hwnd"]
            dep=commands.get("after") if isinstance(commands,dict) else None
            previous=self.active[dep][1] if dep else None
            task = asyncio.create_task(self.run(app, number, commands, previous))
            self.active[app] = number, task
            task.add_done_callback(lambda t, a=app, n=number: self.finish(a,n,t))

    def finish(self, app, number, task):
        self.points43.pop(number,None)
        self.details30.pop(number,None)
        self.tokens31.pop(number,None)
        self.paint_events.pop(number,None)
        self.active.pop(app, None)
        self.windows.pop(app,None)
        if task.cancelled() or task.exception():
            state = "cancelled" if task.cancelled() else "failed"
            self.notify("progress", number=number, app=app, state=state,
                        message="Остановлено. Проверьте уже выполненные изменения.")

    async def run(self, app, number, commands, previous=None):
        success=False
        def report(state, message):
            nonlocal success
            if state=="preview52":
                if isinstance(commands,dict) and "control49" in commands:
                    self.notify("preview52",number=number,message=message)
                return
            if state=="running" and message.startswith("Контрольная точка "):
                self.points43[number]=message.split()[-1]
            if state=="bound31" and isinstance(commands,dict) and "fresh31" in commands:
                hwnd=int(message)
                if hwnd<=0 or hwnd in self.windows.values():
                    raise Clarify("Окно уже занято.")
                self.windows[app]=hwnd
                return
            success=state=="done"
            self.notify("progress", app=app, number=number, state=state, message=message)
        report.number=number
        vision=isinstance(commands,dict) and ("note27" in commands or "vision" in commands or commands.get("desktop",{}).get("op")=="monitor")
        if previous is not None:
            report("waiting","Жду подтверждения рисунка.")
            try:
                ready=await asyncio.shield(previous)
            except Exception:
                ready=False
            if not ready:
                report("cancelled","Рисунок не подтверждён.")
                return False
        if isinstance(commands,dict) and "pipeline40" in commands:
            from freefall.pipeline40 import execute
            record=await execute(commands["pipeline40"],report)
            if record:
                self.deliveries40[number]=record
                if len(self.deliveries40)>64:self.deliveries40.pop(next(iter(self.deliveries40)))
            return bool(record)
        if isinstance(commands,dict) and "agent39" in commands:
            from freefall.agents39 import execute
            return await execute(commands["agent39"],report)
        extended=isinstance(commands,dict) and ("work54" in commands or "control49" in commands or "content48" in commands or "bundle38" in commands or "fresh31" in commands or commands.get("autostart",{}).get("action",[""])[0]=="visual16" or "art24" in commands or "studio" in commands or commands.get("desktop",{}).get("op") in ("paint23","visual16"))
        await asyncio.wait_for(self.execute(app,commands,report),None if vision or (isinstance(commands,dict) and "studio62" in (commands.get("work54") or {})) or (isinstance(commands,dict) and "control49" in commands) else (900 if extended else 90))
        return success

    def cancel(self, number):
        for n, task in self.active.values():
            if n == number:
                if n in self.points43:
                    from freefall.restart43 import suspend
                    suspend(self.points43[n])
                task.cancel()

    async def close(self):
        tasks = [t for _, t in self.active.values()]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def main():
    loop = asyncio.get_running_loop()
    queue = asyncio.Queue()
    def read():
        for line in sys.stdin.buffer:
            loop.call_soon_threadsafe(queue.put_nowait, line)
            try:
                if json.loads(line).get("type") == "stop":
                    return
            except (ValueError, AttributeError):
                continue
        loop.call_soon_threadsafe(queue.put_nowait, None)
    threading.Thread(target=read, daemon=True).start()
    pool = DirectPool()
    try:
        while line := await queue.get():
            try:
                req = json.loads(line)
                if req["type"] == "stop":
                    break
                if req["type"] == "cancel":
                    pool.cancel(req["number"])
                elif req["type"] == "direct":
                    pool.submit(req["text"])
            except (KeyError, ValueError, TypeError) as exc:
                emit("error", message=str(exc) if isinstance(exc, Clarify) else "Ошибка команды.")
    finally:
        await pool.close()


if __name__ == "__main__":
    if sys.argv[1:] == ["--child"]:
        child()
    else:
        asyncio.run(main())

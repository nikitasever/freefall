"""Standalone offline dispatcher. No provider, network or global input hooks."""
import asyncio,threading,sys
from freefall import work54
from freefall.act.motion54 import Fleet
from freefall.voice_auto import Clarify

class Local:
    def __init__(self):
        self.office=self
        self.active={}
        self.plans61=set()
        self.seq=0
        self.motion=Fleet(self)

    def notify(self,event,**data):
        from freefall.locale66 import translate
        msg=data.get("message","")
        if msg.startswith("@66 "):msg=msg[4:]
        print(translate(data.get("app","")),data.get("state",""),translate(msg),flush=True)

    def dispatch_group(self,jobs):
        limit=8 if all("studio62" in d["work54"] for d in jobs.values()) else 4
        if len(jobs)+len(self.active)>limit or self.active.keys() & jobs.keys():raise Clarify("Задача занята или достигнут лимит.")
        for name,details in jobs.items():
            if (sys.platform=="win32" and "studio62" in details["work54"]) or "plan61" in details["work54"]:self.plans61.add(name)
            if name in self.active or len(self.active)>=limit:raise Clarify("Задача занята или достигнут лимит.")
            self.seq+=1
            if not hasattr(self,"numbers65"):self.numbers65={}
            self.numbers65[name]=self.seq
            stop=threading.Event()
            self.active[name]=(stop,asyncio.create_task(self.execute(name,details["work54"],stop)))

    async def execute(self,name,spec,stop):
        success=False
        def report(state,msg):
            nonlocal success
            success=state=="done"
            self.notify("progress",app=name,state=state,message=msg)
        try:
            report.number=getattr(self,"numbers65",{}).pop(name,0)
            if "plan61" in spec or (sys.platform=="win32" and "studio62" in spec):
                from direct_worker import launch
                await launch(name,{"work54":spec},report)
                return success
            result=await asyncio.to_thread(work54.run,lambda:not stop.is_set(),report,**spec)
            report("done",result)
            return True
        except InterruptedError:report("cancelled","Остановлено")
        except Exception as exc:report("failed",str(exc))
        finally:
            self.active.pop(name,None)
            self.plans61.discard(name)

    async def close(self):
        if hasattr(self,"flow64"):await self.flow64.close()
        jobs=list(self.active.values())
        for name in list(self.plans61):
            if name in self.active:self.active[name][1].cancel()
        for stop,_ in jobs:stop.set()
        await self.motion.close()
        await asyncio.gather(*(task for _,task in jobs),return_exceptions=True)

async def main():
    if sys.platform=="win32":
        from freefall._win32 import ensure_dpi_aware
        ensure_dpi_aware()
    local=Local()
    print("Freefall 6601 · примеры в V66-RU.md · выход останавливает задачи")
    try:
        while True:
            try:
                line=(await asyncio.to_thread(input,"> ")).strip()
                if line.lower() in ("выход","exit"):break
                if not line:continue
                from freefall import route60,flow64
                if flow64.get(local).hear(line):continue
                if route60.handle(local,line):continue
                if not work54.handle(local,line) and not local.motion.handle(line):
                    print("Команда не распознана. Не запускаю и не заменяю программы. См. START-RU.txt.")
            except EOFError:break
            except Exception as exc:print("Приостановлено ·",exc)
    finally:await local.close()

if __name__=="__main__":asyncio.run(main())

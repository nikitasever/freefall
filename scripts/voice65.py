"""Windows-only offline dictation over the same duplex source as the panel."""
import asyncio,os,sys
from contextlib import aclosing
from pathlib import Path
from offline54 import Local
from freefall import flow64
from freefall.audio import duplex65
from freefall._win32 import ensure_dpi_aware

async def main():
    ensure_dpi_aware()
    session=Local()
    if "--provider" in sys.argv:
        from freefall.config import load_config
        from freefall.providers import get_provider
        config=load_config()
        session.provider=get_provider(config.provider,config)
        print("Провайдер / Provider",config.provider)
    flow=flow64.get(session)
    shell=Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
    proc=await asyncio.create_subprocess_exec(str(shell),"-NoProfile","-NonInteractive","-ExecutionPolicy","Bypass",
        "-File",str(Path(__file__).with_name("recognize65.ps1")),stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,creationflags=0x08000000)
    async def pump():
        async with aclosing(duplex65.stream(flow.interrupt65)) as source:
            async for data in source:
                proc.stdin.write(data)
                await asyncio.wait_for(proc.stdin.drain(),4)
    async def receive():
        while True:
            raw=await proc.stdout.readline()
            if not raw:raise RuntimeError("Проверьте русский распознаватель Windows / Check Russian Windows Speech")
            text=raw.decode("utf8").strip()
            if flow64.words(text)=="поток выход":return
            try:flow.hear(text)
            except Exception as exc:print("Проверьте поручение / Check request",exc)
    print("AEC · Поток выход / Say «Поток выход» to quit",flush=True)
    tasks=[asyncio.create_task(fn()) for fn in (pump,receive)]
    try:
        done,_=await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
        for task in done:task.result()
    finally:
        for t in tasks:t.cancel()
        if proc.returncode is None:proc.kill()
        await asyncio.gather(*tasks,return_exceptions=True)
        await proc.wait()
        await session.close()

if __name__=="__main__":asyncio.run(main())

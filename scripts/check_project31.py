"""Offline smoke test for the creative route with a scripted provider."""
import asyncio
import json
from pathlib import Path
import sys
import tempfile
from unified_worker import Session,Journal


class Offline:
    supports_images=True
    count=0
    async def stream(self,messages,images=None,**kwargs):
        if images:
            self.count+=1
            yield json.dumps({"ok":self.count==2,"issue":"Добавь солнце"})
        elif "speaker script" in messages[0].content:
            rows=json.loads(messages[1].content)["slides"]
            yield json.dumps(["Обратите внимание на этот пример. "+r["text"] for r in rows])
        elif "slides" in messages[0].content:
            yield json.dumps([dict(title=t,text=v) for t,v in [
                ("Зимние горы","Свежий снег отражает солнечные лучи."),
                ("Тени на снегу","В тени снег освещает рассеянный свет неба."),
                ("Свет на закате","Вершины окрашиваются в тёплые тона.")]],ensure_ascii=False)
        else:
            yield "line #1C5475 40 565 260 290 430 520 580 180 910 565\nline #5CB6D4 40 580 920 580\n"+("circle #E78431 795 175 70" if self.count else "")


async def main():
    monitor=sys.platform=="win32"
    samples=[]
    if monitor:
        import win32gui,win32api
        def snapshot():
            return win32gui.GetForegroundWindow(),win32api.GetCursorPos()
        samples.append(snapshot())
    with tempfile.TemporaryDirectory() as tmp:
        folder=Path(tmp)
        provider=Offline()
        s=Session(provider,Journal(folder,"offline",folder),lambda *a,**k:print(k.get("message","")))
        s.project.root=folder
        try:
            await s.command("Нарисуй зимний пейзаж и параллельно подготовь презентацию на 3 слайда и составь текст выступления")
            while not s.project.task.done():
                if monitor:
                    samples.append(snapshot())
                await asyncio.sleep(.025)
            await s.project.task
            files={p.name for p in folder.glob("project-*/*")}
            if provider.count!=2 or not {"drawing.svg","drawing.png","presentation.pptx","speech.txt"}<=files:
                raise RuntimeError("Missing output or repair")
            script=next(folder.glob("project-*/speech.txt")).read_text("utf-8-sig")
            assert "Слайд 3. Свет на закате" in script and "Обратите внимание" in script
            print("PASS - files and scripted repair:",sorted(files))
            if monitor:
                samples.append(snapshot())
                if not samples[0][0] or len(set(samples))!=1:
                    raise RuntimeError("Foreground or cursor changed during check")
                print("PASS - foreground and cursor stable at",len(samples),"checks")
            else:
                print("Windows focus and pointer check skipped")
        finally:
            await s.close(True)


if __name__=="__main__":
    asyncio.run(main())

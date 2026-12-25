"""Offline concurrency soak, no microphones, Office, live services or credentials."""
import asyncio,sys,time,json,gc,random
from freefall import flow64,studio62,atelier63,economy53
from freefall.audio.duplex65 import Onset
from PIL import Image,ImageDraw
from types import SimpleNamespace
import psutil
def check_picture(seed):
    im=Image.new("RGB",(96,72),"white")
    rng=random.Random(seed)
    target=Image.frombytes("RGB",im.size,bytes(rng.choice((0,127,255)) for _ in range(96*72*3)))
    pen=ImageDraw.Draw(im)
    for _,color,lines in atelier63.bands66(target,im):
        for line in lines:pen.line(line,fill=color)
    assert im.tobytes()==target.tobytes()
async def main(seconds):
    start=time.monotonic()
    proc=psutil.Process()
    jobs=[0]*8
    samples=[]
    async def worker(i):
        flow=flow64.Flow(SimpleNamespace(office=SimpleNamespace(active={}),notify=lambda *a,**k:None))
        gate=Onset()
        while time.monotonic()-start<seconds:
            assert flow.hear("Поток открой")
            assert flow.hear("отмена")
            assert not flow.pending and not flow.running
            group=flow64.requests("Запиши в Word текст Итог и заполни Excel строку Счёт столбец 32")
            assert len(group)==2 and group[1][1]["items"]==[["Счёт",32]]
            gate.feed(bytes(320))
            jobs[i]+=1
            if i==0 and jobs[i]%100==0:await asyncio.to_thread(check_picture,jobs[i])
            await asyncio.sleep(.018)
    tasks=[asyncio.create_task(worker(i)) for i in range(8)]
    while not all(t.done() for t in tasks):
        await asyncio.sleep(min(5,seconds))
        gc.collect()
        samples.append(proc.memory_info().rss)
        if len(samples)%6==0:print(round(time.monotonic()-start),sum(jobs),samples[-1],flush=True)
    await asyncio.gather(*tasks)
    print(json.dumps(dict(seconds=round(time.monotonic()-start),workers=len(jobs),cycles=sum(jobs),images=jobs[0]//100,first=samples[0],last=samples[-1],peak=max(samples))))
    assert min(jobs)>0 and samples[-1]-samples[0]<32*1024**2
if __name__=="__main__":asyncio.run(main(int(sys.argv[1]) if len(sys.argv)>1 else 7200))

import asyncio
from types import SimpleNamespace
import pytest
from PIL import Image,ImageDraw
from freefall import color59 as c,gemini59 as g,paint

def fixture():
    im=Image.new("RGB",(460,360),"white")
    d=ImageDraw.Draw(im)
    d.ellipse((70,50,390,310), fill="#ed1c24",outline="black",width=10)
    d.ellipse((160,120,300,240), fill="#00a2e8",outline="black",width=9)
    return im

def test_closed_holes():
    target,paths=c.vectorize(fixture(),(600,450))
    assert len(paths)==4
    assert all(path[0]==path[-1] for path in paths)
    preview=c.proof(target,paths,paint.COLORS)
    assert c.compare(target,preview)>.93
    assert preview.getpixel((300,225))==(0,162,232)
    assert preview.getpixel((0,0))==(255,255,255)

def test_never_fill_exterior():
    image=Image.new("RGB",(300,300),"white")
    d=ImageDraw.Draw(image)
    d.rectangle((15,15,250,250),outline="black")
    assert len(list(c.components(image)))==1
    d.point((15,90),fill="white")
    assert not list(c.components(image))

def test_empty():
    with pytest.raises(c.Clarify):
        c.vectorize(Image.new("RGB",(300,300),"white"),(300,300))

def test_mismatch():
    with pytest.raises(c.Clarify):
        c.compare(fixture(),Image.new("RGB",(460,360),"white"))

def test_refuse_without_draw():
    session=SimpleNamespace(provider_name="gemini:example",preview59=(float("inf"),"run","mspaint.exe",[1,2,3],[["find","button",""]]))
    with pytest.raises(g.Clarify):
        g.handle(session,"Рисуй цветом")

def test_actual_fill_algorithm(tmp_path):
    target,paths=c.vectorize(fixture(),(600,450))
    preview=c.proof(target,paths,paint.COLORS)
    current=c.render(target.size,paths)
    selected=[]
    def click(point):
        ImageDraw.floodfill(current,point,tuple(bytes.fromhex(selected[-1])))
    result=c.finish(target,preview,current.copy,SimpleNamespace(colors={k:k for k in paint.COLORS},fill="fill",pencil="pencil"),
                    selected.append,click,(0,0,*target.size),lambda *_:None,tmp_path/"output.png")
    assert "100%" in result and current.tobytes()==preview.tobytes()

def test_offline_fallback(monkeypatch):
    from freefall import quality
    from freefall.providers.base import ProviderError
    async def fail(*args):
        raise ProviderError("HTTP 429")
    async def compose(*args):
        return fixture()
    async def review(*args):
        return ""
    monkeypatch.setattr(c,"generate",fail)
    monkeypatch.setattr(c,"compose",compose)
    monkeypatch.setattr(quality,"review",review)
    assert asyncio.run(c.source("test",None,None,lambda *_:None)).size==(460,360)


def test_frame_removed_only_with_gutter():
    image=fixture()
    ImageDraw.Draw(image).rectangle((0,0,459,359),outline="black",width=4)
    t,paths,preview=c.plan(image,(600,450),paint.COLORS,lambda *_:None)
    assert len(paths)==4
    assert c.compare(t,preview)>.93


def test_replan(monkeypatch):
    orig=c.vectorize
    calls=[]
    def attempt(*args):
        calls.append(args[2:])
        if len(calls)==1:
            raise c.Clarify("no outline")
        return orig(*args)
    monkeypatch.setattr(c,"vectorize",attempt)
    c.plan(fixture(),(600,450),paint.COLORS,lambda *_:None)
    assert calls==[(112,False),(78,True),(78,True,True)]


def test_rocket_sample():
    from pathlib import Path
    with Image.open(Path(__file__).resolve().parents[1]/"examples"/"rocket5905.png") as source:
        target,paths,preview=c.plan(source,(1032,612),paint.COLORS,lambda *_:None)
    assert len(paths)>=10 and c.compare(target,preview)>.85
    assert len(preview.getcolors(256))>=6


def test_resume_strict_identity_and_no_duplicate(tmp_path):
    from freefall.paint_resume59 import Progress
    target,paths=c.vectorize(fixture(),(600,450))
    preview=c.proof(target,paths,paint.COLORS)
    canvas=c.render(target.size,paths)
    area=(0,0,*canvas.size)
    job="f"*32
    target.save(tmp_path/f"target-{job}.png")
    preview.save(tmp_path/f"ink-{job}.png")
    progress=Progress(tmp_path,[1,2,3],area)
    selected=[]
    clicks=[]
    tools=SimpleNamespace(colors={k:k for k in paint.COLORS},fill="fill",pencil="pencil")
    def click(p):
        assert p not in clicks
        clicks.append(p)
        ImageDraw.floodfill(canvas,p,tuple(bytes.fromhex(selected[-1])))
    def checkpoint(image,n):
        progress.record(job,target,preview,image,n)
        if n==2:
            raise InterruptedError
    with pytest.raises(InterruptedError):
        c.finish(target,preview,canvas.copy,tools,selected.append,click,area,lambda *_:None,tmp_path/"out.png",checkpoint)
    edited=canvas.copy()
    edited.putpixel((1,1),(255,0,0))
    with pytest.raises(c.Clarify): progress.restore(edited)
    with pytest.raises(c.Clarify): Progress(tmp_path,[1,2,4],area).restore(canvas)
    with pytest.raises(c.Clarify): Progress(tmp_path,[1,2,3],(0,0,601,450)).restore(canvas)
    saved,src,ref,count=progress.restore(canvas)
    assert count==2 and saved==job
    c.finish(src,ref,canvas.copy,tools,selected.append,click,area,lambda *_:None,tmp_path/"out.png",offset=count)
    assert canvas.tobytes()==preview.tobytes()
    progress.complete()
    assert not progress.file.exists()

def test_restore_outline_and_reject_changed_plan(tmp_path):
    from freefall.paint_resume59 import Progress,rebuild,plan_id
    job="a"*32
    source=fixture()
    report=lambda *_:None
    target,paths,preview=c.plan(source,(600,450),paint.COLORS,report)
    for name,image in (("target",target),("ink",preview),("source",source)):
        image.save(tmp_path/f"{name}-{job}.png")
    canvas=Image.new("RGB",target.size,"white")
    ImageDraw.Draw(canvas).line(paths[0],fill="black")
    point=Progress(tmp_path,[21,22,23],(0,0,*canvas.size))
    point.record(job,target,preview,canvas,1,plan_id(paths))
    with pytest.raises(c.Clarify): point.restore(canvas)
    saved=point.restore(canvas,allow_outline=True)
    _,restored=rebuild(tmp_path,saved,paint.COLORS,report)
    assert restored[saved[3]:]==paths[1:]
    for count,key in ((0,saved[4]),(len(paths)+1,saved[4]),(1,plan_id(paths[::-1]))):
        with pytest.raises(c.Clarify):
            rebuild(tmp_path,(*saved[:3],count,key),paint.COLORS,report)
    canvas.putpixel((10,20),(200,10,20))
    with pytest.raises(c.Clarify): point.restore(canvas,allow_outline=True)
    source.transpose(Image.Transpose.ROTATE_90).save(tmp_path/f"source-{job}.png")
    with pytest.raises(c.Clarify): rebuild(tmp_path,saved,paint.COLORS,report)


def test_detail_recovers_thin_marks_without_white_holes():
    image=Image.new("RGB",(544,394),"white")
    draw=ImageDraw.Draw(image)
    draw.rectangle((20,20,523,373),outline="black",width=7,fill="#ed1c24")
    xs=range(60,490,30)
    for x in xs:
        draw.line((x,100,x+13,100),fill="black")
    args=image,(560,410),paint.COLORS,lambda *_:None
    target,_,base=c.plan(*args,legacy=True)
    _,_,fine=c.plan(*args)
    assert all(fine.getpixel((x+12,108))==(0,0,0) for x in xs)
    assert c.detail_error(target,fine)<c.detail_error(target,base)
    assert c.compare(target,fine)>=c.compare(target,base)
    broken=fine.copy()
    ImageDraw.Draw(broken).rectangle((90,130,94,134),fill="white")
    assert c.new_holes(target,base,broken)


def robot():
    image=Image.new("RGB",(720,530),"white")
    d=ImageDraw.Draw(image)
    def box(x,y,w,h,r,color):
        d.rounded_rectangle((x,y,x+w,y+h),r,fill="#"+color,outline="black",width=7)
    box(350,48,20,78,6,"7f7f7f")
    box(335,12,50,50,25,"ed1c24")
    for x in (94,568):
        box(x,173,58,136,18,"ff7f27")
    box(140,106,440,280,64,"00a2e8")
    box(179,144,362,157,48,"3f48cc")
    for x in (226,404):
        box(x,170,90,100,44,"ffffff")
        box(x+30,192,42,55,20,"00a2e8")
    box(270,320,180,44,18,"ffffff")
    for x in range(298,435,21):
        d.line((x,327,x,357),fill="black",width=4)
    box(290,381,140,51,9,"7f7f7f")
    box(173,416,374,100,42,"ff7f27")
    for x,color in zip((269,337,405),("ed1c24","fff200","22b14c")):
        box(x,442,44,44,22,color)
    return image


def test_robot_detail():
    target,paths,proof=c.plan(robot(),(1032,612),paint.COLORS,lambda *_:None)
    assert len(paths)>25 and c.compare(target,proof)>.93


@pytest.mark.parametrize("event",["missing","partial","late","blocked","stop","never"])
def test_checked_stroke(event):
    from freefall.apps59 import checked_stroke
    base=Image.new("RGB",(10,10),"white")
    changed=base.copy()
    changed.putpixel((1,1),(255,0,0))
    calls=[]
    reads=[]
    def read():
        reads.append(1)
        if event=="partial" or (event=="late" and len(reads)==5):
            return changed
        return base
    def draw():
        calls.append(1)
        if event=="blocked":
            raise c.Clarify("blocked")
    def guard():
        if event=="stop":
            raise InterruptedError
    def run():
        checked_stroke(draw,read,lambda _:len(calls)==2 and event=="missing",
                       guard,lambda *_:None,lambda _:None,base)
    if event=="missing":
        run()
    else:
        with pytest.raises(InterruptedError if event=="stop" else c.Clarify):
            run()
    assert len(calls)==(2 if event in ("missing","never") else 1)


def test_detached_parts_before_review(monkeypatch):
    from freefall import quality
    broken=fixture()
    ImageDraw.Draw(broken).rectangle((5,5,45,45),fill="red")
    assert c.separated_parts(broken)==2
    async def generate(*args): return broken
    async def compose(*args): return fixture()
    async def review(*args): return ""
    monkeypatch.setattr(c,"generate",generate)
    monkeypatch.setattr(c,"compose",compose)
    monkeypatch.setattr(quality,"review",review)
    run=lambda desc: asyncio.run(c.source(desc,None,None,lambda *_:None))
    assert c.separated_parts(run("Единый силуэт"))==1
    assert c.separated_parts(run("Два предмета"))==2

"""Offline procedural scenery, layered horizontal vectors and guarded correction."""
import math,random,re
from PIL import Image,ImageOps,ImageChops,ImageDraw
from .voice_auto import Clarify
from .work54 import WHITE

def scene(subject,kind="paint"):
    night="ноч" in subject or "лун" in subject
    winter="зим" in subject or "снег" in subject
    sea="мор" in subject or "маяк" in subject
    rng=random.Random(63)
    layers=[]
    def add(t,c,*xy,**opts):
        layers.append(dict(type=t,fill="#"+c,xy=list(xy),**opts))
    add("gradient","11173F" if night else "527FBC",0,0,1919,1079,end="#807AC0" if night else "#FFE5A5")
    if night:
        for i in range(25):
            x,y=rng.randrange(30,1880),rng.randrange(20,360)
            add("ellipse","FFFCD9",x,y,x+4,y+4)
    for r in (202,170,139):
        add("ellipse","FFFADE" if night else "FFDD76",1390-r,340-r,1390+r,340+r,opacity=1 if r==139 else .19)
    for x,y,w in [(0,330,450),(420,150,540),(980,398,360),(1800,275,510)]:
        l=max(0,x-w);r=min(1919,x+w)
        add("polygon","5868A0",l,727,x,y,r,727)
        add("polygon","334179",x,y,r,727,(r+x)//2,727)
        if x>0:add("polygon","DAEAFE",x-91,y+110,x,y,min(r,x+78),y+138,x,y+78,x-34,y+112)
    add("gradient","364678" if night else "69B6D6",0,720,1919,1079,end="#152A4B")
    for i in range(22):
        x=1390+rng.randint(-130,130);y=736+15*i;w=rng.randint(35,162)
        add("line","F9DB97",x-w,y,x+w,y,width=6,opacity=.76-i*.024)
    add("polygon","192638",0,695,420,668,875,827,1020,942,0,1079)
    if sea:
        add("polygon","F4ECD9",315,733,366,296,482,296,545,733,shadow=True)
        add("polygon","9A7685",450,296,482,296,545,733,470,733)
        for y in (385,545):add("polygon","CA403C",400-y//9,y,441+y//7,y,452+y//7,y+76,390-y//9,y+76)
        add("rectangle","FFE389",357,211,488,294,stroke="#182846",width=14)
        add("polygon","AC3048",316,214,423,136,536,214)
        add("rectangle","1E2543",317,289,529,314)
    else:
        for x,y,h in [(74,849,380),(670,817,252),(795,857,197),(171,770,452)]:
            for i in range(3):
                w=46+i*31
                top=y-h+i*h//5
                add("polygon","C2DDEE" if winter else "103946",max(0,x-w),top+h//2,x,top,x+w,top+h//2)
        add("rectangle","995232",260,604,543,785,shadow=True)
        add("polygon","512F38",543,604,650,565,650,750,543,785)
        add("polygon","C54338",225,616,405,443,574,616)
        add("polygon","E7EEF5" if winter else "772C43",405,443,533,415,680,573,574,616)
        for x in (296,447):
            add("rectangle","FFCB56",x,646,x+59,720,stroke="#442333",width=8)
            add("line","633934",x+30,650,x+30,720,width=6)
    if "снегов" in subject:
        for y,r in [(845,133),(659,97),(519,72)]:
            add("ellipse","B7CEE0",860-r,y-r,860+r,y+r,shadow=True)
            add("ellipse","F6FCFF",860-r,y-r,860+r-21,y+r-17)
        for x in (823,871):add("ellipse","152638",x,484,x+15,501)
        add("polygon","FF7F27",837,513,849,532,762,538)
        add("rectangle","BC2945",767,568,942,604)
        add("line","212945",817,539,838,554,864,554,881,537,width=6)
    return dict(kind=kind,layers=layers,size=[1920,1080],paint_size=[320,180],atelier=True,delay=.08)

def available(nodes):
    from .paint import COLORS
    names=[n.name.strip().casefold().replace("ё","е") for n in nodes if n.enabled]
    colors={bytes.fromhex(k):v for k,v in COLORS.items() if sum(n in v for n in names)==1}
    out={tuple(c):v for c,v in colors.items()}
    for n in names:
        if re.fullmatch(r"#[a-f0-9]{6}",n) and names.count(n)==1:
            out.setdefault(tuple(bytes.fromhex(n[1:])),(n,))
    return out

def projection(im,size,colors):
    from .art62 import size_of
    size=size_of(size)
    if math.prod(size)>2073600:raise Clarify("Слишком большая проекция.")
    source=ImageOps.pad(im,size,Image.Resampling.LANCZOS,color=WHITE)
    unique=source.getcolors(256)
    if unique and all(c==WHITE or c in colors for _,c in unique):return source
    if len(colors)<6:raise Clarify("Недостаточно доступных образцов Paint. Оригинал сохранён.")
    palette=Image.new("P",(1,1))
    swatches=[WHITE]+[c for c in colors if c!=WHITE][:255]
    palette.putpalette(bytes(x for c in swatches for x in c))
    return source.quantize(palette=palette,dither=Image.Dither.FLOYDSTEINBERG).convert("RGB")

def vectors(goal,current):
    """Three non-overlapping passes, longest spans first within a colour."""
    groups={}
    pixels=goal.load()
    old=current.load()
    for y in range(goal.height):
        x=0
        while x<goal.width:
            c=pixels[x,y]
            start=x
            x+=1
            if c==old[start,y]:continue
            if old[start,y]!=WHITE:raise Clarify("Обнаружена чужая правка.")
            while x<goal.width and pixels[x,y]==c and old[x,y]==WHITE:x+=1
            length=x-start
            stage=0 if length>=12 else 1 if length>=3 else 2
            groups.setdefault((stage,c),[]).append((start,y,x-1,y))
    for (stage,c),lines in sorted(groups.items()):
        yield stage,c,lines

def transfer(goal,read,draw,check,report):
    blank=Image.new("RGB",goal.size,WHITE)
    if read().tobytes()!=blank.tobytes():raise Clarify("Нужен чистый холст.")
    if not ImageChops.difference(goal,blank).getbbox():raise Clarify("Пустая проекция.")
    expected=blank.copy()
    pen=ImageDraw.Draw(expected)
    for stage,c,lines in bands66(goal,blank):
        for i in range(0,len(lines),128):
            check()
            if read().tobytes()!=expected.tobytes():raise Clarify("Холст изменился.")
            batch=lines[i:i+128]
            for line in batch:pen.line(line,fill=c)
            for attempt in range(2):
                for line in batch:
                    check()
                    draw(c,line)
                check()
                actual=read()
                box=ImageChops.difference(actual,expected).getbbox()
                if not box:break
                if attempt:raise Clarify("Не удалось подтвердить участок.")
                x,y=box[:2]
                batch=[]
                for _,color,missing in vectors(expected.crop(box),actual.crop(box)):
                    if color!=c:raise Clarify("Посторонняя правка.")
                    batch.extend((a+x,b+y,d+x,b+y) for a,b,d,_ in missing)
                report("running",f"Локальная коррекция · {len(batch)}")
            report("running",f"Paint · проход {stage+1}/3 · {min(i+128,len(lines))}/{len(lines)} штрихов цвета")
    check()
    if read().tobytes()!=goal.tobytes():raise Clarify("Итог не подтверждён.")

def bands66(goal,current,rows=32):
    """Bound intermediate tuple allocation even for highly dithered canvases."""
    for stage in range(3):
        for y in range(0,goal.height,rows):
            area=(0,y,goal.width,min(y+rows,goal.height))
            for level,c,lines in vectors(goal.crop(area),current.crop(area)):
                if stage==level:
                    yield stage,c,[(x,b+y,r,d+y) for x,b,r,d in lines]

"""Editable independent vector objects. No desktop input or destructive raster erasure."""
import copy
import io
import math
import re
import zipfile
from xml.etree import ElementTree as ET

from PIL import Image,ImageDraw
from . import paint
from .desktop10 import SECRET
from .voice_auto import Clarify

FORMAT=paint.FORMAT.split("Return only the strokes")[0]+"""
Return ONLY JSON {"objects":[{"name":"дом","aliases":["домик"],"strokes":["rect #124466 100 200 300 500"]}]}.
Use natural short Russian names and grammatical aliases, including accusative. Group ALL
parts of each independently movable subject together, including occluded portions.
Position objects in one shared 960x720 scene, distant background first. Each object
has 1 to 25 strokes, 1 to 24 objects total. No executable content or explanations."""
COLORS={"красн":"d63f38","син":"2155ca","голуб":"44b7e5","жёлт":"f8bd20","зелён":"218a56",
        "оранжев":"f47824","бел":"ffffff","чёрн":"171820","сер":"838995","фиолетов":"713ab7",
        "розов":"ec6093","коричнев":"8f4e2a","бирюзов":"009d99"}
WORDS="ноль один два три четыре пять шесть семь восемь девять десять одиннадцать двенадцать тринадцать четырнадцать пятнадцать шестнадцать семнадцать восемнадцать девятнадцать двадцать".split()
WORDS.extend(["двадцать "+s for s in WORDS[1:10]])
for tens in "тридцать сорок пятьдесят шестьдесят семьдесят восемьдесят девяносто".split():
    WORDS.extend([tens]+[tens+" "+s for s in WORDS[1:10]])
WORDS.append("сто")
HELP="Нарисуй на живом холсте дом, дерево и солнце. Затем «Объекты холста», «Передвинь дерево вправо на 30», «Удали солнце», «Отмени правку»."


def norm(text):
    return " ".join(text.lower().replace("ё","е").split()).strip("«».,!? ")


def number(text):
    text=norm(text)
    if text in WORDS:
        return WORDS.index(text)
    if text.isdecimal() and len(text)<=6:
        return int(text)
    raise Clarify("Назовите номер цифрами.")


def title(name):
    if not isinstance(name,str) or not re.fullmatch(r"[\w -]{1,48}",name) or not norm(name) or SECRET.search(name):
        raise Clarify("Некорректное имя объекта.")
    return name.strip()


def validate(items):
    if not isinstance(items,list) or len(items)>32:
        raise Clarify("До 32 объектов на холсте.")
    used=set()
    count=0
    for o in items:
        if type(o["id"])!=int or o["id"]<=0 or o["id"] in used:
            raise Clarify("Повтор номера объекта.")
        used.add(o["id"])
        title(o["name"])
        if not isinstance(o["aliases"],list) or len(o["aliases"])>8:
            raise Clarify("Слишком много имён.")
        for alias in o["aliases"]:
            title(alias)
        if not o["lines"]:
            raise Clarify("Пустой объект.")
        for color,points in o["lines"]:
            count+=len(points)
            if not re.fullmatch("[0-9a-fA-F]{6}",color) or len(points)<2 or count>35000:
                raise Clarify("Слишком сложный рисунок.")
            for x,y in points:
                if type(x)!=int or type(y)!=int or not (0<=x<=960 and 0<=y<=720):
                    raise Clarify("Объект выходит за холст. Уменьшите смещение.")
    return items


def decode(obj,first=1):
    rows=obj.get("objects") if isinstance(obj,dict) else None
    if not isinstance(rows,list) or not 1<=len(rows)<=24:
        raise Clarify("Не получен список объектов.")
    items=[]
    for i,r in enumerate(rows,first):
        if not isinstance(r,dict):
            raise Clarify("Нет описания объекта.")
        lines=paint.paths(r["strokes"])
        items.append(dict(id=i,name=title(r.get("name")),aliases=r.get("aliases",[]),
                          lines=[[color,[list(map(round,p)) for p in points]] for color,points in lines]))
    return validate(items)


def imported(path):
    if path.stat().st_size>1800000 or path.is_symlink():
        raise Clarify("Недопустимый размер или ссылка SVG.")
    doc=ET.fromstring(path.read_bytes())
    if doc.get("viewBox")!="0 0 961 721":
        raise Clarify("Нужен drawing.svg из проекта Freefall.")
    objs=[]
    for n,node in enumerate(doc,1):
        if node.tag!="{http://www.w3.org/2000/svg}polyline":
            raise Clarify("Поддерживаются только линии SVG Freefall.")
        coords=[[round(float(v)) for v in p.split(",")] for p in node.get("points","").split()]
        objs.append(dict(id=n,name=f"Линия {n}",aliases=[],lines=[[node.get("stroke","").removeprefix("#"),coords]]))
    if not objs or len(objs)>80:
        raise Clarify("Нужны линии рисунка Freefall.")
    validate([dict(objs[0],lines=[o["lines"][0] for o in objs])])
    return objs


def traces(saved):
    l,t,r,b=saved["area"]
    scale=min(960/(r-l),720/(b-t))
    paths=saved["paths"][:saved["index"]]
    if not 1<=len(paths)<=80:
        raise Clarify("Нужно от 1 до 80 подтверждённых штрихов.")
    out=[]
    for i,pts in enumerate(paths,1):
        points=[[round(480+(x-(l+r)/2)*scale),round(360+(y-(t+b)/2)*scale)] for x,y in pts]
        out.append(dict(id=i,name=f"Линия {i}",aliases=[],lines=[["171820",points]]))
    validate([dict(out[0],lines=[o["lines"][0] for o in out])])
    return out


def regroup(original,groups):
    seen=set()
    out=[]
    for i,g in enumerate(groups,1):
        lines=[]
        for n in g["ids"]:
            if type(n)!=int or n in seen or not 1<=n<=len(original):
                raise Clarify("Неоднозначное разделение линий.")
            seen.add(n)
            lines.extend(original[n-1]["lines"])
        out.append(dict(id=i,name=title(g["name"]),aliases=g.get("aliases",[]),lines=lines))
    if len(seen)!=len(original):
        raise Clarify("Не все линии распознаны.")
    return validate(out)


def lookup(items,name):
    name=norm(name)
    if re.fullmatch(r"(?:объект|слой)(?: номер)? .+",name):
        n=number(re.sub(r"^(объект|слой)( номер)? ","",name))
        matches=[o for o in items if o["id"]==n]
    else:
        matches=[o for o in items if name in [norm(x) for x in [o["name"],*o["aliases"]]]]
    if len(matches)!=1:
        raise Clarify("Уточните объект по номеру. "+listing(items))
    return matches[0]


def listing(items):
    return " · ".join(f"{o['id']} — {o['name']}" for o in items) or "Холст пуст."


def bounds(o):
    x,y=zip(*(p for _,pts in o["lines"] for p in pts))
    return min(x),min(y),max(x),max(y)


def transform(o,fn):
    for line in o["lines"]:
        line[1]=[[round(a),round(b)] for a,b in (fn(x,y) for x,y in line[1])]
        if len(set(map(tuple,line[1])))<2:
            raise Clarify("Деталь станет слишком маленькой.")


def replace(old,new):
    a,b,c,d=bounds(old)
    l,t,r,h=bounds(new)
    scale=min(max(12,c-a)/max(1,r-l),max(12,d-b)/max(1,h-t))
    transform(new,lambda x,y:((x-(r+l)/2)*scale+(a+c)/2,(y-(h+t)/2)*scale+(b+d)/2))
    new["id"]=old["id"]
    return new


def edit(original,text):
    items=copy.deepcopy(original)
    def get(label):
        return lookup(items,label)
    low=norm(text)
    for n,word in reversed(list(enumerate(WORDS))):
        low=re.sub(r" на "+word+r"(?=$| пиксел| градус| процент)",f" на {n}",low)
    if resize:=re.fullmatch(r"сделай (.+?) (больше|меньше)(.*)",low):
        low=("увеличь " if resize[2]=="больше" else "уменьши ")+resize[1]+resize[3]
    if m:=re.fullmatch(r"поверни (.+?) на (\d{1,3})(?: градус\w*)?( против часовой стрелки| по часовой стрелке)?",low):
        o=get(m[1])
        l,t,r,b=bounds(o)
        cx,cy=(l+r)/2,(t+b)/2
        angle=math.radians(int(m[2])*(-1 if (m[3] or "").startswith(" против") else 1))
        co,si=math.cos(angle),math.sin(angle)
        transform(o,lambda x,y:(cx+co*(x-cx)-si*(y-cy),cy+si*(x-cx)+co*(y-cy)))
    elif m:=re.fullmatch(r"(?:удали|убери|сотри) (.+)",low):
        items.remove(get(m[1]))
    elif m:=re.fullmatch(r"(?:перемести|сдвинь|передвинь|подвинь) (.+?) (влево|вправо|вверх|вниз)(?: (?:на )?(\d{1,3})(?: пиксел[яей]*)?)?",low):
        o=get(m[1])
        dx,dy={"влево":(-1,0),"вправо":(1,0),"вверх":(0,-1),"вниз":(0,1)}[m[2]]
        dist=int(m[3] or 40)
        transform(o,lambda x,y:(x+dist*dx,y+dist*dy))
    elif m:=re.fullmatch(r"(?:перемести|передвинь) (.+?) (?:в центр|в точку (\d{1,3})[ ,]+(\d{1,3}))",low):
        o=get(m[1])
        l,t,r,b=bounds(o)
        transform(o,lambda x,y:(x+int(m[2] or 480)-(l+r)/2,y+int(m[3] or 360)-(t+b)/2))
    elif m:=re.fullmatch(r"(увеличь|уменьши) (.+?)(?: на (\d{1,3})(?: ?%| процент\w*)?)?",low):
        o=get(m[2])
        l,t,r,b=bounds(o)
        cx,cy=(l+r)/2,(t+b)/2
        scale=1+(1 if m[1]=="увеличь" else -1)*int(m[3] or 20)/100
        if not .1<=scale<=4:
            raise Clarify("Недопустимый размер.")
        transform(o,lambda x,y:(cx+(x-cx)*scale,cy+(y-cy)*scale))
    elif m:=re.fullmatch(r"(?:перекрась|покрась|сделай) (.+?) (?:в )?([а-я]+|#[a-f0-9]{6})(?: цвет)?",low):
        color=m[2][1:] if m[2].startswith("#") else next((v for k,v in COLORS.items()
                if re.fullmatch(norm(k)+r"(ый|ий|им|ым|юю|ую|ое|ее|ая|яя)",m[2])),None)
        if not color:
            raise Clarify("Уточните цвет.")
        for line in get(m[1])["lines"]:
            line[0]=color
    elif m:=re.fullmatch(r"(?:помести|перенеси) (.+?) на (передний|задний) план",low):
        o=get(m[1])
        items.remove(o)
        items.insert(0 if m[2]=="задний" else len(items),o)
    else:
        raise Clarify(HELP)
    return validate(items)


def render(items,transparent=False):
    image=Image.new("RGBA",(961,721),(0,0,0,0) if transparent else "white")
    return draw_lines(image,items)


def next_frame(image,delta):
    image=render(delta) if image is None else draw_lines(image,delta)
    return image,png(image)


def draw_lines(image,items):
    pen=ImageDraw.Draw(image)
    for o in items:
        for color,pts in o["lines"]:
            pen.line(list(map(tuple,pts)),fill="#"+color,width=3,joint="curve")
    return image


def png(image):
    buf=io.BytesIO()
    image.save(buf,"PNG",compress_level=2)
    return buf.getvalue()


def export(items,folder):
    svg=ET.Element("svg",xmlns="http://www.w3.org/2000/svg",viewBox="0 0 961 721")
    doc=ET.Element("image",w="961",h="721",version="0.0.3")
    stack=ET.SubElement(doc,"stack")
    merged=render(items)
    with zipfile.ZipFile(folder/"layers.ora","x",zipfile.ZIP_DEFLATED) as z:
        z.writestr("mimetype","image/openraster",compress_type=zipfile.ZIP_STORED)
        for o in items:
            group=ET.SubElement(svg,"g",id="id"+str(o["id"]))
            ET.SubElement(group,"title").text=o["name"]
            for color,pts in o["lines"]:
                ET.SubElement(group,"polyline",points=" ".join(f"{x},{y}" for x,y in pts),
                              stroke="#"+color,fill="none",**{"stroke-width":"3","stroke-linejoin":"round"})
            path=f"data/object{o['id']}.png"
            z.writestr(path,png(render([o],True)))
            stack.insert(0,ET.Element("layer",name=o["name"],src=path,x="0",y="0"))
        z.writestr("data/background.png",png(render([])))
        ET.SubElement(stack,"layer",name="Фон",src="data/background.png",x="0",y="0")
        z.writestr("stack.xml",ET.tostring(doc,encoding="utf-8"))
        z.writestr("mergedimage.png",png(merged))
        merged.thumbnail((256,256))
        z.writestr("Thumbnails/thumbnail.png",png(merged))
    ET.ElementTree(svg).write(folder/"layers.svg",encoding="utf-8",xml_declaration=True)
    with zipfile.ZipFile(folder/"layers.ora") as z:
        if z.testzip() or len(ET.fromstring(z.read("stack.xml"))[0])!=len(items)+1:
            raise Clarify("Ошибка проверки ORA.")

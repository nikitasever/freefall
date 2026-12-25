"""Small bounded vector language. No external files, XML or executable expressions."""
import math
import re
from PIL import Image,ImageDraw
from .voice_auto import Clarify

INSTRUCTIONS="""Make ONE professional flat-color vector illustration as drawing instructions.
Canvas is 960 by 720, (0,0) top left. Use 16 to 32 lines, one primitive per line,
ordered from farthest to nearest. No markdown, background, badge or surrounding shape.
All shapes are filled with automatic ink edges, no strokes needed. Only these commands:
path #RRGGBB M x y C x1 y1 x2 y2 x y Q x1 y1 x y L x y Z
  (absolute coordinates, start with M, any sequence of C cubic, Q quadratic, L lines,
  always close with Z. Use generous flowing curves for silhouettes, wings, tails and folds.)
oval #RRGGBB cx cy rx ry angleDegrees
  (center, two radii, clockwise rotation. NOT bounding box.)
box #RRGGBB left top right bottom cornerRadius
eye cx cy radius (radius 14 to 28, draws one bright black eye with a white reflected glint)
mirror (on separate line, repeat previous shape reflected across vertical axis x=480).
Use solid palette #000000 #ffffff #ed1c24 #ff7f27 #fff200 #00a2e8 #99d9ea #3f48cc #22b14c #c3c3c3.
Use large shapes with intentional overlap. Place clothing and accessories AFTER the head and body
so that these are not hidden by later layers. Preserve at least 60% of each accessory.
Keep clothing below the chin. Never place random spots on a face. Do not draw a floor shadow.
Use the named colors on large visible areas.
Avoid random decoration. For living subjects: show all important anatomy, use distinct white
or light colored face area, keep at least 30 px clearance around eyes and between adjacent details.
Face features must be on TOP, accessories below face. Poses should feel lively. Clear negative space.
Keep everything within x=40..920 y=35..685. Do not copy the command examples as shapes."""


def numbers(tokens,n):
    if len(tokens)!=n or any(not re.fullmatch(r"-?\d{1,4}(?:\.\d{1,3})?",x) for x in tokens):
        raise Clarify("Некорректные координаты кривой.")
    return [float(x) for x in tokens]


def curve(data):
    tokens=re.findall(r"[A-Za-z]|-?\d+(?:\.\d+)?",data)
    if ("".join(tokens)!=re.sub(r"[\s,]","",data) or tokens[:1]!=["M"] or
            tokens[-1:]!=["Z"] or len(tokens)>260):
        raise Clarify("Ожидается замкнутая кривая.")
    out=[tuple(numbers(tokens[1:3],2))]
    i=3
    while i<len(tokens)-1:
        n={"L":2,"C":6,"Q":4}.get(tokens[i])
        if n is None:
            raise Clarify("Неизвестный сегмент контура.")
        values=numbers(tokens[i+1:i+1+n],n)
        i+=n+1
        pts=[out[-1],*zip(values[::2],values[1::2])]
        steps=1 if n==2 else min(96,max(8,math.ceil(sum(math.dist(a,b) for a,b in zip(pts,pts[1:]))/5)))
        for j in range(1,steps+1):
            t=j/steps
            row=pts
            while len(row)>1:
                row=[(x+(u-x)*t,y+(v-y)*t) for (x,y),(u,v) in zip(row,row[1:])]
            out.append(row[0])
    if len(out)<3:
        raise Clarify("Неполный контур.")
    return out


def render(raw):
    lines=[x.strip() for x in raw.splitlines() if x.strip() and not x.strip().startswith(chr(96)*3)]
    if not 3<=len(lines)<=50 or len(raw)>18000:
        raise Clarify("Слишком мало или слишком много слоёв.")
    canvas=Image.new("RGB",(960,720),"white")
    pen=ImageDraw.Draw(canvas)
    previous=None
    glints=[]
    for line in lines:
        if line=="mirror":
            if previous is None:
                raise Clarify("Нет фигуры для отражения.")
            layers=[(color,[(960-x,y) for x,y in pts],width) for color,pts,width in previous]
            previous=None
        else:
            kind,*args=line.split()
            layers=[]
            if kind=="eye":
                x,y,r=numbers(args,3)
                if not 4<=r<=90:
                    raise Clarify("Размер глаза вне диапазона.")
                r=max(12,r)
                layers=[("#000000",ellipse(x,y,r,r,0),0),("#ffffff",ellipse(x-r*.28,y-r*.33,r*.32,r*.32,0),0)]
            else:
                if not args or not re.fullmatch("#[0-9a-fA-F]{6}",args[0]):
                    raise Clarify("Неизвестный цвет.")
                color=args.pop(0)
                if kind=="path":
                    pts=curve(" ".join(args))
                elif kind=="oval":
                    pts=ellipse(*numbers(args,5))
                elif kind=="box":
                    a,b,c,d,r=numbers(args,5)
                    if c<=a or d<=b or r<0:
                        raise Clarify("Размер прямоугольника вне диапазона.")
                    r=min(r,(c-a)/2,(d-b)/2)
                    pts=[]
                    for x,y,angle in [(c-r,b+r,-90),(c-r,d-r,0),(a+r,d-r,90),(a+r,b+r,180)]:
                        pts.extend((x+r*math.cos(math.radians(j)),y+r*math.sin(math.radians(j))) for j in range(angle,angle+91,10))
                else:
                    raise Clarify("Неизвестная фигура.")
                layers=[(color,pts,7)]
            previous=layers
        for color,points,width in layers:
            if not all(5<=x<=955 and 5<=y<=715 for x,y in points):
                raise Clarify("Контур обрезан границей рисунка.")
            points=[(round(x),round(y)) for x,y in points]
            if width==0 and color=="#ffffff":
                glints.append((round(sum(x for x,y in points)/len(points)),round(sum(y for x,y in points)/len(points))))
            pen.polygon(points,fill=color)
            if width:
                pen.line(points+[points[0]],fill="black",width=width,joint="curve")
    if any(canvas.getpixel(pos)!=(255,255,255) for pos in glints):
        raise Clarify('Глаза перекрыты последующими слоями. Нарисуй глаза в конце.')
    return canvas


def ellipse(x,y,a,b,angle):
    if min(a,b)<2:
        raise Clarify("Слишком малая деталь.")
    u,v=math.cos(math.radians(angle)),math.sin(math.radians(angle))
    return [(x+u*a*math.cos(t)-v*b*math.sin(t),y+v*a*math.cos(t)+u*b*math.sin(t))
            for t in (math.tau*i/128 for i in range(128))]


async def compose(description,provider):
    from .providers.base import Message
    from copy import copy
    if getattr(provider,"model","").startswith("gemini-3"):
        provider=copy(provider)
        provider.thinking={"thinkingLevel":"medium"}
    raw="".join([s async for s in provider.stream([Message("system",INSTRUCTIONS),
        Message("user",description)],max_tokens=8000)])
    return render(raw)

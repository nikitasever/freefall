"""Small connected glyph classifier. Match both polarities without model weights."""
from PIL import Image,ImageChops,ImageDraw,ImageFilter
from .voice_auto import Clarify

def template(kind):
    im=Image.new("L",(32,32))
    d=ImageDraw.Draw(im)
    if kind=="плюс":
        d.rectangle((0,13,31,18),255)
        d.rectangle((13,0,18,31),255)
    elif kind=="воспроизведение":d.polygon([(0,0),(31,15),(0,31)],255)
    elif kind=="стоп":d.rectangle((0,0,31,31),255)
    else:
        d.line((0,0,31,31),255,5)
        d.line((0,31,31,0),255,5)
    return im

KINDS=("плюс","воспроизведение","крестик")
def find(frame,kind):
    if kind not in KINDS:raise Clarify("Неизвестная пиктограмма.")
    ref=template(kind)
    gray=frame.convert("L")
    w,h=gray.size
    hits=[]
    # Only inspect high contrast foreground against the local background.
    bg=gray.filter(ImageFilter.BoxBlur(5))
    for delta in (ImageChops.subtract(bg,gray),ImageChops.subtract(gray,bg)):
        mask=bytearray(delta.point([0 if x<45 else 255 for x in range(256)]).tobytes())
        i=mask.find(255)
        while i>=0:
            q=[i]
            mask[i]=0
            x0=x1=i%w
            y0=y1=i//w
            for p in q:
                y,x=divmod(p,w)
                x0=min(x0,x);x1=max(x1,x)
                y0=min(y0,y);y1=max(y1,y)
                if len(q)>80000:raise Clarify("Слишком сложный фон для поиска символа.")
                for j in (p-1,p+1,p-w,p+w,p-w-1,p-w+1,p+w-1,p+w+1):
                    if 0<=j<len(mask) and mask[j] and abs(j%w-x)<=1:
                        mask[j]=0
                        q.append(j)
            i=mask.find(255,i+1)
            dx,dy=x1-x0+1,y1-y0+1
            if not (10<=dx<=80 and 10<=dy<=80 and .7<=dx/dy<=1.3 and x0 and y0 and x1<w-1 and y1<h-1):continue
            tile=gray.crop((x0-1,y0-1,x1+2,y1+2))
            corners=sorted(tile.getpixel((x,y)) for x in (0,dx+1) for y in (0,dy+1))
            if corners[-1]-corners[0]>35:continue
            base=corners[2]
            shape=tile.crop((1,1,dx+1,dy+1)).point([255 if abs(v-base)>70 else 0 for v in range(256)])
            shape=shape.resize(ref.size,Image.Resampling.NEAREST)
            diff=ImageChops.difference(shape,ref).histogram()[255]
            if diff>115:continue
            point=((x0+x1)//2,(y0+y1)//2)
            if hits and max(abs(a-b) for a,b in zip(point,hits[0]))>2:
                raise Clarify("Одинаковые значки. Уточните цель с помощью PNG.")
            hits.append(point)
    return hits[0] if hits else None

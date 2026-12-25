"""Offline, layered RGB rendering and a separately verified Paint projection."""
import math,re,uuid,time
from pathlib import Path
from PIL import Image,ImageChops,ImageDraw,ImageFilter,ImageOps,ImageEnhance,ImageColor
from .voice_auto import Clarify
from . import work54 as legacy

def size_of(size):
    if not isinstance(size,(tuple,list)) or len(size)!=2 or not all(type(n)==int and 16<=n<=8192 for n in size) or math.prod(size)>16777216:
        raise Clarify("Размер до 8192 по стороне и до 16 мегапикселей.")
    return tuple(size)

def color(s):
    if not isinstance(s,str) or not re.fullmatch("#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?",s):raise Clarify("Ожидается #RRGGBB или #RRGGBBAA.")
    return ImageColor.getcolor(s,"RGBA")

def photo(path,size,style="photo",correct=True,fit="contain"):
    with Image.open(path,formats=["PNG","JPEG","WEBP","BMP"]) as im:
        if im.width*im.height>40000000:raise Clarify("Слишком большой источник.")
        im=ImageOps.exif_transpose(im).convert("RGBA")
        im=(ImageOps.fit if fit=="cover" else ImageOps.contain)(im,size,Image.Resampling.LANCZOS)
    alpha=im.getchannel("A")
    rgb=im.convert("RGB")
    if correct:
        l=rgb.convert("L")
        if l.getextrema()[1]-l.getextrema()[0]>30:
            enhanced=ImageOps.autocontrast(rgb,cutoff=.4,preserve_tone=True)
            rgb=Image.blend(rgb,enhanced,.38).filter(ImageFilter.UnsharpMask(1.2,70,4))
    if style=="ink":
        gray=ImageOps.grayscale(rgb)
        blur=gray.filter(ImageFilter.GaussianBlur(max(2,min(size)/160)))
        from PIL import ImageMath
        ink=ImageMath.lambda_eval(lambda x:(x["a"]*255)/(x["b"]+1),a=gray,b=blur).convert("L")
        rgb=ImageOps.colorize(ink,"#101426","#fffefa")
    elif style=="paint":
        base=rgb.filter(ImageFilter.SMOOTH_MORE)
        edges=ImageOps.invert(base.convert("L").filter(ImageFilter.FIND_EDGES)).point(lambda n:120+n*.53)
        rgb=ImageChops.multiply(ImageOps.posterize(base,5),edges.convert("RGB"))
    elif style!="photo":raise Clarify("Стиль photo, ink или paint.")
    rgb.putalpha(alpha)
    return rgb

def compose(scene,source,tick):
    size=size_of(scene.get("size",[1920,1080]))
    layers=scene["layers"]
    if not isinstance(layers,list) or not 1<=len(layers)<=128:raise Clarify("Нужно от 1 до 128 слоёв.")
    canvas=Image.new("RGBA",size,color(scene.get("background","#FFFFFF")))
    for index,item in enumerate(layers):
        tick(index,len(layers))
        kind=item["type"]
        xy=item["xy"]
        if not isinstance(xy,list) or len(xy)%2 or not 4<=len(xy)<=4096 or any(type(n)!=int or not 0<=n<size[i%2] for i,n in enumerate(xy)):
            raise Clarify("Проверьте координаты слоя.")
        if kind not in ("line","polygon") and (len(xy)!=4 or xy[0]>=xy[2] or xy[1]>=xy[3]):raise Clarify("Нужны границы слоя.")
        l,t,r,b=min(xy[::2]),min(xy[1::2]),max(xy[::2]),max(xy[1::2])
        extent=(r-l+1,b-t+1)
        if kind=="photo":
            tile=photo(source(item["file"]),extent,item.get("style","photo"),item.get("correct",True),item.get("fit","contain"))
            l+=(extent[0]-tile.width)//2
            t+=(extent[1]-tile.height)//2
        elif kind=="gradient":
            tile=ImageOps.colorize(Image.linear_gradient("L"),color(item["fill"])[:3],color(item["end"])[:3]).resize(extent).convert("RGBA")
        else:
            width=item.get("width",1)
            if type(width)!=int or not 1<=width<=128:raise Clarify("Толщина линии от 1 до 128.")
            if kind=="line":
                l=max(0,l-width);t=max(0,t-width)
                extent=(min(size[0],r+width+1)-l,min(size[1],b+width+1)-t)
            scale=2 if math.prod(extent)<=4000000 else 1
            tile=Image.new("RGBA",tuple(n*scale for n in extent))
            d=ImageDraw.Draw(tile)
            pts=[(x-(l,t)[i%2])*scale for i,x in enumerate(xy)]
            fill=color(item["fill"])
            if kind=="line":d.line(pts,fill,width*scale,joint="curve")
            elif kind in ("polygon","ellipse","rectangle"):
                getattr(d,kind)(pts,fill=fill,outline=color(item["stroke"]) if "stroke" in item else None,width=width*scale)
            else:raise Clarify("Неизвестный тип слоя.")
            if scale>1:tile=tile.resize(extent,Image.Resampling.LANCZOS)
        opacity=item.get("opacity",1)
        if not 0<=opacity<=1:raise Clarify("Прозрачность от 0 до 1.")
        if opacity!=1:tile.putalpha(tile.getchannel("A").point(lambda x:x*opacity))
        if item.get("shadow"):
            shadow=Image.new("RGBA",tile.size,(0,0,0,0))
            shadow.putalpha(tile.getchannel("A").point(lambda x:x*.23))
            canvas.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(6)),(l+5,t+7))
        canvas.alpha_composite(tile,(l,t))
    tick(len(layers),len(layers))
    return canvas.convert("RGB")

def publish(image,root):
    root.mkdir(exist_ok=True,parents=True)
    file=root/("Studio-"+uuid.uuid4().hex[:12]+".png")
    tmp=file.with_suffix(".part")
    try:
        for _ in range(2):
            image.save(tmp,"PNG")
            try:
                with Image.open(tmp) as check:
                    if check.size==image.size and not ImageChops.difference(check.convert("RGB"),image).getbbox():
                        tmp.replace(file)
                        return file
            except OSError:pass
        raise Clarify("Ошибка проверки сохранённого изображения.")
    finally:tmp.unlink(missing_ok=True)

def project(image,size):
    size=size_of(size)
    if math.prod(size)>2073600:raise Clarify("Для Paint допустимо до 1920 × 1080 пикселей площади.")
    canvas=Image.new("RGB",size,legacy.WHITE)
    thumb=ImageOps.contain(image,size,Image.Resampling.LANCZOS)
    canvas.paste(thumb,((size[0]-thumb.width)//2,(size[1]-thumb.height)//2))
    palette=Image.new("P",(1,1))
    palette.putpalette([x for c in [*legacy.PALETTE,legacy.WHITE] for x in c])
    out=canvas.quantize(palette=palette,dither=Image.Dither.NONE).convert("RGB")
    if out.getextrema()==((255,255),)*3:raise Clarify("Проекция пуста.")
    return out

def transfer(goal,read,draw,checkpoint,report):
    blank=Image.new("RGB",goal.size,legacy.WHITE)
    confirmed=blank.copy()
    if read().tobytes()!=blank.tobytes():raise Clarify("Нужен чистый холст.")
    for top in range(0,goal.height,16):
        checkpoint()
        box=(0,top,goal.width,min(goal.height,top+16))
        want=goal.crop(box)
        for retry in range(2):
            current=read()
            if current.tobytes()!=confirmed.tobytes():raise Clarify("Постороннее изменение холста.")
            for c,line in legacy.spans(current.crop(box),want):
                checkpoint()
                x,y,r,_=line
                draw(c,(x,y+top,r,y+top))
            expected=confirmed.copy()
            expected.paste(want,box)
            result=read()
            if result.tobytes()==expected.tobytes():
                confirmed=result
                break
            outside=result.copy()
            outside.paste(confirmed.crop(box),box)
            if outside.tobytes()!=confirmed.tobytes():raise Clarify("Изменения вне текущей полосы.")
            actual=result.crop(box)
            def values(img):return img.get_flattened_data() if hasattr(img,"get_flattened_data") else img.getdata()
            if any(a!=b and a!=legacy.WHITE for a,b in zip(values(actual),values(want))):raise Clarify("Неожиданный цвет.")
            confirmed=result
            report("running","Исправляю пропуски без перерисовки холста")
        else:raise Clarify("Полоса не подтверждена.")
        report("running",f"Paint · {box[3]}/{goal.height}")
    checkpoint()
    if read().tobytes()!=goal.tobytes():raise Clarify("Итог Paint не подтверждён.")

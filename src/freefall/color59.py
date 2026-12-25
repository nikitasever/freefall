"""Flat-color raster to closed vector outlines and verified Paint fills."""
import base64
import io
import math
from PIL import Image,ImageDraw,ImageFilter,ImageChops
from .voice_auto import Clarify

MODEL="gemini-3.1-flash-image"
STYLE="""Draw one polished, charming vector enamel pin illustration of the following subject.
Use expressive dynamic silhouettes, balanced proportions, iconic distinctive details.
Pure white background, centered with margin. Strict flat solid color areas, clean smooth
BLACK continuous closed outlines around every part, 4-6 colors from red, orange, gold,
turquoise, blue, green, white. No shading, gradients, highlights, textures, speckles,
tiny decoration, text, frame or drop shadow. Prefer 10 to 20 large closed regions.
The result will be traced by a mouse on a small canvas. Subject: """


async def generate(description,config):
    from .providers._http import client
    from .providers.base import ProviderError
    base=config.base_url("gemini")
    key=config.api_key("gemini")
    if not key:
        raise Clarify("Нет ключа Gemini для рисования.")
    response=await client(base).post(f"{base}/models/{MODEL}:generateContent",
        headers={"x-goog-api-key":key},timeout=100,
        json={"contents":[{"role":"user","parts":[{"text":STYLE+description}]}],
              "generationConfig":{"responseModalities":["IMAGE"]}})
    if response.status_code!=200:
        raise ProviderError(f"HTTP {response.status_code}")
    for candidate in response.json().get("candidates",[]):
        for part in candidate.get("content",{}).get("parts",[]):
            data=part.get("inlineData") or part.get("inline_data") or {}
            if data.get("data") and len(data["data"])<=24000000:
                image=Image.open(io.BytesIO(base64.b64decode(data["data"],validate=True)))
                if image.width*image.height>16000000:
                    raise Clarify("Слишком большое изображение.")
                return image.convert("RGB")
    raise Clarify("Gemini не вернул изображение.")


async def art_direction(description,provider):
    from .providers.base import Message
    prompt="""Plan a readable flat vector illustration, not a badge. Describe the composition
    in at most 15 compact lines in English. Use a white canvas 960x720, x right y down.
    State the subject and orientation. For each main part list natural color and absolute
    bounding box [left top right bottom] in back-to-front order. Use full canvas height
    with 45 px margins. Give the subject realistic relative proportions, distinct silhouette
    and expressive details. Include every requested object. Avoid unnecessary props, decorative
    background, frames, halos, text or logos. For creatures reserve the upper third for
    the face with two separated eyes, centered nose or beak BELOW them. Eye centers must be at least three eye diameters apart. Clothing must
    lie below the chin and never cover facial features. Specify clear overlap and attachment.
    Output only the brief. No commands or code."""
    brief="".join([s async for s in provider.stream([Message("system",prompt),
                    Message("user",description)],max_tokens=750)])
    return brief.strip()[:2400]


async def compose(description,provider):
    from .providers.base import Message
    from .paint import paths,InstantError
    prompt="""You design polished detailed vector illustrations in layers on a white 960 x 720 canvas.
Return 10-35 plain text lines only, back to front. Each line is a FILLED shape with an automatic black outline.
All coordinates are positive integers. Available shapes:
polygon #RRGGBB x y x y x y ... (closed), rect #RRGGBB left top right bottom,
oval #RRGGBB left top right bottom, loop #RRGGBB x y x y x y ... (smooth closed spline through landmarks),
line #RRGGBB x y x y ... (open line, no outline).
Each new shape covers earlier ones. Use this for inset panels, curved highlights, details.
Palette #000000 #ffffff #ed1c24 #ff7f27 #fff200 #00a2e8 #99d9ea #3f48cc #22b14c #c3c3c3.
Center an expressive iconic silhouette. 40 px margin, no background, no text or border.
Use screen coordinates, y grows DOWN. First establish full silhouette and proportions.
For a single object overlap attached parts by at least 18 px. Never leave floating pieces.
Place wide lateral parts behind narrow central body, then details on top. For symmetric
objects reflect left coordinates exactly around x=480. Preserve characteristic negative space.
Use 3 visual layers: back silhouette, large structural parts, then distinctive foreground details.
Use loop for organic curves with 6-14 ordered landmarks. Use ovals for round parts.
Use mirror 480 on its own line after a shape to draw its exact opposite across x=480.
For each explicitly requested detail reserve at least 50x50 pixels and place it LAST.
Design the body to occupy 70% of the drawing. Include contrasting inset panels or bands.
Avoid repeated concentric outlines. Keep at least 22 px clear gap between small details.
Never add unrequested clothing, background discs, abstract marks or framing. Keep natural colors.
Keep appendages distinct and slender. No markdown."""
    raw="".join([s async for s in provider.stream([Message("system",prompt),
        Message("user",description)],max_tokens=2600)])
    lines=[x.strip() for x in raw.splitlines() if x.strip() and not x.startswith(chr(96)*3)]
    if not 2<=len(lines)<=60:
        raise Clarify("Не удалось построить цветные слои.")
    image=Image.new("RGB",(960,720),"white")
    pen=ImageDraw.Draw(image)
    previous=None
    for line in lines:
        kind=line.split()[0].lower()
        if kind=="mirror":
            if line.strip().lower()!="mirror 480" or not previous:
                raise Clarify("Некорректное отражение фигуры.")
            kind,color,points=previous
            points=[(960-x,y) for x,y in points]
            previous=None
            if kind!="line":
                pen.polygon(points,fill="#"+color)
            pen.line(points,fill="#"+color if kind=="line" else "black",width=9,joint="curve")
            continue
        if kind not in ("polygon","loop","oval","rect","line"):
            raise Clarify("Неизвестный тип фигуры.")
        try:
            color,points=paths([line])[0]
        except (InstantError,ValueError,IndexError) as exc:
            raise Clarify("Ошибка в координатах эскиза.") from exc
        previous=kind,color,points
        if kind=="rect" and color=="ffffff" and min(x for x,y in points)<=10 and max(x for x,y in points)>=950 and min(y for x,y in points)<=10 and max(y for x,y in points)>=710:
            previous=None
            continue
        if kind!="line":
            pen.polygon(points,fill="#"+color)
        pen.line(points,fill="#"+color if kind=="line" else "black",width=9,joint="curve")
    return image


def separated_parts(image):
    # Invert the mask so the existing span scanner finds ink, including pale colors.
    mask=image.convert("L").point(lambda x:255 if x<238 else 0)
    sizes=sorted((sum(b-a for _,a,b in spans) for spans in components(mask)),reverse=True)
    minimum=max(300,sum(sizes)*.005)
    return sum(size>=minimum for size in sizes)


async def retry_art(call,report):
    import asyncio
    from .providers.base import ProviderError
    for attempt in range(3):
        try:
            return await call()
        except ProviderError as exc:
            if attempt==2 or not any(code in str(exc) for code in ("UNAVAILABLE","HTTP 503","HTTP 502")):
                raise
            report("running","Gemini временно недоступен. Повторяю подготовку эскиза.")
            await asyncio.sleep(attempt+1)


async def source(description,provider,config,report,canvas=None):
    from .providers.base import ProviderError
    from .quality import preview, review
    try:
        candidate=await generate(description,config)
    except ProviderError as exc:
        if str(exc) not in ("HTTP 429","HTTP 503","HTTP 404"):
            raise
        report("running","Генератор изображений недоступен. Собираю цветные фигуры по плану Gemini.")
        candidate=None
    import re
    single=bool(re.search(r"\b(?:один цельный|одна цельная|единый силуэт|single connected)\b",description,re.I))
    issue=""
    brief=None
    for attempt in range(3):
        if candidate is None:
            from . import vector59
            painter=compose
            if canvas and attempt<2:
                painter=vector59.compose
                report("running","Строю цветные слои и кривые Безье.")
            elif canvas and brief is None:
                report("running","Уточняю пропорции деталей.")
                brief=await retry_art(lambda:art_direction(description,provider),report)
            design=description+("\nUse this spatial plan for coordinates. No extra decorations:\n"+brief if brief else "")
            try:
                candidate=await retry_art(lambda:painter(design+("\nИсправь: "+issue if issue else ""),provider),report)
            except Clarify as exc:
                issue=str(exc)
                continue
        count=separated_parts(candidate)
        if single and count>1:
            issue=f"Обнаружено {count} раздельных фрагментов. Соедини их в единый силуэт с перекрытием."
            candidate=None
            report("running","Обнаружен разрыв силуэта.")
            continue
        hint=(f" Найдено отдельных крупных частей: {count}. Убедись, что разделение оправдано запросом. "
              "Если части одного предмета висят отдельно, отклони эскиз." if count>1 else "")
        evidence=candidate
        if canvas:
            try:
                target,paths,evidence=plan(candidate,*canvas,report)
            except Clarify as exc:
                issue=str(exc)+" Упрости мелкие участки, сохрани характерные детали и замкни границы."
                report("running","Исправляю контуры перед переносом в Paint.")
                candidate=None
                continue
        issue=await retry_art(lambda:review(provider,description+" Проверь узнаваемость, силуэт и каждую явно запрошенную деталь и цвет. Проверь, что у персонажа лицо открыто, глаза и рот расположены естественно, одежда под головой. Отклони отсутствующие или перекрытые детали, неверные пропорции, постороннюю подложку или цветной круг вокруг предмета, если он не запрошен. Укажи конкретную коррекцию положения."+hint,[preview(evidence)]),report)
        if not issue:
            return (candidate,target,paths,evidence) if canvas else candidate
        candidate=None
        if attempt<2:
            report("running","Исправляю композицию цветного эскиза.")
    raise Clarify("Цветной эскиз не прошёл проверку. "+issue[:160])


def simplify(points,tolerance=1.35):
    keep={0,len(points)-1}
    work=[(0,len(points)-1)]
    while work:
        i,j=work.pop()
        x,y=points[i]
        u,v=points[j]
        dx,dy=u-x,v-y
        norm=math.hypot(dx,dy)
        def distance(k):
            a,b=points[k]
            return abs(dx*(b-y)-dy*(a-x))/norm if norm else math.hypot(a-x,b-y)
        if j>i+1:
            k=max(range(i+1,j),key=distance)
            if distance(k)>tolerance:
                keep.add(k)
                work.extend(((i,k),(k,j)))
    return [points[i] for i in sorted(keep)]


def contours(mask,fine=False):
    """Trace oriented pixel edges, keeping holes as separate closed paths."""
    pix=mask.load()
    edges={}
    for y in range(1,mask.height-1):
        for x in range(1,mask.width-1):
            if not pix[x,y]:
                continue
            for neighbor,a,b in (((x,y-1),(x,y),(x+1,y)),((x+1,y),(x+1,y),(x+1,y+1)),
                                  ((x,y+1),(x+1,y+1),(x,y+1)),((x-1,y),(x,y+1),(x,y))):
                if not pix[neighbor]:
                    edges.setdefault(a,[]).append(b)
    if len(edges)>45000:
        raise Clarify("Слишком много деталей. Нужен более простой силуэт.")
    loops=[]
    while edges:
        p=next(iter(edges))
        line=[p]
        while p in edges:
            end=edges[p].pop()
            if not edges[p]:
                del edges[p]
            line.append(end)
            p=end
            if end==line[0]:
                break
        if len(line)<(18 if fine else 28) or line[-1]!=line[0]:
            continue
        coords=simplify(line,.85 if fine else 1.35)
        if len(coords)<4:
            continue
        path=[coords[0]]
        for a,b in zip(coords,coords[1:]):
            n=max(1,math.ceil(math.dist(a,b)/9))
            path.extend(tuple(round(x+(y-x)*i/n) for x,y in zip(a,b)) for i in range(1,n+1))
        loops.append(path)
    if not loops or len(loops)>70 or sum(map(len,loops))>2300:
        raise Clarify("Не удалось выделить компактные замкнутые контуры.")
    return sorted(loops,key=len,reverse=True)


def vectorize(image,size,threshold=112,seal=False,fine=False):
    from PIL import ImageOps
    if min(size)<240 or max(size)>6000:
        raise Clarify("Измените масштаб холста.")
    source=image.convert("RGB")
    source.thumbnail((1400,1400))
    # Ignore a thin unbroken ink frame only when separated by a white gutter.
    w,h=source.size
    if min(w,h)>200:
        edge=source.convert("L")
        border=(edge.crop((0,0,w,1)),edge.crop((0,h-1,w,h)),
                edge.crop((0,0,1,h)),edge.crop((w-1,0,w,h)))
        if all(channel.getextrema()[1]<100 for channel in border):
            pad=max(10,min(w,h)//40)
            inner=edge.crop((pad,pad,w-pad,h-pad))
            if all(row.getextrema()[0]>230 for row in (inner.crop((0,0,inner.width,2)),
                    inner.crop((0,inner.height-2,inner.width,inner.height)),
                    inner.crop((0,0,2,inner.height)),inner.crop((inner.width-2,0,inner.width,inner.height)))):
                source=source.crop((pad,pad,w-pad,h-pad))
    content=ImageChops.difference(source,Image.new("RGB",source.size,"white")).convert("L")
    bounds=content.point(lambda x:255 if x>38 else 0).getbbox()
    if not bounds:
        raise Clarify("Пустой эскиз.")
    source=ImageOps.contain(source.crop(bounds),(min(720,size[0]-56),min(530,size[1]-56)),Image.Resampling.LANCZOS)
    target=Image.new("RGB",size,"white")
    target.paste(source,((size[0]-source.width)//2,(size[1]-source.height)//2))
    r,g,b=target.split()
    mask=ImageChops.lighter(r,ImageChops.lighter(g,b)).point(lambda v:255 if v<threshold else 0)
    if not fine:
        mask=mask.filter(ImageFilter.MedianFilter(3))
    if seal:
        mask=mask.filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.MinFilter(3))
    return target,contours(mask,fine)


def components(image):
    """Group overlapping white spans. Never return the exterior of a drawing."""
    import re
    pixels=image.convert("L").point(lambda x:255 if x>=248 else 0).tobytes()
    width,height=image.size
    groups={}
    prev=[]
    index=0
    for y in range(height):
        row=[]
        for m in re.finditer(b"\xff+",pixels[y*width:(y+1)*width]):
            x,u=m.span()
            hits={node[2] for node in prev if node[0]<u and node[1]>x}
            if not hits:
                index+=1
                groups[index]=[]
                group=index
            else:
                group=min(hits)
                for k in hits-{group}:
                    groups[group].extend(groups.pop(k))
                    for node in prev+row:
                        if node[2]==k:
                            node[2]=group
            groups[group].append((y,x,u))
            row.append([x,u,group])
        prev=row
    for spans in groups.values():
        if any(y==0 or y==height-1 or not x or u==width for y,x,u in spans):
            continue
        if sum(u-x for y,x,u in spans)>=70:
            yield spans


def layers(outline,target,palette,allow_empty=False):
    from collections import Counter
    colors={k:tuple(bytes.fromhex(k)) for k in palette}
    if not {"000000","ffffff"}<=colors.keys():
        raise Clarify("Не найдена стандартная палитра.")
    pix=target.load()
    planned=[]
    for spans in components(outline):
        # Robust interior samples rather than antialiased edge pixels.
        samples=Counter()
        for y,x,u in spans:
            for i in range(x+1,u-1,max(1,(u-x)//12)):
                samples[tuple(v//16*16+8 for v in pix[i,y])]+=1
        if not samples:
            continue
        votes=Counter()
        for rgb,n in samples.items():
            color=min(colors,key=lambda k:math.dist(rgb,colors[k]))
            votes[color]+=n
        best,n=votes.most_common(1)[0]
        if best=="ffffff":
            continue
        if n<sum(votes.values())*.56 and sum(u-x for y,x,u in spans)>500:
            raise Clarify("Соседние цвета слились. Заливка остановлена.")
        rows={}
        for y,x,u in spans:
            rows.setdefault(y,[]).append((x,u))
        def score(point):
            x,y=point
            for rad in (9,6,4,2,1):
                if all(any(a<=x-rad and b>x+rad for a,b in rows.get(j,())) for j in range(y-rad,y+rad+1)):
                    return rad
            return 0
        seed=max((((x+u)//2,y) for y,x,u in spans),key=score)
        if score(seed)>0:
            planned.append((best,seed,spans))
    if (not planned and not allow_empty) or len(planned)>48:
        raise Clarify("Не удалось безопасно разделить области заливки.")
    return sorted(planned,key=lambda item:item[0])


def render(size,paths):
    image=Image.new("RGB",size,"white")
    for path in paths:
        ImageDraw.Draw(image).line(path,fill="black",width=1)
    return image


def proof(target,paths,palette):
    outline=render(target.size,paths)
    for color,_,spans in layers(outline,target,palette):
        for y,x,u in spans:
            outline.paste("#"+color,(x,y,u,y+1))
    return outline


def compare(expected,actual):
    """Measure disagreement on ink and color, excluding shared white background."""
    if expected.size!=actual.size:
        raise Clarify("Изменился размер рисунка.")
    def painted(img):
        r,g,b=img.split()
        return ImageChops.darker(r,ImageChops.darker(g,b)).point(lambda v:255 if v<210 else 0)
    active=ImageChops.lighter(painted(expected),painted(actual))
    total=active.histogram()[255]
    if total<300:
        raise Clarify("Слишком мало деталей для проверки.")
    diff=ImageChops.difference(expected,actual)
    error=diff.convert("L").point(lambda x:255 if x>82 else 0)
    match=1-ImageChops.darker(active,error).histogram()[255]/total
    if match<.78:
        raise Clarify(f"Несовпадение цветных областей. Совпало {match:.0%}.")
    return match


def finish(target,preview,read,tools,tool,click,area,report,proof,checkpoint=None,offset=0):
    before=read()
    tool(tools.fill)
    initial=read()
    if initial.tobytes()!=before.tobytes():
        raise Clarify("Содержимое холста изменилось до заливки.")
    regions=layers(initial,target,tools.colors,allow_empty=offset>0)
    if len(regions)+offset>48:
        raise Clarify("Число областей изменилось.")
    predicted=initial.copy()
    for color,_,spans in regions:
        for y,x,u in spans:
            predicted.paste("#"+color,(x,y,u,y+1))
    compare(preview,predicted)
    if checkpoint:
        checkpoint(initial,offset)
    previous=None
    for i,(color,(x,y),spans) in enumerate(regions,offset+1):
        if color!=previous:
            tool(tools.colors[color])
            previous=color
        expected=tuple(bytes.fromhex(color))
        current=read()
        if min(current.getpixel((x,y)))<248:
            raise Clarify("Область заливки изменилась.")
        # Refuse a newly opened boundary before sending the bucket click.
        if current.tobytes()!=initial.tobytes():
            raise Clarify("Постороннее изменение холста перед заливкой.")
        click((area[0]+x,area[1]+y))
        after=read()
        if math.dist(after.getpixel((x,y)),expected)>45:
            raise Clarify("Цвет не подтверждён. Заливка не повторяется.")
        # Compare actual and predicted per-region bounds, not only the seed pixel.
        changed=ImageChops.difference(initial,after).getbbox()
        intended=(min(a for _,a,_ in spans),min(y for y,_,_ in spans),
                  max(b for _,_,b in spans),max(y for y,_,_ in spans)+1)
        if not changed or any(abs(a-b)>2 for a,b in zip(changed,intended)):
            raise Clarify("Заливка вышла за ожидаемые границы или неполна. Повтор отключён.")
        initial=after
        if checkpoint:
            checkpoint(after,i)
        report("running",f"Цветные области · {i}/{offset+len(regions)}")
    tool(tools.pencil)
    actual=read()
    actual.save(proof)
    score=compare(preview,actual)
    percent="100%" if actual.tobytes()==preview.tobytes() else ("<100%" if score>=.99995 else f"{score:.2%}")
    return f"Paint · {offset+len(regions)} заливок · сходство с планом {percent} · Results/{proof.name}"

def plan(image,size,palette,report,legacy=False):
    issue=None
    for i,(threshold,seal) in enumerate(((112,False),(78,True),(145,True),(55,False))):
        try:
            target,paths=vectorize(image,size,threshold,seal)
            preview=proof(target,paths,palette)
            score=compare(target,preview)
            if not legacy:
                try:
                    _,detail=vectorize(image,size,threshold,seal,True)
                    refined=proof(target,detail,palette)
                    quality=compare(target,refined)
                    if (quality>=score and detail_error(target,refined)<detail_error(target,preview)
                            and not new_holes(target,preview,refined)):
                        score,paths,preview=quality,detail,refined
                        report("running","Выбран более точный вариант контуров.")
                except Clarify:
                    pass  # The original candidate already passed all checks.
            report("running",f"Проверка эскиза · {score:.0%} · контуров {len(paths)}")
            return target,paths,preview
        except Clarify as exc:
            issue=exc
            if i<3:
                report("running","Уточняю границы цветных областей.")
    raise issue

def detail_error(target,preview):
    """Count color errors and penalize concentrated defects in small regions."""
    diff=ImageChops.difference(target,preview)
    r,g,b=diff.split()
    mask=ImageChops.lighter(r,ImageChops.lighter(g,b)).point(lambda v:255 if v>82 else 0)
    tiles=mask.resize(tuple(max(1,n//16) for n in mask.size),Image.Resampling.BOX)
    return sum(i*(255+i)*n for i,n in enumerate(tiles.histogram()))

def new_holes(target,base,refined):
    def white(image):
        return image.convert("L").point(lambda x:255 if x>=248 else 0)
    added=ImageChops.subtract(white(refined),white(base))
    solid=target.convert("L").point(lambda x:255 if x<160 else 0)
    return ImageChops.darker(added,solid).filter(ImageFilter.MinFilter(3)).getbbox() is not None

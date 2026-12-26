"""Explicit groups of independent HWND-bound workers. Never inject global input."""
import asyncio
from . import editor24, autonomy29, continuity31 as c31
from dataclasses import asdict
import re
import time
from pathlib import Path
import uuid

from . import desktop10 as desk, gestures17 as gesture, speech10 as speech, steps12
from .dialog9 import Draft, CONFIRM
from .voice_auto import Clarify

HELP=("Фоном в Paint нарисуй снеговика параллельно в Блокноте прочитай поле Итог. "
      "Можно назвать заголовок в кавычках или номер окна. Для файла скажите «Фоном для Krita нарисуй дом».")
PREFIX=r"(?:/parallel|фоном|параллельно в фоне)"
SPLIT=r"\s*[,;]?\s+(?:и |а )?(параллельно|после рисунка)\s*[,;]?\s+"


def prepare(session,phrase):
    live=session.desktop.catalog()
    parts=re.split(SPLIT,phrase,flags=re.I)
    if len(parts)>11:
        raise Clarify("Максимум шесть окон.")
    groups={}
    painter=None
    for i,part in enumerate(parts[::2]):
        part=part.strip()
        simple=re.fullmatch(r"в (paint|пейнте|krita|крите) (?:на белом холсте )?((?:нарисуй|рисуй|изобрази) .+)",part,re.I)
        if simple:
            app="krita" if simple[1].lower() in ("krita","крите") else "mspaint"
            if not any(w.app.casefold()==app for w in live):
                part="в новом "+simple[1]+" "+simple[2]
        fresh=c31.fresh(part,session.provider_name)
        if fresh:
            key="Новый "+fresh["app"]
            if key in groups:
                raise Clarify("Одно новое окно каждого редактора на группу.")
            dep=None
            if i and parts[2*i-1].lower()=="после рисунка":
                if not painter:
                    raise Clarify("Сначала укажите рисунок.")
                dep=painter
            groups[key]=dict(fresh31=fresh,summary=part,after=dep)
            if fresh["app"]!="notepad":
                painter=key
            continue
        export=editor24.export_request(part)
        if export:
            fmt,body=export
            key="Results/"+fmt.upper()
        else:
            target,body=editor24.select(part,session.desktop,live)
            key=f"{target.app} [{target.hwnd}]"
        if desk.SECRET.search(body) or gesture.DENY.search(body):
            raise Clarify("Не используйте секреты или опасные действия.")
        if key in groups:
            raise Clarify("Укажите отдельное окно для каждой задачи.")
        after=None
        if i and parts[2*i-1].lower()=="после рисунка":
            if not painter:
                raise Clarify("Перед зависимой задачей укажите рисунок.")
            after=painter
        if export:
            painter=key
            groups[key]=dict(art24=dict(format=fmt,provider=session.provider_name,value=body),after=after,summary=part)
            continue
        spec=dict(target=asdict(target),provider=session.provider_name,label="",value=body)
        area=autonomy29.CANVAS.fullmatch(body)
        automatic=re.fullmatch(r"на белом холсте (?:нарисуй|рисуй|изобрази) (.+)",body,re.I)
        if body.lower().startswith("автономно "):
            from .visual16 import policy
            goal=body[10:].strip()
            if not goal or len(goal)>900:
                raise Clarify("Опишите цель до 900 символов.")
            policy(goal)
            spec["op"]="visual16"
        elif automatic:
            autonomy29.editor(target.app)
            spec.update(op="paint23",canvas29="auto",value="нарисуй "+automatic[1])
            painter=key
        elif area:
            spec.update(op="paint23",canvas29=autonomy29.bounds(target.app,list(map(int,area.groups()[:4]))),value="нарисуй "+area[5])
            painter=key
        elif re.match(r"^(нарисуй|рисуй|изобрази) .+",body,re.I):
            if target.app.lower()!="mspaint":
                raise Clarify("Выберите одно открытое окно Paint для рисования.")
            spec["op"]="paint23"
            painter=key
        elif re.fullmatch(r"(?:распознай|покажи|найди) инструменты[.!?]*",body,re.I):
            spec["op"]="tools25"
        elif gesture.parse(body):
            spec["op"]="visual16"
        else:
            local=speech.local_action(body)
            if local and local[0] in ("write","read","check","scroll","list") and not steps12.special(body):
                speech.validate(body,*local)
                spec["op"],spec["label"],spec["value"]=local
            else:
                spec.update(op="steps",value=steps12.parse(body))
        groups[key]=dict(desktop=spec,after=after,summary=body,selector=part)
    return groups


def handle(session,text):
    draft=session.dialog.draft
    if draft and draft.mode=="parallel23" and re.fullmatch(CONFIRM,text.rstrip(".!?"),re.I):
        session.dialog.draft=None
        if time.monotonic()>=draft.until:
            raise Clarify("Подтверждение устарело.")
        live=session.desktop.catalog()
        groups=dict(draft.parts)
        if any(editor24.select(cmd["selector"],session.desktop,live)[0]!=desk.Target(**cmd["desktop"]["target"])
               for cmd in groups.values() if "desktop" in cmd):
            raise Clarify("Список окон изменился. Повторите команду.")
        session.office.dispatch_group(groups)
        return True
    m=re.fullmatch(PREFIX+r"(?:[, :]+(.+))?",text,re.I)
    if not m:
        return False
    session.dialog.draft=None
    if not m[1]:
        session.dialog.say(HELP)
        return True
    groups=prepare(session,m[1])
    lines=[]
    for key,c in groups.items():
        when="После рисунка" if c["after"] else "Сразу"
        if "fresh31" in c:
            lines.append(f"{when} · {c['summary']} · создам файл и запущу приложение, возможна смена фокуса")
            continue
        if "art24" in c:
            lines.append(f"{when} · {key} · только файл · {c['summary']}")
            continue
        lines.append(f"{when} · {key} «{speech.present(c['desktop']['target']['title'])}» · {c['summary']}")
    session.dialog.draft=Draft("parallel23","","",time.monotonic()+60,parts=tuple(groups.items()))
    session.dialog.say("\n".join(lines)+"\nДля рисунков нужен пустой белый холст и выбранный карандаш. "
        "Provider получит описание рисунка и эскиз, при поиске белого холста и визуальном управлении — снимки и подписи окна. Автономно — до 96 циклов, включая до 36 жестов. Приложения могут изменить фокус. "
        "Проверьте цели. «Подтверждаю» или «Отмена» за минуту.")
    return True


def canvas_box(nodes,origin,size):
    found={}
    for n in nodes:
        if n.enabled and n.rect and n.automation_id in ("image","scrollViewer"):
            if n.automation_id in found:
                raise Clarify("Неоднозначный холст.")
            found[n.automation_id]=n.rect
    if len(found)!=2:
        raise Clarify("Не найден холст Paint.")
    x,y,w,h=found["image"]
    a,b,c,d=found["scrollViewer"]
    l,t=origin
    box=(max(x,a,l)-l+18,max(y,b,t)-t+18,min(x+w,a+c,l+size[0])-l-18,min(y+h,b+d,t+size[1])-t-18)
    # New Paint overlays brush size and opacity sliders on the canvas.
    for node in nodes:
        if not node.rect or getattr(node,"role","").casefold() not in ("slider","ползунок"):
            continue
        sx,sy,sw,sh=node.rect
        if sw<sh and 0<=sx-l<80 and sy+sh>box[1]+t and sy<box[3]+t:
            box=(max(box[0],sx+sw-l+18),*box[1:])
    if box[2]-box[0]<120 or box[3]-box[1]<100:
        raise Clarify("Холст слишком мал.")
    return box


def strokes(plan,box):
    from .paint import Canvas,moves
    commands=list(moves(plan,Canvas(0,box,(0,0),{})))[1:]
    l,t,r,b=box
    if not commands or any(not(l<=x<=r and t<=y<=b) for path in commands for x,y in path):
        raise Clarify("План выходит за границы холста.")
    return commands


def draw(spec,target,guard,report):
    from . import paint
    from .act.uia import window_nodes
    from .windows7 import capture
    from .providers import get_provider
    from .config import load_config
    from PIL import ImageChops
    try:
        from preview_paint import render_plan
    except ModuleNotFoundError:
        from .paint import render_plan
    custom=spec.get("canvas29")
    if not custom and target.app.casefold()!="mspaint":
        raise Clarify("Ожидалось окно Paint.")
    client=gesture.Client(target,guard)
    from .everyday30 import DETAILS,extra
    signals=[]
    if spec.get("event27"):
        import win32event
        signal=win32event.OpenEvent(0x00100000,False,spec["event27"])
        signals=[win32event.OpenEvent(0x00100000,False,spec["event27"]+"-"+str(i)) for i in range(len(DETAILS))]
        client.paused=lambda:win32event.WaitForSingleObject(signal,0)==0
    provider=get_provider(spec["provider"],load_config())
    if custom=="auto" and spec.get("resume31"):
        custom=c31.read(c31.file(spec["token31"]))["area"]
    if custom=="auto":
        if not provider.supports_images:
            raise Clarify("Выберите модель с поддержкой снимков.")
        client.check()
        report("running","Ищу пустой белый холст.")
        frame=capture(target.hwnd,full=True)
        custom=autonomy29.locate(provider,target.app,frame)
        client.check()
        if capture(target.hwnd,full=True).tobytes()!=frame.tobytes():
            raise Clarify("Редактор изменился во время поиска холста.")
    surface=autonomy29.region(client,custom) if custom else None
    def box():
        guard()
        if custom:
            if autonomy29.region(client,custom)!=surface:
                raise Clarify("Получатель штрихов изменился.")
            return tuple(custom)
        return canvas_box(window_nodes(target,limit=320),client.gui.ClientToScreen(target.hwnd,(0,0)),client.size)
    area=box()
    def pixels():
        guard()
        image=capture(target.hwnd,full=True)
        guard()
        return image.crop(tuple(round(p*image.size[i%2]/client.size[i%2]) for i,p in enumerate(area)))
    def blank():
        if min(a for a,b in pixels().getextrema())<235:
            raise Clarify("Выберите пустой белый холст. Перезапись запрещена.")
    root=Path(__file__).resolve().parents[2]/"Results"
    root.mkdir(exist_ok=True)
    start=repairs=0
    if spec.get("resume31"):
        previous=pixels()
        saved=c31.resume(spec,area,previous)
        paths,start,repairs=saved["paths"],saved["index"],saved["repairs"]
        file=root/saved["sketch"]
        report("running",f"Холст совпал. Продолжаю с {start+1}.")
    else:
        blank()
        report("running","Готовлю штрихи для выбранного холста.")
        async def generate():
            from .everyday30 import checked_plan
            return await asyncio.wait_for(checked_plan(provider,spec["value"],render_plan,report),240)
        plan=asyncio.run(generate())
        paths=strokes(plan,area)
        file=root/("paint-"+uuid.uuid4().hex+".png")
        render_plan(plan).save(file)
        report("running","Цветной эскиз · Results/"+file.name)
        if box()!=area:
            raise Clarify("Холст переместился.")
        blank()
        previous=pixels()
        c31.checkpoint(spec,area,paths,0,previous,file,0)
    original=len(paths)
    additions=0
    for i,path in enumerate(paths,1):
        if i<=start:
            continue
        guard()
        if box()!=area or ImageChops.difference(previous,pixels()).getbbox():
            raise Clarify("Пользователь изменил холст. Не продолжаю поверх изменений.")
        if custom and any(client.resolve(point)!=surface for point in path):
            raise Clarify("Штрих пересекает границу холста.")
        segment=[previous]
        def verify(index,rest):
            if box()!=area:
                raise Clarify("Границы холста изменились.")
            current=pixels()
            changed=localized(segment[0],current,area,rest[:max(1,index+1)])
            if (index<0 and changed) or (index>0 and not changed):
                raise Clarify("Не удалось подтвердить прерванный штрих.")
            segment[0]=current
        continue_stroke(client,path,verify,report)
        if box()!=area:
            raise Clarify("Изменились границы холста.")
        from .speed355 import polls
        for wait in polls(.055,5):
            time.sleep(wait)
            guard()
            current=pixels()
            if localized(previous,current,area,path):
                break
        else:
            raise Clarify("Штрих не подтверждён. Эскиз в Results. Глобальный ввод отключён.")
        gap=c31.missing(current,area,path) if repairs<2 else None
        if gap:
            time.sleep(.18)
            if box()!=area or c31.digest(pixels())!=c31.digest(current):
                raise Clarify("Холст изменился перед исправлением.")
            client.check()
            report("running","Исправляю пропуск внутри линии.")
            client.perform(gap,stroke=True)
            time.sleep(.15)
            fixed=pixels()
            if not localized(current,fixed,area,gap) or c31.missing(fixed,area,path):
                raise Clarify("Не удалось подтвердить исправление.")
            current=fixed
            repairs+=1
        previous=current
        c31.checkpoint(spec,area,paths,i,current,file,repairs)
        if spec.get("token31") and additions<4:
            addition=c31.detail(provider,spec["token31"],current,area,paths[i:],report)
            if addition:
                additions+=1
                paths.extend(addition)
                report("running","Добавлены штрихи по вашему описанию.")
                c31.checkpoint(spec,area,paths,i,current,file,repairs)
        for kind,signal30 in enumerate(signals):
            if win32event.WaitForSingleObject(signal30,0)==0:
                addition=extra(kind,area,paths,current)
                if addition:
                    paths.extend(addition)
                    c31.checkpoint(spec,area,paths,i,current,file,repairs)
                    report("running","Добавлю "+DETAILS[kind]+" после основных штрихов.")
                else:
                    report("running","Нет места для детали. Продолжаю основной рисунок.")
        if i==1 or i%5==0 or i==len(paths):
            report("running",f"Рисую · {i}/{len(paths)}")
    if len(paths)>original or spec.get("token31"):
        picture=root/("canvas-"+uuid.uuid4().hex+".png")
        previous.save(picture)
        if spec.get("token31"):
            c31.file(spec["token31"]).unlink(missing_ok=True)
        return "Изменения холста проверены. Снимок Results/"+picture.name
    return "Изменения холста проверены. Эскиз Results/"+file.name


def continue_stroke(client,path,verify,report,delay=time.sleep):
    """Release on interruption, then connect from the last delivered vertex."""
    rest=path
    attempts=0
    while rest:
        try:
            client.perform(rest,stroke=True)
            return
        except gesture.Busy:
            attempts+=1
            if attempts>30:
                raise Clarify("Слишком много прерываний. Эскиз оставлен в Results.")
            index=client.last_index
            report("paused","Пауза Paint · проверю холст перед продолжением.")
            for _ in range(2400):
                delay(.125)
                try:
                    client.check()
                    delay(.12)
                    client.check()
                    verify(index,rest)
                    break
                except gesture.Busy:
                    continue
            else:
                raise Clarify("Истекло ожидание Paint.")
            report("running","Продолжаю рисунок.")
            if index>=len(rest)-1:
                return
            rest=rest[max(0,index):]


def localized(before,after,area,path):
    from PIL import ImageChops
    if before.size!=after.size:
        raise Clarify("Размер изображения изменился.")
    change=ImageChops.difference(before,after).getbbox()
    if not change:
        return False
    xs,ys=zip(*path)
    l,t,_,_=area
    a,b,c,d=change
    if not (min(xs)-l-14<=a and min(ys)-t-14<=b and c<=max(xs)-l+15 and d<=max(ys)-t+15):
        raise Clarify("Изменения за пределами штриха. Проверьте холст.")
    return True

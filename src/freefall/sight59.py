"""Local, window-bound Windows OCR and verified navigation."""
import base64
import io
import json
import re
import subprocess
import time
from .voice_auto import Clarify
from . import universal59 as u, apps59

PS = r"""
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Foundation,ContentType=WindowsRuntime]
$null=[Windows.Storage.Streams.InMemoryRandomAccessStream,Windows.Foundation,ContentType=WindowsRuntime]
$null=[Windows.Globalization.Language,Windows.Foundation,ContentType=WindowsRuntime]
$method=[System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Length -eq 1 -and $_.GetGenericArguments().Length -eq 1 }|Select-Object -First 1
function Wait-Result($op,$type) {
 $task=$method.MakeGenericMethod($type).Invoke($null,@($op))
 $task.GetAwaiter().GetResult()
}
$bytes=[Convert]::FromBase64String([Console]::In.ReadLine())
$s=[Windows.Storage.Streams.InMemoryRandomAccessStream]::new()
$stream=[System.IO.WindowsRuntimeStreamExtensions]::AsStreamForWrite($s)
$stream.Write($bytes,0,$bytes.Length)
$stream.Flush()
$s.Seek(0)
$d=Wait-Result ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($s)) ([Windows.Graphics.Imaging.BitmapDecoder])
$b=Wait-Result ($d.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new('LANG'))
$r=Wait-Result ($engine.RecognizeAsync($b)) ([Windows.Media.Ocr.OcrResult])
$lines=foreach($line in $r.Lines){
 $words=foreach($w in $line.Words){
  $p=$w.BoundingRect
  @{s=$w.Text;x=$p.X;y=$p.Y;w=$p.Width;h=$p.Height}
 }
 @{words=@($words)}
}
[Console]::OutputEncoding=[Text.Encoding]::UTF8
ConvertTo-Json -InputObject @($lines) -Depth 6 -Compress
"""


def read(frame,lang="ru",scale=2):
    if lang not in ("ru","en-US") or scale not in (1,2,3):
        raise Clarify("Неизвестный режим распознавания.")
    scale=min(scale,10000//max(frame.size),int((16000000/(frame.width*frame.height))**.5))
    if scale<1:
        raise Clarify("Уменьшите размер окна.")
    buf=io.BytesIO()
    frame.resize((frame.width*scale,frame.height*scale)).save(buf,"PNG")
    command=base64.b64encode(PS.replace("LANG",lang).encode("utf-16le")).decode()
    task=subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-EncodedCommand",command],
                        input=base64.b64encode(buf.getvalue())+b"\n",capture_output=True,
                        timeout=15,creationflags=subprocess.CREATE_NO_WINDOW)
    if task.returncode:
        raise Clarify("Windows OCR недоступен. Проверьте язык распознавания.")
    return json.loads(task.stdout),scale


def norm(text):
    return " ".join(re.findall(r"\w+",text.casefold().replace("ё","е")))


def locate(lines,k,label):
    wanted=norm(label)
    hits=[]
    for line in lines:
        words=line["words"]
        for i,w in enumerate(words):
            chunk=[]
            for item in words[i:i+12]:
                if chunk and item["x"]-chunk[-1]["x"]-chunk[-1]["w"]>2*item["h"]:
                    break
                if not norm(item["s"]):
                    break
                chunk.append(item)
                value=norm(" ".join(a["s"] for a in chunk))
                if value==wanted:
                    hits.append((int((w["x"]+w["w"]/2)/k),int((w["y"]+w["h"]/2)/k)))
                    break
                if not wanted.startswith(value+" "):
                    break
    if len(hits)>1:
        raise Clarify("Подпись встречается несколько раз.")
    return hits[0] if hits else None


def parse(request):
    m=re.fullmatch(r'визуально (найди|нажми) «([^»]{2,64})»(?:,? (?:проверь|дождись) «([^»]{2,64})»)?',request,re.I)
    if not m or (m[1].lower()=="нажми")!=bool(m[3]):
        raise Clarify("Пример — визуально нажми «Вкладка», проверь «Заголовок».")
    labels=[m[2],m[3] or ""]
    for label in filter(None,labels):
        if (not norm(label) or u.DENY.search(label) or u.desktop10.SECRET.search(label) or
                re.search(r"\b(да|ок|ok|yes|run|apply|allow|save|close|confirm|разрешить|подтвердить|запустить|применить|сохранить|закрыть|сбросить)\b",label,re.I)):
            raise Clarify("Эта подпись не подходит для визуальной навигации.")
    if norm(labels[0])==norm(labels[1]):
        raise Clarify("Нужно отдельное подтверждение результата.")
    return labels


def handle(session,phrase,plain,pending,reset):
    if pending and pending[1]=="sight" and plain=="выполняй план":
        reset(session)
        expires,_,app,binding,labels,stamp=pending
        if expires<time.monotonic() or binding[0] in session.office.windows.values():
            raise Clarify("План истёк или окно занято.")
        spec=dict(app=app,op="sight",seconds=0,binding=binding,confirmed=True,steps=labels,destination=stamp)
        session.office.dispatch_group({f"Экран/{app}/{binding[0]}":dict(work54=dict(map58=spec))})
        return True
    if not re.search(r"\bвизуально\s+(найди|нажми)\b",phrase,re.I):
        return False
    reset(session)
    target=u.resolve(phrase)
    if not target:
        raise Clarify("Назовите окно для визуального поиска.")
    app,binding,request=target
    labels=parse(request)
    import win32gui
    stamp=apps59.digest(win32gui.GetWindowText(binding[0]))
    session.preview59=(time.monotonic()+60,"sight",app,binding,labels,stamp)
    session.notify("notice",message=f"{app} [{binding[0]}] · локальный снимок окна · {request}. «Выполняй план» или «Отмена».")
    return True


def search(frame,label,report):
    lang="ru" if re.search("[а-яё]",label,re.I) else "en-US"
    for scale in (2,3):
        data,k=read(frame,lang,scale)
        point=locate(data,k,label)
        if point:
            return point
        if scale==2:
            report("running","Меняю масштаб распознавания.")
    return None


def capture(ui):
    from PIL import ImageGrab
    w=ui.win
    g,h=w.gui,w.h
    ui.guard()
    if ui.focus!=h:
        return w.frame()
    x,y=g.ClientToScreen(h,(0,0))
    right,bottom=g.ClientToScreen(h,g.GetClientRect(h)[2:])
    if not 0<(right-x)*(bottom-y)<=16000000:
        raise Clarify("Неподходящий размер окна.")
    def clear():
        ui.guard()
        other=g.GetWindow(h,3)
        seen=set()
        while other and other not in seen:
            seen.add(other)
            if g.IsWindowVisible(other) and not g.IsIconic(other):
                a,b,c,d=g.GetWindowRect(other)
                if max(x,a)<min(right,c) and max(y,b)<min(bottom,d):
                    raise Clarify("Окно перекрыто. Освободите область окна.")
            other=g.GetWindow(other,3)
    clear()
    frame=ImageGrab.grab((x,y,right,bottom),all_screens=True)
    clear()
    return frame


def click(ui,point):
    import ctypes
    w=ui.win
    g,h=w.gui,w.h
    ui.guard()
    if ui.focus!=h:
        raise Clarify("Выведите окно на передний план для визуального нажатия.")
    screen=g.ClientToScreen(h,point)
    child=g.WindowFromPoint(screen)
    if not child or (child!=h and not g.IsChild(h,child)) or w.pid(child)!=w.proc.pid or not g.IsWindowEnabled(child):
        raise Clarify("Цель перекрыта или недоступна.")
    x,y=g.ScreenToClient(child,screen)
    _,_,width,height=g.GetClientRect(child)
    if not (0<=x<min(width,32768) and 0<=y<min(height,32768)):
        raise Clarify("Точка вне окна.")
    ui.guard()
    send=ctypes.windll.user32.SendMessageTimeoutW
    result=ctypes.c_size_t()
    for msg,button in ((513,1),(514,0)):
        if not send(ctypes.c_void_p(child),msg,button,x|(y<<16),0x23,750,ctypes.byref(result)):
            raise Clarify("Окно не ответило. Повтор отключён.")


def execute(ui,labels,stamp,confirmed,report):
    from PIL import ImageChops
    w=ui.win
    def guard():
        ui.guard()
        if apps59.digest(w.gui.GetWindowText(w.h))!=stamp:
            raise Clarify("Заголовок окна изменился.")
    if confirmed is not True or not isinstance(labels,list) or len(labels)!=2:
        raise Clarify("Нет подтверждения визуального плана.")
    target,goal=labels
    if parse(f"визуально нажми «{target}», проверь «{goal}»" if goal else f"визуально найди «{target}»")!=labels:
        raise Clarify("Неверные подписи.")
    if goal and ui.focus!=w.h:
        raise Clarify("Сначала выведите целевое окно на передний план.")
    for attempt in range(2):
        guard()
        frame=capture(ui)
        if goal and search(frame,goal,report):
            guard()
            return goal+" · уже видно, без нажатия"
        point=search(frame,target,report)
        guard()
        if not point:
            raise Clarify("Подпись не найдена · "+target)
        if not goal:
            return f"{target} · найдено в окне {point}"
        fresh=capture(ui)
        if fresh.size==frame.size and not ImageChops.difference(frame,fresh).getbbox():
            break
        report("running","Изображение изменилось · заново ищу цель.")
    else:
        raise Clarify("Нестабильное изображение. Ввод отменён.")
    guard()
    click(ui,point)
    time.sleep(.35)
    rect=w.gui.GetWindowRect(w.h)
    if rect[:3]==ui.bounds[:3] and w.gui.GetForegroundWindow()==w.h:
        ui.bounds=rect
    guard()
    after=capture(ui)
    if search(after,goal,report):
        guard()
        final=capture(ui)
        if final.size!=after.size or ImageChops.difference(after,final).getbbox():
            if not search(final,goal,report):
                raise Clarify("Результат исчез. Повтор отключён.")
            guard()
        return goal+" · подтверждено по снимку"
    raise Clarify("Результат не подтверждён. Повтор нажатия отключён.")

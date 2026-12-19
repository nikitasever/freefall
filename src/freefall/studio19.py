"""Local photo production and isolated browser jobs. No global input."""
import asyncio
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import uuid
from urllib.parse import urlsplit
from PIL import Image, ImageOps, ImageEnhance
from .voice_auto import Clarify

ROOT=Path(__file__).resolve().parents[2]
MODEL=ROOT/"models"/"u2netp.onnx"
DIGEST="309c8469258dda742793dce0ebea8e6dd393174f89934733ecc8b14c76f4ddd8"


def parse(text):
    if text in ("/detect","/photoshop"):
        return text[1:],""
    match=re.fullmatch(r"/(photos|web|blender) (.+)",text)
    if not match:
        raise Clarify("Примеры — /photos D:\\Фото или /web https://example.org текст")
    return match.groups()


def installed():
    roots=[Path(os.environ[k]) for k in ("ProgramFiles","ProgramFiles(x86)") if k in os.environ]
    paths={"Blender":"Blender Foundation/Blender */blender.exe","Photoshop":"Adobe/Adobe Photoshop */Photoshop.exe",
           "Word":"Microsoft Office/root/Office*/WINWORD.EXE","Excel":"Microsoft Office/root/Office*/EXCEL.EXE",
           "PowerPoint":"Microsoft Office/root/Office*/POWERPNT.EXE","Chrome":"Google/Chrome/Application/chrome.exe",
           "Edge":"Microsoft/Edge/Application/msedge.exe"}
    return {name:exe for name,pattern in paths.items() for root in roots for exe in sorted(root.glob(pattern)) if exe.is_file()}


def model():
    try:
        import onnxruntime as ort
    except ImportError:
        raise Clarify("Запустите install-photos.cmd.") from None
    if not MODEL.exists() or hashlib.sha256(MODEL.read_bytes()).hexdigest()!=DIGEST:
        raise Clarify("Запустите install-photos.cmd для установки модели.")
    opts=ort.SessionOptions()
    opts.intra_op_num_threads=2
    return ort.InferenceSession(str(MODEL),opts,providers=["CPUExecutionProvider"])


def process(session,source,dest):
    import numpy as np
    with Image.open(source) as raw:
        if raw.width*raw.height>40000000:
            raise Clarify("Фото больше 40 Мп.")
        image=ImageOps.exif_transpose(raw).convert("RGB")
    image.info.clear()
    arr=np.asarray(image.resize((320,320)),dtype=np.float32)
    arr/=max(float(arr.max()),1)
    arr=(arr-[.485,.456,.406])/[.229,.224,.225]
    values=session.run(None,{session.get_inputs()[0].name:arr.transpose(2,0,1)[None].astype("float32")})[0][0,0]
    span=float(values.max()-values.min())
    if not np.isfinite(span) or span<.01:
        raise Clarify("Объект не выделен.")
    mask=Image.fromarray(((values-values.min())*255/span).astype("uint8")).resize(image.size,Image.Resampling.BILINEAR)
    lit=ImageOps.autocontrast(image,cutoff=1,preserve_tone=True)
    lit=ImageEnhance.Brightness(lit).enhance(1.05)
    lit.putalpha(mask)
    lit.save(dest)
    with Image.open(dest) as check:
        if check.size!=image.size or check.getchannel("A").getextrema()[1]<128:
            raise Clarify("Проверка PNG не пройдена.")
        check.load()
    return dest


def gallery(folder,out,guard,report):
    from concurrent.futures import ThreadPoolExecutor
    from pptx import Presentation
    from pptx.util import Inches,Pt
    from pptx.dml.color import RGBColor
    files=sorted(p for p in folder.iterdir() if p.suffix.lower() in (".png",".jpg",".jpeg",".webp")
                 and p.is_file() and not p.is_symlink())
    if not 1<=len(files)<=50:
        raise Clarify("В папке должно быть от 1 до 50 фотографий.")
    session=model()
    deck=Presentation()
    deck.slide_width=Inches(13.333)
    deck.slide_height=Inches(7.5)
    errors=[]
    with ThreadPoolExecutor(2) as pool:
        jobs=[]
        for i,path in enumerate(files,1):
            jobs.append(pool.submit(process,session,path,out/f"{i:03}.png"))
        for i,(job,path) in enumerate(zip(jobs,files),1):
            guard()
            try:
                png=job.result()
            except Exception as exc:
                errors.append(f"{path.name} — {exc}")
                continue
            slide=deck.slides.add_slide(deck.slide_layouts[6])
            fill=slide.background.fill
            fill.solid()
            fill.fore_color.rgb=RGBColor.from_string("EEF1F4")
            with Image.open(png) as im:
                scale=min(12/im.width,5.9/im.height)
                w,h=im.width*scale,im.height*scale
            slide.shapes.add_picture(str(png),Inches((13.333-w)/2),Inches(.25+(5.9-h)/2),Inches(w),Inches(h))
            p=slide.shapes.add_textbox(Inches(.55),Inches(6.42),Inches(12),Inches(.7)).text_frame.paragraphs[0]
            p.text=f"{i:02}    /    {path.stem[:48]}"
            p.font.size=Pt(22)
            p.font.color.rgb=RGBColor.from_string("12344C")
            report("running",f"PNG и слайд {i}/{len(files)}")
    if errors:
        (out/"errors.txt").write_text("\n".join(errors),encoding="utf-8")
    if deck.slides:
        file=out/"gallery.pptx"
        deck.save(file)
        if len(Presentation(file).slides)!=len(deck.slides):
            raise Clarify("Проверка PPTX не пройдена.")
    if errors:
        raise Clarify(f"Пропущено {len(errors)} фото. См. Results/{out.name}/errors.txt")


def photoshop(out,connected):
    import pythoncom
    from win32com.client import GetActiveObject,Dispatch
    from .windows7 import bind
    pythoncom.CoInitialize()
    try:
        h,owner,guard=bind("Photoshop",connected)
        app=GetActiveObject("Photoshop.Application")
        if app.Documents.Count!=1:
            raise Clarify("Оставьте один документ Photoshop.")
        doc=app.ActiveDocument
        options=Dispatch("Photoshop.PNGSaveOptions")
        target=out/"export.png"
        guard()
        doc.SaveAs(str(target),options,True)
        guard()
        with Image.open(target) as im:
            im.verify()
    finally:
        pythoncom.CoUninitialize()


async def web(arg,out,*,exe45=None):
    from playwright.async_api import async_playwright
    url,_,phrase=arg.partition(" ")
    u=urlsplit(url)
    if (u.scheme!="https" or not u.hostname or u.username or u.password or u.port not in (443,None)
            or not phrase.strip() or not re.fullmatch(r"[a-zA-Z0-9.-]+",u.netloc)):
        raise Clarify("Укажите публичный HTTPS-адрес и фразу.")
    import socket,ipaddress
    if not all(ipaddress.ip_address(a[4][0]).is_global for a in socket.getaddrinfo(u.hostname,443)):
        raise Clarify("Нужен публичный сайт.")
    async with async_playwright() as pw:
        exe=exe45 or installed().get("Edge") or installed().get("Chrome") or shutil.which("chromium")
        browser=await pw.chromium.launch(executable_path=str(exe) if exe else None,headless=True,chromium_sandbox=True)
        try:
            page=await browser.new_page(java_script_enabled=False,service_workers="block",accept_downloads=False)
            from urllib.request import build_opener,HTTPRedirectHandler
            class NoRedirect(HTTPRedirectHandler):
                def redirect_request(self,*args,**kwargs):
                    return None
            def document():
                with build_opener(NoRedirect).open(url,timeout=18) as response:
                    body=response.read(4000001)
                    if len(body)>4000000 or response.headers.get_content_type()!="text/html":
                        raise Clarify("Нужна страница HTML до 4 МБ.")
                    return body.decode(response.headers.get_content_charset() or "utf-8","replace")
            html=await asyncio.to_thread(document)
            await page.route("**/*",lambda route:route.abort())
            await page.set_content(html,wait_until="domcontentloaded",timeout=12000)
            for _ in range(5):
                matches=page.get_by_text(phrase,exact=False)
                for element in (await matches.all())[:40]:
                    if await element.is_visible():
                        await element.scroll_into_view_if_needed(timeout=2500)
                        await element.screenshot(path=str(out/"match.png"),timeout=5000)
                        (out/"match.txt").write_text(url+"\n"+(await element.inner_text())[:6000],encoding="utf-8")
                        return
                closed=page.locator("details:not([open]) > summary")
                if not await closed.count():
                    break
                await closed.first.click(timeout=2000)
            raise Clarify("Фраза не найдена в доступном HTML.")
        finally:
            await browser.close()


def run(task,connected,report):
    kind,arg=task
    if kind=="detect":
        return ", ".join(installed()) or "Нет совпадений в стандартных папках."
    out=ROOT/"Results"/(kind+"-"+uuid.uuid4().hex[:12])
    out.mkdir(parents=True)
    report("running","Results/"+out.name)
    def guard():
        if not connected():
            raise Clarify("Остановлено.")
    guard()
    if kind=="photos":
        if not Path(arg).is_absolute() or not Path(arg).is_dir():
            raise Clarify("Укажите полный путь к папке.")
        gallery(Path(arg),out,guard,report)
    elif kind=="photoshop":
        photoshop(out,connected)
    elif kind=="web":
        asyncio.run(web(arg,out))
    elif kind=="blender":
        exe=installed().get("Blender")
        src=Path(arg)
        if not exe or not src.is_absolute() or not src.is_file() or src.suffix.lower()!=".blend":
            raise Clarify("Нужны Blender и полный путь к доверенному .blend.")
        proc=subprocess.Popen([str(exe),"-b","--factory-startup","--disable-autoexec",str(src),
                        "-o",str(out/"frame_####"),"-F","PNG","-f","1"],
                       stdout=subprocess.DEVNULL,creationflags=0x08000000)
        import time
        deadline=time.monotonic()+300
        try:
            while proc.poll() is None:
                guard()
                if time.monotonic()>deadline:
                    raise Clarify("Превышено время рендера.")
                time.sleep(.2)
            if proc.returncode:
                raise Clarify("Blender не завершил рендер.")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        with Image.open(out/"frame_0001.png") as im:
            im.verify()
    else:
        raise Clarify("Неизвестный режим.")
    return "Results/"+out.name

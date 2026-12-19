"""Local window selection and editable artwork export."""
import asyncio
import io
import re
import uuid
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from . import speech10 as speech
from .voice_auto import Clarify

ALIASES = {
    **speech.APP, "блокноте": "notepad", "ноутпаде": "notepad",
    "фотошопе": "photoshop", "фотошоп": "photoshop", "adobe photoshop": "photoshop",
    "крите": "krita", "крита": "krita", "гимпе": "gimp", "гимп": "gimp",
    "инкскейпе": "inkscape", "инкскейп": "inkscape", "блендере": "blender",
    "блендер": "blender", "paint.net": "paintdotnet", "paint net": "paintdotnet",
    "хроме": "chrome", "эдже": "msedge", "файрфоксе": "firefox",
}
for stem in ("photoshop","krita","inkscape","blender","gimp","msedge","firefox","notepad","mspaint"):
    ALIASES[stem] = stem
FORMATS = {"krita":"ora", "gimp":"ora", "inkscape":"svg", "svg":"svg", "ora":"ora"}
NAMES = "|".join(map(re.escape, sorted(ALIASES, key=len, reverse=True)))


def select(part, desktop, live):
    numbered = re.fullmatch(r"(?:в окне|окно) (?:номер )?("+speech.NUMBER+r")[ ,:]+(.+)",part,re.I)
    if numbered:
        return desktop.choose(numbered[1],live), numbered[2]
    m = re.fullmatch(r'(?:в окне|в приложении|в|окно) (?:(?:с заголовком )?[«"]([^»"]+)[»"]|('+NAMES+r'|[\w.+-]+)(?: [«"]([^»"]+)[»"])?)[ ,:]+(.+)',part,re.I)
    if not m:
        raise Clarify("Укажите приложение или заголовок в кавычках.")
    stem = (m[2] or "").casefold().removesuffix(".exe")
    stem = ALIASES.get(stem,stem).casefold()
    title = (m[1] or m[3] or "").strip().casefold()
    if not stem and not title:
        raise Clarify("Пустой заголовок.")
    def matches(w):
        app = w.app.casefold()
        return (not stem or app==stem or (stem=="gimp" and re.fullmatch(r"gimp-\d+(?:\.\d+)*",app)))
    rows = [w for w in live if matches(w) and title in w.title.casefold()]
    if len(rows)!=1:
        raise Clarify("Найдено окон: "+str(len(rows))+". Уточните заголовок в кавычках или скажите «Покажи окна».")
    return rows[0],m[4]


def export_request(part):
    m = re.fullmatch(r"для ([\w.]+)[ ,:]+(?:нарисуй|рисуй|изобрази) (.+)",part,re.I)
    if m:
        key=m[1].casefold()
        fmt=FORMATS.get(ALIASES.get(key,key))
        if not fmt:
            raise Clarify("Выберите Krita, GIMP или Inkscape.")
        return fmt,m[2]


def png(image):
    buf=io.BytesIO()
    image.save(buf,"PNG")
    return buf.getvalue()


def write(plan,fmt,directory,connected):
    from PIL import Image,ImageDraw
    if fmt not in ("svg","ora") or not plan:
        raise Clarify("Не удалось подготовить рисунок.")
    size=(961,721)
    directory.mkdir(exist_ok=True,parents=True)
    file=directory/("art-"+uuid.uuid4().hex+"."+fmt)
    tmp=file.with_suffix(".tmp")
    try:
        if fmt=="svg":
            doc=ET.Element("svg",xmlns="http://www.w3.org/2000/svg",viewBox="0 0 961 721")
            for color,points in plan:
                ET.SubElement(doc,"polyline",points=" ".join(f"{x},{y}" for x,y in points),
                    stroke="#"+color,fill="none",**{"stroke-width":"2.5","stroke-linecap":"round","stroke-linejoin":"round"})
            ET.ElementTree(doc).write(tmp,encoding="utf-8",xml_declaration=True)
            if len(ET.parse(tmp).getroot())!=len(plan):
                raise Clarify("Ошибка проверки SVG.")
        else:
            doc=ET.Element("image",w="961",h="721",version="0.0.3")
            stack=ET.SubElement(doc,"stack")
            merged=Image.new("RGBA",size,"white")
            with zipfile.ZipFile(tmp,"x") as z:
                z.writestr("mimetype","image/openraster")
                for i,(color,points) in enumerate([(None,None),*plan]):
                    if not connected():
                        raise Clarify("Остановлено.")
                    layer=merged.copy() if not i else Image.new("RGBA",size)
                    if i:
                        ImageDraw.Draw(layer).line(points,fill="#"+color,width=3,joint="curve")
                        merged.alpha_composite(layer)
                    path=f"data/layer{i}.png"
                    z.writestr(path,png(layer))
                    stack.insert(0,ET.Element("layer",name=f"Stroke {i}" if i else "Background",src=path,x="0",y="0"))
                z.writestr("stack.xml",ET.tostring(doc,encoding="utf-8"))
                z.writestr("mergedimage.png",png(merged))
                merged.thumbnail((256,256))
                z.writestr("Thumbnails/thumbnail.png",png(merged))
            with zipfile.ZipFile(tmp) as z:
                if z.testzip() or len(ET.fromstring(z.read("stack.xml"))[0])!=len(plan)+1:
                    raise Clarify("Ошибка проверки ORA.")
        if not connected():
            raise Clarify("Остановлено.")
        tmp.rename(file)
        return file
    finally:
        tmp.unlink(missing_ok=True)


def run(spec,connected,report):
    from . import paint
    from .config import load_config
    from .providers import get_provider
    provider=get_provider(spec["provider"],load_config())
    report("running","Готовлю редактируемый рисунок.")
    async def generate():
        return await asyncio.wait_for(paint.generate(provider,spec["value"]),100)
    plan=paint.finish_plan(asyncio.run(generate()),spec["value"])
    result=write(plan,spec["format"],Path(__file__).resolve().parents[2]/"Results",connected)
    return "Файл проверен и сохранён в Results/"+result.name

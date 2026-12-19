"""Independent offscreen editors. The only executable inputs are bundled tools."""
import asyncio,json,os,re,sys,time,shutil,subprocess
from concurrent.futures import ThreadPoolExecutor
from xml.dom.minidom import Document
from pathlib import Path
from PIL import Image,ImageDraw
from .control49 import ROOT,preview,write,Clarify,choose

def validate(data):
    lines=data["strokes"]
    if not isinstance(lines,list) or not 1<=len(lines)<=120:raise Clarify("Нужно от 1 до 120 штрихов.")
    for line in lines:
        if not re.fullmatch("#[0-9a-fA-F]{6}",line["color"]) or type(line["width"])!=int or not 1<=line["width"]<=40:
            raise Clarify("Проверьте кисть.")
        pts=line["points"]
        if not 2<=len(pts)<=3000 or any(len(p)!=2 or any(type(x)!=int or not 0<=x<bound for x,bound in zip(p,(800,500))) for p in pts):
            raise Clarify("Точка вне холста.")
    return lines

async def smooth(lines):
    from mcp import ClientSession,StdioServerParameters
    from mcp.client.stdio import stdio_client
    server=StdioServerParameters(command=sys.executable,args=["-I","-X","utf8",str(ROOT/"scripts/brush49.py")])
    async with stdio_client(server) as (read,send),ClientSession(read,send) as client:
        await client.initialize()
        result=[]
        for line in lines:
            response=await client.call_tool("smooth",{"points":line["points"]})
            if response.isError:raise Clarify("Ошибка обработки штриха MCP.")
            result.append(dict(line,points=response.structuredContent["result"]))
        return validate(dict(strokes=result))

def render(engine,lines,folder,alive,report,fill=None):
    im=Image.new("RGB",(800,500),"white")
    pen=ImageDraw.Draw(im)
    dom=Document()
    svg=dom.createElement("svg")
    dom.appendChild(svg)
    for k,v in dict(xmlns="http://www.w3.org/2000/svg",width="800",height="500",viewBox="0 0 800 500").items():svg.setAttribute(k,v)
    log=[]
    color="#B13EFF" if engine=="vector" else "#008A81"
    for index,line in enumerate(lines):
        pts=list(map(tuple,line["points"]))
        if engine=="vector":
            node=dom.createElement("polyline")
            for key,val in {"stroke":line["color"],"stroke-width":str(line["width"]),"fill":"none","stroke-linejoin":"round",
                            "points":" ".join(f"{x},{y}" for x,y in pts)}.items():node.setAttribute(key,val)
            svg.appendChild(node)
        stride=max(1,len(pts)//14)
        for i in range(1,len(pts),stride):
            if not alive():raise InterruptedError()
            part=pts[i-1:i+stride]
            pen.line(part,fill=line["color"],width=line["width"],joint="curve")
            preview(im,folder/(engine+"-live.png"),part[-1],color)
            time.sleep(.025)
        log.append(dict(**choose(engine,{"DOM","API"}),cursor=pts[-1]))
        report("running",f"{engine} · {index+1}/{len(lines)}")
    if not alive():raise InterruptedError()
    if engine=="raster":
        if fill:
            if not re.fullmatch("#[0-9A-Fa-f]{6}",fill):raise Clarify("Проверьте цвет заливки.")
            # Flood exterior pixels, then fill only enclosed white regions.
            mask=im.convert("L").point(lambda x:255 if x==255 else 0)
            for x in range(800):
                for y in (0,499):
                    if mask.getpixel((x,y))==255:ImageDraw.floodfill(mask,(x,y),0)
            for y in range(500):
                for x in (0,799):
                    if mask.getpixel((x,y))==255:ImageDraw.floodfill(mask,(x,y),0)
            if not mask.getbbox():raise Clarify("Нет замкнутой области.")
            im.paste(fill,(0,0,800,500),mask)
            log.append(dict(**choose("fill",{"visual"}),bounds=mask.getbbox()))
            preview(im,folder/"raster-live.png",pts[-1],color)
        if im.convert("L").getextrema()[0]==255:raise Clarify("Рисунок пуст.")
        im.save(folder/"drawing.png")
        with Image.open(folder/"drawing.png") as result:
            if result.tobytes()!=im.tobytes():raise Clarify("Ошибка проверки PNG.")
    else:
        path=folder/"drawing.svg"
        path.write_bytes(dom.toxml(encoding="utf-8"))
        from xml.etree import ElementTree
        if len(ElementTree.parse(path).getroot())!=len(lines):raise Clarify("Ошибка проверки SVG.")
        exe=(Path(os.environ.get("ProgramFiles",r"C:\Program Files"))/"Inkscape/bin/inkscape.com" if os.name=="nt" else shutil.which("inkscape"))
        if exe and Path(exe).is_file():
            dest=folder/"inkscape.png"
            subprocess.run([str(exe),str(path),"--export-background=white","--export-background-opacity=1",
                "--export-filename="+str(dest)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=45,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            with Image.open(dest) as image:
                if image.size!=(800,500) or image.convert("L").getextrema()[0]==255:raise Clarify("Пустой экспорт Inkscape.")
            log.append(dict(route="Inkscape"))
    return log

def paint(data,folder,alive=lambda:True,report=lambda *a:None):
    lines=validate(data)
    method=None
    if data.get("smooth"):
        from importlib.util import find_spec
        available={"API"}
        if find_spec("mcp") and (ROOT/"scripts/brush49.py").exists():available.add("MCP")
        method=choose("smooth",available)
        if method["route"]=="MCP":
            report("running","MCP · сглаживание")
            try:lines=asyncio.run(asyncio.wait_for(smooth(lines),90))
            except Exception:method=choose("smooth",{"API"})
        if method["route"]=="API":
            report("running","API · сглаживание")
            def local(p):
                return [p[0]]+[[round((a[i]+2*b[i]+c[i])/4) for i in range(2)]
                    for a,b,c in zip(p,p[1:],p[2:])]+[p[-1]]
            lines=[dict(line,points=local(line["points"])) for line in lines]
    import threading
    stop=threading.Event()
    lock=threading.Lock()
    def notify(*args):
        with lock:report(*args)
    def worker(engine):
        start=time.monotonic()
        try:
            actions=render(engine,lines,folder,lambda:not stop.is_set() and alive(),notify,data.get("fill"))
            return dict(start=start,end=time.monotonic(),actions=actions)
        except Exception:
            stop.set()
            raise
    with ThreadPoolExecutor(2) as pool:
        tasks={k:pool.submit(worker,k) for k in ("vector","raster")}
        results={k:f.result() for k,f in tasks.items()}
    if not alive():raise InterruptedError()
    write(folder/"complete.json",dict(preprocess=method,editors=results))
    return results

"""Language-specific build contracts for confirmed development tasks."""
import asyncio, json, os, re, shutil, tempfile
from pathlib import Path
from . import agents39 as agents
from .voice_auto import Clarify

TOOLS=Path(__file__).resolve().parents[2]/"scripts"/"tools47"
WEB={"javascript":"main.js","typescript":"main.ts","react":"main.tsx"}
DOT={"dotnet","winforms"}
PIP={"pillow":"11.3.0","openpyxl":"3.1.5","python-docx":"1.2.0","python-pptx":"1.0.2"}
def profile(goal):
    text=goal.casefold()
    if re.search(r"\breact\b",text):return "react"
    if re.search(r"\b(typescript|ts)\b",text):return "typescript"
    if re.search(r"c#|\bdotnet\b|\.net\b|\bcsharp\b|winforms",text):
        return "winforms" if re.search("winforms|desktop|десктоп|настольн|оконн|с интерфейсом",text) else "dotnet"
    if re.search(r"\b(javascript|js|html)\b|\bсайт\b|лендинг|веб-приложен",text):return "javascript"
    return "python"

def packaging(goal):
    return bool(re.search(r"\bexe\b|установщик",goal,re.I))

def contract(kind,goal):
    if kind in WEB:
        return f"""Build a self-contained offline {kind} website. Use root {WEB[kind]} as browser entry, style.css for all styling and mount into #root. Runner supplies HTML, esbuild and strict TS, React 19 automatic JSX. No external resources, no package files. Last assignment ONLY creates test_ui.json, an array of 2-20 independent ordered browser steps. Example [{{"selector":"#city","fill":"Kazan"}},{{"selector":"#save","click":true}},{{"selector":"#result","expect":"Kazan"}}]. Each selector matches exactly one visible element. Require at least one interaction followed by a text assertion. Must fit 390 and 1366 px without horizontal scrolling."""
    if kind in DOT:
        mode="Windows Forms: Program.Main opens new MainForm() (public, global, no constructor arguments); tests run without showing the form." if kind=="winforms" else "console app"
        return f"""C# .NET 8 {mode}. Use root *.cs only. Program.cs must contain class Program with static Main in global namespace. No top-level statements or project files. Last assignment ONLY creates TestApp.cs with public static class TestApp, public static int Run() throwing on failure and returning number of passed tests. No NuGet packages. Runner supplies build and test harness."""
    return ("Python unittest, standard library. Optional requirements47.txt with only these package names, one per line: "+", ".join(PIP)+". "+("Use main.py as packaged entry point. " if packaging(goal) else "")+("Use tkinter for desktop UI." if re.search("десктоп|настольн|desktop",goal,re.I) else ""))

def validates(kind,files):
    if kind in WEB:return {WEB[kind],"test_ui.json","style.css"}.issubset(files)
    if kind in DOT:return {"Program.cs","TestApp.cs"}.issubset(files)
    return any(Path(k).name.startswith("test_") and k.endswith(".py") or k.endswith("_test.py") or ("tests" in Path(k).parts and k.endswith(".py")) for k in files) and any(k.endswith(".py") and not Path(k).name.startswith("test_") and "tests" not in Path(k).parts for k in files)

def exe(name):
    result=shutil.which(name)
    if not result:raise Clarify("Не найден инструмент сборки · "+name)
    return str(Path(result).resolve())

async def dependencies(work):
    node=exe("node")
    for name in ("package.json","package-lock.json"):shutil.copyfile(TOOLS/name,work/name)
    npm=Path(node).parent/"node_modules"/"npm"/"bin"/"npm-cli.js"
    command=[node,str(npm)] if npm.is_file() else [exe("npm")]
    await agents.process(command+["ci","--ignore-scripts","--no-audit","--no-fund","--include=dev","--include=optional","--cache",str(work/"cache")],work,240)
    return node

def checks(file):
    try:steps=json.loads(file.read_text("utf8"))
    except (ValueError,OSError) as exc:raise Clarify("Нужен список проверок test_ui.json.") from exc
    if not isinstance(steps,list) or not 2<=len(steps)<=20:raise Clarify("Нужно от 2 до 20 действий.")
    acted=verified=False
    for step in steps:
        if not isinstance(step,dict) or set(step)-{"selector","click","fill","expect"} or len(step)!=2 or not isinstance(step.get("selector"),str) or not 0<len(step["selector"])<=160:
            raise Clarify("Нужен селектор и одна операция.")
        if step.get("click") is True or isinstance(step.get("fill"),str):acted=True
        elif isinstance(step.get("expect"),str) and step["expect"].strip():verified|=acted
        else:raise Clarify("Некорректная операция проверки.")
    if not verified:raise Clarify("Нет проверки текста после взаимодействия.")
    return steps

def verify_image(path):
    from PIL import Image
    with Image.open(path) as im:
        if min(im.size)<100 or len(im.convert("RGB").resize((100,100)).getcolors(10001))<3:
            raise Clarify("Пустой снимок приложения.")

async def visual(site,steps,shots):
    from playwright.async_api import async_playwright
    from .studio19 import installed
    binary=installed().get("Edge") or installed().get("Chrome") or shutil.which("chromium")
    shots.mkdir(exist_ok=True)
    async with async_playwright() as pw:
        browser=await pw.chromium.launch(executable_path=str(binary) if binary else None,headless=True,chromium_sandbox=True)
        try:
            for width,height in ((390,844),(1366,768)):
                errors=[]
                page=await browser.new_page(viewport={"width":width,"height":height},service_workers="block",accept_downloads=False)
                page.set_default_timeout(4000)
                page.on("pageerror",lambda e:errors.append(str(e)))
                async def respond(route):
                    name=route.request.url.removeprefix("https://freefall.test/")
                    if name in ("index.html","style.css","app.js"):
                        await route.fulfill(path=site/name,headers={"Content-Security-Policy":"default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src data:"})
                    else:await route.abort()
                await page.route("**/*",respond)
                await page.goto("https://freefall.test/index.html")
                async def inspect(suffix):
                    await page.wait_for_timeout(120)
                    path=shots/f"{width}-{suffix}.png"
                    await page.screenshot(path=str(path),animations="disabled")
                    if errors:raise Clarify(f"JS {width}px · "+errors[0][:300])
                    if await page.evaluate("document.documentElement.scrollWidth > innerWidth + 1"):
                        raise Clarify(f"Горизонтальное переполнение на ширине {width}px")
                    verify_image(path)
                await inspect("start")
                for i,s in enumerate(steps,1):
                    element=page.locator(s["selector"])
                    await element.wait_for(state="visible")
                    if "click" in s:await element.click()
                    elif "fill" in s:await element.fill(s["fill"])
                    else:
                        from playwright.async_api import expect
                        await expect(element).to_contain_text(s["expect"],timeout=3000)
                await inspect("end")
                await page.context.close()
        finally:await browser.close()
    return len(steps)*2

def notices(modules,site):
    body="\n\n".join(name+"\n"+(modules/name/"LICENSE").read_text("utf8") for name in ("react","react-dom","scheduler"))
    (site/"THIRD-PARTY-NOTICES.txt").write_text(body,"utf8")

async def web(kind,project,work,release):
    steps=checks(project/"test_ui.json")
    node=await dependencies(work)
    src=work/"src"
    src.mkdir()
    for path in project.rglob("*"):
        if path.is_file() and path.suffix in (".ts",".js",".tsx",".jsx",".css",".json"):
            rel=path.relative_to(project)
            if set(rel.parts)&{"node_modules","package.json","tsconfig.json"}:continue
            (src/rel).parent.mkdir(exist_ok=True,parents=True)
            shutil.copyfile(path,src/rel)
    entry=str(src/WEB[kind])
    modules=work/"node_modules"
    if kind!="javascript":
        await agents.process([node,str(modules/"typescript/bin/tsc"),"--noEmit","--strict","--skipLibCheck","--target","ES2020","--module","ESNext","--moduleResolution","bundler","--jsx","react-jsx",entry],work,90)
    site=release/"site"
    site.mkdir()
    await agents.process([node,str(modules/"esbuild/bin/esbuild"),entry,"--bundle","--jsx=automatic","--outfile="+str(site/"app.js")],work,90)
    shutil.copyfile(src/"style.css",site/"style.css")
    (site/"index.html").write_text('<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Freefall</title><link rel="stylesheet" href="style.css"><body><div id="root"></div><script src="app.js"></script></body></html>',"utf8")
    notices(modules,site)
    return await visual(site,steps,release/"screens")

async def python_env(cfg,project,work,package):
    env=work/"env"
    args=[cfg["python"],"-I","-m","venv","--without-pip",str(env)]
    await agents.process(args,work,100)
    py=str(env/("Scripts/python.exe" if os.name=="nt" else "bin/python"))
    req=project/"requirements47.txt"
    names=set(req.read_text("utf8").lower().split()) if req.exists() else set()
    if names-PIP.keys():raise Clarify("Недопустимая зависимость requirements47.txt")
    wheels=[k+"=="+PIP[k] for k in sorted(names)]
    if package:wheels.append("pyinstaller==6.16.0")
    if wheels:await agents.process([cfg["python"],"-I","-m","pip","--isolated","--python",py,"install","--only-binary=:all:","--no-cache-dir",*wheels],work,240)
    return py

async def dotnet(kind,project,work,release,package):
    sdk=exe("dotnet")
    forms=kind=="winforms"
    if forms and os.name!="nt":raise Clarify("Для запуска WinForms требуется Windows.")
    for path in project.glob("*.cs"):shutil.copyfile(path,work/path.name)
    target="net8.0-windows" if forms else "net8.0"
    extra="<UseWindowsForms>true</UseWindowsForms>" if forms else ""
    proj=work/"App.csproj"
    def configure(start,test):
        output="WinExe" if forms and not test else "Exe"
        proj.write_text(f'<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>{target}</TargetFramework><OutputType>{output}</OutputType>{extra}<ImplicitUsings>enable</ImplicitUsings><StartupObject>{start}</StartupObject><NuGetAudit>false</NuGetAudit></PropertyGroup></Project>',"utf8")
    configure("Runner47",True)
    screen="""using var f=new MainForm();f.PerformLayout();using var b=new System.Drawing.Bitmap(f.Width,f.Height);f.DrawToBitmap(b,new System.Drawing.Rectangle(0,0,f.Width,f.Height));b.Save("form.png",System.Drawing.Imaging.ImageFormat.Png);""" if forms else ""
    harness=work/"Runner47.cs"
    harness.write_text('class Runner47 { [System.STAThread] static void Main(){int n=TestApp.Run();'+screen+'System.Console.WriteLine("OK47="+n);}}',"utf8")
    args=[sdk,"build",str(proj),"-c","Release","--nologo","--disable-build-servers"]
    await agents.process(args,work,180)
    log=await agents.process([sdk,str(work/"bin/Release"/target/"App.dll")],work,90)
    result=re.search(r"OK47=([1-9]\d*)\s*$",log)
    if not result:raise Clarify("Тесты .NET не подтвердили результат.")
    if forms:
        verify_image(work/"form.png")
        shutil.copyfile(work/"form.png",release/"form.png")
    harness.unlink()
    (work/"TestApp.cs").unlink()
    configure("Program",False)
    cmd=[sdk,"publish",str(proj),"-c","Release","--disable-build-servers","-o",str(release/"app")]
    if package:cmd+=["-r","win-x64","--self-contained","true","-p:PublishSingleFile=true","-p:IncludeNativeLibrariesForSelfExtract=true"]
    await agents.process(cmd,work,420)
    shutil.copyfile(proj,release/"App.csproj")
    if not (release/"app"/("App.exe" if package else "App.dll")).is_file():raise Clarify("Нет результата dotnet publish.")
    return int(result[1])

async def installer(release,job):
    tool=shutil.which("makensis") or next((str(Path(os.environ[k])/"NSIS/makensis.exe") for k in ("ProgramFiles(x86)","ProgramFiles") if k in os.environ and (Path(os.environ[k])/"NSIS/makensis.exe").is_file()),None)
    if not tool:raise Clarify("Для установщика требуется NSIS 3.")
    name="App-"+job.name[-12:]
    if not re.fullmatch("App-[a-f0-9]{12}",name):raise Clarify("Неверное имя сборки.")
    script=release/"setup.nsi"
    script.write_text(r'''Unicode True
Name "NAME47"
OutFile "Setup.exe"
RequestExecutionLevel user
InstallDir "$LOCALAPPDATA\FreefallApps\NAME47"
Page directory
Page instfiles
Section
 SetOutPath "$INSTDIR"
 File /r "app\*"
 CreateShortcut "$SMPROGRAMS\NAME47.lnk" "$INSTDIR\App.exe"
SectionEnd
'''.replace("NAME47",name),"utf8")
    await agents.process([tool,str(script)],release,240)
    check_exe(release/"Setup.exe")

def check_exe(path):
    if path.is_file():
        with path.open("rb") as f:
            if f.read(2)==b"MZ":return
    raise Clarify("Не найден корректный EXE.")

async def run(cfg,goal,project,files,job,i,python_check):
    kind=profile(goal)
    package=packaging(goal)
    if package and (kind in WEB or os.name!="nt"):raise Clarify("EXE поддерживается для Python и .NET в Windows.")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            work=Path(tmp).resolve()
            release=work/"release"
            release.mkdir()
            if kind in WEB:
                count=await web(kind,project,work,release)
            elif kind in DOT:
                count=await dotnet(kind,project,work,release,package)
            else:
                py=await python_env(cfg,project,work,package)
                count=await python_check(dict(cfg,python=py),project,files,job,i)
                if package:
                    source=work/"source"
                    shutil.copytree(project,source)
                    await agents.process([py,"-I","-m","PyInstaller","--onefile","--name","App","--distpath",str(release/"app"),"main.py"],source,600)
            if package:
                check_exe(release/"app/App.exe")
                if "установщик" in goal.lower():await installer(release,job)
            agents.inventory(release)
            shutil.copytree(release,job/"release")
            (job/"build47.json").write_text(json.dumps(dict(profile=kind,checks=count,attempt=i+1,
                artifacts=agents.inventory(job/"release")),ensure_ascii=False,indent=2),"utf8")
            return count
    except Clarify:raise
    except Exception as exc:
        raise Clarify(f"Сборка {kind} · {type(exc).__name__} · {str(exc)[:380]}") from exc

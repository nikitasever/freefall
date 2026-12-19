"""One confirmed launch per child. Never activate a window or inject input."""
import asyncio
from contextlib import suppress
from dataclasses import asdict
import os
from pathlib import Path
import subprocess
import tempfile
import time
import uuid

from freefall import desktop10
from freefall.autostart11 import pin
from freefall.config import load_config
from freefall.isolated import ask
from freefall.providers import get_provider
from freefall.voice_auto import Clarify
from isolated_worker import ROOT, search, write_office


def foreground_guard(connected, front):
    initial=front()
    def guard():
        if not initial or not connected() or front()!=initial:
            raise Clarify("Смена фокуса или остановка. Проверьте уже открытые приложения.")
    guard()
    return guard


def classic(spec,guard,report):
    import psutil
    approved=spec["pin"]
    exe=Path(approved["path"])
    if pin(exe)!=approved:
        raise Clarify("Программа изменилась. Добавьте её заново.")
    if any((p.info["name"] or "").lower()==exe.name.lower() for p in psutil.process_iter(["name"])):
        raise Clarify("Программа уже запущена. Выберите её в разделе «Окна».")
    startup=subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow=4  # SW_SHOWNOACTIVATE is advisory
    env={k:v for k,v in os.environ.items() if k.upper() in {
        "SYSTEMROOT","WINDIR","TEMP","TMP","LOCALAPPDATA","APPDATA","USERPROFILE","PROGRAMDATA",
        "PROGRAMFILES","PROGRAMFILES(X86)","COMMONPROGRAMFILES","USERNAME","SYSTEMDRIVE","PUBLIC"}}
    guard()
    proc=subprocess.Popen([str(exe)],cwd=exe.parent,startupinfo=startup,env=env,
        stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    previous=None
    for _ in range(120):
        guard()
        if proc.poll() is not None:
            break
        windows=[w for w in desktop10.catalog() if w.pid==proc.pid]
        if len(windows)==1 and windows[0]==previous:
            target=windows[0]
            if Path(psutil.Process(proc.pid).exe()).resolve()!=exe or proc.poll() is not None:
                break
            op,label,value=spec["action"]
            def alive():
                guard()
                return proc.poll() is None
            result=desktop10.run(dict(target=asdict(target),op=op,label=label,value=value,provider=spec.get("provider","")),alive,report)
            guard()
            return result
        previous=windows[0] if len(windows)==1 else None
        time.sleep(.15)
    raise Clarify("Не найдено единственное стабильное окно нового процесса. Проверьте запуск.")


def edit(server,spec,source,dest,guard,owned,missing=None):
    word=spec["app"]=="Word"
    docs=server.Documents if word else server.Workbooks
    if server.Visible or docs.Count:
        raise Clarify("Office вернул занятый экземпляр. Работа отменена.")
    guard()
    doc=None
    try:
        # Only create a private document or open our freshly generated, macro-free XLSX.
        if word:
            doc=docs.Add(missing,False,0,False)
        elif source:
            doc=docs.Open(str(source),0,True)
        else:
            doc=docs.Add(-4167)  # xlWBATWorksheet
        if server.Visible or docs.Count!=1 or not owned(doc):
            raise Clarify("Не удалось подтвердить отдельный фоновый процесс Office.")
        guard()
        if word:
            doc.Content.Text=spec["text"]
            guard()
            doc.SaveAs2(str(dest),16,False,missing,False)
        else:
            sheet=doc.Worksheets.Item(1)
            for cell,number in spec.get("cells",{}).items():
                guard()
                sheet.Range(cell).Value2=number
            guard()
            sheet.UsedRange.Columns.AutoFit()
            guard()
            doc.SaveAs(str(dest),51)
        guard()
    finally:
        if doc is not None:
            with suppress(Exception):
                if not server.Visible:
                    doc.Close(False)


def office(spec,source,dest,guard):
    import pythoncom
    import psutil
    import win32process
    import win32com.client
    pythoncom.CoInitialize()
    try:
        before=set(psutil.pids())
        guard()
        server=win32com.client.DispatchEx(spec["app"]+".Application")
        word=spec["app"]=="Word"
        verified=False
        def owned(doc):
            nonlocal verified
            # Word's hidden documents may have no Window. Use the application's
            # process ID when available; otherwise require an identifiable HWND.
            if word and doc.Windows.Count==0:
                # No HWND exists for this hidden document. Only touch the new
                # document we created. Never Quit an unverified Word process.
                return True
            if word and hasattr(server,"ProcessID"):
                pid=int(server.ProcessID)
            else:
                window=doc.Windows.Item(1) if word else server
                pid=win32process.GetWindowThreadProcessId(int(window.Hwnd))[1]
            verified=pid not in before and psutil.Process(pid).name().lower()==(
                "winword.exe" if word else "excel.exe")
            return verified
        try:
            edit(server,spec,source,dest,guard,owned,pythoncom.Missing)
        finally:
            with suppress(Exception):
                if verified and not server.Visible and not (server.Documents if word else server.Workbooks).Count:
                    server.Quit()
    finally:
        pythoncom.CoUninitialize()


def verify(spec,source,dest):
    if spec["app"]=="Word":
        from docx import Document
        actual="\n".join(p.text for p in Document(dest).paragraphs)
        if actual!=spec["text"].replace("\r\n","\n").replace("\r","\n"):
            raise Clarify("Word изменил текст при сохранении.")
    else:
        from openpyxl import load_workbook
        def values(path):
            book=load_workbook(path)
            try:
                return {c.coordinate:c.value for c in book.active._cells.values() if c.value is not None}
            finally:
                book.close()
        if values(dest)!=(values(source) if source else spec["cells"]):
            raise Clarify("Excel изменил значения при сохранении.")


def run(spec,connected,report):
    import win32gui
    guard=foreground_guard(connected,win32gui.GetForegroundWindow)
    if spec["kind"]=="gui":
        return classic(spec,guard,report)
    ROOT.mkdir(exist_ok=True,parents=True)
    name=spec["app"]+"-"+uuid.uuid4().hex
    with tempfile.TemporaryDirectory(dir=ROOT) as folder:
        folder=Path(folder)
        if spec["kind"]=="web":
            body=asyncio.run(search(spec["app"],spec["query"]))
            dest=folder/(name+".txt")
            dest.write_text(body,encoding="utf-8-sig")
        else:
            word=spec["app"]=="Word"
            source=None
            dest=folder/(name+(".docx" if word else ".xlsx"))
            if spec["kind"]=="prepared" and not word:
                source=folder/"input.xlsx"
                write_office(source,spec["text"])
            if spec["kind"]=="generate":
                provider=get_provider(spec["provider"],load_config())
                prompt=("Return just the requested document as plain text in user's language." if word else
                        "Return JSON array of rows, header first, strings or numbers, no formulas, max 500 rows x 40.")
                body=asyncio.run(ask(provider,prompt,spec["text"]))
                if not body.strip():
                    raise Clarify("Пустой ответ модели.")
                if word:
                    spec=dict(spec,text=body)
                else:
                    source=folder/"input.xlsx"
                    write_office(source,body)
            guard=foreground_guard(connected,win32gui.GetForegroundWindow)
            report("running","Запускаю отдельный экземпляр "+spec["app"])
            office(spec,source,dest,guard)
            verify(spec,source,dest)
        if not connected():
            raise Clarify("Остановлено.")
        dest.rename(ROOT/dest.name)
        return "Results/"+dest.name

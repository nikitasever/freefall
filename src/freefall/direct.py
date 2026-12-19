"""Small, explicit Office commands. Only attach to already-running servers."""
import re
from collections import defaultdict

from .voice_auto import Clarify

APPS = {"word": "Word", "ворд": "Word", "excel": "Excel", "эксель": "Excel",
        "powerpoint": "PowerPoint", "пауэрпоинт": "PowerPoint"}
EXE = {"Word": "WINWORD.EXE", "Excel": "EXCEL.EXE", "PowerPoint": "POWERPNT.EXE"}
HELP = "Пример: Word: Привет; Excel B2: 42; PowerPoint 1: План"
HEAD = re.compile(r"(word|ворд|excel|эксель|powerpoint|пауэрпоинт)\b(.*)", re.I)
ADDRESS = re.compile(r"([a-zA-Z]{1,3})([1-9][0-9]{0,6})")


def parse(text):
    if not isinstance(text, str) or not 1 <= len(text) <= 4000:
        raise Clarify(HELP)
    parts = re.split(r"[;\r\n]+|\s+параллельно\s+", text.strip(), flags=re.I)
    if not 1 <= len(parts) <= 12:
        raise Clarify("До 12 команд.")
    groups = defaultdict(list)
    for part in parts:
        match = HEAD.fullmatch(part.strip())
        if not match:
            raise Clarify(HELP)
        app = APPS[match[1].lower()]
        tail = match[2].strip()
        if tail.lower().rstrip(".!?") in ("статус", "status"):
            groups[app].append(("status", None, ""))
            continue
        chunks = re.split(r"\s*:\s*|\s*\bтекст\b\s+", tail, maxsplit=1, flags=re.I)
        if len(chunks) != 2:
            raise Clarify(HELP)
        target, value = (x.strip() for x in chunks)
        if not value or len(value) > 1600 or any(ord(c) < 32 for c in value):
            raise Clarify("Нужно от 1 до 1600 печатных символов.")
        if app == "Word":
            if target:
                raise Clarify(HELP)
            command = ("append", None, value)
        elif app == "Excel":
            if re.match(r"[A-Za-z]{1,3}[0-9]{1,7}\s*:", value):
                raise Clarify("Диапазоны не поддерживаются. Задайте каждую ячейку отдельно.")
            address = ADDRESS.fullmatch(target)
            if not address or int(address[2]) > 1048576 or (len(address[1]) == 3 and address[1].upper() > "XFD"):
                raise Clarify("Нужен адрес одной ячейки, например B2.")
            if value[0] in "=+@'" or (value.startswith("-") and not re.fullmatch(r"-[0-9]{1,14}", value)):
                raise Clarify("Формулы и специальные префиксы не разрешены.")
            command = ("cell", target.upper(), value)
        else:
            if not re.fullmatch(r"[1-9][0-9]{0,3}", target):
                raise Clarify("Укажите номер слайда, например PowerPoint 1: План")
            command = ("title", int(target), value)
        groups[app].append(command)
    return dict(groups)


def update(app, doc, command, guard):
    """Use document ranges only. No selection, simulated input, saving or retries."""
    op, target, value = command
    guard()
    if op == "status":
        if app == "Word":
            return f"Абзацев: {doc.Paragraphs.Count}"
        if app == "Excel":
            return f"Листов: {doc.Worksheets.Count}"
        return f"Слайдов: {doc.Slides.Count}"
    if op in ("words","paragraph","slide","sheets","sum","read"):
        from .native9 import inspect_office
        return inspect_office(app,doc,op,target,guard)
    if doc.ReadOnly:
        raise Clarify("Документ открыт только для чтения.")
    if app == "Word" and op == "append":
        if doc.ProtectionType != -1:
            raise Clarify("Документ защищён.")
        pos = doc.Content.End - 1
        segment = ("\r" if pos else "") + value
        insertion = doc.Range(pos, pos)
        guard()
        if doc.Content.End - 1 != pos:
            raise Clarify("Документ изменился.")
        guard(after=True)
        insertion.InsertAfter(segment)
        end = doc.Content.End - 1
        ok = end > pos and doc.Range(pos, end).Text == segment
    elif app == "Excel" and op == "cell":
        sheet = doc.Worksheets.Item(1)
        if sheet.Visible != -1 or sheet.ProtectContents:
            raise Clarify("Первый лист скрыт или защищён.")
        cell = sheet.Range(target)
        guard()
        if cell.MergeCells or cell.HasFormula or cell.Value2 is not None:
            raise Clarify("Нужна пустая необъединённая ячейка на первом листе.")
        guard(after=True)
        if re.fullmatch(r"-?(?:0|[1-9][0-9]{0,13})", value):
            value = int(value)
            cell.Value2 = value
        else:
            cell.Value2 = "'" + value
        ok = not cell.HasFormula and cell.Value2 == value
    elif app == "PowerPoint" and op == "title":
        if target > doc.Slides.Count:
            raise Clarify("Нет такого слайда.")
        slide = doc.Slides.Item(target)
        if not slide.Shapes.HasTitle:
            raise Clarify("Выберите слайд с пустым заголовком.")
        title = slide.Shapes.Title.TextFrame.TextRange
        guard()
        if title.Text:
            raise Clarify("Заголовок уже заполнен.")
        guard(after=True)
        title.Text = value
        ok = slide.Shapes.Title.TextFrame.TextRange.Text == value
    else:
        raise Clarify("Операция недоступна.")
    guard(after=True)
    if not ok:
        raise Clarify("Не удалось подтвердить запись. Проверьте документ, без автоповтора.")
    return "Проверено чтением"


def office(app, commands, report, connected=lambda: True, expected=None):
    import pythoncom
    import win32gui
    import win32process
    import psutil
    from win32com.client import GetActiveObject

    pythoncom.CoInitialize()
    try:
        try:
            server = GetActiveObject(app + ".Application")
        except Exception:
            raise Clarify("Откройте приложение и один документ. Перейдите в другое окно.") from None
        docs = getattr(server, {"Word":"Documents", "Excel":"Workbooks", "PowerPoint":"Presentations"}[app])
        if docs.Count != 1 or server.Windows.Count != 1:
            raise Clarify("Оставьте ровно один документ и одно окно этого приложения.")
        doc = docs.Item(1)
        def handle():
            return int(server.Windows.Item(1).Hwnd if app == "Word" else server.Hwnd)
        hwnd = handle()
        if expected is not None and hwnd!=expected:
            raise Clarify("Окно Excel изменилось.")
        pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        owner = psutil.Process(pid)
        if owner.name().upper() != EXE[app] or not server.Visible:
            raise Clarify("Не удалось подтвердить окно Office.")
        peers = [p for p in psutil.process_iter(["name", "username"])
                 if (p.info["name"] or "").upper() == EXE[app] and p.info["username"] == owner.username()]
        if len(peers) != 1 or peers[0].pid != pid:
            raise Clarify("Несколько экземпляров приложения. Оставьте один.")
        def foreground():
            front = win32gui.GetForegroundWindow()
            return not front or win32process.GetWindowThreadProcessId(front)[1] == pid
        def guard(after=False):
            import time
            if not connected():
                raise Clarify("Канал управления закрыт.")
            if foreground() and not after and expected is None:
                report("waiting", "Перейдите в другое приложение. Ожидание до 30 секунд.")
                deadline = time.monotonic() + 30
                while connected() and foreground() and time.monotonic() < deadline:
                    time.sleep(.15)
            if (not connected() or not owner.is_running() or not win32gui.IsWindow(hwnd) or
                    win32process.GetWindowThreadProcessId(hwnd)[1] != pid or
                    docs.Count != 1 or server.Windows.Count != 1 or handle() != hwnd or
                    docs.Item(1)._oleobj_ != doc._oleobj_ or not win32gui.IsWindowEnabled(hwnd)):
                raise Clarify("Окно или документ изменились либо заняты.")
            if foreground():
                raise Clarify("Цель активна. Проверьте документ, автоматического повтора нет.")
        from . import office44
        recovery=office44.track(app,doc,commands,report) if expected is None else None
        for i, command in enumerate(commands, 1):
            report("running", f"Шаг {i}/{len(commands)}")
            try:
                result = update(app, doc, command, guard)
            except Exception:
                if recovery and connected():
                    office44.record(recovery["key"]).unlink(missing_ok=True)
                raise
            if recovery:
                recovery["confirmed"]=i
                office44.write(recovery)
            report("running", f"{i}/{len(commands)} · {result}")
        if recovery:office44.record(recovery["key"]).unlink(missing_ok=True)
    finally:
        pythoncom.CoUninitialize()

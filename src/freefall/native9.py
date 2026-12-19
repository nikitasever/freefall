"""Small local actions for Unified. No model input, focus or synthetic keys."""
import re
from decimal import Decimal
from .voice_auto import Clarify
from .windows7 import BROWSERS, EDITORS

CELL = r"[A-Za-z]{1,3}[1-9][0-9]{0,6}"


def coords(address):
    match = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]{0,6})",address.upper())
    if not match:
        raise Clarify("Некорректная ячейка.")
    col = 0
    for letter in match[1]:
        col = col*26 + ord(letter)-64
    row = int(match[2])
    if row>1048576 or col>16384:
        raise Clarify("Адрес вне листа Excel.")
    return row,col


def span(address):
    start, end = address.split(":")
    r,c = coords(start)
    y,x = coords(end)
    if y<r or x<c or (y-r+1)*(x-c+1)>500:
        raise Clarify("Укажите прямоугольник до 500 ячеек от верхнего левого угла.")
    return address.upper()


def parse_local(raw,names):
    t = " ".join(raw.lower().strip().rstrip(".!?").split())
    m = re.fullmatch(r"(?:покажи |прочитай |скажи )?(?:значение |что в )?(?:ячейки |ячейку |ячейке )("+CELL+r") (?:в )?(\w+)",t,re.I)
    if m and names.get(m[2])=="Excel":
        coords(m[1])
        return "Excel",[("read",m[1].upper(),"")]
    m = re.fullmatch(r"(?:посчитай сумму|сумма|сложи) (?:в )?(\w+) (?:от )?("+CELL+r")\s*(?::|до|по)\s*("+CELL+r")",t,re.I)
    if m and names.get(m[1])=="Excel":
        return "Excel",[("sum",span(m[2]+":"+m[3]),"")]
    m = re.fullmatch(r"(?:покажи |назови )?(?:листы|список листов) (?:в )?(\w+)",t)
    if m and names.get(m[1])=="Excel":
        return "Excel",[("sheets",None,"")]
    m = re.fullmatch(r"(?:сколько слов|посчитай слова) (?:в )?(\w+)",t)
    if m and names.get(m[1])=="Word":
        return "Word",[("words",None,"")]
    m = re.fullmatch(r"(?:прочитай |покажи )?(абзац|заголовок слайда) (\d{1,4}) (?:в )?(\w+)",t)
    if m:
        app,op = ("Word","paragraph") if m[1]=="абзац" else ("PowerPoint","slide")
        if names.get(m[3])==app and int(m[2])>0:
            return app,[(op,int(m[2]),"")]
    m = re.fullmatch(r"(?:покажи |перечисли )?(?:слои|список слоёв|список слоев) (?:в )?(\w+)",t)
    if m and names.get(m[1]) in EDITORS:
        return names[m[1]],{"window":("list",None)}
    m = re.fullmatch(r"(?:прокрути|перейди) (?:в )?(\w+) (?:на |в |к )?(начало|конец|вверх|вниз|\d{1,3}(?:%| процент(?:а|ов)?))(?: страницы)?",t)
    if m and names.get(m[1]) in BROWSERS:
        direction = m[2]
        if direction in ("вверх","вниз"):
            cmd=("scroll",1 if direction=="вверх" else 3)
        else:
            amount={"начало":0,"конец":100}.get(direction)
            if amount is None:
                amount=int(re.match(r"\d+",direction)[0])
            if amount>100:
                raise Clarify("Позиция страницы от 0 до 100%.")
            cmd=("position",amount)
        return names[m[1]],{"window":cmd}
    if re.match(r"(прочитай ячейку|что в ячейке|покажи листы|прочитай абзац|прочитай заголовок слайда|покажи слои|прокрути)\b",t):
        raise Clarify("Проверьте приложение, номер или адрес в команде.")
    return None


def summary(value):
    return " ".join(str(value).split())[:500] or "Пусто"


def inspect_office(app,doc,op,target,guard):
    if app=="Word" and op=="words":
        result=f"Слов в Word: {doc.ComputeStatistics(0)}"
    elif app=="Word" and op=="paragraph" and 1<=target<=doc.Paragraphs.Count:
        result=summary(doc.Paragraphs.Item(target).Range.Text)
    elif app=="PowerPoint" and op=="slide" and 1<=target<=doc.Slides.Count:
        slide=doc.Slides.Item(target)
        result=summary(slide.Shapes.Title.TextFrame.TextRange.Text) if slide.Shapes.HasTitle else "Нет заголовка."
    elif app=="Excel" and op=="sheets":
        sheets=doc.Worksheets
        result="Видимые листы: "+", ".join(s.Name for s in
           (sheets.Item(i) for i in range(1,min(30,sheets.Count)+1)) if s.Visible==-1)
    elif app=="Excel" and op in ("sum","read"):
        sheet=doc.Worksheets.Item(1)
        if sheet.Visible!=-1:
            raise Clarify("Первый лист скрыт.")
        if op=="read":
            coords(target)
        else:
            span(target)
        cells=sheet.Range(target)
        if cells.EntireRow.Hidden != False or cells.EntireColumn.Hidden != False:
            raise Clarify("В диапазоне есть скрытые строки или столбцы.")
        data=cells.Value2
        if op=="read":
            result=f"{target} · "+(summary(data) if data is not None else "Пусто")
        else:
            vals=[v for row in data for v in row] if isinstance(data,tuple) else [data]
            if any(type(v) not in (int,float,type(None)) for v in vals):
                raise Clarify("Для суммы нужны только числа и пустые ячейки.")
            total=sum((Decimal(str(v)) for v in vals if v is not None),Decimal(0))
            result=f"Сумма {target} = {total}"
    else:
        raise Clarify("Такого элемента нет.")
    guard(after=True)
    return result


def literal_goal(goal):
    literal=re.sub(r"^(?:найди (?:на странице )?)?(?:раздел |текст )?", "", goal.strip(),flags=re.I)
    return literal.strip('«»" ') if 2<=len(literal)<=90 else ""


def exact_seek(doc, ui, goal, guard):
    """Only fall back before scrolling. A failed post-check must not repeat a change."""
    text=literal_goal(goal)
    if not text:
        return False
    guard()
    try:
        pattern=doc.GetCurrentPattern(10014)
        if not pattern:
            return False
        api=pattern.QueryInterface(ui.IUIAutomationTextPattern)
        found=api.DocumentRange.FindText(text, False, True)
        if not found:
            return False
        def visible():
            ranges=api.GetVisibleRanges()
            return any(ranges.GetElement(i).CompareEndpoints(0,found,0)<=0 and
                       ranges.GetElement(i).CompareEndpoints(1,found,1)>=0
                       for i in range(min(ranges.Length,128)))
        already=visible()
    except Exception:
        return False
    guard()
    if not already:
        if found.GetText(-1).casefold()!=text.casefold():
            raise Clarify("Текст страницы изменился.")
        guard()
        found.ScrollIntoView(True)
        import time
        for _ in range(10):
            time.sleep(.1)
            guard()
            if visible():
                break
        else:
            raise Clarify("Не удалось подтвердить позицию текста после прокрутки.")
    guard()
    if not visible() or found.GetText(-1).casefold()!=text.casefold():
        raise Clarify("Результат поиска изменился.")
    return True

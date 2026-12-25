"""Screen-space Office ranges, with no selection, scrolling or foreground calls."""
import os,time,json,uuid
from pathlib import Path
from .voice_auto import Clarify

def column(n):
    value=""
    while n:
        n,letter=divmod(n-1,26)
        value=chr(65+letter)+value
    return value

def word_point(window,span):
    from win32com.client import VARIANT
    import pythoncom
    args=None
    try:values=window.GetPoint(0,0,0,0,span)
    except Exception:
        args=[VARIANT(pythoncom.VT_BYREF|pythoncom.VT_I4,0) for _ in range(4)]
        try:values=window.GetPoint(*args,span)
        except TypeError:values=window.GetPoint(span)
    x,y,w,h=values if isinstance(values,tuple) and len(values)==4 else [v.value for v in (args or ())]
    if h<=0 or w<0:return
    pos=(int(x+w//2),int(y+h//2))
    hit=window.RangeFromPoint(*pos)
    if span.Start<=hit.Start<=span.End and hit.StoryType==span.StoryType:return pos

def excel_point(window,sheet,cell):
    if window.ActiveSheet.Name!=sheet.Name or cell.EntireRow.Hidden or cell.EntireColumn.Hidden:return
    for i in range(1,window.Panes.Count+1):
        try:
            pane=window.Panes.Item(i)
            rng=pane.VisibleRange
            if not (rng.Row<=cell.Row<rng.Row+rng.Rows.Count and rng.Column<=cell.Column<rng.Column+rng.Columns.Count):continue
            for view in (pane,window):
                try:
                    x=view.PointsToScreenPixelsX(round(cell.Left+cell.Width/2))
                    y=view.PointsToScreenPixelsY(round(cell.Top+cell.Height/2))
                    hit=window.RangeFromPoint(x,y)
                    if hit.Row==cell.Row and hit.Column==cell.Column and hit.Parent.Name==sheet.Name:return int(x),int(y)
                except Exception:continue
        except Exception:continue

def visible(bounds,point,hwnd):
    if not point:return False
    import win32gui as gui
    x,y=point
    l,t,r,b=bounds
    return l<=x<r and t<=y<b and gui.GetAncestor(gui.WindowFromPoint(point),2)==hwnd

def show(gate,guard,label,locate):
    from . import marker27
    hwnd=gate.spec["binding"][0]
    guard()
    try:
        point=locate()
        if not visible(gate.spec["bounds"],point,hwnd):point=None
    except Exception:point=None
    guard()
    if point:marker27.get().point(hwnd,point,"target")
    gate.progress_state("running","@66 "+label+(" visible" if point else " address"))

def root():
    return Path(os.environ["LOCALAPPDATA"])/"Freefall"/"resume66"

def store(kind,binding,items,count):
    import win32crypt
    folder=root()
    folder.mkdir(exist_ok=True,parents=True)
    data=json.dumps(dict(binding=binding,items=items,count=count,stamp=time.time()),allow_nan=False).encode()
    encrypted=win32crypt.CryptProtectData(data,"Freefall",None,None,None,1)
    temp=folder/(uuid.uuid4().hex+".part")
    try:
        with temp.open("xb") as f:
            f.write(encrypted)
            f.flush()
            os.fsync(f.fileno())
        temp.replace(folder/kind)
    finally:temp.unlink(missing_ok=True)

def resume(kind):
    if kind not in ("word","excel"):raise Clarify("Для восстановления укажите Word или Excel.")
    import win32crypt
    path=root()/kind
    if not path.is_file():raise Clarify("Нет сохранённого шага.")
    d=json.loads(win32crypt.CryptUnprotectData(path.read_bytes(),None,None,None,1)[1])
    if not 0<=time.time()-d["stamp"]<=86400:
        path.unlink(missing_ok=True)
        raise Clarify("Срок восстановления истёк.")
    from .studio62 import validate
    validate(kind,d["items"])
    if not 0<=d["count"]<=len(d["items"]):raise Clarify("Недопустимый шаг.")
    return dict(kind=kind,items=d["items"]),d["binding"],d["count"]

def reconcile(items,count,actual):
    """Only acknowledge a pending write if its complete result is already visible."""
    for k in (count,count+1):
        if k<=len(items) and items[:k]==actual:return k
    raise Clarify("Содержимое изменилось. Продолжение отменено.")

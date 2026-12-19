"""Reconcile an interrupted, observable UIA action by reading its postcondition."""
from . import desktop10 as desk
from .voice_auto import Clarify

KINDS={"write":50004,"check":50002,"tab":50019,"item":50007,"expand":50024,"collapse":50024}

def possible(data):
    return bool(data.get("pending") and data["spec"]["op"]=="steps" and
                data.get("proof46",{}).get("op") in KINDS)

def observe(rows,ui,op,label):
    row=desk.unique(rows,label,(KINDS[op],))
    obj=row.obj
    if obj.CurrentIsPassword or obj.CurrentIsOffscreen or not obj.CurrentIsEnabled or desk.SECRET.search(label):
        raise Clarify("Элемент недоступен.")
    uid=str(obj.CurrentAutomationId or "")
    if not uid:return None,None
    if op=="write":value=desk.pattern(obj,10002,ui.IUIAutomationValuePattern).CurrentValue
    elif op=="check":value=desk.pattern(obj,10015,ui.IUIAutomationTogglePattern).CurrentToggleState
    elif op in ("tab","item"):value=bool(desk.pattern(obj,10010,ui.IUIAutomationSelectionItemPattern).CurrentIsSelected)
    else:value=desk.pattern(obj,10005,ui.IUIAutomationExpandCollapsePattern).CurrentExpandCollapseState
    return uid,value

def before(point,rows,ui,op,label,value,pending,results,scrolls):
    proof=None
    if op in KINDS:
        try:
            uid,_=observe(rows,ui,op,label)
            if uid and not desk.SECRET.search(uid):
                expected=value if op=="write" else int(value=="включить") if op=="check" else int(op not in ("collapse",))
                proof=dict(op=op,label=label,expected=expected,uid=uid,remaining=list(pending),results=list(results),scrolls=scrolls)
        except Exception:pass
    if proof:point.data["proof46"]=proof
    else:point.data.pop("proof46",None)
    point.before()

def reconcile(point,scan,ui,guard,frame):
    d=point.data
    if not possible(d):return
    p=d["proof46"]
    def check():
        guard()
        uid,value=observe(scan(),ui,p["op"],p["label"])
        if uid!=p["uid"] or value!=p["expected"]:
            raise Clarify("Последнее действие не подтверждено. Повтор исключён.")
        guard()
    check()
    image=frame()
    check()
    results=p["results"]+["Проверено после перезапуска · "+p["label"]]
    point.commit(image,remaining=p["remaining"],results=results,scrolls=p["scrolls"],count=len(results))

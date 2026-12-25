"""Scoped UIA tree paths and toolbar actions with live postconditions."""
import json
import re
import time
from .map58 import Clarify, SECRET, app_name, key, save, vision57
from .visual56 import norm

ACTIONS = ("раскрой","сверни","выбери","проверь","меню","панель","исследуй")


def safe(name):
    return bool(name.strip() and len(name)<=140 and not SECRET.search(name)
                and not re.search(r"[@\\:]|\d{6}|\.\w{2,5}$",name))


def parse_steps(text):
    m = re.fullmatch(r'(?:фон )?(?:структура|поручение в) (?:"([^"]+)"|([\w.-]+))(?: (.+))?',text.strip(),re.I)
    if not m:
        return
    body = m[3] or ""
    if text.casefold().strip().removeprefix("фон ").startswith("структура "):
        if body:
            raise Clarify("Укажите только название приложения.")
    elif not body:
        raise Clarify("Перечислите шаги поручения.")
    confirmed = bool(re.search(r",? подтверждаю$",body,re.I))
    body = re.sub(r",? подтверждаю$","",body,flags=re.I)
    steps = []
    for part in re.split(r"\s*;\s*|,?\s+затем\s+",body,flags=re.I) if body else []:
        action,_,args = part.strip().partition(" ")
        target,_,expect = args.partition(" -> ")
        action = action.casefold()
        if (action not in ACTIONS or not safe(target) or len(steps)>=12
                or (action in ("панель","меню")) != bool(expect)
                or (expect and (not safe(expect) or " -> " in expect))):
            raise Clarify("Проверьте шаги. Для меню и панели укажите ожидаемый элемент через ->.")
        steps.append([action,target,expect])
    if any(a!="проверь" for a,_,_ in steps) and not confirmed:
        raise Clarify("Для выполнения шагов добавьте в конце «подтверждаю».")
    return dict(app=app_name(m[1] or m[2]), op="sections", seconds=0,steps=steps,confirmed=confirmed)


def paths(ui, nodes):
    tree, tools = {}, {}
    walker = ui.win.api.ControlViewWalker
    for node in nodes:
        if not node.visible or node.role not in (50024,50000,50013,50002):
            continue
        if not safe(node.name) or "/" in node.name:
            continue
        ui.guard()
        parts = [node.name.strip()]
        el = node.element
        for _ in range(12):
            el = walker.GetParentElement(el)
            if not el or el.CurrentProcessId != ui.win.proc.pid:
                break
            role = el.CurrentControlType
            if node.role == 50024 and role == 50024:
                parent = el.CurrentName or ""
                if el.CurrentIsPassword or not safe(parent) or "/" in parent:
                    break
                parts.insert(0,parent.strip())
            elif (node.role == 50024 and role == 50023) or (node.role != 50024 and role == 50021):
                if role == 50021 and el.CurrentName and safe(el.CurrentName) and "/" not in el.CurrentName:
                    parts.insert(0,el.CurrentName.strip())
                dest = tree if role == 50023 else tools
                path = "/".join(parts)
                if safe(path):
                    dest.setdefault(path,[]).append(node)
                break
            elif role == 50032:
                break
    return tree, tools


def read(ui):
    nodes,_ = ui.snapshot()
    tree,tools = paths(ui,nodes)
    menu = {k:v for k,v in ui.menu().items() if safe(k)}
    visible = [n.name for n in nodes if n.visible and n.role in (50000,50002,50011,50013,50019)
               and safe(n.name)]
    ui.guard()
    return tree,tools,menu,visible


def one(group,target):
    hits = [n for path,items in group.items() if norm(path)==norm(target) for n in items]
    if len(hits)!=1:
        raise Clarify("Нет однозначного полного пути — "+target)
    return hits[0]


def present(state,name):
    tree,tools,menu,visible = state
    return any(norm(s)==norm(name) for s in [*tree,*tools,*menu,*visible])


def verify(ui, predicate):
    deadline = time.monotonic()+4
    stable = False
    while True:
        ui.guard()
        time.sleep(.12)
        state = read(ui)
        ok = predicate(state)
        if ok and stable:
            return state
        stable = ok
        if time.monotonic()>=deadline:
            raise Clarify("Результат шага не подтверждён. Повтор отключён.")


def tree_action(ui,node,op,value):
    # Classic tree UIA ExpandCollapse may foreground the application.
    # Resolve the child through its accessibility ID, never by row number.
    import ctypes as ct
    win = ui.win
    el = node.element
    for _ in range(12):
        el = win.api.ControlViewWalker.GetParentElement(el)
        if not el or el.CurrentProcessId != win.proc.pid:
            raise Clarify("Цель дерева изменилась.")
        if el.CurrentControlType==50023:
            break
    hwnd = el.CurrentNativeWindowHandle
    if not hwnd or win.gui.GetClassName(hwnd).lower()!="systreeview32":
        ui.perform(node,op,value)
        return
    if win.pid(hwnd)!=win.proc.pid or not win.gui.IsChild(win.h,hwnd):
        raise Clarify("Дерево не принадлежит окну.")
    legacy = node.element.GetCurrentPattern(10018).QueryInterface(win.ui.IUIAutomationLegacyIAccessiblePattern)
    child = legacy.CurrentChildId
    def send(msg,param,arg):
        result = ct.c_size_t()
        ui.guard()
        win.guard(True)
        if not ct.windll.user32.SendMessageTimeoutW(ct.c_void_p(hwnd),msg,ct.c_size_t(param),
                ct.c_void_p(arg),0x23,1200,ct.byref(result)):
            raise Clarify("Дерево не ответило. Автоповтор отключён.")
        return result.value
    item = send(0x112A,child,0) if child>0 else 0
    if not item and child==0:
        # Some Windows providers expose CHILDID_SELF. Match only a live,
        # enumerated handle with a reversible accessibility mapping.
        rid = node.element.GetRuntimeId()
        if len(rid)==5 and rid[0]==42 and rid[1]==hwnd and rid[2]==4:
            candidate = (rid[3]&0xffffffff) | ((rid[4]&0xffffffff)<<32)
            cursor = send(0x110A,5,0)
            for _ in range(256):
                if not cursor:
                    break
                if cursor==candidate:
                    child = send(0x112B,cursor,0)
                    if child and send(0x112A,child,0)==cursor:
                        item = cursor
                    break
                cursor = send(0x110A,6,cursor)
    if not item or send(0x112B,item,0)!=child:
        raise Clarify("Нет однозначной привязки узла.")
    if op=="select":
        send(0x110B,9,item)
    else:
        send(0x1102,2 if value else 1,item)


def change(ui,state,action,target,expect):
    tree,tools,menu,_ = state
    if action=="проверь":
        if not present(state,target):
            raise Clarify("Не найден ожидаемый элемент — "+target)
        return state
    ui.guard()
    ui.win.guard(True)
    if action in ("панель","меню"):
        disappear = expect.casefold().startswith("исчез ")
        name = expect[6:].strip() if disappear else expect
        if not name or present(state,name) != disappear:
            raise Clarify("Исходное состояние не позволяет проверить изменение.")
        if action=="меню":
            match = [k for k in menu if norm(k)==norm(target)]
            if len(match)!=1:
                raise Clarify("Неоднозначный путь меню.")
            vision57.Port.send(ui,match[0],menu[match[0]])
        else:
            ui.perform(one(tools,target),"invoke",None)
        return verify(ui,lambda s:present(s,name)!=disappear)
    op = "select" if action=="выбери" else "expand"
    value = action!="сверни"
    node = one(tree,target)
    if not ui.satisfied(node,op,value):
        tree_action(ui,node,op,value)
    return verify(ui,lambda s:ui.satisfied(one(s[0],target),op,value))


def execute(ui,folder,steps,confirmed,report):
    if (not isinstance(steps,list) or len(steps)>12 or
            any(a not in ACTIONS or (a!="проверь" and confirmed is not True)
                or not safe(t) or (a in ("панель","меню") and not safe(e)) for a,t,e in steps)):
        raise Clarify("Некорректное или неподтверждённое поручение.")
    identity = key(ui.identity())
    state = None if steps else read(ui)
    history = []
    for i,(action,target,expect) in enumerate(steps,1):
        report("running",f"Шаг {i}/{len(steps)} · {action} {target}")
        state = read(ui)
        if action=="исследуй":
            one(state[0],target)
            queue = [next(k for k in state[0] if norm(k)==norm(target))]
            opened = []
            while queue:
                ui.guard()
                current = queue.pop(0)
                node = one(state[0],current)
                mode = ui.pattern(node,"expand").CurrentExpandCollapseState
                if mode not in (0,1,3):
                    raise Clarify("Неизвестное состояние ветки.")
                if mode==0:
                    if len(opened)>=8:
                        raise Clarify("Лимит исследования. Укажите более узкую ветку.")
                    state = change(ui,state,"раскрой",current,"")
                    opened.append(current)
                if mode in (0,1):
                    children = [p for p in state[0] if p.rpartition("/")[0]==current]
                    if not children:
                        raise Clarify("Не видно дочерних разделов. Проверьте ветку.")
                    queue.extend(children)
            history.append(dict(branch=target, paths=[k for k in state[0] if norm(k).startswith(norm(target)+"/")]))
            for current in reversed(opened):
                state = change(ui,state,"сверни",current,"")
        else:
            state = change(ui,state,action,target,expect)
            history.append(dict(step=i,action=action,target=target,expected=expect))
    tree,tools,menu,_ = state
    data = dict(identity=identity,tree=list(tree),toolbar=list(tools),menu=list(menu),verified=history)
    path = folder/(identity+".json")
    if path.exists() and path.stat().st_size <= 8000000:
        old = json.loads(path.read_text("utf8"))
        if old.get("identity")==identity:
            data["branches"] = old.get("branches",{})
    for entry in history:
        if "branch" in entry:
            data.setdefault("branches",{})[entry["branch"]] = entry["paths"]
    save(ui,path,data)
    return (f"Проверено шагов {len(steps)} · дерево {len(tree)} · панель {len(tools)} · меню {len(menu)} · "
            +" / ".join(list(tree)[:4]+list(tools)[:4]+list(menu)[:3]))

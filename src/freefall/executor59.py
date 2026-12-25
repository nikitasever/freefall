"""Local goal planning over live, window-scoped evidence."""
import json
import re
import time
from . import sections58 as sec
from .map58 import Clarify, app_name, key, save
from .visual56 import norm, changed

VERBS = {"открой раздел":"section","перейди в раздел":"section","открой вкладку":"tab",
         "найди":"find","включи флажок":"on","выключи флажок":"off",
         "выполни команду":"command"}


def parse_goal(text):
    match = re.fullmatch(r'(?:фон )?цель в (?:"([^"]+)"|([\w.-]+))\s+(.+)',text.strip(),re.I)
    if not match:
        return
    body = match[3]
    confirmed = bool(re.search(r",? подтверждаю$",body,re.I))
    body = re.sub(r",? подтверждаю$","",body,flags=re.I)
    goals = []
    for part in re.split(r"\s*;\s*|,?\s+затем\s+",body,flags=re.I):
        verb = next((v for v in VERBS if part.casefold().startswith(v+" ")),None)
        if not verb:
            raise Clarify("Назовите раздел, вкладку, флажок или команду с проверяемым результатом.")
        target,_,expect = part[len(verb)+1:].partition(" -> ")
        goals.append([VERBS[verb],target.strip(' «»"'),expect.strip()])
    validate(goals,confirmed)
    return dict(app=app_name(match[1] or match[2]),op="goal",seconds=0,goals=goals,confirmed=confirmed)


def validate(goals,confirmed):
    if not isinstance(goals,list) or not 1<=len(goals)<=6:
        raise Clarify("Укажите от одной до шести целей.")
    for op,name,expect in goals:
        if op not in VERBS.values() or not sec.safe(name) or (op=="command")!=bool(expect) or (
                expect and (not sec.safe(expect) or "->" in expect)):
            raise Clarify("Для команды нужен результат через ->. Проверьте название цели.")
        if op!="find" and confirmed is not True:
            raise Clarify("Для управления фоновым окном добавьте «подтверждаю» в конце.")


def matches(paths,name):
    return [path for path in paths if norm(path)==norm(name) or
            norm(path).endswith("/"+norm(name))]


def unique(items):
    if len(items)>1:
        raise Clarify("Несколько совпадений. Уточните полный путь.")
    return items[0] if items else None


def apply_control(ui,node,pattern,value):
    # The classic UIA toggle provider can activate another process.
    # BM_CLICK is scoped to an enabled, same-process auto checkbox.
    hwnd = getattr(getattr(node,"element",None),"CurrentNativeWindowHandle",0)
    if pattern=="toggle" and hwnd and ui.win.gui.GetClassName(hwnd).casefold()=="button":
        import ctypes as ct
        win = ui.win
        if (win.pid(hwnd)!=win.proc.pid or not win.gui.IsChild(win.h,hwnd)
                or not win.gui.IsWindowEnabled(hwnd) or not win.gui.IsWindowVisible(hwnd)
                or win.gui.GetWindowLong(hwnd,-16)&15 != 3
                or node.element.CurrentName!=node.name
                or ui.pattern(node,"toggle").CurrentToggleState!=int(not value)):
            raise Clarify("Цель флажка изменилась или недоступна.")
        ui.guard()
        win.guard(True)
        result = ct.c_size_t()
        if not ct.windll.user32.SendMessageTimeoutW(ct.c_void_p(hwnd),0xF5,0,0,0x23,1200,ct.byref(result)):
            raise Clarify("Нет ответа флажка. Повтор отключён.")
        ui.guard()
    else:
        ui.perform(node,pattern,value)


class Planner:
    def __init__(self,ui,folder,report):
        self.ui,self.report = ui,report
        identity = key(ui.identity())+".json"
        self.path = folder/"goals59"/identity
        self.hints = []
        self.moves = 0
        self.deadline = time.monotonic()+90
        for path in (self.path,folder/"sections"/identity):
            if path.exists() and path.stat().st_size<=8000000:
                try:
                    data = json.loads(path.read_text("utf8"))
                    for paths in data.get("branches",{}).values():
                        self.hints.extend(p for p in paths if isinstance(p,str) and sec.safe(p))
                except (ValueError,TypeError,AttributeError,OSError):
                    continue

    def observe(self):
        self.ui.guard()
        if time.monotonic()>self.deadline:
            raise Clarify("Истекло время выполнения. Проверьте окно.")
        nodes,self.frame = self.ui.snapshot()
        self.nodes = [n for n in nodes if n.visible and sec.safe(n.name)]
        tree,tools = sec.paths(self.ui,nodes)
        menu = {k:v for k,v in self.ui.menu().items() if sec.safe(k)}
        self.state = tree,tools,menu,[n.name for n in self.nodes if n.role in (50000,50002,50011,50013,50019)]
        self.ui.guard()
        return tree

    def before(self,description):
        self.moves+=1
        if self.moves>24:
            raise Clarify("Достигнут предел действий.")
        self.report("running",f"Шаг {self.moves} · {description}")
        self.ui.guard()
        self.ui.win.guard(True)
        return self.frame

    def after(self,frame,box=None):
        self.observe()
        different = changed(frame,self.frame,box or (0,0,*frame.size))
        if not different:
            time.sleep(.2)
            self.observe()
            if not changed(frame,self.frame,box or (0,0,*frame.size)):
                raise Clarify("Windows сообщила об изменении, но изображение окна его не подтверждает.")
        self.report("running","Проверено по интерфейсу и снимку окна.")

    def tree_step(self,path,action):
        node = sec.one(self.state[0],path)
        selected = action=="выбери"
        op,value = ("select",True) if selected else ("expand",action=="раскрой")
        if self.ui.satisfied(node,op,value):
            return
        frame = self.before(action+" "+path)
        sec.change(self.ui,self.state,action,path,"")
        # Only count visible change in the target row or immediately below it.
        left,top,right,bottom = node.box
        self.after(frame,(0,top,frame.width,min(frame.height,bottom+max(8,bottom-top))))
        if not self.ui.satisfied(sec.one(self.state[0],path),op,value):
            raise Clarify("Раздел изменился после перехода.")

    def section(self,name):
        tree = self.state[0]
        route = matches(self.hints,name)
        def rank(p):
            return 0 if any(norm(q).startswith(norm(p)+"/") for q in route+[name]) else 1
        stack = []
        visited = set()
        while True:
            tree = self.state[0]
            target = unique(matches(tree,name))
            if target:
                self.tree_step(target,"выбери")
                if target not in self.hints:
                    self.hints.append(target)
                save(self.ui,self.path,dict(branches={"verified":self.hints[-128:]}))
                return target
            options = []
            for p in tree:
                if p in visited or (stack and not p.startswith(stack[-1]+"/")):
                    continue
                if "/" in name and not norm(name).startswith(norm(p)+"/"):
                    continue
                node = sec.one(tree,p)
                if self.ui.pattern(node,"expand").CurrentExpandCollapseState==0:
                    options.append(p)
            if options and len(visited)<9:
                path = min(options,key=rank)
                visited.add(path)
                self.tree_step(path,"раскрой")
                stack.append(path)
            elif stack:
                self.report("running","Цель не обнаружена в ветке. Меняю путь.")
                self.tree_step(stack.pop(),"сверни")
            else:
                raise Clarify("Раздел не найден в проверенных ветках. Укажите полный путь.")

    def control(self,op,name):
        role,pattern,value = (50019,"select",True) if op=="tab" else (50002,"toggle",op=="on")
        def current():
            node = unique([n for n in self.nodes if n.role==role and norm(n.name)==norm(name)])
            if not node:
                raise Clarify("Элемент не найден.")
            return node
        node = current()
        if not self.ui.satisfied(node,pattern,value):
            frame = self.before(name)
            apply_control(self.ui,node,pattern,value)
            for _ in range(6):
                time.sleep(.15)
                self.observe()
                if self.ui.satisfied(current(),pattern,value):
                    break
            else:
                raise Clarify("Изменение не подтверждено. Повтор отключён.")
            self.after(frame,node.box)
            if not self.ui.satisfied(current(),pattern,value):
                raise Clarify("Изменение не сохранилось.")
        return name

    def goal(self,op,name,expect):
        self.observe()
        tree,tools,menu,visible = self.state
        if op=="find":
            hits = matches([*tree,*tools,*menu],name)
            if not hits:
                hits = matches(visible,name)
            result = unique(hits)
            if not result:
                raise Clarify("Элемент не найден в текущем окне.")
            return result
        if op=="section":
            return self.section(name)
        if op=="command":
            choices = [(kind,k) for kind,group in (("панель",tools),("меню",menu))
                       for k in matches(group,name)]
            choice = unique(choices)
            if not choice:
                raise Clarify("Нет однозначной команды.")
            kind,path = choice
            frame = self.before(kind+" "+path)
            sec.change(self.ui,self.state,kind,path,expect)
            self.after(frame)
            absent = expect.casefold().startswith("исчез ")
            if sec.present(self.state,expect[6:] if absent else expect)==absent:
                raise Clarify("Ожидаемое состояние не сохранилось.")
            return path
        return self.control(op,name)


def execute(ui,folder,goals,confirmed,report):
    validate(goals,confirmed)
    planner = Planner(ui,folder,report)
    results = []
    for index,goal in enumerate(goals,1):
        report("running",f"Цель {index}/{len(goals)} · {goal[1]}")
        results.append(planner.goal(*goal))
        ui.guard()
    return f"Проверено целей {len(results)}, действий {planner.moves} · "+" · ".join(results)

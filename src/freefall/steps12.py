"""Local, bounded UI Automation plans. No screen data is used as instructions."""
import re
import time

from . import desktop10 as desk
from .voice_auto import Clarify

TITLES = {"field":"Заполнить в порядке доступности, с поиском вниз","tab":"Выбрать вкладку","item":"Выбрать пункт списка","expand":"Раскрыть узел",
          "collapse":"Свернуть узел","find":"Найти поле прокруткой вниз",
          "wait":"Дождаться поля","read":"Прочитать","write":"Заполнить пустое поле",
          "list":"Показать элементы","scroll":"Прокрутить","check":"Флажок"}
KINDS = {"field":50004,"tab":50019,"item":50007,"expand":50024,"collapse":50024,
         "find":50004,"wait":50004,"write":50004,"check":50002}
VERBS = {
    "tab":r"(?:выбери|открой|покажи) вкладку",
    "item":r"выбери (?:пункт списка|элемент списка)",
    "expand":r"(?:раскрой|разверни) (?:узел|ветку)",
    "collapse":r"сверни (?:узел|ветку)",
    "find":r"(?:найди|отыщи) поле",
    "wait":r"(?:дождись появления поля|дождись поля|жди поле)",
}
JOIN = r"\s*(?:;|(?:,\s*|\s+)(?:и\s+|а\s+)?(?:затем|потом|далее|после этого)\b[:, ]*)\s*"
FORM = r"заполни (?:форму|поля)[, :]+"
HELP = ("В окне 2 выбери вкладку Адрес, затем заполни форму Город: Казань; Улица: Мира. "
        "Для поиска скажите «найди поле Город», для ожидания — «дождись поля Город». "
        "До 10 шагов. Для нескольких окон разделите поручения словом «параллельно».")


def special(text):
    return bool(re.search(JOIN,text,re.I) or re.match(FORM,text,re.I) or
                any(re.match(v+r"\b",text,re.I) for v in VERBS.values()))


def parse(text):
    from .speech10 import local_action, validate, UNSAFE
    if UNSAFE.search(text) or desk.SECRET.search(text):
        raise Clarify("Исключите секреты, отрицания и внешние действия из плана.")
    plan=[]
    form=False
    for part in re.split(JOIN,text,flags=re.I):
        part=part.strip(" ,")
        if re.match(FORM,part,re.I):
            form=True
            part=re.sub("^"+FORM,"",part,flags=re.I)
        entries=[part]
        if form:
            entries=re.split(r",\s*|\s+и\s+(?=[^,:=]{1,60}(?:[:=]| равно ))",part,flags=re.I)
        for entry in entries:
            pair=re.fullmatch(r"([^:=,]{1,120}?)(?:\s*[:=]\s*|\s+равно\s+)(.+)",entry,re.I) if form else None
            if pair:
                cmd=("write",pair[1].strip(),pair[2].strip())
                validate("заполни поле "+entry,*cmd)
                cmd=("field",cmd[1],cmd[2])
            else:
                form=False
                cmd=None
                for op,verb in VERBS.items():
                    m=re.fullmatch(verb+r"\s+(.{1,120})",entry,re.I)
                    if m:
                        cmd=(op,m[1].strip(),"")
                        break
                if not cmd:
                    cmd=local_action(entry)
                    if not cmd or cmd[0] not in TITLES:
                        raise Clarify(HELP)
                    validate(entry,*cmd)
            op,label,value=cmd
            if (op in KINDS and not desk.norm(label)) or any(ord(c)<32 for c in label+value):
                raise Clarify("Назовите элемент однозначно.")
            if op in ("write","field") and any(a in ("write","field") and desk.norm(b)==desk.norm(label) for a,b,_ in plan):
                raise Clarify("Одно значение для каждого поля.")
            plan.append(cmd)
    if not 1<=len(plan)<=10:
        raise Clarify("Поддерживается от одного до десяти шагов.")
    return plan


def preview(plan):
    return "\n".join(f"{i}. {TITLES[op]} «{label}» {value}".strip()
                     for i,(op,label,value) in enumerate(plan,1))


def navigate(row,ui,op,guard):
    obj=row.obj
    def verify():
        guard()
        if (obj.CurrentIsPassword or obj.CurrentIsOffscreen or not obj.CurrentIsEnabled or
            obj.CurrentControlType!=row.kind or desk.norm(obj.CurrentName or "")!=desk.norm(row.label)):
            raise Clarify(desk.CHANGED)
    verify()
    if op in ("tab","item"):
        action=desk.pattern(obj,10010,ui.IUIAutomationSelectionItemPattern)
        checked=lambda: bool(action.CurrentIsSelected)
        change=action.Select
    else:
        action=desk.pattern(obj,10005,ui.IUIAutomationExpandCollapsePattern)
        expected=int(op=="expand")
        if action.CurrentExpandCollapseState not in (0,1):
            raise Clarify("Узел не поддерживает однозначное раскрытие.")
        checked=lambda: action.CurrentExpandCollapseState==expected
        change=action.Expand if expected else action.Collapse
    verify()
    if not checked():
        verify()
        change()
    from .speed355 import polls
    for wait in polls(.08,12):
        verify()
        if checked():
            return "Проверено."
        time.sleep(wait)
    verify()
    if checked():
        return "Проверено."
    raise Clarify("Новое состояние не подтверждено. Повтора не будет.")


def execute(plan,scan,ui,guard,report):
    if not 1<=len(plan)<=10:
        raise Clarify(HELP)
    results=[]
    pending=list(plan)
    scrolls=0
    point=getattr(report,"point42",None)
    def frame():
        from .windows7 import capture
        guard()
        image=capture(guard.target.hwnd,full=True)
        guard()
        return image
    if point:
        from .proof46 import reconcile
        reconcile(point,scan,ui,guard,frame)
        state=point.start(frame())
        pending=state.get("remaining",pending)
        results=state.get("results",results)
        scrolls=state.get("scrolls",0)
    def scroll(rows):
        if point:point.before()
        desk.perform(rows,ui,"scroll","","вниз",guard)
        if point:guard.after_input()
    for i in range(len(results)+1,len(plan)+1):
        op,label,value=pending[0]
        try:
            guard()
            if op=="field":
                # Only reorder consecutive form entries, never cross a navigation barrier.
                block=[]
                for action in pending:
                    if action[0]!="field":
                        break
                    block.append(action)
                for _ in range(20):
                    visible=[desk.norm(r.label) for r in scan() if r.kind==50004]
                    guard()
                    if any(visible.count(desk.norm(a[1]))>1 for a in block):
                        raise Clarify("Несколько полей с одинаковой подписью.")
                    ready=next((a for a in block if desk.norm(a[1]) in visible),None)
                    if ready:
                        pending.remove(ready)
                        op,label,value="write",ready[1],ready[2]
                        break
                    if scrolls>=8:
                        raise Clarify("Остались недоступные поля. Достигнут предел прокрутки.")
                    report("running","Ищу поля ниже: "+", ".join(a[1] for a in block))
                    time.sleep(.25)
                    rows=scan()
                    guard()
                    if any(r.kind==50004 and desk.norm(r.label)==desk.norm(a[1]) for r in rows for a in block):
                        continue
                    scroll(rows)
                    scrolls+=1
                else:
                    raise Clarify("Форма нестабильна.")
            else:
                pending.pop(0)
            report("running",f"Шаг {i}/{len(plan)} · {TITLES[op]} {label}")
            attempts=0
            deadline=time.monotonic()+(6 if op=="wait" else 1.2)
            while True:
                guard()
                rows=scan()
                guard()
                if op in ("scroll","list"):
                    break
                kinds=(50004,50020,50030) if op=="read" else (KINDS[op],)
                matches=[r for r in rows if r.kind in kinds and desk.norm(r.label)==desk.norm(label)]
                if len(matches)>1:
                    raise Clarify("Найдено несколько одноимённых элементов.")
                if matches:
                    row=matches[0]
                    break
                if op=="find" and attempts<8:
                    scroll(rows)
                    attempts+=1
                elif op=="find" or time.monotonic()>=deadline:
                    raise Clarify("Элемент не найден: "+label)
                time.sleep(.12)
            if point and op not in ("find","wait","list","read"):
                from .proof46 import before
                before(point,rows,ui,op,label,value,pending,results,scrolls)
            if op in ("find","wait"):
                result="Поле найдено: "+label
            elif op in ("tab","item","expand","collapse"):
                result=navigate(row,ui,op,guard)
            elif op=="write" and desk.pattern(row.obj,10002,ui.IUIAutomationValuePattern).CurrentValue==value:
                result="Значение уже совпадает."
            else:
                result=desk.perform(rows,ui,op,label,value,guard)
            if point:guard.after_input()
            guard()
            results.append(f"{i}. {label} · {result}")
            if point:
                guard.after_input()
                if desk.SECRET.search(result):raise Clarify("Конфиденциальный результат не сохранён.")
                point.commit(frame(),remaining=pending,results=results,scrolls=scrolls,count=i)
            report("running",results[-1])
        except Exception as exc:
            reason=str(exc) if isinstance(exc,Clarify) else "Проверьте состояние окна."
            raise Clarify(f"Остановлено на шаге {i}/{len(plan)}. {reason} Ранее выполненные действия сохранены.") from exc
    return "\n".join(results)[:3200]

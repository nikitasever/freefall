"""Named local canvas workflows. Saved text is never dispatched as an OS command."""
import copy
import re
from . import objects31 as art
from .learn20 import NAME,SECRET,digest
from .voice_auto import Clarify

TYPES={"цепочку":"chain","фразу":"phrase","шаблон":"template"}
HELP=("Запомни цепочку Рассвет из 2 правок · Повтори цепочку Рассвет · "
      "Запомни фразу Заря как перекрась солнце в красный · Примени фразу Заря · "
      "Запомни шаблон Лето · Открой шаблон Лето · Покажи память · Забудь цепочку Рассвет")


class Memory:
    def __init__(self,s):
        self.s=s
        self.lib=s.library
        self.live=s.scenes
        self.history={}
        self.suggested=set()

    def active(self):
        if self.lib.error:
            return False
        with self.lib.db() as db:
            return self.lib.enabled(db)

    def note(self,c,steps):
        if not self.active() or any(len(x)>240 or SECRET.search(x) for x in steps):
            self.history.pop(c,None)
            return
        last,old=self.history.get(c,(-1,[]))
        self.history={k:v for k,v in self.history.items() if k in self.live.open.values()}
        recent=((old if last==c.rev-1 else [])+steps)[-12:]
        self.history[c]=(c.rev,recent)
        if len(steps)==1:
            for n in range(min(6,len(recent)//2),1,-1):
                key=digest(recent[-n:])
                if recent[-n:]==recent[-2*n:-n] and key not in self.suggested:
                    self.suggested.add(key)
                    self.s.notify("notice",message=f"Повторяются {n} шага. Можно сказать «Запомни цепочку Стиль из {n} правок».")
                    break

    def current(self):
        c=self.live.current
        if not c:
            raise Clarify("Сначала выберите живой холст.")
        return c

    def summary(self):
        lines=[self.lib.summary()]
        if hasattr(self.s,"adaptive"):lines.append(self.s.adaptive.summary())
        with self.lib.db() as db:
            rows=db.execute("SELECT kind,k,hits FROM skills WHERE kind IN ('chain','phrase','template') ORDER BY stamp DESC").fetchall()
        for label,kind in TYPES.items():
            names=[v["name"]+f" ({hits})" for k,key,hits in rows if k==kind and (v:=self.lib.get(k,key))]
            if names:
                lines.append({"phrase":"Фразы","chain":"Цепочки","template":"Шаблоны"}[kind]+" · "+", ".join(names))
        return "\n".join(lines)

    def handle(self,text):
        t=art.norm(text)
        if t in ("/memory33","помощь по памяти"):
            return HELP
        if t=="покажи память":
            return self.summary()
        if t in ("выключи обучение","включи обучение"):
            return self.s.skill("/learn-off" if t.startswith("вы") else "/learn-on")
        if t=="забудь маршруты окон":
            with self.lib.db() as db:
                db.execute("DELETE FROM skills WHERE kind='route'")
                db.execute("UPDATE settings SET epoch=epoch+1")
                self.lib.epoch=db.execute("SELECT epoch FROM settings").fetchone()[0]
            self.history.clear()
            return "Память маршрутов окон очищена. Поправки вкладок сохранены."
        if t.startswith("моя команда "):
            t="примени фразу "+t.removeprefix("моя команда ")
        m=re.fullmatch(r"(запомни|исправь|покажи|повтори|примени|забудь|открой) (цепочку|фразу|шаблон) (.+)",t)
        if not m:
            return None
        verb,label,body=m.groups()
        kind=TYPES[label]
        save=verb in ("запомни","исправь")
        if not self.active():
            raise Clarify("Память отключена или недоступна.")
        if SECRET.search(body):
            raise Clarify("Не сохраняю секретные данные.")
        name=body
        if save and kind=="chain":
            spec=re.fullmatch(r"(.+?) из (?:последних )?(.+?) прав(?:ки|ок|ку)",body)
            if not spec:
                raise Clarify(HELP)
            forms="одной двух трех четырех пяти шести семи восьми девяти десяти одиннадцати двенадцати".split()
            name,count=spec[1],forms.index(spec[2])+1 if spec[2] in forms else art.number(spec[2])
        if save and kind=="phrase":
            spec=re.fullmatch(r"(.+?)[, ]+как (.{1,240})",body)
            if not spec:
                raise Clarify(HELP)
            name,command=spec.groups()
        name=name.strip()
        if not re.fullmatch(NAME,name):
            raise Clarify("Нужно короткое название до 48 знаков.")
        key=digest(name)
        value=self.lib.get(kind,key)
        if save:
            if bool(value)!=(verb=="исправь"):
                raise Clarify("Для нового имени скажите «Запомни», для замены — «Исправь».")
            c=self.current()
            value={"name":name}
            if kind=="chain":
                rev,steps=self.history.get(c,(-1,[]))
                if rev!=c.rev or not 1<=count<=len(steps):
                    raise Clarify("Недостаточно последовательных локальных правок на этом холсте.")
                value["steps"]=steps[-count:]
            elif kind=="phrase":
                if command=="последнюю правку":
                    rev,steps=self.history.get(c,(-1,[]))
                    if rev!=c.rev or not steps:
                        raise Clarify("Нет последней локальной правки.")
                    command=steps[-1]
                else:
                    art.edit(c.items,command)
                value["steps"]=[command]
            else:
                if not c.items:
                    raise Clarify("Пустой холст.")
                value["items"]=art.validate(c.items)
            if not self.lib.write(kind,key,value):
                raise Clarify("Память недоступна.")
            return "Сохранил "+label+" «"+name+"»."
        if not value:
            raise Clarify("Нет записи «"+name+"».")
        if verb=="забудь":
            if not self.lib.write(kind,key,None):
                raise Clarify("Не удалось удалить запись.")
            return "Удалена запись «"+name+"»."
        if verb=="покажи":
            return name+" · "+(art.listing(value["items"]) if kind=="template" else " → ".join(value["steps"]))
        if kind=="template":
            items=art.validate(copy.deepcopy(value["items"]))
            c=self.live.create()
            c.change(items)
        else:
            c=self.current()
            steps=value["steps"]
            if not isinstance(steps,list) or not 1<=len(steps)<=12:
                raise Clarify("Недопустимая цепочка.")
            items=c.items
            for step in steps:
                items=art.edit(items,step)
            c.change(items)
            self.note(c,steps)
        self.live.refresh(c)
        self.lib.hit(kind,key)
        return f"Холст {c.n} · {name} · "+art.listing(c.items)

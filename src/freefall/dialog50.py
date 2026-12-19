"""Bounded local follow-ups for active file jobs. Never executes a model reply."""
import re,time
from .voice_auto import Clarify

WORDS="ноль один два три четыре пять шесть семь восемь девять десять".split()
NUM=r"(?:\d{1,5}|"+"|".join(WORDS[1:])+")"
APPS={"документе":"document","таблице":"spreadsheet","заметке":"notes","рисунке":"png","pdf":"pdf"}
TARGET=rf"(?:в (?:задаче (?:номер )?{NUM}|{'|'.join(APPS)})|задач[ау] (?:номер )?{NUM})"
SEP=rf"(?:\s*[,;]\s*(?:(?:а|и) )?|\s+(?:а|и) )(?={TARGET}\b)"
def number(s):return int(s) if s.isdecimal() else WORDS.index(s)

def clauses(text):
    both=re.fullmatch(rf"(?:измени |уточни )?(?:в задачах|задачи) (?:номер )?({NUM}) и (?:номер )?({NUM})[,: —]+(.+)",text,re.I)
    if both:return [(number(n),both[3]) for n in both.group(1,2)]
    parts=re.split(SEP,text,flags=re.I)
    result=[]
    for part in parts:
        m=re.fullmatch(rf"({TARGET})[,: —]+(.+)",part,re.I)
        if not m:return []
        name=m[1].lower().split()[-1]
        result.append((name if name in APPS else number(name),m[2].strip()))
    return result if len(parts)>1 or text.lower().startswith("в задаче ") else []

class Follow:
    def __init__(self,clock=time.monotonic):
        self.clock=clock
        self.reset()

    def reset(self):
        self.pending=None
        self.last=()
        self.until=0

    def apply(self,talk,items,bindings=None):
        s=talk.s
        bindings=dict(bindings or {})
        active={e.number:e for e in s.files.entries.values() if e.state in ("running","queued") and e.job["app"] in APPS.values()}
        resolved=[]
        for i,(ref,body) in enumerate(items):
            candidates=[n for n,e in active.items() if (ref==n or e.job["app"]==APPS.get(ref))]
            if i in bindings:
                candidates=[n for n in candidates if n==bindings[i]]
            if not candidates:raise Clarify("Цель недоступна. Повторите правки с актуальными номерами.")
            if len(candidates)>1:
                self.pending=(items,bindings,i,tuple(candidates),self.clock()+30)
                talk.say(f"Какую задачу изменить в {ref}? Назовите номер из списка "+", ".join(map(str,candidates))+". Пока ничего не изменено.")
                return
            n=candidates[0]
            bindings[i]=n
            resolved.append((n,body))
        if len(set(n for n,_ in resolved))!=len(resolved):raise Clarify("Назовите разные задачи.")
        s.files.amend_many(resolved)
        self.last=tuple(n for n,_ in resolved)
        self.until=self.clock()+60
        talk.choice=None
        talk.say("Правки приняты для задач "+", ".join(map(str,self.last))+".")

    def handle(self,talk,text):
        if talk.s.dialog.draft:
            self.reset()
            return False
        low=text.lower()
        pending,self.pending=self.pending,None
        if pending:
            items,bindings,i,allowed,expiry=pending
            if low in ("отмена","не надо","забудь"):
                talk.say("Правки отменены.")
                return True
            pick=re.fullmatch(rf"(?:(?:номер|задача|задачу) )?({NUM})",low)
            if pick:
                n=number(pick[1])
                if self.clock()>=expiry or n not in allowed:raise Clarify("Повторите правки с нужными номерами.")
                bindings[i]=n
                self.apply(talk,items,bindings)
                return True
        follow=re.fullmatch(r"(?:в тех же задачах|для тех же задач|в обеих|в той же задаче|в первой из них|во второй из них)[,: —]+(.+)",text,re.I)
        if follow:
            ids=self.last
            if (not ids or self.clock()>=self.until or (low.startswith("в той") and len(ids)!=1)
                or (low.startswith(("в обеих","во второй","в первой")) and len(ids)!=2)):
                raise Clarify("Уточните номера задач.")
            if low.startswith("в первой"):ids=ids[:1]
            if low.startswith("во второй"):ids=ids[1:]
            items=[(n,follow[1]) for n in ids]
        else:
            items=clauses(text)
            if not items:
                if re.match(r"^(?:в задачах|(?:измени |уточни )?задачи) ",low) or (re.match(TARGET,low) and re.search(SEP,low)):
                    raise Clarify("Укажите номера и правки для каждой задачи.")
                return False
        if len(items)>6 or any(not b.strip() for _,b in items):raise Clarify("Уточните до шести задач за раз.")
        self.apply(talk,items)
        return True

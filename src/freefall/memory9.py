"""Explicit, user-scoped preferences. Never store transcripts, frames or executable commands."""
import json
import os
import re
import tempfile
from pathlib import Path

from .recovery import protect
from .voice_auto import Clarify
from .windows7 import BROWSERS

LABEL = r"[\w][\w -]{0,59}"
OPTIONS = {"браузер": BROWSERS, "режим": ("быстрый","обычный","экономный"),
           "стиль": ("кратко","подробно","списком")}
HELP = "Например, «Запомни браузер Chrome», «Запомни режим экономный» или «Запомни замену прайс на цены»."


def valid(key, value):
    if not isinstance(value, str):
        return False
    if key in OPTIONS:
        return value in OPTIONS[key]
    return (key.startswith("замена ") and re.fullmatch(LABEL, key[7:]) and
            re.fullmatch(LABEL, value) and key[7:] != value.casefold()
            and not re.search(r"парол|секрет|токен|password|api key|\d{7}", key+" "+value, re.I))


class Preferences:
    def __init__(self, directory):
        self.path = Path(directory) / "preferences-v9.dat"
        self.values = {}
        self.damaged = False
        if self.path.is_file():
            try:
                if self.path.stat().st_size > 65536:
                    raise ValueError
                stored = json.loads(protect(self.path.read_bytes(), decrypt=True))
                if not isinstance(stored,dict) or len(stored)>50 or not all(valid(k,v) for k,v in stored.items()):
                    raise ValueError
                self.values = stored
            except (OSError,ValueError,TypeError,RecursionError):
                self.damaged = True

    def save(self, data):
        if self.damaged:
            raise Clarify("Память повреждена. Для сброса введите /forget-all.")
        if len(data)>50:
            raise Clarify("Лимит памяти — 50 записей. Удалите ненужные.")
        blob = protect(json.dumps(data, ensure_ascii=False).encode())
        self.path.parent.mkdir(exist_ok=True,parents=True,mode=0o700)
        with tempfile.NamedTemporaryFile(dir=self.path.parent,delete=False) as f:
            tmp=Path(f.name)
            try:
                f.write(blob)
                f.flush()
                os.fsync(f.fileno())
            except Exception:
                f.close()
                tmp.unlink(missing_ok=True)
                raise
        try:
            os.replace(tmp,self.path)
        finally:
            tmp.unlink(missing_ok=True)
        self.values=data

    def remember(self, key, value):
        if not valid(key,value):
            raise Clarify("Сохраните короткую замену без секретных данных. "+HELP)
        self.save({**self.values,key:value})
        return f"Запомнил: {key} → {value}"

    def command(self, raw, names, last=None):
        text = " ".join(raw.strip().rstrip(".!?").split())
        low = text.casefold()
        if raw == "/forget-all":
            self.path.unlink(missing_ok=True)
            self.damaged=False
            self.values={}
            return "Постоянные настройки и замены удалены."
        if low in ("что ты помнишь","покажи память","/memory"):
            if self.damaged:
                raise Clarify("Память недоступна. Для сброса введите /forget-all.")
            return " · ".join(f"{k} → {v}" for k,v in sorted(self.values.items())) or "Память пуста."
        if low in ("запомни поправку","запомни исправление"):
            if not last:
                raise Clarify("Нет недавней поправки для поиска или наблюдения.")
            return self.remember("замена "+last[0].casefold(),last[1])
        m=re.fullmatch(r"запомни[,:]? (браузер|стиль|режим) (.+)", low)
        if m:
            key,value=m.groups()
            return self.remember(key, names.get(value,value) if key=="браузер" else value)
        m=re.fullmatch(rf"запомни[,:]? (?:замену|исправление) ({LABEL}?) (?:на|→) ({LABEL})",text,re.I)
        if m:
            return self.remember("замена "+m[1].casefold(),m[2])
        m=re.fullmatch(r"забудь (браузер|стиль|режим|замену .+)",low)
        if m:
            key=m[1].replace("замену ","замена ",1)
            if key not in self.values:
                raise Clarify("Этой записи нет в памяти.")
            self.save({k:v for k,v in self.values.items() if k!=key})
            return "Запись удалена."
        if re.match(r"^(запомни|забудь|покажи память|что ты помнишь)\b",low):
            raise Clarify(HELP)
        return None

    def correct(self, goal):
        pairs={k[7:]:v for k,v in self.values.items() if k.startswith("замена ")}
        if not pairs:
            return goal
        words="|".join(re.escape(k) for k in sorted(pairs,key=len,reverse=True))
        return re.sub(r"(?<!\w)(?:"+words+r")(?!\w)",lambda m:pairs.get(m[0].casefold(),m[0]),goal,flags=re.I)

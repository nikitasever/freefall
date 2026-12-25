"""Plan independent background requests. Only original user text can reach workers."""
import asyncio
import json
import re
from collections import deque

from .live.agent import voiced
from .providers.base import Message

APPS = {
    "notes": ("notepad", "notepad++"),
    "calculator": ("calculatorapp", "calculator", "calc"),
    "browser": ("chrome", "msedge", "firefox", "opera", "brave"),
    "document": ("winword", "wordpad"),
    "spreadsheet": ("excel",),
    "presentation": ("powerpnt",),
    "editor": ("code",),
    "files": ("explorer",),
}
# If a user names a target explicitly, do not silently substitute another program.
NAMED = {
    r"блокнот\w*|notepad": ("notepad",),
    r"калькулятор\w*|calculator": APPS["calculator"],
    r"хром\w*|chrome": ("chrome",),
    r"edge|эдж\w*": ("msedge",),
    r"firefox|файрфокс\w*": ("firefox",),
    r"эксел\w*|excel": ("excel",),
    r"ворд\w*|word": ("winword",),
    r"powerpoint": ("powerpnt",),
    r"проводник\w*": ("explorer",),
    r"paint|пейнт\w*": (),
}
PROMPT = """Route a spoken request into independent tasks. Only output JSON:
{"jobs":[{"app":"notes","text":"exact original clause"}]}
Use png for new drawings saved to file. Infer suitable roles from the task:
%s. For a specifically named app use its exact listed executable stem instead of a role.
Use calculator for Windows Calculator. Use notes for an unspecified notes app.
Keep the original language, punctuation inside clauses, modifiers, quotes and spelling.
Cover the entire input in order, omitting only separators between tasks. Keep dictated
content together. Never invent, rewrite or execute commands. For ambiguous, dependent,
conditional, negated, unsupported or non-command speech return {"jobs":[]}.""" % json.dumps(APPS)
GAP = re.compile(r"(?:[\s,.;!?—–]|\b(?:и|а|ещё|еще|параллельно|одновременно|and|also)\b)*", re.I)
DEPENDENT = re.compile(r"\b(?:не|если|затем|потом|после|сначала|когда|оттуда|результат|then|after|if|don't|not)\b", re.I)


class Clarify(ValueError):
    pass


def worker_error(exc: Exception) -> str:
    if isinstance(exc, Clarify):
        return str(exc)
    if isinstance(exc, ModuleNotFoundError) and exc.name and all(
        part.isidentifier() for part in exc.name.split(".")
    ):
        return f"ModuleNotFoundError: {exc.name}"
    return type(exc).__name__


def validate(text, raw, targets):
    raw = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", raw)
    data = json.loads(raw)
    jobs = data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(jobs, list) or not 1 <= len(jobs) <= 9:
        raise Clarify("Назовите независимые задачи и приложения точнее.")
    stems = {stem for names in APPS.values() for stem in names}
    resolved = []
    pos = 0
    for job in jobs:
        if not isinstance(job, dict) or set(job) != {"app", "text"}:
            raise Clarify("Некорректный план.")
        app, clause = job["app"], job["text"]
        if not isinstance(clause, str) or not clause.strip() or not isinstance(app, str):
            raise Clarify("Пустое задание.")
        start = text.find(clause, pos)
        if start < 0 or not GAP.fullmatch(text[pos:start]) or (not pos and text[:start].strip()):
            raise Clarify("Не удалось точно разделить фразу. Повторите по частям.")
        if clause.count('"') % 2 or clause.count("«") != clause.count("»") or clause.count("“") != clause.count("”"):
            raise Clarify("Не удалось выделить цитату.")
        pos = start + len(clause)
        unquoted = re.sub(r'«[^»]*»|"[^"]*"|“[^”]*”', "", clause.lower())
        explicit = [names for pattern, names in NAMED.items()
                    if re.search(r"\b(?:в|во|через|in|using)\s+(?:" + pattern + r")\b", unquoted)]
        if app == "png" and explicit:
            raise Clarify("Для фонового рисунка попросите создать PNG без указания приложения.")
        if app == "png":
            key = "png"
        else:
            names = APPS.get(app, (app,) if app in stems else ())
            if app in APPS["calculator"]:
                names = APPS["calculator"]
            filenames = {n + ".exe" for n in names if all(n in allowed for allowed in explicit)}
            keys = {t["key"] for t in targets if t["app"].lower() in filenames}
            if len(keys) != 1:
                raise Clarify(f"Для {app[:32]} нужно одно открытое приложение. Проверьте Target и перезапустите Auto.")
            key = keys.pop()
        resolved.append({"key": key, "text": clause})
    if not re.fullmatch(r"[\s.,;!?]*", text[pos:]) or len({j["key"] for j in resolved}) > 3:
        raise Clarify("Дайте до трёх независимых задач без дополнительных условий.")
    return resolved


async def plan(provider, text, targets):
    if not text.strip() or len(text) > 4000 or DEPENDENT.search(text):
        raise Clarify("Сформулируйте независимые задания без условий и отрицаний.")
    messages = [Message("system", PROMPT), Message("user", text)]
    raw = "".join([part async for part in provider.stream(messages, max_tokens=2500)])
    return validate(text, raw, targets)


class Segmenter:
    """30 ms frames. Keep onset, tolerate pauses, discard overlong turns whole."""
    def __init__(self, end_frames=38):
        self.end_frames=end_frames
        self.pre = deque(maxlen=12)
        self.frames = []
        self.speech = self.quiet = 0
        self.overflow = False

    def feed(self, pcm):
        active = voiced(pcm)
        self.quiet = 0 if active else self.quiet + 1
        if not self.frames:
            self.pre.append(pcm)
            self.speech = self.speech + 1 if active else 0
            if self.speech >= 3:
                self.frames = list(self.pre)
            return
        self.speech += int(active)
        if len(self.frames) >= 1000:
            self.overflow = True
        else:
            self.frames.append(pcm)
        if self.quiet >= self.end_frames:
            clip = b"" if self.overflow else b"".join(self.frames) if self.speech >= 7 else None
            self.__init__(self.end_frames)
            return clip

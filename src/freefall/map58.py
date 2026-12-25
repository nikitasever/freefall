"""Read-only, local discovery. Observed state changes are not executable edges."""
import hashlib
import json
import os
import re
import time
import uuid
from collections import Counter
from pathlib import Path

from . import visual56, vision57
from .desktop10 import BLOCKED, SECRET
from .voice_auto import Clarify

ROLES = {50000:"button", 50002:"check", 50003:"combo", 50004:"edit", 50008:"list",
         50009:"menu", 50010:"menubar", 50011:"item", 50013:"radio", 50014:"scroll",
         50015:"slider", 50018:"tabbar", 50019:"tab", 50021:"toolbar", 50023:"tree",
         50030:"document", 50031:"split", 50032:"window", 50033:"pane"}
LABELS = {"button", "check", "radio", "item", "split", "toolbar", "menubar"}
ALIASES = {"блокнот":"notepad", "paint":"mspaint", "пейнт":"mspaint", "проводник":"explorer"}
PATTERNS = ("Invoke", "Toggle", "SelectionItem", "ExpandCollapse", "Scroll", "RangeValue", "Value")


def app_name(raw):
    name = raw.strip().casefold()
    if not name.endswith(".exe"):
        name = ALIASES.get(name, name) + ".exe"
    if not re.fullmatch(r"[\w-][\w .-]{0,80}\.exe", name) or name[:-4].strip() in BLOCKED:
        raise Clarify("Цель недоступна для изучения.")
    return name


def parse(text):
    from .executor59 import parse_goal
    goal = parse_goal(text)
    if goal:
        return dict(map58=goal)

    from .sections58 import parse_steps
    spec = parse_steps(text)
    if spec:
        return dict(map58=spec)

    route = re.fullmatch(r'(исследуй разделы|маршрут к разделу [«"]?([^»"]{1,64}?)[»"]? в|перейди в раздел [«"]?([^»"]{1,64}?)[»"]? в) (?:"([^"]+)"|«([^»]+)»|([\w.-]+))(,? подтверждаю)?', text.strip(), re.I)
    if route:
        op = "plan" if route[2] else "go" if route[3] else "explore"
        if op != "plan" and not route[7]:
            raise Clarify("Будут переключены вкладки фонового окна. Добавьте в конце «подтверждаю».")
        return dict(map58=dict(app=app_name(route[4] or route[5] or route[6]), op=op,
                               seconds=0, destination=route[2] or route[3], confirmed=bool(route[7])))

    find = re.fullmatch(r'(?:фон(?:ом)? )?(?:где|найди) (кнопк[ау]|пункт|элемент) [«"]?([^"«»\n]{1,80}?)[»"]? в (?:"([^"]+)"|«([^»]+)»|([\w.-]+))', text.strip(), re.I)
    if find:
        return dict(map58=dict(app=app_name(find[3] or find[4] or find[5]),
                               op="find", seconds=0, query=find[2].strip(), kind=find[1].casefold()))

    current = re.fullmatch(r"(?:фон(?:ом)? )?изучи (?:эту программу|это приложение|активное окно)(?: (\d{1,2}) секунд[уы]?)?", text.strip(), re.I)
    if current:
        from .desktop10 import catalog
        import win32gui
        hwnd = win32gui.GetForegroundWindow()
        hits = [t for t in catalog() if t.hwnd == hwnd]
        if len(hits) != 1 or hits[0].app.casefold() in {"python", "pythonw"}:
            raise Clarify("Не удалось определить приложение. Назовите его явно.")
        seconds = int(current[1] or 0)
        if seconds > 60:
            raise Clarify("Лимит изучения 60 секунд.")
        return dict(map58=dict(app=app_name(hits[0].app), op="scan", seconds=seconds, hwnd=hwnd))
    m = re.fullmatch(r'(?:фон(?:ом)? )?(изучи(?: программу| приложение)?|карта(?: программы)?) '
                     r'(?:"([^"]+)"|«([^»]+)»|([\w.-]+))(?: (\d{1,3}) (?:с|секунд[уы]?))?', text.strip(), re.I)
    if not m:
        return None
    verb = m[1].casefold()
    op = "scan" if verb.startswith("изучи") else "show"
    seconds = int(m[5] or 0)
    if m[5] and (op != "scan" or not 1 <= seconds <= 60):
        raise Clarify("Длительность изучения от 1 до 60 секунд.")
    return dict(map58=dict(app=app_name(m[2] or m[3] or m[4]), op=op, seconds=seconds))


class Reader(visual56.UI):
    def guard(self):
        if not self.alive():
            raise InterruptedError
        w = self.win
        w.guard(False)
        if not self.focus or w.gui.GetForegroundWindow() != self.focus or w.gui.GetWindowRect(w.h) != self.bounds:
            raise Clarify("Изменился фокус или положение окна. Повторите изучение.")

    def menu(self):
        self.h = self.win.h
        return vision57.Port.menu(self)

    def identity(self):
        exe = Path(self.win.identity[0])
        st = exe.stat()
        return [str(exe), st.st_size, st.st_mtime_ns, self.win.identity[1]]

    def patterns(self, node):
        found = []
        for name in PATTERNS:
            prop = getattr(self.win.ui, "UIA_Is" + name + "PatternAvailablePropertyId")
            if node.element.GetCurrentPropertyValue(prop):
                found.append(name)
        return found


def key(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:24]


def describe(reader, snapshot=None):
    nodes, frame = snapshot or reader.snapshot()
    controls = []
    for n in nodes:
        role = ROLES.get(n.role)
        if not role or not n.visible or SECRET.search(n.name + " " + n.aid):
            continue
        name = " ".join(n.name.split()) if role in LABELS else ""
        if len(name) > 80 or re.search(r"[@\\/]|https?:|\d{6}", name, re.I):
            name = ""
        patterns = reader.patterns(n)
        if not patterns and role in ("pane", "window"):
            continue
        controls.append(dict(role=role, label=name, id=key([role,n.aid,name]), box=list(n.box),
                             patterns=patterns, source="uia"))
        if len(controls) % 25 == 0:
            reader.guard()
    ids = Counter(c["id"] for c in controls)
    for c in controls:
        c["ambiguous"] = ids[c["id"]] > 1
    # Pixel-only hints cannot authorize actions.
    hints = []
    for kind, box in vision57.regions(frame):
        x, y = (box[0]+box[2])/2, (box[1]+box[3])/2
        if not any(l <= x < r and t <= y < b for l,t,r,b in (c["box"] for c in controls)):
            hints.append(dict(role=kind, box=list(box), source="visual", verified=False))
    reader.guard()
    menu = sorted(name for name in reader.menu()
                  if len(name) <= 120 and not SECRET.search(name)
                  and not re.search(r"[@\\:]|\d{6}|\.\w{2,5}$", name))[:256]
    if not controls and not hints and not menu:
        raise Clarify("Доступных элементов или контуров не найдено.")
    signature = sorted((c["id"],c["patterns"]) for c in controls)
    return key([signature or hints, menu]), dict(size=list(frame.size), controls=controls, hints=hints, menu=menu)


def locate(data, query, kind="элемент"):
    def norm(text):
        return " ".join(text.casefold().replace("ё","е").split()).rstrip(".…")
    target = norm(query)
    if not target:
        raise Clarify("Назовите элемент.")
    def matches(view):
        hits = []
        for c in view["controls"]:
            if kind.startswith("кнопк") and c["role"] not in ("button","split"):
                continue
            if kind == "пункт" and c["role"] != "item":
                continue
            if c["label"] and norm(c["label"]) == target:
                l,t,r,b = c["box"]
                x,y = view["size"]
                col = max(0,min(2, 3*(l+r)//(2*x)))
                row = max(0,min(2, 3*(t+b)//(2*y)))
                place = (("слева вверху","сверху по центру","справа вверху"),
                         ("слева","по центру","справа"),
                         ("слева внизу","снизу по центру","справа внизу"))[row][col]
                hits.append(c["label"] + " — " + place)
        for path in view["menu"]:
            if not kind.startswith("кнопк") and target in (norm(path),norm(path.split("/")[-1])):
                hits.append("меню " + path.replace("/", " → "))
        return hits
    current = data["current"]
    found = matches(data["states"][current])
    if len(found)>1:
        return f"Совпадений {len(found)}. Уточните цель. " + " · ".join(found[:4])
    if found:
        return found[0]
    if any(matches(view) for k,view in data["states"].items() if k != current):
        return "Элемент встречался раньше, сейчас отсутствует. Проверьте другой раздел."
    return "Элемент с такой подписью не найден в карте приложения."


def learn(reader, app, folder, seconds, report, query=None, kind="элемент"):
    identity = key(reader.identity())
    path = folder / (identity + ".json")
    data = dict(schema=58, app=app, identity=identity, states={}, observations=[])
    if path.exists():
        try:
            if path.stat().st_size > 8000000:
                raise ValueError
            data = json.loads(path.read_text(encoding="utf8"))
            if (data["schema"] != 58 or data["identity"] != identity or data["app"] != app
                    or not isinstance(data["states"], dict) or not isinstance(data["observations"], list)):
                raise ValueError
        except (ValueError, KeyError, TypeError) as exc:
            raise Clarify("Карта повреждена. Исходный файл сохранён.") from exc
    previous = None
    end = time.monotonic() + seconds
    while True:
        reader.guard()
        state, view = describe(reader)
        if previous != state and previous is not None:
            data["observations"].append([previous, state])
            data["observations"] = data["observations"][-256:]
        states = data["states"]
        states.pop(state, None)
        states[state] = view
        if len(states) > 32:
            del states[next(iter(states))]
        data["current"] = previous = state
        report("running", f"Состояний {len(states)} · элементов {len(view['controls'])} · контуров {len(view['hints'])}")
        if time.monotonic() >= end:
            break
        time.sleep(min(.6, max(0, end-time.monotonic())))
    data["observations"] = [[a,b] for a,b in data["observations"] if a in states and b in states]
    result = locate(data, query, kind) if query else summary(data)
    save(reader, path, data)
    return result


def save(reader, path, data):
    folder = path.parent
    payload = json.dumps(data, ensure_ascii=False, separators=(",",":")).encode()
    if len(payload) > 8000000:
        raise Clarify("Карта слишком велика. Предыдущая версия сохранена.")
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / (uuid.uuid4().hex + ".tmp")
    try:
        tmp.write_bytes(payload)
        reader.guard()
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def summary(data):
    view = data["states"][data["current"]]
    names = [c["label"] for c in view["controls"] if c["label"] and not c["ambiguous"]]
    return (f"{data['app']} · состояний {len(data['states'])} · UIA {len(view['controls'])} · "
            f"контуров {len(view['hints'])} · меню {len(view['menu'])} · " + " / ".join((names + view["menu"])[:8]))


def run(app, op, seconds, root, alive, report, hwnd=None, query=None, kind="элемент", destination=None, confirmed=False, steps=None, goals=None, binding=None, app_provider=None, channel=None):
    app = app_name(app)
    if op == "find" and isinstance(query,str) and 0 < len(query.strip()) <= 80 and seconds == 0:
        op = "scan"
    elif query is not None:
        raise Clarify("Некорректный запрос поиска.")
    if type(seconds) is not int or not 0 <= seconds <= 60 or op not in ("scan","show","explore","plan","go","sections","goal","uia","sight"):
        raise Clarify("Некорректная команда карты.")
    if not alive():
        raise InterruptedError
    if op in ("uia","sight") and (not binding or confirmed is not True or seconds):
        raise Clarify("Не подтверждён план окна.")
    folder = root / "Maps58" / key(app)
    if op == "show":
        paths = [p for p in folder.glob("*.json") if re.fullmatch("[0-9a-f]{24}.json",p.name)]
        if not paths:
            raise Clarify("Сначала изучите приложение.")
        path = max(paths, key=lambda p:p.stat().st_mtime_ns)
        try:
            if path.stat().st_size > 8000000:
                raise ValueError
            data = json.loads(path.read_text(encoding="utf8"))
            if data["app"] != app or data["schema"] != 58 or data["identity"] != path.stem:
                raise ValueError
            return summary(data)
        except (KeyError, TypeError, ValueError, OSError) as exc:
            raise Clarify("Не удалось прочитать карту.") from exc
    import pythoncom
    pythoncom.CoInitialize()
    try:
        reader = Reader(app, alive, binding[0]) if binding else Reader(app, alive)
        if hwnd is not None and (reader.win.h != hwnd or reader.focus != hwnd):
            raise Clarify("Активное окно изменилось.")
        if binding is not None:
            from .gemini59 import check_window
            check_window(reader,binding)
        if op=="sight" and binding:
            from .sight59 import execute
            return execute(reader,steps,destination,confirmed,report)
        if op=="uia" and binding:
            from .universal59 import execute
            return execute(reader,steps,destination,confirmed,report)
        if op=="goal" and app_provider and binding:
            from .apps59 import execute
            if channel and app=="mspaint.exe" and confirmed and goals[0][0] in ("mouse","color","resume","reference"):
                from .along59 import Gate
                reader.paint_gate=Gate(channel)
                try:
                    return execute(reader,app,goals,confirmed,report,app_provider)
                finally:
                    reader.paint_gate.release()
            return execute(reader,app,goals,confirmed,report,app_provider)
        if op == "goal":
            from .executor59 import execute
            return execute(reader, folder, goals, confirmed, report)
        if op == "sections":
            from .sections58 import execute
            return execute(reader, folder / "sections", steps, confirmed, report)
        if op in ("explore","plan","go"):
            from .routes58 import navigate
            return navigate(reader, folder / "routes", op, destination, confirmed, report)
        return learn(reader, app, folder, seconds, report, query, kind)
    except (Clarify, InterruptedError):
        raise
    except Exception as exc:
        if op in ("explore","go","plan","sections","goal","uia","sight"):
            raise Clarify(f"Маршрут не подтверждён. Проверьте окно · {type(exc).__name__}") from exc
        raise Clarify(f"Карта не сохранена · {type(exc).__name__}") from exc
    finally:
        pythoncom.CoUninitialize()

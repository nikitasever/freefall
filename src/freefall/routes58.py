"""Verified selection-only routes. Never replay arbitrary recorded input."""
import json
import re
import time
from collections import deque

from .map58 import Clarify, SECRET, describe, key, save


def label(name):
    return " ".join(name.casefold().split())


def inspect(reader):
    reader.guard()
    snapshot = reader.snapshot()
    tabs = {}
    selected = []
    for node in snapshot[0]:
        if node.role != 50019 or not node.visible:
            continue
        name = label(node.name)
        if (not name or len(name)>64 or name in tabs or SECRET.search(name)
                or re.search(r"[@\\/:]|\d{6}|\.\w{2,5}$", name)):
            raise Clarify("Неоднозначные или закрытые для изучения вкладки.")
        tabs[name] = node
        if reader.satisfied(node, "select", None):
            selected.append(name)
    if not 2 <= len(tabs) <= 8 or len(selected) != 1:
        raise Clarify("Нужна одна группа из 2–8 видимых вкладок с одним выбранным разделом.")
    # Compare visible UIA structure without recomputing visual contours on every poll.
    signature = key(sorted((n.role, n.aid, n.name if n.role in (50000,50002,50013,50031) else "")
                           for n in snapshot[0] if n.visible))
    reader.guard()
    return selected[0], tabs, signature, snapshot


def shortest(edges, start, end):
    queue = deque([[start]])
    seen = {start}
    while queue:
        path = queue.popleft()
        if path[-1] == end:
            return path
        for a,b in edges:
            if a == path[-1] and b not in seen:
                seen.add(b)
                queue.append(path + [b])
    raise Clarify("Нет проверенного маршрута. Повторите исследование.")


def navigate(reader, folder, op, destination, confirmed, report):
    if op not in ("explore","plan","go") or (op != "plan" and confirmed is not True):
        raise Clarify("Нет подтверждения переключения вкладок.")
    if op != "plan":
        reader.win.guard(True)
    ident = key(reader.identity())
    path = folder / (ident + ".json")
    start, tabs, sig, view = inspect(reader)
    names = list(tabs)
    data = dict(identity=ident, names=names, edges=[], pages={})
    if op == "explore":
        data["pages"][start] = dict(signature=sig, view=describe(reader, view)[1])
        order = [start] + [n for n in names if n != start] + [start]
    else:
        if not path.exists() or path.stat().st_size > 8000000:
            raise Clarify("Сначала исследуйте разделы.")
        data = json.loads(path.read_text("utf8"))
        if (data["identity"] != ident or names != data["names"]
                or data["pages"][start]["signature"] != sig
                or any(a not in names or b not in names for a,b in data["edges"])):
            raise Clarify("Интерфейс изменился. Повторите исследование.")
        order = shortest(data["edges"], start, label(destination))
        if op == "plan":
            return "Проверенный маршрут — " + " → ".join(order)
    for source, target in zip(order, order[1:]):
        report("running", f"Проверяю переход {source} → {target}")
        active, nodes, current, _ = inspect(reader)
        if active != source or list(nodes) != names or current != data["pages"][source]["signature"]:
            raise Clarify("Исходный раздел изменился. Маршрут остановлен.")
        reader.guard()
        reader.win.guard(True)
        reader.perform(nodes[target], "select", None)
        deadline = time.monotonic() + 3
        previous = None
        while True:
            reader.guard()
            time.sleep(.15)
            active, nodes, current, view = inspect(reader)
            if list(nodes) != names or active not in (source, target):
                raise Clarify("Неожиданный раздел. Проверьте окно.")
            expected = data["pages"].get(target)
            if active == target and (not expected or current == expected["signature"]):
                if current == previous:
                    break
                previous = current
            else:
                previous = None
            if time.monotonic() >= deadline:
                raise Clarify("Переход не подтверждён. Проверьте текущую вкладку.")
        if op == "explore":
            data["pages"][target] = dict(signature=current, view=describe(reader, view)[1])
            data["edges"].append([source,target])
    reader.guard()
    if op == "explore":
        save(reader, path, data)
        return "Проверены переходы с возвратом — " + " → ".join(order)
    return "Выбран раздел " + order[-1]

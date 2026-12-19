"""One private VirtualBox shared folder per guest. Only high-level requests cross it."""
import asyncio
import json
import os
from pathlib import Path
import re
import time
import uuid

from .voice_auto import Clarify

BASE = Path(__file__).resolve().parents[2] / "VMs"
NAME = re.compile(r"[\w][\w +.()-]{0,47}")
TOKEN = re.compile("[0-9a-f]{32}")


def put(path, data):
    tmp = path.with_suffix("." + uuid.uuid4().hex)
    try:
        with tmp.open("x", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(.015)
    finally:
        tmp.unlink(missing_ok=True)


def get(path):
    try:
        if path.is_symlink() or path.stat().st_size > 128000:
            return {}
        with path.open(encoding="utf-8") as f:
            data = json.loads(f.read(128001))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def fresh(obj, seconds=10):
    stamp = obj.get("time")
    return type(stamp) in (float, int) and abs(time.time()-stamp) < seconds


def slots(base=BASE):
    result = {}
    seen = set()
    for i in range(1, 7):
        folder = base / str(i)
        if folder.is_symlink():
            continue
        data = get(folder / "ready.json")
        apps = data.get("apps")
        session = data.get("session")
        if (fresh(data) and isinstance(session, str) and TOKEN.fullmatch(session)
                and isinstance(apps, list) and 1 <= len(apps) <= 64
                and all(isinstance(a, str) and NAME.fullmatch(a) for a in apps)
                and session not in seen):
            seen.add(session)
            result[folder] = data
    return result


def catalog(base=BASE):
    return sorted({a for d in slots(base).values() for a in d["apps"]})


def valid_request(req, session, apps):
    if any(key in req for key in ("token", "resume", "recovery")):
        if (req.get("recovery") != 3 or type(req.get("resume")) is not bool
                or not isinstance(req.get("token"), str) or not TOKEN.fullmatch(req["token"])):
            return False
    return (fresh(req, 5) and req.get("session") == session
            and isinstance(req.get("id"), str) and TOKEN.fullmatch(req["id"])
            and req.get("app") in apps and isinstance(req.get("text"), str)
            and 0 < len(req["text"]) <= 4000 and isinstance(req.get("context"), list)
            and len(req["context"]) <= 12 and all(isinstance(s, str) and len(s) <= 6000 for s in req["context"]))


class Paused(Clarify):
    """Retry only after user-requested reconciliation with the original VM."""


class Guests:
    def __init__(self, base=BASE, results=None):
        self.results = results
        self.base = base
        self.busy = set()

    async def perform(self, job, context, on_step=None, *, token=None, slot=None, pin=None):
        app = job["query"]
        end = time.monotonic() + 150
        unavailable = Paused if token else Clarify
        if token and (not TOKEN.fullmatch(token) or pin is None):
            raise Clarify("Неверный идентификатор восстановления.")
        while True:
            candidates = [(p, d) for p,d in slots(self.base).items() if app in d["apps"]
                          and (slot is None or p.name == str(slot))
                          and (not token or d.get("recovery") == 3)
                          and (self.results is None or d.get("delivery") == 1)]
            if not candidates:
                raise unavailable(f"Нет готовой VM для {app}. Проверьте версию гостя и разрешения.")
            for folder, info in candidates:
                if folder in self.busy or info.get("idle") is not True:
                    continue
                lock = folder / "active.lock"
                try:
                    if slot and lock.is_file() and not lock.is_symlink() and lock.stat().st_size == 32:
                        # Only reclaim our own stale lock, never another operation's.
                        if lock.read_bytes() == token.encode() and not fresh(get(folder/"lease.json"), 5):
                            lock.unlink()
                    with lock.open("x") as f:
                        f.write(token or uuid.uuid4().hex)
                except OSError:
                    if on_step:
                        on_step(f"VM {folder.name} недоступна, проверяю другие VM")
                    continue
                break
            else:
                if time.monotonic() > end or all(d.get("idle") is True and p not in self.busy for p,d in candidates):
                    raise unavailable("Виртуальные машины заняты или заблокированы.")
                await asyncio.sleep(.35)
                continue
            break
        self.busy.add(folder)
        ident = uuid.uuid4().hex
        session = info["session"]
        request = folder / "request.json"
        lease = folder / "lease.json"
        answer = folder / "answer.json"
        try:
            payload = dict(id=ident, session=session, app=app, text=job["text"],
                           context=context, time=time.time())
            if token:
                if slot is None:
                    pin(int(folder.name))
                payload.update(token=token, resume=slot is not None, recovery=3)
                if self.results is not None:
                    payload["delivery"] = 1
            put(lease, dict(id=ident, time=time.time()))
            put(request, payload)
            last = time.monotonic()
            previous = ""
            while True:
                await asyncio.sleep(.25)
                response = get(answer)
                if response.get("id") == ident and response.get("session") == session:
                    message = response.get("message")
                    if not isinstance(message, str):
                        raise Clarify("Неверный ответ виртуальной машины.")
                    label = f"VM {folder.name} / {app}: {message[:1400]}"
                    if token and response.get("paused") is True:
                        raise Paused(label)
                    if response.get("ok") is not True:
                        raise Clarify(label)
                    if self.results is not None and token:
                        from .delivery import receive
                        label += receive(folder, ident, token, response.get("files"), self.results)
                    return message[:6000], label
                state = get(folder / "ready.json")
                if not fresh(state) or state.get("session") != session:
                    raise unavailable("Связь с виртуальной машиной потеряна.")
                step = state.get("step")
                if on_step and state.get("current") == ident and isinstance(step,str) and step != previous:
                    previous = step
                    on_step(f"VM {folder.name} / {step[:120]}")
                if time.monotonic()-last > 1:
                    put(lease, dict(id=ident, time=time.time()))
                    last = time.monotonic()
        finally:
            self.busy.discard(folder)
            staged = [folder / f"out-{ident}-{i}.bin" for i in range(8)]
            for p in (lease, request, answer, *staged, lock):
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass

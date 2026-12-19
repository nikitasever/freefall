"""One atomic snapshot per installation. Separate queues for isolated files and VM sessions."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from .isolated import Entry, check
from .voice_auto import Clarify


def protect(data, decrypt=False):
    """Windows DPAPI, user scope, no UI. Never fall back to plaintext on Windows."""
    if os.name != "nt":
        return data

    class Blob(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint32), ("ptr", ctypes.c_void_p)]

    source = ctypes.create_string_buffer(data)
    raw = Blob(len(data), ctypes.addressof(source))
    out = Blob()
    api = ctypes.WinDLL("crypt32", use_last_error=True)
    fn = api.CryptUnprotectData if decrypt else api.CryptProtectData
    if not fn(ctypes.byref(raw), None, None, None, None, 1, ctypes.byref(out)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(out.ptr, out.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(out.ptr))


class Journal:
    def __init__(self, root, provider, directory=None, *, vm_only=False):
        self.vm_only = vm_only
        base = directory or Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local/state") / "Freefall"
        base.mkdir(mode=0o700, parents=True, exist_ok=True)
        key = hashlib.sha256(os.path.normcase(str(root.resolve())).encode()).hexdigest()[:24]
        self.path = base / (key + (".vm.queue" if vm_only else ".queue"))
        self.profile = hashlib.sha256(provider.encode()).hexdigest()
        self.lock = self.path.with_suffix(".lock").open("a+b")
        try:
            if os.name == "nt":
                import msvcrt
                self.lock.seek(0)
                msvcrt.locking(self.lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.lock.close()
            raise Clarify("Другой процесс уже использует очередь Freefall.") from None

    def close(self):
        self.lock.close()

    def clear(self):
        self.path.unlink(missing_ok=True)

    def save(self, pool):
        records = []
        blocked = set()
        for e in sorted(pool.entries.values(), key=lambda e: e.number):
            if (e.task and e.task.cancelling() and e.state!="paused" and not e.replacement) or any(d.number in blocked for d in e.deps):
                blocked.add(e.number)
                continue
            if (e.job["app"] == "vm") != self.vm_only:
                raise ValueError("Wrong recovery mode")
            inputs = [d.result[:6000] if d.state == "done" else d.number for d in e.deps]
            records.append([e.number, e.replacement or e.job, inputs, e.output_id, e.slot])
        if not records:
            self.clear()
            return
        paused={e.number for e in pool.entries.values() if e.state=="paused" and not self.vm_only}
        if paused:
            records=[row+[row[0] in paused] for row in records]
        data = protect(json.dumps([3 if paused else 2, self.profile, records], ensure_ascii=False).encode())
        with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as f:
            tmp = Path(f.name)
            try:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
                f.close()
                os.replace(tmp, self.path)
            finally:
                f.close()
                tmp.unlink(missing_ok=True)

    def restore(self, pool):
        if pool.entries or pool.seq:
            raise Clarify("Восстановление возможно только в новой сессии.")
        if not self.path.exists():
            raise Clarify("Нет сохранённых заданий.")
        entries = {}
        try:
            version, profile, records = json.loads(protect(self.path.read_bytes(), True))
            if version not in (1, 2, 3) or (self.vm_only and version != 2) or not 1 <= len(records) <= 36:
                raise ValueError
            if profile != self.profile:
                raise Clarify("Для восстановления выберите прежний Provider.")
            for row in records:
                paused=False
                if version==3:
                    *row,paused=row
                    if type(paused)!=bool:
                        raise ValueError
                number, job, inputs, token, slot = row if version >= 2 else [*row, None]
                if slot is not None and (not self.vm_only or type(slot) is not int or not 1 <= slot <= 6):
                    raise ValueError
                if type(number) is not int or number <= max(entries, default=0):
                    raise ValueError
                if (job["app"] == "vm") != self.vm_only or not re.fullmatch("[0-9a-f]{32}", token):
                    raise ValueError
                if len(inputs) != len(job["after"]) or len(inputs) > 66:
                    raise ValueError
                # Check the job with equivalent earlier dependencies; saved inputs
                # refer to global task numbers, not original batch-local positions.
                check([dict(app="notes", text="_", after=[], query=""),
                       dict(job, after=[1] * len(inputs))])
                deps = []
                for item in inputs:
                    if type(item) is int:
                        deps.append(entries[item])
                    elif isinstance(item, str) and len(item) <= 6000:
                        deps.append(Entry(0, {}, [], False, "done", item))
                    else:
                        raise ValueError
                entries[number] = Entry(number, job, deps, bool(re.search(r"\b(срочно|urgent)\b", job["text"], re.I)), output_id=token, slot=slot,state="paused" if paused else "queued")
        except Clarify:
            raise
        except (ValueError, KeyError, TypeError, OSError, AttributeError):
            raise Clarify("Не удалось прочитать очередь. Для удаления введите /discard.") from None
        pool.entries.update(entries)
        pool.seq = max(entries)
        for e in entries.values():
            pool.update(e, e.state, e.job["text"])
        pool.pump()

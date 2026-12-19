"""Private guest receipts. Never deserialize paths or process identity from the share."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time

from .recovery import protect
from .vm_pool import TOKEN, Paused
from .voice_auto import Clarify


class Receipt:
    def __init__(self, directory, req, path, provider):
        token = req["token"]
        if not isinstance(token, str) or not TOKEN.fullmatch(token):
            raise Clarify("Неверный номер операции.")
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.file = directory / (token + ".step")
        binding = json.dumps([req["app"], str(path), provider, req["text"], req["context"]])
        signature = hashlib.sha256(binding.encode()).hexdigest()
        self.data = dict(signature=signature, phase="new", history=[], step=0)
        if self.file.exists():
            try:
                self.data = json.loads(protect(self.file.read_bytes(), True))
            except (ValueError, OSError):
                raise Paused("Запись VM недоступна. Проверьте профиль.") from None
            if self.data.get("signature") != signature:
                raise Paused("Изменились приложение, провайдер или данные задачи.")
        elif req.get("resume"):
            raise Paused("В этой VM нет записи задания. Проверьте машину и результат вручную.")

    def save(self, **changes):
        snapshot = dict(self.data, **changes)
        raw = protect(json.dumps(snapshot, ensure_ascii=False).encode())
        with tempfile.NamedTemporaryFile(dir=self.file.parent, delete=False) as f:
            tmp = Path(f.name)
            try:
                f.write(raw)
                f.flush()
                os.fsync(f.fileno())
                f.close()
                os.replace(tmp, self.file)
            finally:
                f.close()
                tmp.unlink(missing_ok=True)
        self.data = snapshot


def expire(directory):
    if directory.exists():
        for path in directory.glob("*.step"):
            try:
                if TOKEN.fullmatch(path.stem) and time.time() - path.stat().st_mtime > 7*86400:
                    path.unlink()
            except OSError:
                continue

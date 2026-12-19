"""Bounded transfer from a job-specific guest output directory. Never open imports."""
import hashlib
from pathlib import Path
import re
import stat
import tempfile
import zipfile

from .vm_pool import TOKEN, Paused

LIMIT = 25 * 1024 * 1024
COUNT = 8
FORMATS = {".png", ".jpg", ".jpeg", ".txt", ".pdf", ".docx", ".xlsx", ".pptx"}


def regular(path, directory=False):
    st = path.lstat()
    if getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return False
    if directory:
        return stat.S_ISDIR(st.st_mode)
    return stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and 0 < st.st_size <= LIMIT


def checked_copy(source, dest):
    if not regular(source):
        raise Paused("Нужен обычный файл до 25 МиБ без ссылок.")
    digest = hashlib.sha256()
    size = 0
    with source.open("rb") as src, dest.open("xb") as out:
        while chunk := src.read(256 * 1024):
            size += len(chunk)
            if size > LIMIT:
                raise Paused("Превышен размер файла.")
            out.write(chunk)
            digest.update(chunk)
    if not size or source.stat().st_size != size:
        raise Paused("Файл ещё записывается.")
    return size, digest.hexdigest()


def validate_type(path, suffix):
    with path.open("rb") as f:
        header = f.read(12)
    if suffix in (".docx", ".xlsx", ".pptx"):
        part = {".docx":"word/document.xml", ".xlsx":"xl/workbook.xml",
                ".pptx":"ppt/presentation.xml"}[suffix]
        try:
            with zipfile.ZipFile(path) as archive:
                names = archive.namelist()
                if (header.startswith(b"PK\x03\x04") and part in names and "[Content_Types].xml" in names
                        and not any("vbaproject" in s.lower() for s in names)):
                    return
        except zipfile.BadZipFile:
            pass
    elif suffix == ".txt":
        try:
            if b"\0" not in header and path.read_text("utf-8-sig").strip():
                return
        except UnicodeError:
            pass
    elif suffix in FORMATS and header.startswith({
            ".png": b"\x89PNG\r\n\x1a\n", ".jpg": b"\xff\xd8\xff",
            ".jpeg": b"\xff\xd8\xff", ".pdf": b"%PDF-"}[suffix]):
        return
    raise Paused("Формат готового файла не подтверждён.")


def stage(directory, share, ident):
    if not regular(directory, True):
        raise Paused("Неверная папка вывода VM.")
    manifest = []
    total = 0
    for path in sorted(directory.iterdir()):
        suffix = path.suffix.lower()
        if path.name.startswith(("~$", ".~lock.")) or suffix not in FORMATS:
            continue
        if len(manifest) >= COUNT:
            raise Paused("Не более восьми результатов за задание.")
        dest = share / f"out-{ident}-{len(manifest)}.bin"
        size, digest = checked_copy(path, dest)
        total += size
        if total > LIMIT:
            raise Paused("Общий размер результатов превышает 25 МиБ.")
        validate_type(dest, suffix)
        manifest.append(dict(ext=suffix, size=size, sha256=digest))
    return manifest


def receive(share, ident, token, manifest, root):
    if not TOKEN.fullmatch(ident) or not TOKEN.fullmatch(token):
        raise Paused("Неверный номер передачи.")
    if not isinstance(manifest, list) or len(manifest) > COUNT:
        raise Paused("Неверный список результатов.")
    if not manifest:
        return ""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    folder = root / ("vm-" + token)
    total = 0
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        pending = Path(tmp)/"pending"
        pending.mkdir()
        for i, item in enumerate(manifest):
            if (not isinstance(item, dict) or type(item.get("size")) is not int or
                    not isinstance(item.get("ext"), str) or item["ext"] not in FORMATS or
                    not isinstance(item.get("sha256"), str) or not re.fullmatch("[a-f0-9]{64}", item["sha256"])):
                raise Paused("Неверные данные файла VM.")
            total += item["size"]
            if not 0 < item["size"] <= LIMIT or total > LIMIT:
                raise Paused("Превышен лимит передачи VM.")
            out = pending / (str(i+1) + item["ext"])
            size, digest = checked_copy(share / f"out-{ident}-{i}.bin", out)
            if (size, digest) != (item["size"], item["sha256"]):
                raise Paused("Не совпала контрольная сумма файла VM.")
            validate_type(out, item["ext"])
        if folder.exists():
            if not regular(folder, True):
                raise Paused("Неверная папка назначения.")
            for out in pending.iterdir():
                old = folder / out.name
                if not old.exists() or not regular(old) or old.read_bytes() != out.read_bytes():
                    raise Paused("В Results уже есть другой результат.")
        else:
            pending.rename(folder)
    return f" · Results/{folder.name} ({len(manifest)})"

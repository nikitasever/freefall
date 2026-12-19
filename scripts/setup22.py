"""Per-user installation, local update channel and rollback. Embedded CPython 3.12."""
import hashlib
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import uuid
import zipfile

HOME = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Freefall53"
STATE = "installation.json"
PY = Path("runtime/python.exe")


def read_state(home):
    path = home / STATE
    return json.loads(path.read_text("utf8")) if path.exists() else {}


def commit(home, state):
    tmp = home / (uuid.uuid4().hex + ".tmp")
    tmp.write_text(json.dumps(state), encoding="utf8")
    tmp.replace(home / STATE)


def unpack(file, target, expected=None):
    with zipfile.ZipFile(file) as z:
        if len(z.infolist()) > 14000 or sum(i.file_size for i in z.infolist()) > 550_000_000:
            raise ValueError("Слишком большой пакет")
        import re
        roots=[n.split("/")[0] for n in z.namelist() if re.fullmatch(r"Freefall-v[0-9]{2,3}/BUILD.txt",n)]
        if len(roots)!=1:
            raise ValueError("Нет единственного корня сборки")
        root=roots[0]
        build = int(z.read(root+"/BUILD.txt"))
        if build < 1 or (expected is not None and build != expected):
            raise ValueError("Номер сборки не совпадает")
        names = set()
        for item in z.infolist():
            parts = item.filename.removesuffix("/").split("/")
            if len(parts) < 2 or parts[0] != root or any(
                not p or p.endswith((" ", ".")) or "\\" in p or ":" in p or
                Path(p).is_reserved() for p in parts
            ) or parts[1].casefold() in (".venv", "results"):
                raise ValueError("Недопустимый путь в архиве")
            if parts[1].casefold() == "photos":
                if item.is_dir() and len(parts) == 2:
                    continue
                raise ValueError("В пакете не должно быть личных фото")
            path = target.joinpath(*parts[1:])
            if str(path).casefold() in names:
                raise ValueError("Повтор файла в архиве")
            names.add(str(path).casefold())
            if not item.is_dir():
                path.parent.mkdir(parents=True, exist_ok=True)
                with z.open(item) as src, path.open("xb") as dst:
                    shutil.copyfileobj(src, dst)
        for required in ("scripts/start-local.ps1", "scripts/setup22.py",
                         "clients/target/release/freefall-windows.exe", "pyproject.toml"):
            if not (target / required).is_file():
                raise ValueError("Отсутствует " + required)
        return build


def run(folder, *args):
    with (folder / "setup.log").open("ab") as log:
        env = os.environ.copy()
        env.pop("PYTHONPATH", None)
        env["PYTHONUTF8"] = "1"
        env["PIP_RETRIES"] = "2"
        env["PIP_TIMEOUT"] = "20"
        subprocess.run(args, cwd=folder, env=env, check=True, timeout=900,
                       stdout=log, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)


def verify_tree(source,dest=None):
    import re
    manifest=source/"files35.json"
    files=json.loads(manifest.read_text("utf8"))
    if not isinstance(files,dict) or not {"BUILD.txt","runtime/python.exe","scripts/setup22.py","scripts/start-local.ps1"}<=files.keys():
        raise ValueError("Неполный каталог установки")
    for name,expected in files.items():
        parts=name.split("/")
        if any(not p or p.endswith((" ",".")) or "\\" in p or ":" in p or Path(p).is_reserved() for p in parts) or parts[0].lower() in ("results","photos",".venv"):
            raise ValueError("Недопустимый путь")
        f=source.joinpath(*parts)
        if not f.resolve().is_relative_to(source.resolve()) or not re.fullmatch("[a-f0-9]{64}",expected):
            raise ValueError(name)
        if dest:
            target=dest.joinpath(*parts)
            target.parent.mkdir(parents=True,exist_ok=True)
            with f.open("rb") as src,target.open("xb") as dst:
                shutil.copyfileobj(src,dst)
            f=target
        with f.open("rb") as stream:
            if hashlib.file_digest(stream,"sha256").hexdigest()!=expected:
                raise ValueError("Повреждён файл "+name)
    if dest:
        shutil.copyfile(manifest,dest/manifest.name)
    elif any(p.is_file() and p!=manifest and p.relative_to(source).as_posix() not in files for p in source.rglob("*")):
        raise ValueError("Лишний файл в обновлении")
    return int(((dest or source)/"BUILD.txt").read_text())


def prepare(folder,report):
    import _winapi
    home=folder.parent.parent
    for name in ("Photos","Results"):
        (home/name).mkdir(exist_ok=True)
        _winapi.CreateJunction(str(home/name),str(folder/name))
    report("Проверяю встроенный Python, голосовые библиотеки и панель")
    run(folder,folder/PY,"-I","-X","utf8","scripts/check35.py")
    run(folder,"powershell.exe","-NoProfile","-ExecutionPolicy","Bypass","-File","scripts/start-local.ps1","-Check")


def install(home, archive, auto, report, expected=None):
    home.mkdir(parents=True, exist_ok=True)
    state = read_state(home)
    folder = home / "builds" / uuid.uuid4().hex
    folder.mkdir(parents=True)
    report("Распаковываю новую сборку")
    try:
        if isinstance(archive,Path) and archive.is_dir():
            version=verify_tree(archive,folder)
        else:
            version=unpack(archive,folder,expected)
            if version>=3501:
                verify_tree(folder)
        if expected is not None and version!=expected:
            raise ValueError("Неожиданный номер сборки")
        if version < state.get("version", 0):
            raise ValueError("Для возврата используйте кнопку отката")
        prepare(folder, report)
        (home / "Updates").mkdir(exist_ok=True)
        commit(home, dict(current=folder.name, version=version, auto=auto,
                          previous=state.get("current"), old_version=state.get("version")))
    except Exception:
        if (folder / "setup.log").exists():
            shutil.copyfile(folder / "setup.log", home / "last-error.log")
        shutil.rmtree(folder)
        raise


def rollback(home):
    state = read_state(home)
    old = state.get("previous")
    if not old or not (home / "builds" / old / PY).is_file():
        raise ValueError("Нет предыдущей установки")
    commit(home, dict(current=old, version=state["old_version"], auto=False,
                      previous=state["current"], old_version=state["version"]))


def update_message(build,checksum):
    import re
    if type(build) is not int or build<1 or not isinstance(checksum,str) or not re.fullmatch("[0-9a-f]{64}",checksum):
        raise ValueError("Неверные данные обновления")
    return f"Freefall/Windows/x64\n{build}\n{checksum}\n".encode("ascii")


def check_signature(home,info):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from cryptography.exceptions import InvalidSignature
    try:
        raw=bytes.fromhex((home/"publisher53.pub").read_text("ascii").strip())
        key=Ed25519PublicKey.from_public_bytes(raw)
        key.verify(bytes.fromhex(info["signature"]),update_message(info["build"],info["sha256"]))
    except (OSError,ValueError,TypeError,KeyError,InvalidSignature) as exc:
        raise ValueError("Нет доверенного ключа или неверная подпись обновления") from exc


def update(home, report):
    state = read_state(home)
    channel = home / "Updates"
    manifest = channel / "latest.json"
    if not state.get("auto") or not manifest.is_file():
        return False
    if manifest.stat().st_size>8192:raise ValueError("Слишком большой манифест")
    info = json.loads(manifest.read_text("utf8"))
    version = info["build"]
    if type(version) is not int or version <= state["version"]:
        return False
    if state["version"]>=5301 or version>=5301:
        check_signature(home,info)
    report("Проверяю обновление " + str(version))
    with (channel / f"Freefall-{version}.zip").open("rb") as f, tempfile.TemporaryFile() as copy:
        if os.fstat(f.fileno()).st_size > 200_000_000:
            raise ValueError("Пакет слишком большой")
        digest = hashlib.sha256()
        while block := f.read(1024 * 1024):
            digest.update(block)
            copy.write(block)
        if digest.hexdigest() != info["sha256"]:
            raise ValueError("SHA-256 не совпадает")
        copy.seek(0)
        install(home, copy, True, report, version)
    return True


def pending(home):
    state=read_state(home)
    if not state.get("auto"):
        return False
    try:
        path=home/"Updates/latest.json"
        if path.stat().st_size>8192:return False
        version=json.loads(path.read_text("utf8"))["build"]
        return type(version)==int and version>state["version"]
    except (OSError,ValueError,TypeError,KeyError):
        return False


def launch(home):
    folder = home / "builds" / read_state(home)["current"]
    env = dict(os.environ, FREEFALL_TIMINGS="1", FREEFALL_UNIFIED_START="1",
               FREEFALL_DIRECT_START="1", PYTHONUTF8="1")
    env.pop("PYTHONPATH", None)
    subprocess.Popen(["powershell.exe", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass",
                      "-File", str(folder / "scripts/start-local.ps1")],
                     env=env, cwd=folder, creationflags=subprocess.CREATE_NO_WINDOW)


def shortcuts(home):
    import win32com.client
    shell = win32com.client.Dispatch("WScript.Shell")
    folder = home / "builds" / read_state(home)["current"]
    for where, args, title in (("Desktop", "--launch", "Freefall v53"),
                               ("Programs", "--manage", "Freefall v53 - Управление"),
                               ("Programs", "--launch", "Freefall v53")):
        link = shell.CreateShortcut(str(Path(shell.SpecialFolders(where)) / (title + ".lnk")))
        link.TargetPath = str(Path(sys._base_executable).with_name("pythonw.exe"))
        link.Arguments = '-I "' + str(folder / "scripts/setup22.py") + '" ' + args
        link.WorkingDirectory = str(home)
        link.Save()


def gui(archive=None, opening=False):
    import tkinter as tk
    from tkinter import ttk, messagebox
    root = tk.Tk()
    root.title("Freefall  ·  v53")
    root.resizable(False, False)
    panel = ttk.Frame(root, padding=24)
    panel.pack()
    state = read_state(HOME)
    title = "Установка Freefall" if archive else "Freefall   ·   " + str(state.get("version", "v35"))
    ttk.Label(panel, text=title, font=("Segoe UI", 18, "bold")).pack(anchor="w")
    ttk.Label(panel, text=str(HOME), wraplength=460).pack(anchor="w", pady=8)
    auto = tk.BooleanVar(value=state.get("auto", False))
    check = ttk.Checkbutton(panel, text="При запуске обновлять из локальной папки Updates", variable=auto)
    check.pack(anchor="w")
    ttk.Label(panel, wraplength=460, text="Библиотеки уже в комплекте. Используйте только доверенные пакеты в Updates. Интернет для установки не требуется.").pack(anchor="w", pady=8)
    label = ttk.Label(panel, text="Готово к установке" if archive else "Управление установленной версией", wraplength=460)
    label.pack(anchor="w")
    bar = ttk.Progressbar(panel, mode="indeterminate", length=460)
    bar.pack(pady=14)
    row = ttk.Frame(panel)
    row.pack(fill="x")
    events = queue.Queue()

    def pin_key():
        from tkinter import filedialog
        name=filedialog.askopenfilename(title="Открытый ключ издателя Ed25519",filetypes=[("Public key","*.pub")])
        if not name:return
        try:
            path=Path(name)
            if path.stat().st_size>256:raise ValueError()
            raw=bytes.fromhex(path.read_text("ascii").strip())
            if len(raw)!=32:raise ValueError()
            fingerprint=hashlib.sha256(raw).hexdigest()
            if messagebox.askyesno("Ключ обновлений","Сверьте отпечаток с издателем по независимому каналу. Доверять этому ключу?\n"+fingerprint):
                HOME.mkdir(exist_ok=True,parents=True)
                staging=HOME/(uuid.uuid4().hex+".tmp")
                staging.write_text(raw.hex(),"ascii")
                staging.replace(HOME/"publisher53.pub")
                label.configure(text="Ключ обновлений сохранён")
        except (OSError,ValueError):
            messagebox.showerror("Freefall","Нужен открытый ключ Ed25519 в виде 64 шестнадцатеричных цифр.")
    def start(action):
        if auto.get() and not opening and action!="rollback" and not (HOME/"publisher53.pub").is_file():
            messagebox.showinfo("Freefall","Сначала выберите доверенный ключ или отключите автообновление.")
            return
        enabled = auto.get()
        for w in [check, *row.winfo_children()]:
            w.configure(state="disabled")
        root.protocol("WM_DELETE_WINDOW", lambda: None)
        bar.start()
        def work():
            try:
                if action == "install":
                    install(HOME, archive, enabled, events.put)
                    folder = HOME / "builds" / read_state(HOME)["current"]
                    run(folder, folder / PY, "-I", folder / "scripts/setup22.py", "--links")
                elif action == "rollback":
                    rollback(HOME)
                else:
                    if not opening:
                        commit(HOME, dict(read_state(HOME), auto=enabled))
                    changed=update(HOME, events.put)
                if action=="rollback" or (action=="update" and changed):
                    folder=HOME/"builds"/read_state(HOME)["current"]
                    run(folder,folder/PY,"-I",folder/"scripts/setup22.py","--links")
                events.put(True)
            except Exception as exc:
                events.put(exc)
        threading.Thread(target=work).start()
        root.after(800, poll)

    def poll():
        while not events.empty():
            item = events.get()
            if isinstance(item, str):
                label.configure(text=item)
                continue
            bar.stop()
            if item is True:
                if opening:
                    launch(HOME)
                elif messagebox.askyesno("Freefall", "Готово. Запустить Freefall?"):
                    launch(HOME)
            else:
                messagebox.showerror("Freefall", str(item) + "\nПроверьте журнал установки в папке Freefall53.")
                if opening:
                    launch(HOME)
            root.destroy()
            return
        root.after(800, poll)

    if opening:
        start("update")
    else:
        ttk.Button(row,text="Ключ обновлений",command=pin_key).pack(side="left")
        if state.get("previous"):
            ttk.Button(row, text="Откатить", command=lambda: start("rollback")).pack(side="left")
        ttk.Button(row, text="Установить" if archive else "Сохранить и проверить",
                   command=lambda: start("install" if archive else "update")).pack(side="right")
    root.mainloop()


if __name__ == "__main__":
    action = sys.argv[1]
    if action == "--links":
        shortcuts(HOME)
    elif action == "--launch":
        if pending(HOME):
            gui(opening=True)
        else:
            launch(HOME)
    elif action == "--local":
        gui(Path(__file__).resolve().parents[1])
    elif action == "--manage":
        gui()
    else:
        gui(Path(action))

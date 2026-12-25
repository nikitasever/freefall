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

HOME = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Freefall66"
STATE = "installation.json"
PY = Path("runtime/python.exe")


def english():
    try:return (HOME.parent/"Freefall/language.txt").read_text("utf-8-sig").strip()=="en"
    except OSError:
        if os.name!="nt":return False
        import locale
        return not (locale.getlocale()[0] or "").lower().startswith(("ru","russian"))

def tr(ru,en):return en if english() else ru

def read_state(home):
    path = home / STATE
    try:
        if path.exists():return json.loads(path.read_text("utf8"))
    except (ValueError,OSError):pass
    backup=home/"installation.previous.json"
    if backup.exists():return json.loads(backup.read_text("utf8"))
    if path.exists():raise ValueError("Invalid installation state")
    return {}


def commit(home, state):
    tmp = home / (uuid.uuid4().hex + ".tmp")
    tmp.write_text(json.dumps(state), encoding="utf8")
    if (home/STATE).is_file():
        try:
            prev=(home/STATE).read_bytes()
            json.loads(prev)
            backup=home/(uuid.uuid4().hex+".bak")
            backup.write_bytes(prev)
            backup.replace(home/"installation.previous.json")
        except ValueError:pass
    tmp.replace(home / STATE)


def unpack(file, target, expected=None):
    with zipfile.ZipFile(file) as z:
        if len(z.infolist()) > 14000 or sum(i.file_size for i in z.infolist()) > 550_000_000:
            raise ValueError(tr("Слишком большой пакет","Package too large"))
        import re
        roots=[n.split("/")[0] for n in z.namelist() if re.fullmatch(r"Freefall-v[0-9]{2,3}/BUILD.txt",n)]
        if len(roots)!=1:
            raise ValueError(tr("Нет единственного корня сборки","Missing unique package root"))
        root=roots[0]
        build = int(z.read(root+"/BUILD.txt"))
        if build < 1 or (expected is not None and build != expected):
            raise ValueError(tr("Номер сборки не совпадает","Build number mismatch"))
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
        launcher = target / "scripts/freefall-windows.ps1"
        if launcher.is_file() and "ui-settings.ps1" in launcher.read_text("utf-8-sig", errors="ignore"):
            for ui_mod in ("scripts/ui/ui-settings.ps1", "scripts/ui/ui-xaml.ps1",
                           "scripts/ui/ui-i18n.ps1", "scripts/ui/ui-events.ps1"):
                if not (target / ui_mod).is_file():
                    raise ValueError("Отсутствует " + ui_mod)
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
        raise ValueError(tr("Неполный каталог установки","Incomplete installation"))
    for name,expected in files.items():
        parts=name.split("/")
        if any(not p or p.endswith((" ",".")) or "\\" in p or ":" in p or Path(p).is_reserved() for p in parts) or parts[0].lower() in ("results","photos",".venv"):
            raise ValueError(tr("Недопустимый путь","Invalid path"))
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
        raise ValueError(tr("Лишний файл в обновлении","Unexpected file in update"))
    return int(((dest or source)/"BUILD.txt").read_text())


def prepare(folder,report):
    import _winapi
    home=folder.parent.parent
    for name in ("Photos","Results"):
        (home/name).mkdir(exist_ok=True)
        _winapi.CreateJunction(str(home/name),str(folder/name))
    report(tr("Проверяю встроенный Python, голосовые библиотеки и панель","Checking embedded Python, speech libraries and panel"))
    run(folder,folder/PY,"-I","-X","utf8","scripts/check35.py")
    run(folder,"powershell.exe","-NoProfile","-ExecutionPolicy","Bypass","-File","scripts/start-local.ps1","-Check")


def install(home, archive, auto, report, expected=None):
    home.mkdir(parents=True, exist_ok=True)
    state = read_state(home)
    folder = home / "builds" / uuid.uuid4().hex
    folder.mkdir(parents=True)
    report(tr("Распаковываю новую сборку","Extracting new build"))
    try:
        if isinstance(archive,Path) and archive.is_dir():
            version=verify_tree(archive,folder)
        else:
            version=unpack(archive,folder,expected)
            if version>=3501:
                verify_tree(folder)
        if expected is not None and version!=expected:
            raise ValueError(tr("Неожиданный номер сборки","Unexpected build number"))
        if version < state.get("version", 0):
            raise ValueError(tr("Для возврата используйте кнопку отката","Use Roll back to return to the previous version"))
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
        raise ValueError(tr("Нет предыдущей установки","No previous installation"))
    commit(home, dict(current=old, version=state["old_version"], auto=False,
                      previous=state["current"], old_version=state["version"]))


def update_message(build,checksum):
    import re
    if type(build) is not int or build<1 or not isinstance(checksum,str) or not re.fullmatch("[0-9a-f]{64}",checksum):
        raise ValueError(tr("Неверные данные обновления","Invalid update metadata"))
    return f"Freefall/Windows/x64\n{build}\n{checksum}\n".encode("ascii")


def check_signature(home,info):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from cryptography.exceptions import InvalidSignature
    try:
        raw=bytes.fromhex((home/"publisher53.pub").read_text("ascii").strip())
        key=Ed25519PublicKey.from_public_bytes(raw)
        key.verify(bytes.fromhex(info["signature"]),update_message(info["build"],info["sha256"]))
    except (OSError,ValueError,TypeError,KeyError,InvalidSignature) as exc:
        raise ValueError(tr("Нет доверенного ключа или неверная подпись обновления","Missing trusted key or invalid signature")) from exc


def update(home, report):
    state = read_state(home)
    channel = home / "Updates"
    manifest = channel / "latest.json"
    if not state.get("auto") or not manifest.is_file():
        return False
    if manifest.stat().st_size>8192:raise ValueError(tr("Слишком большой манифест","Oversized update manifest"))
    info = json.loads(manifest.read_text("utf8"))
    version = info["build"]
    if type(version) is not int or version <= state["version"]:
        return False
    if state["version"]>=5301 or version>=5301:
        check_signature(home,info)
    report(tr("Проверяю обновление ","Verifying update ") + str(version))
    with (channel / f"Freefall-{version}.zip").open("rb") as f, tempfile.TemporaryFile() as copy:
        if os.fstat(f.fileno()).st_size > 200_000_000:
            raise ValueError(tr("Пакет слишком большой","Package too large"))
        digest = hashlib.sha256()
        while block := f.read(1024 * 1024):
            digest.update(block)
            copy.write(block)
        if digest.hexdigest() != info["sha256"]:
            raise ValueError(tr("SHA-256 не совпадает","SHA-256 mismatch"))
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
    state=read_state(home)
    folder=home/"builds"/state["current"]
    if not all((folder/item).is_file() for item in (PY,"scripts/start-local.ps1","scripts/freefall-windows.ps1")):
        rollback(home)
        folder=home/"builds"/read_state(home)["current"]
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
    for where, args, title in (("Desktop", "--launch", "Freefall v66"),
                               ("Programs", "--manage", tr("Freefall v66 - Управление","Freefall v66 - Manage")),
                               ("Programs", "--launch", "Freefall v66")):
        link = shell.CreateShortcut(str(Path(shell.SpecialFolders(where)) / (title + ".lnk")))
        link.TargetPath = str(folder/"runtime/pythonw.exe")
        link.Arguments = '-I "' + str(folder / "scripts/setup22.py") + '" ' + args
        link.WorkingDirectory = str(home)
        link.Save()
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER,r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Freefall66") as key:
        runner=str(folder/"runtime/pythonw.exe")
        setup=str(folder/"scripts/setup22.py")
        for field,value in {"DisplayName":"Freefall v66","DisplayVersion":str(read_state(home)["version"]),
                "InstallLocation":str(home),"UninstallString":subprocess.list2cmdline([runner,"-I",setup,"--uninstall"]),
                "ModifyPath":subprocess.list2cmdline([runner,"-I",setup,"--manage"])}.items():
            winreg.SetValueEx(key,field,0,winreg.REG_SZ,value)

def uninstall():
    from tkinter import messagebox
    if not messagebox.askyesno("Freefall",tr("Удалить установленные файлы Freefall v66? Результаты и настройки останутся.","Remove Freefall v66 program files? Results and settings will be kept.")):return
    import winreg,win32com.client
    shell=win32com.client.Dispatch("WScript.Shell")
    for where in ("Desktop","Programs"):
        for name in ("Freefall v66","Freefall v66 - Управление","Freefall v66 - Manage"):
            link=Path(shell.SpecialFolders(where))/(name+".lnk")
            if link.exists() and Path(shell.CreateShortcut(str(link)).TargetPath).is_relative_to(HOME/"builds"):
                link.unlink()
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r"Software\Microsoft\Windows\CurrentVersion\Uninstall",0,winreg.KEY_WRITE) as reg:
        try:winreg.DeleteKey(reg,"Freefall66")
        except FileNotFoundError:pass
    for name in (STATE,"installation.previous.json"):(HOME/name).unlink(missing_ok=True)
    env=dict(os.environ,FF66_PROGRAM_DIR=str(HOME/"builds"),FF66_PID=str(os.getpid()))
    command="""Wait-Process -Id ([int]$env:FF66_PID) -ErrorAction SilentlyContinue
$base=$env:FF66_PROGRAM_DIR
Get-ChildItem -LiteralPath $base -Directory | Where-Object { $_.Name -match '^[a-f0-9]{32}$' -and !($_.Attributes -band [IO.FileAttributes]::ReparsePoint) } | ForEach-Object {
  $build=$_.FullName
  $manifest=Join-Path $build 'files35.json'
  if (!(Test-Path -LiteralPath $manifest)) {return}
  $files=Get-Content -LiteralPath $manifest -Raw -Encoding UTF8 | ConvertFrom-Json
  foreach ($entry in $files.PSObject.Properties) {
    $parts=$entry.Name.Replace([char]92,[char]47).Split([char]47)
    if ($parts -contains '..' -or $parts[0] -in @('Results','Photos') -or $entry.Name -match ':') {continue}
    $file=[IO.Path]::GetFullPath((Join-Path $build $entry.Name))
    if (!$file.StartsWith($build+'\\')) {continue}
    $probe=Get-Item -LiteralPath $file -ErrorAction SilentlyContinue
    if (!$probe -or $probe.PSIsContainer -or ($probe.Attributes -band [IO.FileAttributes]::ReparsePoint)) {continue}
    $safe=$true
    for ($d=$probe.Directory;$d -and $d.FullName -ne $build;$d=$d.Parent) {
      if ($d.Attributes -band [IO.FileAttributes]::ReparsePoint) {$safe=$false;break}
    }
    if ($safe -and (Get-FileHash -LiteralPath $file).Hash -eq $entry.Value) {Remove-Item -LiteralPath $file}
  }
}"""
    subprocess.Popen([str(Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"),"-NoProfile","-NonInteractive","-Command",command],env=env,cwd=HOME,creationflags=subprocess.CREATE_NO_WINDOW)



def gui(archive=None, opening=False):
    import tkinter as tk
    from tkinter import ttk, messagebox
    root = tk.Tk()
    root.title("Freefall  ·  v66")
    root.resizable(False, False)
    panel = ttk.Frame(root, padding=24)
    panel.pack()
    state = read_state(HOME)
    title = tr("Установка Freefall","Install Freefall") if archive else "Freefall   ·   " + str(state.get("version", "v66"))
    ttk.Label(panel, text=title, font=("Segoe UI", 18, "bold")).pack(anchor="w")
    ttk.Label(panel, text=str(HOME), wraplength=460).pack(anchor="w", pady=8)
    auto = tk.BooleanVar(value=state.get("auto", False))
    check = ttk.Checkbutton(panel, text=tr("Проверять подписанные обновления при запуске (локально или HTTPS)","Check for signed updates at launch (local or HTTPS)"), variable=auto)
    check.pack(anchor="w")
    ttk.Label(panel, wraplength=460, text=tr("Библиотеки уже в комплекте. Используйте только доверенные пакеты в Updates. Интернет для установки не требуется.","Includes dependencies. Installation works offline. Only enable updates from a trusted source.")).pack(anchor="w", pady=8)
    label = ttk.Label(panel, text=tr("Готово к установке","Ready to install") if archive else tr("Управление установленной версией","Manage installation"), wraplength=460)
    label.pack(anchor="w")
    bar = ttk.Progressbar(panel, mode="indeterminate", length=460)
    bar.pack(pady=14)
    row = ttk.Frame(panel)
    row.pack(fill="x")
    events = queue.Queue()

    def pin_key():
        from tkinter import filedialog
        name=filedialog.askopenfilename(title=tr("Открытый ключ издателя Ed25519","Publisher Ed25519 public key"),filetypes=[("Public key","*.pub")])
        if not name:return
        try:
            path=Path(name)
            if path.stat().st_size>256:raise ValueError()
            raw=bytes.fromhex(path.read_text("ascii").strip())
            if len(raw)!=32:raise ValueError()
            fingerprint=hashlib.sha256(raw).hexdigest()
            if messagebox.askyesno(tr("Ключ обновлений","Update key"),tr("Сверьте отпечаток с издателем по независимому каналу. Доверять этому ключу?\n","Confirm this fingerprint with the publisher through an independent channel. Trust key?\n")+fingerprint):
                HOME.mkdir(exist_ok=True,parents=True)
                staging=HOME/(uuid.uuid4().hex+".tmp")
                staging.write_text(raw.hex(),"ascii")
                staging.replace(HOME/"publisher53.pub")
                label.configure(text=tr("Ключ обновлений сохранён","Update key saved"))
        except (OSError,ValueError):
            messagebox.showerror("Freefall",tr("Нужен открытый ключ Ed25519 в виде 64 шестнадцатеричных цифр.","Enter an Ed25519 public key as 64 hexadecimal digits."))
    def switch66():
        path=HOME.parent/"Freefall"/"language.txt"
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text("ru" if english() else "en","utf8")
        root.destroy()
        gui(archive)

    def channel():
        from tkinter import simpledialog
        import channel66
        val=simpledialog.askstring("HTTPS",tr("Каталог подписанных обновлений. Пустая строка — локально.","Signed update folder. Leave blank for local updates."))
        if val is None:return
        folder=HOME/"Updates"
        folder.mkdir(parents=True,exist_ok=True)
        try:
            if val.strip():(folder/"source.txt").write_text(channel66.url(val.strip()),"utf8")
            else:(folder/"source.txt").unlink(missing_ok=True)
            label.configure(text=tr("Канал сохранён","Channel saved"))
        except ValueError as exc:messagebox.showerror("Freefall",str(exc))

    def start(action):
        if auto.get() and not opening and action!="rollback" and not (HOME/"publisher53.pub").is_file():
            messagebox.showinfo("Freefall",tr("Сначала выберите доверенный ключ или отключите автообновление.","Select a trusted key or disable automatic updates."))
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
                    import channel66
                    channel66.refresh(HOME,read_state(HOME),check_signature)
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
                elif messagebox.askyesno("Freefall", tr("Готово. Запустить Freefall?","Ready. Start Freefall?")):
                    launch(HOME)
            else:
                messagebox.showerror("Freefall", str(item) + tr("\nПроверьте журнал установки в папке Freefall66.","\nCheck the installation log in Freefall66."))
                if opening:
                    launch(HOME)
            root.destroy()
            return
        root.after(800, poll)

    if opening:
        start("update")
    else:
        ttk.Button(row,text="RU / EN",command=lambda: switch66()).pack(side="left")
        ttk.Button(row,text="HTTPS",command=channel).pack(side="left")
        ttk.Button(row,text=tr("Ключ обновлений","Update key"),command=pin_key).pack(side="left")
        if state.get("previous"):
            ttk.Button(row, text=tr("Откатить","Roll back"), command=lambda: start("rollback")).pack(side="left")
        ttk.Button(row, text=tr("Установить","Install") if archive else tr("Сохранить и проверить","Save and check"),
                   command=lambda: start("install" if archive else "update")).pack(side="right")
    root.mainloop()


if __name__ == "__main__":
    action = sys.argv[1]
    if action == "--uninstall":uninstall()
    elif action == "--links":
        shortcuts(HOME)
    elif action == "--launch":
        if pending(HOME) or (read_state(HOME).get("auto") and (HOME/"Updates/source.txt").is_file()):
            gui(opening=True)
        else:
            launch(HOME)
    elif action == "--local":
        gui(Path(__file__).resolve().parents[1])
    elif action == "--manage":
        gui()
    else:
        gui(Path(action))

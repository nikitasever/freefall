import json
from tkinter import Tk,filedialog,messagebox
from pathlib import Path
from freefall.agents39 import CONFIG,git
root=Tk()
root.withdraw()
folder=filedialog.askdirectory(title="Доверенный Git-проект. Используется последний коммит")
if not folder:raise SystemExit
config=dict(repo=git(folder,"rev-parse","--show-toplevel"))
git(folder,"rev-parse","--verify","HEAD")
for key in ("codex","claude","python"):
    title="Python для запуска unittest в изменённой копии на компьютере" if key=="python" else key+" CLI"
    if messagebox.askyesno("Freefall",title+" — подключить?"):
        path=filedialog.askopenfilename(title=title,filetypes=[("Windows","*.exe")])
        if path and Path(path).suffix.lower()==".exe":config[key]=path
if not any(config.get(k) for k in ("codex","claude")):raise SystemExit
CONFIG.parent.mkdir(parents=True,exist_ok=True)
CONFIG.write_text(json.dumps(config),"utf8")
messagebox.showinfo("Freefall","Настройки сохранены. Для запуска используйте режим Фон.")

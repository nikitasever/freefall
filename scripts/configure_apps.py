"""Local opt-in for Win32 applications."""
import json
import re
from tkinter import Tk, filedialog, messagebox, simpledialog
from freefall.autostart11 import ALIASES, CONFIG, pin, registered


def configure():
    root=Tk()
    root.withdraw()
    data=registered()
    name=simpledialog.askstring("Freefall","Имя из одного слова. Для удаления введите существующее имя.\n"+", ".join(data))
    if not name:
        return
    name=name.strip().lower()
    if name in data:
        if not messagebox.askyesno("Freefall","Удалить "+name+"?"):
            return
        del data[name]
    else:
        if name in ALIASES or not re.fullmatch(r"[a-zа-яё][\w-]{1,30}",name):
            raise ValueError("Нужно свободное имя, от 2 до 31 знака.")
        path=filedialog.askopenfilename(filetypes=[("Windows","*.exe")])
        if not path:
            return
        item=pin(path)
        if not messagebox.askyesno("Freefall",item["path"]+"\nРазрешить запуск голосом после подтверждения? "
                "Программа может перехватить фокус или показать диалог. Добавляйте только доверенные приложения."):
            return
        data[name]=item
    CONFIG.parent.mkdir(exist_ok=True,parents=True)
    CONFIG.write_text(json.dumps(data,ensure_ascii=False),encoding="utf-8")
    messagebox.showinfo("Freefall","Список обновлён.")


if __name__=="__main__":
    try:
        configure()
    except Exception as exc:
        messagebox.showerror("Freefall",str(exc))

"""Local management of learned preferences."""
from freefall.adapt51 import Adaptive
from freefall.voice_auto import Clarify

def main():
    import tkinter as tk
    from tkinter import ttk,messagebox
    a=Adaptive()
    root=tk.Tk()
    root.title("Freefall 51 · Адаптивная память")
    root.geometry("880x560")
    box=ttk.Frame(root,padding=18)
    box.pack(fill="both",expand=True)
    ttk.Label(box,text="Привычки и оформление",font=("Segoe UI",17,"bold")).pack(anchor="w")
    ttk.Label(box,text="Три совпадения включают правило. Закреплённое значение сохраняется до ручного изменения.").pack(anchor="w",pady=8)
    table=ttk.Treeview(box,columns=("key","value","state","hits"),show="headings",selectmode="browse",height=9)
    for k,label,w in zip(table["columns"],("Область","Значение","Состояние","Применений"),(300,180,180,100)):
        table.heading(k,text=label)
        table.column(k,width=w)
    scroll=ttk.Scrollbar(box,command=table.yview)
    table.configure(yscrollcommand=scroll.set)
    area=ttk.Frame(box)
    area.pack(side="bottom",fill="x")
    table.pack(side="left",expand=True,fill="both")
    scroll.pack(side="right",fill="y")
    row=ttk.Frame(area)
    row.pack(fill="x",pady=10)
    edit=ttk.Combobox(row,width=24)
    edit.pack(side="left")
    summary=tk.StringVar()
    ttk.Label(area,textvariable=summary,wraplength=815).pack(anchor="w")
    def load():
        table.delete(*table.get_children())
        edit.set("")
        for k,v,n,p,h in a.rows():
            table.insert("", "end",iid=k,values=(k,v,"Закреплено" if p else "Активно" if n>=3 else f"{n}/3",h))
        summary.set("\n".join(a.summary().splitlines()[:5]))
    def select(event):
        if not table.selection():return
        k=table.selection()[0]
        from freefall.art48 import PALETTES
        from freefall.adapt51 import STYLES
        edit["values"]={"style":list(STYLES),"theme":list(PALETTES),"font":["Arial","Times New Roman","Calibri","Cambria","Liberation Serif"],"size":list(range(10,17)),"spacing":[1,1.15,1.5,2]}[k.split(".")[-1]]
        edit.set(table.set(k,"value"))
    def change(remove=False):
        if not table.selection():return
        k=table.selection()[0]
        if remove and not messagebox.askyesno("Удаление",f"Удалить правило {k}?"):return
        try:a.handle("удали правило "+k if remove else "закрепи правило "+k+" "+edit.get())
        except Clarify as exc:messagebox.showerror("Память",str(exc))
        load()
    table.bind("<<TreeviewSelect>>",select)
    for label,cmd in (("Закрепить",change),("Удалить",lambda:change(True)),("Обновить",load)):
        ttk.Button(row,text=label,command=cmd).pack(side="left",padx=5)
    load()
    root.mainloop()

if __name__=="__main__":main()

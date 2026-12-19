import sys
from pathlib import Path
from freefall.content48 import generate

def main(args):
    if not args:
        from tkinter import Tk,filedialog
        root=Tk()
        root.withdraw()
        file=filedialog.askopenfilename(title="Выберите проект Freefall",filetypes=[("Проект","*.json *.md *.csv")])
        root.destroy()
        if not file:return
        args=["all",file]
    if len(args)!=2:raise ValueError('content-v48.cmd all "project.json"')
    print(generate(args[0],Path(args[1]).resolve(),report=lambda _,msg:print(msg,flush=True)))

if __name__=="__main__":
    try:main(sys.argv[1:])
    except Exception as e:
        print("Ошибка",e)
        sys.exit(1)

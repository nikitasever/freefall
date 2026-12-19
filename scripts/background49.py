import json,sys,threading,uuid,queue
from pathlib import Path
from freefall.control49 import ROOT,RESULTS,run,write
from freefall.canvas49 import paint

def studio():
    import tkinter as tk
    from PIL import Image,ImageTk
    main=tk.Tk()
    main.title("Freefall 49 · Обучение на холсте")
    main.configure(bg="#17263E")
    title=tk.StringVar(value="Покажите движение кисти на белом поле. Координаты записываются только внутри него.")
    tk.Label(main,textvariable=title,bg="#17263E",fg="white",pady=8).pack()
    pad=tk.Canvas(main,width=800,height=500,highlightthickness=0,bg="white")
    pad.pack()
    strokes=[]
    choice=tk.StringVar(value="#193056")
    job={}
    messages=queue.Queue()
    def point(e):return [max(0,min(e.x,799)),max(0,min(e.y,499))]
    def begin(e):
        if not job:strokes.append(dict(color=choice.get(),width=7,points=[point(e)]))
    def move(e):
        if job or not strokes:return
        line=strokes[-1]
        points=line["points"]
        if len(points)<3000:
            pad.create_line(*points[-1],*point(e),width=7,fill=line["color"],capstyle="round")
            points.append(point(e))
    pad.bind("<ButtonPress-1>",begin)
    pad.bind("<B1-Motion>",move)
    bar=tk.Frame(main,bg="#17263E")
    bar.pack(pady=8)
    for col in ["#193056","#F06B46","#098776"]:
        tk.Radiobutton(bar,text="●",variable=choice,value=col,fg=col,indicatoron=False,width=4).pack(side="left")
    def clear():
        if not job:pad.delete("all");strokes.clear()
    def launch(demo=False):
        if job:return
        data=json.loads((ROOT/"examples/Control49/lesson.json").read_text("utf8")) if demo else dict(strokes=[s for s in strokes if len(s["points"])>1],smooth=True)
        if not data["strokes"]:title.set("Сначала нарисуйте линию.");return
        dest=RESULTS/("Background-"+uuid.uuid4().hex[:12])
        dest.mkdir(parents=True)
        write(dest/"lesson.json",data)
        stop=threading.Event()
        job.update(stop=stop,folder=dest)
        pad.delete("all")
        strokes.clear()
        title.set("SVG и PNG · подготовка")
        for i,k in enumerate(("vector","raster")):
            pad.create_text(200+i*400,90,text=k.upper(),fill="#17263E")
        def worker():
            try:
                paint(data,dest,lambda:not stop.is_set())
                messages.put("Готово · Results/"+dest.name)
            except InterruptedError:messages.put("Остановлено")
            except Exception as e:messages.put(str(e))
        threading.Thread(target=worker,daemon=True).start()
    photos={}
    def poll():
        if job:
            for i,k in enumerate(("vector","raster")):
                try:
                    with Image.open(job["folder"]/(k+"-live.png")) as im:
                        pic=ImageTk.PhotoImage(im.resize((398,249)))
                    pad.delete(k)
                    photos[k]=pic
                    pad.create_image(200+i*400,250,image=pic,tags=k)
                except OSError:pass
            if not messages.empty():
                title.set(messages.get()+" · Нажмите «Очистить» перед следующим рисунком.")
                job.clear()
        main.after(80,poll)
    for name,fn in [("Очистить",clear),("Повторить на двух холстах",launch),("Пример",lambda:launch(True)),("Стоп",lambda:job and job["stop"].set())]:
        tk.Button(bar,text=name,command=fn).pack(side="left",padx=4)
    poll()
    main.mainloop()

if __name__=="__main__":
    if len(sys.argv)==1:studio()
    else:
        mode,target=sys.argv[1:3]
        if mode not in ("scan","watch","play","learn","draw"):raise ValueError(mode)
        seconds=int(sys.argv[3]) if len(sys.argv)>3 else 15
        if not 1<=seconds<=86400:raise ValueError(seconds)
        if mode=="draw":target=str(Path(target).resolve())
        print(run(mode,target,seconds,lambda:True,lambda _,s:print(s,flush=True)))

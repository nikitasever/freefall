"""Local plan vs. actual worksheet. Only the application defines formulas."""
from .art48 import PALETTES
import math
from .voice_auto import Clarify

def matrix(rows):
    if not isinstance(rows,list) or not 1<=len(rows)<=3000:raise Clarify("Нужно от 1 до 3000 строк.")
    periods=[]; groups=[]
    for row in rows:
        if not isinstance(row,list) or len(row)!=4:raise Clarify("Столбцы — период, категория, план, факт.")
        for name,keys in zip(row[:2],(periods,groups)):
            if (not isinstance(name,str) or not name.strip() or name.strip()!=name or len(name)>35
                    or not name.isprintable() or name[0] in "=+-@" or any(c in name for c in "*?~")
                    or name.casefold()=="все"):raise Clarify("Проверьте название периода или категории.")
            if name not in keys:
                if name.casefold() in {v.casefold() for v in keys}:raise Clarify("Названия различаются только регистром.")
                keys.append(name)
        if not all(type(v) in (float,int) and abs(v)<=10**12 and math.isfinite(v) for v in row[2:]):
            raise Clarify("План и факт должны быть конечными числами.")
    if len(groups)>16 or len(periods)>60:raise Clarify("До 16 категорий и 60 периодов.")
    return ["Все",*periods],groups

def build(path,data):
    import xlsxwriter
    rows=data["rows"]
    periods,groups=matrix(rows)
    ink,primary,paper,light,warm=["#"+c for c in PALETTES[data["theme"]]]
    wb=xlsxwriter.Workbook(str(path),{"strings_to_urls":False,"strings_to_formulas":False})
    view,source,options=[wb.add_worksheet(x) for x in ("Обзор","Данные","Периоды")]
    def fmt(fg=ink,bg="#FFFFFF",sz=11,bold=False,num=None):
        opts=dict(font_name="Calibri",font_size=sz,bold=bold,font_color=fg,bg_color=bg,valign="vcenter",indent=1)
        if num:opts["num_format"]=num;opts["align"]="right"
        return wb.add_format(opts)
    title=fmt("#FFFFFF",ink,18,True)
    title.set_text_wrap()
    hdr=fmt("#FFFFFF",primary,11,True)
    entry=fmt("#164FA4",light,13,True)
    basic=fmt()
    basic.set_text_wrap()
    entry.set_text_wrap()
    view.set_row(2,42)
    numeric='#,##0.00;[Red](#,##0.00);0'
    amt=fmt(num=numeric)
    pct=fmt(num='0.0%;[Red](0.0%);0.0%')
    for ws in (view,source,options):
        ws.hide_gridlines(2)
        ws.set_default_row(23)
        ws.set_landscape()
        ws.fit_to_pages(1,0)
        ws.set_margins(.28,.28,.45,.45)
    view.set_column("A:A",33)
    view.set_column("B:E",19)
    view.set_column("F:F",2)
    view.set_column("G:M",10)
    view.set_row(0,74 if len(data["title"])>65 else 42)
    view.merge_range("A1:M1",data["title"],title)
    view.write("A3","Период",hdr)
    view.merge_range("B3:C3","Все",entry)
    view.merge_range("D3:M3","Выберите период в B3. Числа можно изменить на листе «Данные».",fmt(primary,paper))
    options.write_column(0,0,periods)
    wb.define_name("Periods48",f"='Периоды'!$A$1:$A${len(periods)}")
    view.data_validation("B3",{"validate":"list","source":"=Periods48","error_title":"Неизвестный период","error_message":"Выберите значение из списка."})
    options.hide()
    source.freeze_panes(1,2)
    source.set_column("A:B",36)
    source.set_column("C:D",22,fmt("#164FA4",num=numeric))
    source.write_row(0,0,["Период","Категория","План","Факт"],hdr)
    for i,row in enumerate(rows,1):source.write_row(i,0,row)
    source.autofilter(0,0,len(rows),3)
    view.write_row("A8",["Категория","План","Факт","Отклонение","Факт / план"],hdr)
    end=8+len(groups)
    n=len(rows)+1
    def column(c):return f"'Данные'!${c}$2:${c}${n}"
    for i,g in enumerate(groups,9):
        if len(g)>22:view.set_row(i-1,45)
        view.write(f"A{i}",g,basic)
        plan,actual=[sum(x[j] for x in rows if x[1]==g) for j in (2,3)]
        for col,src,num in (("B","C",plan),("C","D",actual)):
            criteria=f'{column(src)},{column("B")},$A{i}'
            formula=f'=IF($B$3="Все",SUMIFS({criteria}),SUMIFS({criteria},{column("A")},$B$3))'
            view.write_formula(f"{col}{i}",formula,amt,num)
        view.write_formula(f"D{i}",f"=C{i}-B{i}",amt,actual-plan)
        view.write_formula(f"E{i}",f'=IF(B{i}=0,"",C{i}/B{i})',pct,actual/plan if plan else "")
    view.conditional_format(f"E9:E{end}",{"type":"data_bar","bar_color":light})
    for start,label,col,idx in [("A","План","B",2),("B","Факт","C",3),("C","Отклонение","D",None)]:
        view.write(start+"5",label,hdr)
        total=sum(r[idx] if idx else r[3]-r[2] for r in rows)
        view.write_formula(start+"6",f"=SUM({col}9:{col}{end})",fmt(ink,paper,13,True,numeric),total)
    view.merge_range("D5:E5","Единица измерения",hdr)
    view.merge_range("D6:E6",data.get("unit","ед."),fmt(ink,paper,12,True))
    view.set_row(5,32)
    view.freeze_panes(8,1)
    chart=wb.add_chart({"type":"bar"})
    for c,color in (("B","#9DAFC0"),("C",primary)):
        chart.add_series({"name":f"='Обзор'!${c}$8","categories":f"='Обзор'!$A$9:$A${end}",
                          "values":f"='Обзор'!${c}$9:${c}${end}","fill":{"color":color},"border":{"none":True}})
    chart.set_title({"name":"План и факт по категориям","name_font":{"size":13}})
    chart.set_legend({"position":"bottom"})
    chart.set_chartarea({"border":{"none":True}})
    chart.set_size({"width":490,"height":max(340,len(groups)*37)})
    view.insert_chart("G5",chart)
    view.print_area(0,0,max(19,end+1),12)
    view.fit_to_pages(1,1)
    wb.close()

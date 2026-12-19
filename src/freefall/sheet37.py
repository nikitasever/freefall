"""Small arithmetic grammar. Never send provider expressions to Excel verbatim."""
import math
import operator
import re
from openpyxl.utils import get_column_letter,column_index_from_string
from openpyxl import load_workbook

PROMPT="""Return only a JSON matrix with a header. Use JSON numbers for amounts, counts and prices.
Only if requested, use formulas as strings exactly like =B2-C2 or =SUM(B2:B4).
Only + - * / between two prior numeric cells, or SUM down one earlier range.
For budgets include balance formulas per month and totals. No other formulas or external links."""
REF=r"([A-Z]{1,2}[1-9][0-9]{0,2})"
OPS={"+":operator.add,"-":operator.sub,"*":operator.mul,"/":operator.truediv}

def evaluate(expr,known):
    def number(key):
        if key not in known:
            raise ValueError("Non-numeric, forward or missing reference")
        return known[key]
    pair=re.fullmatch("="+REF+"([-+*/])"+REF,expr)
    total=re.fullmatch(r"=SUM\("+REF+":"+REF+r"\)",expr)
    if pair:
        a,op,b=pair.groups()
        x,y=number(a),number(b)
        if op=="/" and y==0:
            raise ValueError("Division by zero")
        result=OPS[op](x,y)
        formula=f"={a}{op}{b}"
    elif total:
        a,b=total.groups()
        col=a.rstrip("0123456789")
        if b.rstrip("0123456789")!=col or int(a[len(col):])>int(b[len(col):]):
            raise ValueError("Invalid range")
        result=sum(number(col+str(i)) for i in range(int(a[len(col):]),int(b[len(col):])+1))
        formula=f"=SUM({a}:{b})"
    else:
        raise ValueError("Unsupported expression")
    if not math.isfinite(result) or abs(result)>1e100:
        raise ValueError("Invalid result")
    return formula,result

def prepare(rows,request):
    enabled=re.search(r"формул|formula|остат[оа]к|остатка|доходы минус расходы",request,re.I)
    if enabled and re.search("доход",request,re.I) and re.search("расход",request,re.I):
        if not all(isinstance(row,list) and 1<=len(row)<=40 for row in rows):
            raise ValueError("Invalid budget")
        heads=[str(x).lower() for x in rows[0]]
        if (len(heads) in (3,4) and "доход" in heads[1] and "расход" in heads[2]
                and (len(heads)==3 or "остат" in heads[3])):
            if len(heads)==3:
                rows[0].append("Остаток")
            if not re.search("итог|всего",str(rows[-1][0]),re.I):
                if len(rows)>=500:
                    raise ValueError("Budget too large")
                rows.append(["Итого"])
            for i,row in enumerate(rows[1:],2):
                if len(row)>4:
                    raise ValueError("Unexpected columns")
                row.extend([None]*(4-len(row)))
                if i==len(rows):
                    for j,col in enumerate("BCD",1):
                        row[j]=f"=SUM({col}2:{col}{i-1})"
                else:
                    row[3]=f"=B{i}-C{i}"
    known={}
    formulas={}
    for i,row in enumerate(rows,1):
        if not isinstance(row,list) or not 1<=len(row)<=40:
            raise ValueError("Invalid row")
        for j,v in enumerate(row):
            key=get_column_letter(j+1)+str(i)
            if i>1 and isinstance(v,str):
                header=str(rows[0][j]) if j<len(rows[0]) else ""
                raw=v.strip().replace(",",".")
                if re.fullmatch(r"-?(?:0|[1-9]\d*)(?:\.\d+)?",raw) and len(raw)<=15 and not re.search(r"код|номер|телефон|индекс|артикул|\bid\b|zip",header,re.I):
                    v=row[j]=float(raw) if "." in raw else int(raw)
                elif enabled and raw.startswith("="):
                    formula,value=evaluate(raw.upper().replace(" ",""),known)
                    row[j]=formula
                    formulas[key]=formula
                    known[key]=value
            if type(v) in (float,int):
                if abs(v)>1e100 or not math.isfinite(v):
                    raise ValueError("Invalid number")
                known[key]=v
    if enabled and not formulas:
        raise ValueError("Missing formulas")
    if enabled and re.search("доход",request,re.I) and re.search("расход",request,re.I):
        headers=[str(x).lower() for x in rows[0]]
        def column(word):
            matches=[get_column_letter(i+1) for i,h in enumerate(headers) if word in h]
            if len(matches)!=1:
                raise ValueError("Ambiguous budget")
            return matches[0]
        income,expense,balance=column("доход"),column("расход"),column("остат")
        for i,row in enumerate(rows[1:],2):
            if re.search("итог|всего",str(row[0]),re.I):
                for col in (income,expense,balance):
                    if formulas.get(col+str(i))!=f"=SUM({col}2:{col}{i-1})":
                        raise ValueError("Invalid total")
            elif formulas.get(balance+str(i))!=f"={income}{i}-{expense}{i}":
                raise ValueError("Invalid balance")
    return formulas,known

def verify(path,formulas,expected):
    book=load_workbook(path)
    try:
        known={}
        for row in book.active:
            for cell in row:
                k=cell.coordinate
                if k in formulas:
                    if cell.data_type!="f" or cell.value!=formulas[k]:
                        raise ValueError("Formula lost")
                    known[k]=evaluate(cell.value,known)[1]
                elif cell.data_type=="f":
                    raise ValueError("Unexpected formula")
                elif k in expected and cell.data_type=="n":
                    known[k]=cell.value
        if known.keys()!=expected.keys() or any(not math.isclose(known[k],v,rel_tol=1e-12,abs_tol=1e-10) for k,v in expected.items()):
            raise ValueError("Calculation mismatch")
    finally:
        book.close()


def cache(path,formulas,values):
    """Populate numeric cached results without changing the generated formulas."""
    if not formulas:
        return
    from zipfile import ZipFile
    from xml.etree import ElementTree as ET
    ns="{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    tmp=path.with_suffix(".tmp")
    with ZipFile(path) as src, ZipFile(tmp,"w") as dst:
        for info in src.infolist():
            data=src.read(info)
            if info.filename=="xl/worksheets/sheet1.xml":
                root=ET.fromstring(data)
                for cell in root.iter(ns+"c"):
                    k=cell.get("r")
                    if k in formulas:
                        v=cell.find(ns+"v")
                        if v is None:
                            v=ET.SubElement(cell,ns+"v")
                        v.text=str(values[k])
                data=ET.tostring(root,encoding="utf-8")
            dst.writestr(info,data)
    tmp.replace(path)
    book=load_workbook(path,data_only=True)
    try:
        if any(book.active[k].value!=values[k] for k in formulas):
            raise ValueError("Invalid cached result")
    finally:
        book.close()

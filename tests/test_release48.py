import json
from pathlib import Path
from types import SimpleNamespace
import pytest
from freefall import art48,content48 as c,publish48,dashboard48
from openpyxl import load_workbook
from pptx import Presentation
from docx import Document

sample=Path(__file__).resolve().parents[1]/"examples/Content48/project.json"

def test_content48_theme():
    for name in art48.PALETTES:
        assert art48.choose(name)==name
        assert art48.art("A",name,0)!=art48.art("A",name,1)

def test_content48_offline(tmp_path,monkeypatch):
    monkeypatch.setattr(c,"office",lambda:None)
    out=c.generate("all",sample,tmp_path)
    ppt=Presentation(out/"pitch.pptx")
    assert len(ppt.slides)==6 and any(s.has_chart for s in ppt.slides[-1].shapes)
    assert ppt.slides[1].notes_slide.notes_text_frame.text
    doc=Document(out/"brief.docx")
    assert doc.sections[0].left_margin.mm==pytest.approx(30,abs=.05)
    assert "PAGEREF section" in doc._element.xml
    w=load_workbook(out/"dashboard.xlsx",data_only=True)
    assert [a.value for a in w.active[6][:3]]==[600,571,-29]
    assert w.active.data_validations.count and w.active._charts

def test_content48_rules(tmp_path):
    data=c.parse(sample)
    data['rules'].update(font="Arial",size=12,left=25,spacing=1.15,new_page=True)
    d,r=c.prepare(data,'degree')
    publish48.academic(tmp_path,d,r,"Дипломная работа")
    doc=Document(tmp_path/"brief.docx")
    assert doc.styles['Normal'].font.size.pt==12 and doc.styles['Normal'].font.name=="Arial"
    assert doc.sections[0].left_margin.mm==pytest.approx(25,abs=.05)
    data["rules"]["unknown"]=True
    with pytest.raises(c.Clarify):c.prepare(data,"course")

def test_content48_reflow(tmp_path):
    md=tmp_path/"project.md"
    md.write_text("# "+"ШШШШШ "*16+"\n## "+"ЩЩЩЩЩ "*13+"\n"+"Контроль результата. "*60,encoding="utf8")
    d,_=c.prepare(c.parse(md),"slides")
    pages=publish48.deck(tmp_path,d,0)
    assert len(pages)>3 and d["_fixes"]

def test_content48_cancel(tmp_path):
    with pytest.raises(InterruptedError):c.generate("all",sample,tmp_path,lambda:False)
    assert not list(tmp_path.iterdir())

def test_content48_route():
    received={}
    assert c.handle(SimpleNamespace(office=SimpleNamespace(seq=7,dispatch_group=received.update)),f'Оформи курсовую "{sample}"')
    assert received["Контент/8"]["content48"]==dict(mode="course",source=str(sample))

@pytest.mark.parametrize("value",["=A1","*","Все","?"])
def test_content48_validation(value):
    with pytest.raises(c.Clarify):dashboard48.matrix([["Май",value,100,50]])

@pytest.mark.skipif(not c.office(),reason="LibreOffice")
def test_content48_recalc(tmp_path):
    file=tmp_path/"example.csv"
    file.write_text("Месяц;Группа;План;Факт\nМай;A;0;1,5\nИюнь;A;12;10",encoding="utf8")
    dest=tmp_path/"recalc"
    dest.mkdir()
    files=[]
    for i,raw in enumerate([c.parse(sample),c.parse(file)]):
        p=tmp_path/f"{i}.xlsx"
        dashboard48.build(p,c.prepare(raw,"xlsx")[0])
        b=load_workbook(p)
        b.active["B3"]="Май"
        b.save(p)
        files.append(p)
    c.convert(c.office(),files,dest,"xlsx")
    assert load_workbook(dest/"0.xlsx",data_only=True).active["B6"].value==301
    a=load_workbook(dest/"1.xlsx",data_only=True).active
    assert a["B6"].value==1.5 and a["E9"].value in (None,"")

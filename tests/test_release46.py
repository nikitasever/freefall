import json,shutil,subprocess
from pathlib import Path
from types import SimpleNamespace as NS
from PIL import Image
import pytest
from freefall import resume42 as j,drafts46 as d,proof46 as proof,steps12,windows7
from freefall.voice_auto import Clarify

@pytest.fixture(autouse=True)
def config(tmp_path,monkeypatch):
    monkeypatch.setattr(j,"BASE",tmp_path/"queue")
    j.BASE.mkdir()
    d.svc.marker().write_text("a"*32)
    monkeypatch.setattr(d.office44,"boot",lambda:1)

@pytest.mark.parametrize("app",list(d.TYPES))
def test_reboot(monkeypatch,app):
    k=d.snapshot(app,reader=lambda *args:([2],"один".encode()))
    d.snapshot(app,k,lambda *args:([2],"два".encode()))
    monkeypatch.setattr(d.office44,"boot",lambda:2)
    d.tick()
    item=d.read(k)
    output=j.BASE.parent/Path(item["state"]).name
    assert output.suffix==d.TYPES[app][0] and output.read_bytes()=="два".encode()
    output.write_bytes(b"edited")
    d.tick()
    with pytest.raises(Clarify):d.export(item)
    assert output.read_bytes()==b"edited"

def test_changed_binding():
    k=d.snapshot("word",reader=lambda *a:([11],b"saved"))
    with pytest.raises(Clarify):d.snapshot("word",k,lambda *a:([12],b"wrong"))
    assert d.read(k)["body"]==b"saved"
    ui=NS(notify=lambda *a,**kw:None)
    assert j.command(ui,"Верни черновик "+k)
    assert j.command(ui,"Забудь черновик "+k)
    assert not d.file(k).exists()

@pytest.mark.parametrize("op",list(proof.KINDS))
def test_observed_postcondition(op,monkeypatch):
    spec=dict(op="steps",value=[[op,"City","Moscow"]])
    p=j.Point("abcdef123456",spec,False)
    im=Image.new("RGB",(4,3),"green")
    p.start(im)
    obj=NS(CurrentIsOffscreen=False,CurrentIsPassword=False,CurrentIsEnabled=True,CurrentAutomationId="city")
    rows=[NS(kind=proof.KINDS[op],obj=obj,label="City")]
    ui=NS(IUIAutomationValuePattern=1,IUIAutomationTogglePattern=1,IUIAutomationSelectionItemPattern=1,IUIAutomationExpandCollapsePattern=1)
    value="включить" if op=="check" else "Moscow"
    pattern=NS(CurrentValue=value,CurrentToggleState=1,CurrentIsSelected=True,CurrentExpandCollapseState=int(op=="expand"))
    monkeypatch.setattr(proof.desk,"pattern",lambda *a:pattern)
    proof.before(p,rows,ui,op,"City",value,[],[],0)
    restored=j.Point("abcdef123456",spec,True)
    obj.CurrentAutomationId="other"
    with pytest.raises(Clarify):proof.reconcile(restored,lambda:rows,ui,lambda:None,lambda:im)
    assert j.load("abcdef123456")["pending"]
    obj.CurrentAutomationId="city"
    def guard():pass
    guard.target=NS(hwnd=3)
    def report(*a):pass
    report.point42=restored
    monkeypatch.setattr(windows7,"capture",lambda *a,**kw:im)
    monkeypatch.setattr(proof.desk,"perform",lambda *a:pytest.fail("replay"))
    assert "Проверено" in steps12.execute(spec["value"],lambda:rows,ui,guard,report)
    assert not j.load("abcdef123456")["pending"]

def test_no_blind_gesture():
    assert not proof.possible(dict(spec=dict(op="visual16"),pending=True,proof46=dict(op="write")))

def test_extension():
    root=Path(__file__).resolve().parents[1]/"tabs46"
    manifest=json.loads((root/"manifest.json").read_text())
    assert manifest["incognito"]=="not_allowed" and set(manifest["permissions"])=={"tabs","storage","alarms"}
    if not shutil.which("node"):pytest.skip("Node not installed")
    subprocess.run(["node","-e",r'''
      const {address,snapshot,missing}=require("./worker.js"),assert=require("node:assert");
      const sites=["https://example.org"],one={url:"https://example.org/a"};
      const list=snapshot([one,one,{url:"https://other.example/"},{...one,incognito:true}],sites);
      assert.equal(list.length,2);
      assert.equal(missing(list,[one],sites).length,1);
      assert.equal(missing(list,[one,one],sites).length,0);
      for(const s of ["file:///tmp/x","http://example.org","https://example.org/?q=a","https://example.org/reset","https://example.org/#x","https://u@example.org"])assert.equal(address(s),null);
    '''],cwd=root,check=True)

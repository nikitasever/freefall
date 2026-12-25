"""Resume verified Paint contours and fills without storing commands or executable coordinates."""
from hashlib import sha256
import json
import os
import re
import uuid
from PIL import Image
from .voice_auto import Clarify


def fingerprint(image):
    return sha256(image.convert("RGB").tobytes()).hexdigest()


class Progress:
    def __init__(self,folder,binding,area):
        self.folder=folder
        self.binding=list(binding)
        self.area=list(area)
        self.file=folder/("fills-"+str(binding[0])+".json")

    def record(self,job,target,preview,screen,count,plan=None):
        data=dict(binding=self.binding,area=self.area,job=job,screen=fingerprint(screen),
                  target=fingerprint(target),preview=fingerprint(preview),count=count)
        if plan is not None:
            data["plan"]=plan
        tmp=self.file.with_suffix("."+uuid.uuid4().hex+".tmp")
        try:
            tmp.write_text(json.dumps(data),encoding="utf8")
            os.replace(tmp,self.file)
        finally:
            tmp.unlink(missing_ok=True)

    def restore(self,screen,*,allow_outline=False):
        try:
            if self.file.stat().st_size>4096:
                raise ValueError
            data=json.loads(self.file.read_text("utf8"))
            job=data["job"]
            if (not re.fullmatch("[0-9a-f]{32}",job) or type(data["count"])!=int
                    or not 0<=data["count"]<=(4096 if "plan" in data else 48) or data["binding"]!=self.binding
                    or data["area"]!=self.area or fingerprint(screen)!=data["screen"]):
                raise ValueError
            result=[]
            for prefix,key in (("target","target"),("ink","preview")):
                with Image.open(self.folder/(prefix+"-"+job+".png")) as image:
                    if image.size!=screen.size or image.format!="PNG" or fingerprint(image)!=data[key]:
                        raise ValueError
                    result.append(image.convert("RGB"))
            if "plan" in data:
                if not allow_outline or not re.fullmatch("[0-9a-f]{64}",data["plan"]):
                    raise ValueError
                return job,*result,data["count"],data["plan"]
            return job,*result,data["count"]
        except (OSError,ValueError,TypeError,KeyError) as exc:
            raise Clarify("Нет совпадающей точки продолжения. Проверьте окно, размеры и рисунок.") from exc

    def complete(self):
        self.file.unlink(missing_ok=True)

def plan_id(paths):
    return sha256(json.dumps(paths,separators=(",",":"),default=int).encode()).hexdigest()


def rebuild(folder,saved,palette,report):
    from .color59 import plan
    job,target,preview,count,digest=saved
    try:
        with Image.open(folder/("source-"+job+".png")) as source:
            if source.format!="PNG" or source.width*source.height>16000000:
                raise ValueError
            image=source.convert("RGB")
    except (OSError,ValueError) as exc:
        raise Clarify("Не удалось восстановить исходный эскиз.") from exc
    new,paths,proof=plan(image,target.size,palette,report)
    if plan_id(paths)!=digest:
        # A 5907 checkpoint may predate contour refinement.
        new,paths,proof=plan(image,target.size,palette,report,legacy=True)
    if (not 0<count<=len(paths) or plan_id(paths)!=digest or
            fingerprint(new)!=fingerprint(target) or fingerprint(proof)!=fingerprint(preview)):
        raise Clarify("План рисунка изменился. Продолжение отменено.")
    return image,paths

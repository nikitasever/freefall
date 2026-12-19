"""Install in Blender. Copy only the project explicitly selected by the user."""
bl_info={"name":"Freefall 46 Draft","author":"Freefall","version":(1,0,0),
         "blender":(4,0,0),"location":"F3 > Freefall","category":"System"}
import bpy
from pathlib import Path
import uuid

state={}

def copy_scene(dest):
    if not dest.is_absolute() or dest.suffix.lower()!=".blend" or not dest.parent.is_dir():
        raise ValueError("Choose a local .blend file")
    original=bpy.data.filepath
    if original and Path(original).resolve()==dest.resolve():raise ValueError("Choose a new file")
    path=dest.parent/("checkpoint-"+uuid.uuid4().hex+".blend")
    try:
        result=bpy.ops.wm.save_as_mainfile(filepath=str(path),copy=True,relative_remap=True,check_existing=False)
        if "FINISHED" not in result or bpy.data.filepath!=original or not path.stat().st_size:
            raise RuntimeError("Copy not confirmed")
        if state.get("stamp")!=stamp(dest):raise RuntimeError("Destination changed")
        path.replace(dest)
    finally:path.unlink(missing_ok=True)
    state["stamp"]=stamp(dest)
    return 30.0

def stamp(dest):
    if dest.is_symlink():raise ValueError("Link not allowed")
    if dest.exists():
        st=dest.stat()
        return (st.st_size,st.st_mtime_ns)

def timer():
    if not state or state["source"]!=bpy.data.filepath:return None
    if bpy.app.is_job_running("RENDER") or not bpy.data.is_dirty:return 30.0
    try:return copy_scene(state["dest"])
    except Exception as exc:
        print("Freefall draft stopped",exc)
        return None

def stop():
    if bpy.app.timers.is_registered(timer):bpy.app.timers.unregister(timer)
    state.clear()

class FFStart(bpy.types.Operator):
    bl_idname="wm.freefall_draft"
    bl_label="Freefall Start Draft"
    filepath:bpy.props.StringProperty(subtype="FILE_PATH")
    def invoke(self,context,event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}
    def execute(self,context):
        dest=Path(bpy.path.abspath(self.filepath))
        if dest.exists():
            self.report({"ERROR"},"Choose a new .blend filename")
            return {"CANCELLED"}
        stop()
        state.update(source=bpy.data.filepath,dest=dest)
        try:
            copy_scene(dest)
            bpy.app.timers.register(timer,first_interval=30.0)
        except Exception as exc:
            stop()
            self.report({"ERROR"},str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}

class FFStop(bpy.types.Operator):
    bl_idname="wm.freefall_stop_draft"
    bl_label="Freefall Stop Draft"
    def execute(self,context):
        stop()
        return {"FINISHED"}

def register():
    for cls in (FFStart,FFStop):bpy.utils.register_class(cls)
def unregister():
    stop()
    for cls in (FFStop,FFStart):bpy.utils.unregister_class(cls)

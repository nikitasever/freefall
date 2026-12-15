"""UI Automation on Windows (ctypes): read an app's element tree and act on it.

The macOS side gets its element table from the app client over AX; Windows has
no client here yet, so the brain can read the same kind of table straight from
the target window through UI Automation Core (no pywin32, no vendor SDK).
Only the pieces Freefall needs are wrapped: a bounded ControlViewWalker walk of
one window's subtree, the properties the prompt shows, and the patterns that
act on an element (Invoke, Toggle, ValuePattern, SetFocus).

Everything fails soft: a missing provider, an element that vanished, or a
pattern the control does not implement returns None/False, and the caller falls
back to clicking the element's centre.
"""
from __future__ import annotations

import ctypes
import sys
from dataclasses import dataclass
from ctypes import wintypes

from ..capture.windows import region_for_app, window_for_app

MAX_NODES = 150
MAX_DEPTH = 8
MAX_SIBLINGS = 30


# --------------------------------------------------------------------- COM bits
class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _guid(text: str) -> _GUID:
    p = [part for part in text.strip("{}").split("-")]
    data4 = bytes.fromhex(p[3] + p[4] + (p[5] if len(p) > 5 else "00")) + b"\x00\x00"
    return _GUID(int(p[0], 16), int(p[1], 16), int(p[2], 16), (ctypes.c_ubyte * 8)(*data4[:8]))


IID_IUIAutomation = _guid("30cbe57d-d9d0-452a-ab13-7ac5ac4825ee")
CLSID_CUIAutomation = _guid("ff48dba4-60ef-4201-aa87-54103eef594e")
IID_INVOKE = _guid("fb377fbe-8ea6-46d5-9c73-6499642d3059")
IID_TOGGLE = _guid("94cf8058-9b8d-4ab9-8bfd-4cd0a33c8c70")
IID_VALUE = _guid("a94cd8b1-0844-4cd6-9d2d-640537ab39e9")

_HRESULT = ctypes.c_int32
_COINIT_APARTMENTTHREADED = 0x2
_CLSCTX_INPROC_SERVER = 1


def _vtable(ptr: int) -> int:
    return ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0]


def _call(ptr: int, slot: int, restype, argtypes, args) -> int:
    """Call vtable entry `slot` (IUnknown occupies 0..2). Returns the HRESULT."""
    if not ptr:
        return -1
    fn = ctypes.CFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(_vtable(ptr) + slot * 8)
    return int(fn(ptr, *args))


def _release(ptr: int) -> None:
    if ptr:
        try:
            _call(ptr, 2, _HRESULT, [], [])
        except Exception:
            pass


if sys.platform == "win32":  # COM setup; the readers below bail out elsewhere
    _ole32 = ctypes.OleDLL("ole32")
    _oleaut32 = ctypes.OleDLL("oleaut32")

    _co_create = _ole32.CoCreateInstance
    _co_create.restype = _HRESULT
    _co_create.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int32, ctypes.c_void_p,
                           ctypes.POINTER(ctypes.c_void_p)]

    _co_init = _ole32.CoInitializeEx
    _co_init.restype = _HRESULT
    _co_init.argtypes = [ctypes.c_void_p, ctypes.c_uint32]

    _sys_alloc = _oleaut32.SysAllocString
    _sys_alloc.restype = ctypes.c_void_p
    _sys_alloc.argtypes = [ctypes.c_wchar_p]
    _sys_free = _oleaut32.SysFreeString
    _sys_free.argtypes = [ctypes.c_void_p]

_AUTOMATION: int | None = None
_COM_STATE: bool | None = None


def _bstr(text: str) -> int:
    return int(_sys_alloc(text) or 0)


def _unbstr(ptr: int) -> str:
    if not ptr:
        return ""
    try:
        return ctypes.wstring_at(ptr)
    finally:
        _sys_free(ptr)


def _init_com() -> bool:
    global _COM_STATE
    if _COM_STATE is not None:
        return _COM_STATE
    hr = _co_init(None, _COINIT_APARTMENTTHREADED)
    # RPC_E_CHANGED_MODE: another apartment owns COM on this thread; calls may
    # still work, so do not refuse outright.
    _COM_STATE = hr >= 0 or hr == 0x80010106
    return _COM_STATE


def _automation() -> int | None:
    global _AUTOMATION
    if _AUTOMATION is not None:
        return _AUTOMATION
    if not _init_com():
        return None
    out = ctypes.c_void_p()
    hr = _co_create(ctypes.byref(CLSID_CUIAutomation), None, _CLSCTX_INPROC_SERVER,
                    ctypes.byref(IID_IUIAutomation), ctypes.byref(out))
    if hr < 0 or not out.value:
        return None
    _AUTOMATION = int(out.value)
    return _AUTOMATION


# -------------------------------------------------------------------- properties
class _VARIANT(ctypes.Structure):
    _fields_ = [
        ("vt", ctypes.c_ushort),
        ("wReserved1", ctypes.c_ushort),
        ("wReserved2", ctypes.c_ushort),
        ("wReserved3", ctypes.c_ushort),
        ("value", ctypes.c_void_p),
    ]


_CONTROL_TYPES = {
    50000: "Button", 50001: "Calendar", 50002: "CheckBox", 50003: "ComboBox", 50004: "RadioButton",
    50006: "Window", 50007: "TitleBar", 50008: "ToolBar", 50009: "ToolTip", 50010: "Tree",
    50011: "TreeItem", 50012: "Tab", 50013: "TabItem", 50014: "Hyperlink", 50015: "ScrollBar",
    50016: "Slider", 50017: "SpinButton", 50018: "MenuItem", 50019: "Menu", 50020: "MenuBar",
    50021: "ListItem", 50022: "List", 50023: "Image", 50024: "Group", 50025: "Custom",
    50026: "DataGrid", 50027: "DataItem", 50028: "Document", 50029: "Edit", 50030: "Separator",
    50031: "ProgressBar", 50032: "Pane", 50033: "StatusBar", 50034: "Header", 50035: "HeaderItem",
    50036: "Table", 50037: "TitleBar2", 50038: "Text", 50039: "Thumb", 50040: "WrapPanel",
}


def _get_str(el: int, slot: int) -> str:
    out = ctypes.c_void_p()
    if _call(el, slot, _HRESULT, [ctypes.POINTER(ctypes.c_void_p)], [ctypes.byref(out)]) < 0:
        return ""
    return _unbstr(out.value)


def _get_int(el: int, slot: int) -> int | None:
    out = ctypes.c_int32()
    if _call(el, slot, _HRESULT, [ctypes.POINTER(ctypes.c_int32)], [ctypes.byref(out)]) < 0:
        return None
    return int(out.value)


def _get_bool(el: int, slot: int) -> bool | None:
    value = _get_int(el, slot)
    return None if value is None else bool(value)


def _get_rect(el: int) -> tuple[int, int, int, int] | None:
    rect = wintypes.RECT()
    if _call(el, 43, _HRESULT, [ctypes.POINTER(wintypes.RECT)], [ctypes.byref(rect)]) < 0:
        return None
    return (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)


def _get_property(el: int, prop: str) -> str:
    """One string-valued UIA property (e.g. ``Value.Value``)."""
    key = _bstr(prop)
    if not key:
        return ""
    var = _VARIANT()
    var.vt = 0
    try:
        if _call(el, 10, _HRESULT, [ctypes.c_void_p, ctypes.POINTER(_VARIANT)], [key, ctypes.byref(var)]) < 0:
            return ""
        if var.vt == 8 and var.value:  # VT_BSTR
            return _unbstr(var.value)
        if var.vt == 11 and var.value:  # VT_BOOL
            return bool(ctypes.cast(var.value, ctypes.POINTER(ctypes.c_int16))[0])
        return ""
    finally:
        _sys_free(key)


def _is_password(el: int) -> bool:
    return _get_property(el, "IsPassword") == "True"


# ----------------------------------------------------------------------- walking
@dataclass
class Node:
    role: str
    name: str
    value: str
    enabled: bool
    rect: tuple[int, int, int, int] | None
    automation_id: str = ""
    ptr: int | None = None


def _describe(el: int, keep: bool) -> Node | None:
    rect = _get_rect(el)
    if rect is None or rect[2] <= 0 or rect[3] <= 0:
        return None
    localized = _get_str(el, 22)
    control_type = _get_int(el, 21)
    role = localized or _CONTROL_TYPES.get(control_type or 0, "")
    if not role:
        return None
    value = _get_property(el, "Value.Value")
    if _is_password(el):
        value = ""
    enabled = _get_bool(el, 28)
    return Node(
        role=role,
        name=_get_str(el, 23),
        value=value,
        enabled=True if enabled is None else enabled,
        rect=rect,
        automation_id=_get_str(el, 29),
        ptr=el if keep else None,
    )


def _children(walker: int, el: int, depth: int) -> list[int]:
    if depth >= MAX_DEPTH:
        return []
    found: list[int] = []
    child = ctypes.c_void_p()
    if _call(walker, 4, _HRESULT, [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
             [el, ctypes.byref(child)]) < 0 or not child.value:
        return found
    current = int(child.value)
    while current and len(found) < MAX_SIBLINGS:
        found.append(current)
        nxt = ctypes.c_void_p()
        if _call(walker, 6, _HRESULT, [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
                 [current, ctypes.byref(nxt)]) < 0 or not nxt.value:
            break
        current = int(nxt.value)
    return found


def _walk(root: int, walker: int, keep: bool) -> list[Node]:
    nodes: list[Node] = []
    stack = [(root, 0)]
    while stack and len(nodes) < MAX_NODES:
        el, depth = stack.pop()
        children = _children(walker, el, depth)
        node = _describe(el, keep)
        if not keep or node is None:
            _release(el)
        if node is not None:
            nodes.append(node)
        for child in children:
            stack.append((child, depth + 1))
    if keep:
        for node in nodes:
            if node.ptr:
                node.ptr = int(node.ptr)
    return nodes


def read_nodes(app: str, keep: bool = False) -> list[Node]:
    """Elements of `app`'s largest visible window, front-to-back order."""
    if sys.platform != "win32" or not app:
        return []
    window = window_for_app(app)
    if not window or not window.hwnd:
        return []
    automation = _automation()
    if not automation:
        return []
    walker = ctypes.c_void_p()
    if _call(automation, 14, _HRESULT, [ctypes.POINTER(ctypes.c_void_p)], [ctypes.byref(walker)]) < 0:
        return []
    if not walker.value:
        return []
    root = ctypes.c_void_p()
    if _call(automation, 6, _HRESULT, [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
             [window.hwnd, ctypes.byref(root)]) < 0 or not root.value:
        _release(walker.value)
        return []
    try:
        return _walk(int(root.value), int(walker.value), keep)
    finally:
        _release(root.value)
        _release(walker.value)


def available() -> bool:
    return sys.platform == "win32" and _automation() is not None


# ---------------------------------------------------------------------- table
def table_payload(app: str, frame, region: dict | None = None) -> dict | None:
    """An `ax.elements` payload for `app`, cropped to the captured frame."""
    if sys.platform != "win32" or not app:
        return None
    window = region if region is not None else region_for_app(app)
    if window is None:
        return None
    nodes = read_nodes(app)
    if not nodes:
        return None
    width = max(1, int(window["width"]))
    height = max(1, int(window["height"]))
    scale_x = frame.width / width
    scale_y = frame.height / height
    origin = [int(window["left"]), int(window["top"])]
    scale = [round(scale_x, 4), round(scale_y, 4)]
    elements = []
    for index, node in enumerate(nodes, 1):
        if node.rect is None:
            continue
        x = round((node.rect[0] - origin[0]) * scale_x)
        y = round((node.rect[1] - origin[1]) * scale_y)
        w = round(node.rect[2] * scale_x)
        h = round(node.rect[3] * scale_y)
        if w <= 0 or h <= 0:
            continue
        elements.append({
            "n": index,
            "role": node.role,
            "name": node.name,
            "value": node.value,
            "enabled": node.enabled,
            "x": x,
            "y": y,
            "w": w,
            "h": h,
            "uia": index,
            "uia_app": app,
            "uia_origin": origin,
            "uia_scale": scale,
        })
    return {
        "table": "uia",
        "frame_seq": int(getattr(frame, "seq", 0)),
        "frame": [int(frame.width), int(frame.height)],
        "elements": elements,
    }


# ---------------------------------------------------------------------- acting
def _pattern(el: int, iid: _GUID) -> int | None:
    out = ctypes.c_void_p()
    if _call(el, 14, _HRESULT, [ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)],
             [ctypes.byref(iid), ctypes.byref(out)]) < 0:
        return None
    return int(out.value) if out.value else None


def _invoke(el: int) -> bool:
    pattern = _pattern(el, IID_INVOKE)
    if not pattern:
        return False
    try:
        return _call(pattern, 3, _HRESULT, [], []) >= 0
    finally:
        _release(pattern)


def _toggle(el: int) -> bool:
    pattern = _pattern(el, IID_TOGGLE)
    if not pattern:
        return False
    try:
        return _call(pattern, 3, _HRESULT, [], []) >= 0
    finally:
        _release(pattern)


def _set_value(el: int, text: str) -> bool:
    pattern = _pattern(el, IID_VALUE)
    if not pattern:
        return False
    value = _bstr(text)
    try:
        if not value:
            return False
        return _call(pattern, 3, _HRESULT, [ctypes.c_void_p], [value]) >= 0
    finally:
        if value:
            _sys_free(value)
        _release(pattern)


def _set_focus(el: int) -> bool:
    return _call(el, 3, _HRESULT, [], []) >= 0


def _same_text(a: str, b: Any) -> bool:
    return " ".join((a or "").split()) == " ".join((b or "").split())


def _changed(node: Node, expected: dict) -> bool:
    if expected.get("role") and node.role.casefold() != str(expected["role"]).casefold():
        return True
    if expected.get("name") and not _same_text(node.name, expected["name"]):
        return True
    if expected.get("value") and not _same_text(node.value, expected["value"]):
        return True
    origin = expected.get("uia_origin")
    scale = expected.get("uia_scale")
    if node.rect and isinstance(origin, list) and isinstance(scale, list) and len(origin) == 2 and len(scale) == 2:
        x = round((node.rect[0] - origin[0]) * scale[0])
        y = round((node.rect[1] - origin[1]) * scale[1])
        w = round(node.rect[2] * scale[0])
        h = round(node.rect[3] * scale[1])
        if abs(x - expected.get("x", x)) > 3 or abs(y - expected.get("y", y)) > 3:
            return True
        if abs(w - expected.get("w", w)) > 3 or abs(h - expected.get("h", h)) > 3:
            return True
    return False


def act(app: str, index: int, verb: str, text: str = "", expected: dict | None = None):
    """Re-read the tree, check `expected` still matches, then act.

    Returns (ok, reason, observed): reason is None on success, else one of
    "gone", "stale", "no_action", "no_value", "no_focus"."""
    nodes = read_nodes(app, keep=True)
    try:
        if index < 1 or index > len(nodes):
            return False, "gone", None
        node = nodes[index - 1]
        if node.ptr is None:
            return False, "gone", None
        if expected is not None and _changed(node, expected):
            return False, "stale", None
        if verb == "focus":
            return (True, None, {"via": "focus"}) if _set_focus(node.ptr) else (False, "no_focus", None)
        if verb == "type":
            if _set_value(node.ptr, text):
                return True, None, {"via": "value"}
            return False, "no_value", None
        if verb == "press":
            if _invoke(node.ptr):
                return True, None, {"via": "invoke"}
            if _toggle(node.ptr):
                return True, None, {"via": "toggle"}
            if _set_focus(node.ptr):
                return True, None, {"via": "focus"}
            return False, "no_action", None
        return False, "unknown_verb", None
    finally:
        for node in nodes:
            if node.ptr:
                _release(node.ptr)

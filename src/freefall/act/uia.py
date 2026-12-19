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
import threading
from dataclasses import dataclass
from ctypes import wintypes

from ..capture.windows import region_for_app, window_for_app

MAX_NODES = 150
# Depth is not the cost bound here: MAX_NODES caps how many elements are ever
# read and MAX_SIBLINGS caps the breadth, so a shallow cut-off only hides
# controls. At 8 the interesting part of a Chromium tree (the page's fields and
# buttons, ~10-14 levels down) never reached the element table at all.
MAX_DEPTH = 64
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
    # A vtable slot *holds* a pointer to the implementation; the slot address has
    # to be dereferenced before it can be called. Handing the slot itself to
    # CFUNCTYPE executes those pointer bytes as code and faults with an access
    # violation on the first real UIA call, which silently disables every element
    # table on Windows.
    fn_ptr = ctypes.cast(_vtable(ptr) + slot * 8, ctypes.POINTER(ctypes.c_void_p))[0]
    if not fn_ptr:
        return -1
    fn = ctypes.CFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(fn_ptr)
    return int(fn(ptr, *args))


def _release(ptr: int) -> None:
    if ptr:
        try:
            _call(ptr, 2, _HRESULT, [], [])
        except Exception:
            pass


if sys.platform == "win32":  # COM setup; the readers below bail out elsewhere
    _ole32 = ctypes.OleDLL("ole32")
    # WinDLL, not OleDLL: OleDLL's function pointers misreport a 64-bit pointer
    # result (SysAllocString -> OverflowError: Python int too large to convert to
    # C long), while the same call through WinDLL returns the BSTR correctly.
    _oleaut32 = ctypes.WinDLL("oleaut32")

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

_com = threading.local()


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
    if hasattr(_com, "initialized"):
        return _com.initialized
    hr = _co_init(None, _COINIT_APARTMENTTHREADED)
    # RPC_E_CHANGED_MODE: another apartment owns COM on this thread; calls may
    # still work, so do not refuse outright.
    _com.initialized = hr >= 0 or hr == 0x80010106
    return _com.initialized


def _automation() -> int | None:
    if hasattr(_com, "automation"):
        return _com.automation
    if not _init_com():
        return None
    out = ctypes.c_void_p()
    hr = _co_create(ctypes.byref(CLSID_CUIAutomation), None, _CLSCTX_INPROC_SERVER,
                    ctypes.byref(IID_IUIAutomation), ctypes.byref(out))
    if hr < 0 or not out.value:
        return None
    _com.automation = int(out.value)
    return _com.automation


# -------------------------------------------------------------------- properties
class _VARIANT_VALUE(ctypes.Union):
    _fields_ = [
        ("bstrVal", ctypes.c_void_p),
        ("boolVal", ctypes.c_int16),
        ("lVal", ctypes.c_int32),
        ("llVal", ctypes.c_int64),
    ]


class _VARIANT(ctypes.Structure):
    _fields_ = [
        ("vt", ctypes.c_ushort),
        ("wReserved1", ctypes.c_ushort),
        ("wReserved2", ctypes.c_ushort),
        ("wReserved3", ctypes.c_ushort),
        ("value", _VARIANT_VALUE),
    ]


_CONTROL_TYPES = {
    50000: "Button", 50001: "Calendar", 50002: "CheckBox", 50003: "ComboBox", 50004: "Edit",
    50005: "Hyperlink", 50006: "Image", 50007: "ListItem", 50008: "List", 50009: "Menu",
    50010: "MenuBar", 50011: "MenuItem", 50012: "ProgressBar", 50013: "RadioButton",
    50014: "ScrollBar", 50015: "Slider", 50016: "Spinner", 50017: "StatusBar", 50018: "Tab",
    50019: "TabItem", 50020: "Text", 50021: "ToolBar", 50022: "ToolTip", 50023: "Tree",
    50024: "TreeItem", 50025: "Custom", 50026: "Group", 50027: "Thumb", 50028: "DataGrid",
    50029: "DataItem", 50030: "Document", 50031: "SplitButton", 50032: "Window", 50033: "Pane",
    50034: "Header", 50035: "HeaderItem", 50036: "Table", 50037: "TitleBar", 50038: "Separator",
    50039: "SemanticZoom", 50040: "AppBar",
}

UIA_IS_PASSWORD_PROPERTY_ID = 30019
UIA_PROCESS_ID_PROPERTY_ID = 30002
UIA_VALUE_VALUE_PROPERTY_ID = 30045
_VARIANT_CLEAR = None
if sys.platform == "win32":
    _VARIANT_CLEAR = _oleaut32.VariantClear
    _VARIANT_CLEAR.restype = _HRESULT
    _VARIANT_CLEAR.argtypes = [ctypes.POINTER(_VARIANT)]


def _variant_result(value: _VARIANT) -> str | bool | int | None:
    if value.vt == 8:  # VT_BSTR
        return ctypes.wstring_at(value.value.bstrVal) if value.value.bstrVal else ""
    if value.vt == 11:  # VT_BOOL (VARIANT_BOOL is inline, not a pointer)
        return value.value.boolVal != 0
    if value.vt == 3:  # VT_I4
        return int(value.value.lVal)
    return None


def _get_property(el: int, property_id: int) -> str | bool | int | None:
    """Get one UIA property using its numeric PROPERTYID."""
    value = _VARIANT()
    if _call(
        el,
        10,
        _HRESULT,
        [ctypes.c_int32, ctypes.POINTER(_VARIANT)],
        [property_id, ctypes.byref(value)],
    ) < 0:
        return None
    try:
        return _variant_result(value)
    finally:
        if _VARIANT_CLEAR is not None:
            _VARIANT_CLEAR(ctypes.byref(value))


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


def _is_password(el: int) -> bool | None:
    value = _get_property(el, UIA_IS_PASSWORD_PROPERTY_ID)
    return value if isinstance(value, bool) else None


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


def _describe(el: int, keep: bool, is_password: bool | None = None) -> Node | None:
    rect = _get_rect(el)
    if rect is None or rect[2] <= 0 or rect[3] <= 0:
        return None
    if is_password is None:
        is_password = _is_password(el)
    if is_password is not False:
        return None
    localized = _get_str(el, 22)
    control_type = _get_int(el, 21)
    role = localized or _CONTROL_TYPES.get(control_type or 0, "")
    if not role:
        return None
    value = _get_property(el, UIA_VALUE_VALUE_PROPERTY_ID)
    if not isinstance(value, str):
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


def _walk(root: int, walker: int, keep: bool, target_pid: int, limit: int = MAX_NODES, tabs_only=False) -> list[Node]:
    nodes: list[Node] = []
    stack = [(root, 0)]
    scanned=0
    while stack and len(nodes) < limit and (not tabs_only or scanned<600):
        scanned+=1
        el, depth = stack.pop()
        process_id = _get_property(el, UIA_PROCESS_ID_PROPERTY_ID)
        if not isinstance(process_id, int) or isinstance(process_id, bool) or process_id != target_pid:
            _release(el)
            continue
        is_password = _is_password(el)
        if is_password is not False:
            _release(el)
            continue
        if tabs_only:
            kind=_get_int(el,21)
            if kind!=50019:  # UIA_TabItemControlTypeId
                if kind!=50030:  # Never search the web document for browser tabs.
                    stack.extend((child,depth+1) for child in reversed(_children(walker,el,depth)))
                _release(el)
                continue
        children = [] if tabs_only else _children(walker, el, depth)
        if tabs_only:
            # Minimized windows may expose a tab name without a usable rectangle.
            node=Node(role="tabitem",name=_get_str(el,23),value="",enabled=_get_bool(el,28) is not False,
                      rect=_get_rect(el) or (0,0,0,0),automation_id="",ptr=el if keep else None)
        else:
            node = _describe(el, keep, is_password=False)
        if not keep or node is None:
            _release(el)
        if node is not None:
            nodes.append(node)
        stack.extend((child, depth + 1) for child in reversed(children))
    for el, _depth in stack:
        _release(el)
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
    return window_nodes(window, keep)


def window_nodes(window, keep=False, limit=MAX_NODES, *, tabs_only=False):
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
        # _walk consumes a reference for every element; keep the caller's root
        # reference separate so a retained root remains valid for `act`.
        _call(root.value, 1, ctypes.c_ulong, [], [])
        return _walk(int(root.value), int(walker.value), keep, window.pid, limit, tabs_only)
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
# `IUIAutomationElement::GetCurrentPattern` takes a numeric PATTERNID
# (UIAutomationClient.h), not the pattern interface id, and returns the pattern
# as IUnknown: the interface ids below identify what that pointer supports.
#   UIA_InvokePatternId = 10000, UIA_ValuePatternId = 10002, UIA_TogglePatternId = 10015
PATTERN_INVOKE = 10000
PATTERN_VALUE = 10002
PATTERN_TOGGLE = 10015
# Vtable 16 on IUIAutomationElement (IUnknown 0..2).
_GET_CURRENT_PATTERN = 16
_QUERY_INTERFACE = 0
# First method after IUnknown on the pattern interfaces: UIA declares the
# methods before the property getters, so SetValue is 3 on the value pattern
# (verified against a live Chromium edit control).
_INVOKE_SLOT = 3
_TOGGLE_SLOT = 3
_SET_VALUE_SLOT = 3


def _pattern(el: int, pattern_id: int, iid: _GUID) -> int | None:
    """`GetCurrentPattern` (vtable 16) plus QueryInterface for the pattern.

    The interface it returns is only reachable through QI: calling the pattern's
    methods straight on that pointer answers S_OK and does nothing at all."""
    unk = ctypes.c_void_p()
    if _call(el, _GET_CURRENT_PATTERN, _HRESULT,
             [ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)],
             [pattern_id, ctypes.byref(unk)]) < 0 or not unk.value:
        return None
    out = ctypes.c_void_p()
    try:
        if _call(unk.value, _QUERY_INTERFACE, _HRESULT,
                 [ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)],
                 [ctypes.byref(iid), ctypes.byref(out)]) < 0:
            return None
        return int(out.value) if out.value else None
    finally:
        _release(unk.value)


def _invoke(el: int) -> bool:
    pattern = _pattern(el, PATTERN_INVOKE, IID_INVOKE)
    if not pattern:
        return False
    try:
        return _call(pattern, _INVOKE_SLOT, _HRESULT, [], []) >= 0
    finally:
        _release(pattern)


def _toggle(el: int) -> bool:
    pattern = _pattern(el, PATTERN_TOGGLE, IID_TOGGLE)
    if not pattern:
        return False
    try:
        return _call(pattern, _TOGGLE_SLOT, _HRESULT, [], []) >= 0
    finally:
        _release(pattern)


def _set_value(el: int, text: str) -> bool:
    pattern = _pattern(el, PATTERN_VALUE, IID_VALUE)
    if not pattern:
        return False
    value = _bstr(text)
    try:
        if not value:
            return False
        return _call(pattern, _SET_VALUE_SLOT, _HRESULT, [ctypes.c_void_p], [value]) >= 0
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

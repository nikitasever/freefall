"""Can we trust a file on Windows? (owner + write access, via ctypes).

The POSIX check in `chatgpt` uses owner uid and mode bits; Windows has neither.
This module answers the same question with the two things that matter there: the
file (or folder) is owned by this user, an administrator or SYSTEM, and its
security descriptor does not let anybody else rewrite it. Both are read with
`GetNamedSecurityInfoW`; the DACL is walked ACE by ACE and compared to
`ConvertSidToStringSidW` output, so no pywin32 is needed.

Everything fails closed: an unreadable security descriptor, a NULL DACL (which
means "everybody has full control") or an unparseable ACE is untrusted.
"""
from __future__ import annotations

import ctypes
import struct
import sys
from ctypes import wintypes

ADMINS_SID = "S-1-5-32-544"
SYSTEM_SID = "S-1-5-18"

# Access masks that let a principal replace the file or rewrite its security.
WRITE_MASK = (
    0x00000002  # FILE_WRITE_DATA / FILE_ADD_FILE
    | 0x00000004  # FILE_APPEND_DATA / FILE_ADD_SUBDIRECTORY
    | 0x00000010  # FILE_WRITE_EA
    | 0x00000040  # FILE_DELETE_CHILD
    | 0x00000100  # FILE_WRITE_ATTRIBUTES
    | 0x00010000  # DELETE
    | 0x00040000  # FILE_WRITE_DAC
    | 0x00080000  # FILE_WRITE_OWNER
    | 0x40000000  # GENERIC_WRITE
    | 0x10000000  # GENERIC_ALL
)
_ACE_ALLOWED = 0


class _ACL_HEADER(ctypes.Structure):
    _fields_ = [
        ("AclRevision", ctypes.c_ubyte),
        ("Sbz1", ctypes.c_ubyte),
        ("AclSize", wintypes.WORD),
        ("AceCount", wintypes.WORD),
        ("Sbz2", wintypes.WORD),
    ]


def _write_mask_grants(mask: int) -> bool:
    return bool(mask & WRITE_MASK)


def _aces_safe(aces: list | None, user: str | None) -> bool:
    """True when no allow-ACE with a write mask names an untrusted principal."""
    if aces is None:  # NULL DACL: everybody has full control
        return False
    trusted = {user, ADMINS_SID, SYSTEM_SID}
    for sid, mask, allow in aces:
        if allow and _write_mask_grants(mask) and sid not in trusted:
            return False
    return True


def _sid_string_bytes(raw: bytes) -> str | None:
    if len(raw) < 8 or raw[0] != 1:
        return None
    count = raw[1]
    if len(raw) < 8 + 4 * count:
        return None
    authority = int.from_bytes(raw[2:8], "big")
    subauthorities = struct.unpack_from(f"<{count}I", raw, 8) if count else ()
    suffix = "".join(f"-{part}" for part in subauthorities)
    return f"S-{raw[0]}-{authority}{suffix}"


def _parse_aces(raw: bytes) -> list | None:
    """Parse a bounded ACL; malformed or unsupported ACEs fail closed."""
    if len(raw) < ctypes.sizeof(_ACL_HEADER):
        return None
    revision, _sbz1, size, count, _sbz2 = struct.unpack_from("<BBHHH", raw)
    if revision not in (2, 4) or size < ctypes.sizeof(_ACL_HEADER) or size > len(raw) or count > 256:
        return None
    aces = []
    offset = ctypes.sizeof(_ACL_HEADER)
    allowed = {0, 5, 9, 11}  # standard, object, callback and callback-object allow
    denied = {1, 6, 10, 12}
    non_access = {2, 3, 7, 8, 13, 14, 17}
    for _ in range(count):
        if offset + 4 > size:
            return None
        ace_type, _flags, ace_size = struct.unpack_from("<BBH", raw, offset)
        if ace_size < 8 or offset + ace_size > size:
            return None
        if ace_type not in allowed | denied | non_access:
            return None
        if ace_type in allowed:
            mask = struct.unpack_from("<I", raw, offset + 4)[0]
            sid_offset = 8
            if ace_type in {5, 11}:
                if ace_size < 12:
                    return None
                object_flags = struct.unpack_from("<I", raw, offset + 8)[0]
                sid_offset = 12 + (16 if object_flags & 1 else 0) + (16 if object_flags & 2 else 0)
            sid = _sid_string_bytes(raw[offset + sid_offset:offset + ace_size])
            if sid is None:
                return None
            aces.append((sid, mask, True))
        offset += ace_size
    return aces


if sys.platform != "win32":  # the ctypes part below needs advapi32

    def inspect(path):
        return None

    def current_user_sid() -> str | None:
        return None

else:
    _ADV = ctypes.WinDLL("advapi32", use_last_error=True)
    _KERNEL = ctypes.WinDLL("kernel32", use_last_error=True)

    _GetNamedSecurityInfoW = _ADV.GetNamedSecurityInfoW
    _GetNamedSecurityInfoW.restype = wintypes.DWORD
    _GetNamedSecurityInfoW.argtypes = [
        ctypes.c_wchar_p, ctypes.c_int, ctypes.c_uint,
        ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
    ]

    _ConvertSidToStringSidW = _ADV.ConvertSidToStringSidW
    _ConvertSidToStringSidW.restype = wintypes.BOOL
    _ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]

    _LocalFree = _KERNEL.LocalFree
    _LocalFree.restype = ctypes.c_void_p
    _LocalFree.argtypes = [ctypes.c_void_p]

    _OpenProcessToken = _ADV.OpenProcessToken
    _OpenProcessToken.restype = wintypes.BOOL
    _OpenProcessToken.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]

    _GetTokenInformation = _ADV.GetTokenInformation
    _GetTokenInformation.restype = wintypes.BOOL
    _GetTokenInformation.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p,
                                     wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]

    _CloseHandle = _KERNEL.CloseHandle
    _CloseHandle.argtypes = [ctypes.c_void_p]

    class _SID_AND_ATTRIBUTES(ctypes.Structure):
        _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]

    class _TOKEN_USER(ctypes.Structure):
        _fields_ = [("User", _SID_AND_ATTRIBUTES)]

    _USER_SID: str | None = None


    def _sid_string(sid: int) -> str | None:
        if not sid:
            return None
        out = ctypes.c_void_p()
        if not _ConvertSidToStringSidW(sid, ctypes.byref(out)) or not out.value:
            return None
        try:
            return ctypes.wstring_at(out.value)
        finally:
            _LocalFree(out)


    def _current_user_sid() -> str | None:
        global _USER_SID
        if _USER_SID is not None:
            return _USER_SID
        token = ctypes.c_void_p()
        if not _OpenProcessToken(_KERNEL.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
            return None
        try:
            size = wintypes.DWORD()
            _GetTokenInformation(token, 1, None, 0, ctypes.byref(size))  # TokenUser
            buffer = ctypes.create_string_buffer(size.value)
            if not _GetTokenInformation(token, 1, buffer, size, ctypes.byref(size)):
                return None
            user = ctypes.cast(buffer, ctypes.POINTER(_TOKEN_USER)).contents
            _USER_SID = _sid_string(user.User.Sid)
            return _USER_SID
        finally:
            _CloseHandle(token)


    def current_user_sid() -> str | None:
        return _current_user_sid()


    def inspect(path) -> tuple | None:
        """(owner SID string, [(sid, mask, allow), ...]) or None; aces None = NULL DACL."""
        owner = ctypes.c_void_p()
        group = ctypes.c_void_p()
        dacl = ctypes.c_void_p()
        sacl = ctypes.c_void_p()
        descriptor = ctypes.c_void_p()
        rc = _GetNamedSecurityInfoW(
            ctypes.c_wchar_p(str(path)), 1, 0x5,  # SE_FILE_OBJECT, OWNER | DACL
            ctypes.byref(owner), ctypes.byref(group), ctypes.byref(dacl),
            ctypes.byref(sacl), ctypes.byref(descriptor),
        )
        if rc != 0 or not descriptor.value:
            return None
        try:
            owner_sid = _sid_string(owner.value) if owner.value else None
            if not dacl.value:
                return (owner_sid, None)
            header = ctypes.cast(dacl, ctypes.POINTER(_ACL_HEADER))[0]
            return (owner_sid, _parse_aces(ctypes.string_at(dacl, header.AclSize)))
        finally:
            _LocalFree(descriptor)


def _trusted_impl(path) -> bool:
    info = inspect(path)
    if info is None:
        return False
    owner, aces = info
    if owner is None or owner not in (current_user_sid(), ADMINS_SID, SYSTEM_SID):
        return False
    return _aces_safe(aces, current_user_sid())


def trusted(path) -> bool:
    """Owned by an admin/SYSTEM/this user and not writable by anybody else."""
    if sys.platform != "win32":
        return False
    return _trusted_impl(path)

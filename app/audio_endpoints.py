# -*- coding: utf-8 -*-
"""Windows CoreAudio render endpoints via raw COM vtables (ctypes only, zero external deps).

* enumerate ACTIVE render endpoints (id + friendly name), cached for a short time
* match configured devices to endpoints by regex (pure function, unit-tested)
* read / write endpoint volume either as Windows scalar percent or through a calibrated LUT
* query / set the default render endpoint (used by the OSD to decide whether to take over keys)

Nothing touches ``ctypes.windll`` at import time, so the module imports on any OS.
"""
from __future__ import annotations

import ctypes
import sys
import threading
import time
from ctypes import POINTER, byref, c_float, c_int, c_long, c_ubyte, c_uint16, c_uint32, c_ulong, c_ushort, c_void_p, c_wchar_p
from typing import Iterable, Sequence

_tls = threading.local()
_cache_lock = threading.Lock()
_cache: dict[str, object] = {"ts": 0.0, "items": []}

CLSID_MMDeviceEnumerator = "{BCDE0395-E52F-467C-8E3D-C4579291692E}"
IID_IMMDeviceEnumerator = "{A95664D2-9614-4F35-A746-DE8DB63617E6}"
IID_IAudioEndpointVolume = "{5CDF2C82-841E-4546-9722-0CF74078229A}"
PKEY_Device_FriendlyName = ("{A45C254E-DF1C-4EFD-8020-67D146A850E0}", 14)
CLSID_PolicyConfig = "{870af99c-171d-4f9e-af0d-e63df40c2bc9}"
IID_IPolicyConfig = "{f8679f50-850a-41cf-9c72-430f290290c8}"
CLSCTX_ALL = 0x17
E_RENDER, DEVICE_STATE_ACTIVE = 0, 1


# ------------------------------------------------------------------ pure helpers
def match_devices(devices: Sequence, endpoints: Iterable[tuple[str, str]]) -> dict[str, tuple[str, str] | None]:
    """Map each configured device id to the first *unclaimed* endpoint whose name matches.

    Devices are resolved in config order and an endpoint can be claimed only once, so two
    identical speakers can be told apart by a more specific regex listed first.
    """
    eps = list(endpoints)
    claimed: set[str] = set()
    out: dict[str, tuple[str, str] | None] = {}
    for dev in devices:
        hit = None
        for ep_id, name in eps:
            if ep_id in claimed:
                continue
            if dev.match.search(name or ""):
                hit = (ep_id, name)
                claimed.add(ep_id)
                break
        out[dev.id] = hit
    return out


def scalar_to_pct(scalar: float) -> float:
    return round(max(0.0, min(1.0, float(scalar))) * 100.0, 1)


def pct_to_scalar(pct: float) -> float:
    return max(0.0, min(1.0, float(pct) / 100.0))


# ------------------------------------------------------------------ COM plumbing (lazy)
class GUID(ctypes.Structure):
    _fields_ = [("Data1", c_uint32), ("Data2", c_uint16), ("Data3", c_uint16), ("Data4", c_ubyte * 8)]


class PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", c_uint32)]


class PROPVARIANT(ctypes.Structure):
    _fields_ = [("vt", c_ushort), ("r1", c_ushort), ("r2", c_ushort), ("r3", c_ushort), ("p", c_void_p), ("p2", c_void_p)]


def _ole32():
    if sys.platform != "win32":
        raise OSError("CoreAudio is only available on Windows")
    return ctypes.windll.ole32


def _guid(s: str) -> GUID:
    g = GUID()
    _ole32().CLSIDFromString(c_wchar_p(s), byref(g))
    return g


def _vt(ptr, idx: int):
    return ctypes.cast(ptr, POINTER(POINTER(c_void_p))).contents[idx]


def _release(ptr) -> None:
    if ptr:
        ctypes.WINFUNCTYPE(c_ulong, c_void_p)(_vt(ptr, 2))(ptr)


def _ensure_com() -> None:
    if not getattr(_tls, "ok", False):
        _ole32().CoInitialize(None)
        _tls.ok = True


def _enumerator():
    _ensure_com()
    p_enum = c_void_p()
    hr = _ole32().CoCreateInstance(byref(_guid(CLSID_MMDeviceEnumerator)), None, CLSCTX_ALL,
                                   byref(_guid(IID_IMMDeviceEnumerator)), byref(p_enum))
    return p_enum if hr == 0 and p_enum else None


def _device_id(p_dev) -> str:
    get_id = ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(c_void_p))(_vt(p_dev, 5))
    pid = c_void_p()
    if get_id(p_dev, byref(pid)) == 0 and pid.value:
        s = ctypes.wstring_at(pid.value)
        _ole32().CoTaskMemFree(pid)
        return s
    return ""


def _friendly_name(p_dev) -> str:
    open_ps = ctypes.WINFUNCTYPE(c_long, c_void_p, c_uint32, POINTER(c_void_p))(_vt(p_dev, 4))
    p_ps = c_void_p()
    if open_ps(p_dev, 0, byref(p_ps)) != 0 or not p_ps:
        return ""
    try:
        get_val = ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(PROPERTYKEY), POINTER(PROPVARIANT))(_vt(p_ps, 5))
        key = PROPERTYKEY(_guid(PKEY_Device_FriendlyName[0]), PKEY_Device_FriendlyName[1])
        pv = PROPVARIANT()
        name = ""
        if get_val(p_ps, byref(key), byref(pv)) == 0:
            if pv.vt == 31 and pv.p:  # VT_LPWSTR
                name = ctypes.wstring_at(pv.p)
            _ole32().PropVariantClear(byref(pv))
        return name
    finally:
        _release(p_ps)


def list_active_render_endpoints(max_age: float = 2.0) -> list[tuple[str, str]]:
    """``[(endpoint_id, friendly_name), ...]`` for every ACTIVE render endpoint."""
    now = time.time()
    with _cache_lock:
        if _cache["items"] and now - float(_cache["ts"]) < max_age:
            return list(_cache["items"])  # type: ignore[arg-type]
    results: list[tuple[str, str]] = []
    p_enum = _enumerator()
    if not p_enum:
        return results
    try:
        enum_fn = ctypes.WINFUNCTYPE(c_long, c_void_p, c_uint32, c_uint32, POINTER(c_void_p))(_vt(p_enum, 3))
        p_col = c_void_p()
        if enum_fn(p_enum, E_RENDER, DEVICE_STATE_ACTIVE, byref(p_col)) != 0 or not p_col:
            return results
        try:
            get_cnt = ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(c_uint32))(_vt(p_col, 3))
            get_item = ctypes.WINFUNCTYPE(c_long, c_void_p, c_uint32, POINTER(c_void_p))(_vt(p_col, 4))
            cnt = c_uint32()
            if get_cnt(p_col, byref(cnt)) != 0:
                return results
            for i in range(cnt.value):
                p_dev = c_void_p()
                if get_item(p_col, i, byref(p_dev)) != 0 or not p_dev:
                    continue
                try:
                    dev_id = _device_id(p_dev)
                    if dev_id:
                        results.append((dev_id, _friendly_name(p_dev)))
                finally:
                    _release(p_dev)
        finally:
            _release(p_col)
    finally:
        _release(p_enum)
    with _cache_lock:
        _cache["ts"] = now
        _cache["items"] = list(results)
    return results


def get_default_render() -> tuple[str, str]:
    """``(endpoint_id, friendly_name)`` of the default multimedia render endpoint ('' if none)."""
    p_enum = _enumerator()
    if not p_enum:
        return "", ""
    try:
        get_def = ctypes.WINFUNCTYPE(c_long, c_void_p, c_int, c_int, POINTER(c_void_p))(_vt(p_enum, 4))
        p_dev = c_void_p()
        if get_def(p_enum, E_RENDER, 1, byref(p_dev)) != 0 or not p_dev:  # eMultimedia
            return "", ""
        try:
            return _device_id(p_dev), _friendly_name(p_dev)
        finally:
            _release(p_dev)
    finally:
        _release(p_enum)


def set_default_render(endpoint_id: str) -> bool:
    """Make ``endpoint_id`` the default for console/multimedia/communications (IPolicyConfig)."""
    _ensure_com()
    pc = c_void_p()
    if _ole32().CoCreateInstance(byref(_guid(CLSID_PolicyConfig)), None, CLSCTX_ALL,
                                 byref(_guid(IID_IPolicyConfig)), byref(pc)) != 0 or not pc:
        return False
    try:
        set_def = ctypes.WINFUNCTYPE(c_long, c_void_p, c_wchar_p, c_int)(_vt(pc, 13))
        return all(set_def(pc, endpoint_id, role) == 0 for role in (0, 1, 2))
    finally:
        _release(pc)


class _EndpointVolume:
    """Context manager around IAudioEndpointVolume for one endpoint id."""

    def __init__(self, endpoint_id: str) -> None:
        self.endpoint_id = endpoint_id
        self.ptr = None

    def __enter__(self):
        p_enum = _enumerator()
        if not p_enum:
            return None
        try:
            get_dev = ctypes.WINFUNCTYPE(c_long, c_void_p, c_wchar_p, POINTER(c_void_p))(_vt(p_enum, 5))
            p_dev = c_void_p()
            if get_dev(p_enum, self.endpoint_id, byref(p_dev)) != 0 or not p_dev:
                return None
            try:
                activate = ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(GUID), c_uint32, c_void_p, POINTER(c_void_p))(_vt(p_dev, 3))
                p_vol = c_void_p()
                if activate(p_dev, byref(_guid(IID_IAudioEndpointVolume)), CLSCTX_ALL, None, byref(p_vol)) != 0 or not p_vol:
                    return None
                self.ptr = p_vol
                return self
            finally:
                _release(p_dev)
        finally:
            _release(p_enum)

    def __exit__(self, *exc) -> None:
        _release(self.ptr)
        self.ptr = None

    # IAudioEndpointVolume vtable: 6 SetMasterVolumeLevel, 7 SetMasterVolumeLevelScalar,
    # 8 GetMasterVolumeLevel, 9 GetMasterVolumeLevelScalar, 14 SetMute, 15 GetMute, 20 GetVolumeRange
    def _get_float(self, idx: int) -> float:
        fn = ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(c_float))(_vt(self.ptr, idx))
        v = c_float()
        fn(self.ptr, byref(v))
        return float(v.value)

    def db(self) -> float:
        return round(self._get_float(8), 2)

    def scalar(self) -> float:
        return self._get_float(9)

    def muted(self) -> bool:
        fn = ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(c_int))(_vt(self.ptr, 15))
        v = c_int()
        fn(self.ptr, byref(v))
        return bool(v.value)

    def db_range(self) -> tuple[float, float]:
        fn = ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(c_float), POINTER(c_float), POINTER(c_float))(_vt(self.ptr, 20))
        lo, hi, inc = c_float(), c_float(), c_float()
        if fn(self.ptr, byref(lo), byref(hi), byref(inc)) != 0:
            return -96.0, 0.0
        return float(lo.value), float(hi.value)

    def set_db(self, db: float) -> bool:
        lo, hi = self.db_range()
        fn = ctypes.WINFUNCTYPE(c_long, c_void_p, c_float, c_void_p)(_vt(self.ptr, 6))
        return fn(self.ptr, c_float(max(lo, min(hi, float(db)))), None) == 0

    def set_scalar(self, scalar: float) -> bool:
        fn = ctypes.WINFUNCTYPE(c_long, c_void_p, c_float, c_void_p)(_vt(self.ptr, 7))
        return fn(self.ptr, c_float(max(0.0, min(1.0, float(scalar)))), None) == 0

    def set_mute(self, muted: bool) -> bool:
        fn = ctypes.WINFUNCTYPE(c_long, c_void_p, c_int, c_void_p)(_vt(self.ptr, 14))
        return fn(self.ptr, 1 if muted else 0, None) == 0


class CoreAudioBackend:
    """Real hardware backend. The console server talks to anything with this interface."""

    def list_endpoints(self, max_age: float = 2.0) -> list[tuple[str, str]]:
        return list_active_render_endpoints(max_age=max_age)

    def get_volume(self, endpoint_id: str, lut=None) -> dict | None:
        with _EndpointVolume(endpoint_id) as ev:
            if ev is None:
                return None
            db = ev.db()
            pct = lut.db_to_pct(db) if lut is not None else scalar_to_pct(ev.scalar())
            return {"pct": pct, "db": db, "muted": ev.muted()}

    def set_volume(self, endpoint_id: str, pct: float | None = None, muted: bool | None = None, lut=None) -> bool:
        with _EndpointVolume(endpoint_id) as ev:
            if ev is None:
                return False
            ok = True
            if pct is not None:
                ok = (ev.set_db(lut.pct_to_db(pct)) if lut is not None else ev.set_scalar(pct_to_scalar(pct))) and ok
            if muted is not None:
                ok = ev.set_mute(bool(muted)) and ok
            return ok

    def get_db(self, endpoint_id: str) -> float | None:
        with _EndpointVolume(endpoint_id) as ev:
            return None if ev is None else ev.db()

    def set_db(self, endpoint_id: str, db: float) -> bool:
        with _EndpointVolume(endpoint_id) as ev:
            return False if ev is None else ev.set_db(db)


if __name__ == "__main__":
    for ep_id, ep_name in list_active_render_endpoints(max_age=0):
        print(f"ACTIVE | {ep_name}")
    print("DEFAULT |", get_default_render()[1])

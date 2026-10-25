"""Rollback nativo de un driver con `DiRollbackDriver` (newdev.dll).

Es la misma operacion que "Volver al driver anterior" del Administrador de
dispositivos. Necesita localizar el dispositivo por su hardware ID (el que
publica WUAPI como `DriverHardwareID`), asi que se enumeran los dispositivos
presentes con SetupAPI y se compara `SPDRP_HARDWAREID`.

Si Windows ya no conserva el driver anterior, la llamada falla y la UI
ofrece el punto de restauracion del sistema.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes

from ..utils import is_admin
from .models import RollbackOutcome

_DIGCF_PRESENT = 0x2
_DIGCF_ALLCLASSES = 0x4
_SPDRP_HARDWAREID = 0x1
_ERROR_NO_MORE_ITEMS = 259


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _SP_DEVINFO_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("ClassGuid", _GUID),
        ("DevInst", wintypes.DWORD),
        ("Reserved", ctypes.c_void_p),
    ]


def _load_apis():
    """Cargar setupapi/newdev con prototipos correctos (seguro en 64 bits)."""
    setupapi = ctypes.WinDLL("setupapi.dll", use_last_error=True)
    newdev = ctypes.WinDLL("newdev.dll", use_last_error=True)

    setupapi.SetupDiGetClassDevsW.argtypes = [
        ctypes.c_void_p, wintypes.LPCWSTR, ctypes.c_void_p, wintypes.DWORD]
    setupapi.SetupDiGetClassDevsW.restype = wintypes.HANDLE
    setupapi.SetupDiEnumDeviceInfo.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(_SP_DEVINFO_DATA)]
    setupapi.SetupDiEnumDeviceInfo.restype = wintypes.BOOL
    setupapi.SetupDiGetDeviceRegistryPropertyW.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(_SP_DEVINFO_DATA), wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.BYTE),
        wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    setupapi.SetupDiGetDeviceRegistryPropertyW.restype = wintypes.BOOL
    setupapi.SetupDiDestroyDeviceInfoList.argtypes = [wintypes.HANDLE]
    setupapi.SetupDiDestroyDeviceInfoList.restype = wintypes.BOOL

    newdev.DiRollbackDriver.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(_SP_DEVINFO_DATA), wintypes.DWORD,
        wintypes.HWND, ctypes.POINTER(wintypes.BOOL)]
    newdev.DiRollbackDriver.restype = wintypes.BOOL
    return setupapi, newdev


def _hardware_ids(setupapi, device_set, data) -> list[str]:
    """Hardware IDs de un dispositivo (REG_MULTI_SZ), en minusculas."""
    buffer = ctypes.create_unicode_buffer(4096)
    needed = wintypes.DWORD()
    ok = setupapi.SetupDiGetDeviceRegistryPropertyW(
        device_set, ctypes.byref(data), _SPDRP_HARDWAREID, None,
        ctypes.cast(buffer, ctypes.POINTER(wintypes.BYTE)),
        ctypes.sizeof(buffer), ctypes.byref(needed))
    if not ok:
        return []
    raw = buffer[:needed.value // ctypes.sizeof(ctypes.c_wchar)]
    return [part.strip().lower() for part in raw.split("\x00") if part.strip()]


def find_device(hardware_id: str) -> tuple[int | None, _SP_DEVINFO_DATA | None]:
    """Buscar un dispositivo presente por hardware ID.

    Returns:
        tuple: (device_set, SP_DEVINFO_DATA) o (None, None). El llamador
        debe liberar device_set con SetupDiDestroyDeviceInfoList.
    """
    target = (hardware_id or "").strip().lower()
    if not target:
        return None, None
    setupapi, _newdev = _load_apis()
    device_set = setupapi.SetupDiGetClassDevsW(
        None, None, None, _DIGCF_PRESENT | _DIGCF_ALLCLASSES)
    if not device_set or device_set == ctypes.c_void_p(-1).value:
        return None, None
    data = _SP_DEVINFO_DATA()
    data.cbSize = ctypes.sizeof(_SP_DEVINFO_DATA)
    index = 0
    while setupapi.SetupDiEnumDeviceInfo(device_set, index,
                                         ctypes.byref(data)):
        if target in _hardware_ids(setupapi, device_set, data):
            return device_set, data
        index += 1
    setupapi.SetupDiDestroyDeviceInfoList(device_set)
    return None, None


def rollback_driver(hardware_id: str, device: str = "") -> RollbackOutcome:
    """Volver al driver anterior del dispositivo indicado.

    Args:
        hardware_id: Hardware ID publicado por WUAPI.
        device: Nombre para el mensaje/registro (opcional).

    Returns:
        RollbackOutcome: ok=True solo si Windows acepto el rollback.
    """
    if not is_admin():
        return RollbackOutcome(hardware_id, device, False, "admin")
    try:
        setupapi, newdev = _load_apis()
    except (AttributeError, OSError) as exc:
        return RollbackOutcome(hardware_id, device, False, f"unavailable: {exc}")
    device_set, data = find_device(hardware_id)
    if device_set is None or data is None:
        return RollbackOutcome(hardware_id, device, False, "not_found")
    try:
        reboot = wintypes.BOOL()
        ok = newdev.DiRollbackDriver(device_set, ctypes.byref(data), 0, None,
                                     ctypes.byref(reboot))
        if not ok:
            return RollbackOutcome(
                hardware_id, device, False,
                f"win32:{ctypes.get_last_error()}")
        return RollbackOutcome(hardware_id, device, True)
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(device_set)

"""Preflight de seguridad antes de instalar drivers.

Nada de esto toca la capa de borrado del limpiador. Antes de instalar:

1. Se comprueban bloqueos: admin, bateria, poco disco, reinicio pendiente y
   conexion.
2. Se crea un punto de restauracion con `SRSetRestorePointW` (srclient.dll),
   que NO tiene el limite de 24 h de `Checkpoint-Computer`.
3. Se exportan los drivers actuales con `pnputil /export-driver`.

Si el punto de restauracion falla, se aborta. Si el backup falla, se avisa
pero se continua (puede fallar legitimamente si no hay drivers de terceros).
"""

from __future__ import annotations

import ctypes
import os
import shutil
import socket
import subprocess
from ctypes import wintypes
from datetime import datetime

from ..audit_log import audit
from ..paths import get_user_data_dir
from ..utils import is_admin, system32_exe
from .models import SafetyReport

# 1 GiB: un paquete de driver + su instalacion necesita espacio holgado.
_MIN_FREE_BYTES = 1 << 30

_RESTORE_DESCRIPTION = "LimpiaPro: actualizacion de drivers"

_PENDING_CHECKS = (
    (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based "
     r"Servicing\RebootPending", None),
    (r"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto "
     r"Update\RebootRequired", None),
    (r"SYSTEM\CurrentControlSet\Control\Session Manager",
     "PendingFileRenameOperations"),
)

# SRSetRestorePointW event types / restore point types.
_BEGIN_SYSTEM_CHANGE = 100
_END_SYSTEM_CHANGE = 101
_MODIFY_SETTINGS = 12


class _RESTOREPOINTINFO(ctypes.Structure):
    """RESTOREPOINTINFO de srclient.dll."""

    _fields_ = [
        ("dwEventType", wintypes.DWORD),
        ("dwRestorePtType", wintypes.DWORD),
        ("llSequenceNumber", ctypes.c_int64),
        ("szDescription", ctypes.c_wchar * 256),
    ]


class _STATEMGRSTATUS(ctypes.Structure):
    """STATEMGRSTATUS de srclient.dll."""

    _fields_ = [
        ("nStatus", wintypes.DWORD),
        ("llSequenceNumber", ctypes.c_int64),
    ]


def backup_dir() -> str:
    """Carpeta nueva para exportar los drivers actuales (con marca de tiempo)."""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return os.path.join(get_user_data_dir(), "driver_backups", stamp)


def on_ac_power() -> bool:
    """True si el equipo esta conectado a la corriente (o es desconocido)."""
    class _PowerStatus(ctypes.Structure):
        _fields_ = [
            ("ACLineStatus", wintypes.BYTE),
            ("BatteryFlag", wintypes.BYTE),
            ("BatteryLifePercent", wintypes.BYTE),
            ("Reserved1", wintypes.BYTE),
            ("BatteryLifeTime", wintypes.DWORD),
            ("BatteryFullLifeTime", wintypes.DWORD),
        ]

    try:
        status = _PowerStatus()
        if not ctypes.windll.kernel32.GetSystemPowerStatus(
                ctypes.byref(status)):
            return True
        return status.ACLineStatus != 0  # 0 = bateria; 255 = desconocido
    except (AttributeError, OSError):
        return True


def free_bytes(path: str | None = None) -> int:
    """Espacio libre en el disco del sistema (o en `path`)."""
    target = path or (os.environ.get("SystemDrive")  # noqa: SIM112 - Windows name
                      or "C:") + "\\"
    try:
        return shutil.disk_usage(target).free
    except OSError:
        return 1 << 62  # desconocido: no bloquear por disco


def _pending_value(key_path: str, value_name: str | None) -> bool:
    """True si la clave/valor de reinicio pendiente existe con datos."""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path) as key:
            if value_name is None:
                return True
            data, _kind = winreg.QueryValueEx(key, value_name)
            return bool(data)
    except (ImportError, OSError):
        return False


def pending_reboot() -> bool:
    """True si Windows tiene un reinicio pendiente."""
    return any(_pending_value(path, name) for path, name in _PENDING_CHECKS)


def is_online(host: str = "www.microsoft.com", port: int = 443,
              timeout: float = 2.0) -> bool:
    """Comprobacion barata de conexion al canal de Windows Update."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def check_blockers() -> tuple[str, ...]:
    """Claves de bloqueo que impiden instalar ahora mismo."""
    blockers = []
    if not is_admin():
        blockers.append("admin")
    if not on_ac_power():
        blockers.append("battery")
    if free_bytes() < _MIN_FREE_BYTES:
        blockers.append("disk")
    if pending_reboot():
        blockers.append("reboot")
    if not is_online():
        blockers.append("offline")
    return tuple(blockers)


def create_restore_point(description: str = _RESTORE_DESCRIPTION
                         ) -> tuple[bool, str]:
    """Crear un punto de restauracion del sistema.

    Args:
        description: Texto que vera el usuario en Restaurar sistema.

    Returns:
        tuple[bool, str]: (exito, mensaje de error).
    """
    try:
        srclient = ctypes.WinDLL("srclient.dll")
    except (AttributeError, OSError) as exc:
        return False, f"srclient.dll no disponible: {exc}"
    srclient.SRSetRestorePointW.argtypes = [
        ctypes.POINTER(_RESTOREPOINTINFO), ctypes.POINTER(_STATEMGRSTATUS)]
    srclient.SRSetRestorePointW.restype = wintypes.BOOL
    begin = _RESTOREPOINTINFO()
    begin.dwEventType = _BEGIN_SYSTEM_CHANGE
    begin.dwRestorePtType = _MODIFY_SETTINGS
    begin.llSequenceNumber = 0
    begin.szDescription = description[:255]
    status = _STATEMGRSTATUS()
    if not srclient.SRSetRestorePointW(ctypes.byref(begin),
                                       ctypes.byref(status)):
        return False, f"SRSetRestorePointW fallo (status {status.nStatus})"
    end = _RESTOREPOINTINFO()
    end.dwEventType = _END_SYSTEM_CHANGE
    end.dwRestorePtType = _MODIFY_SETTINGS
    end.llSequenceNumber = status.llSequenceNumber
    end.szDescription = description[:255]
    srclient.SRSetRestorePointW(ctypes.byref(end), ctypes.byref(status))
    return True, ""


def export_drivers(dest: str) -> tuple[bool, str]:
    """Exportar los drivers actuales a `dest` con pnputil.

    Args:
        dest: Carpeta de destino (se crea si no existe).

    Returns:
        tuple[bool, str]: (exito, mensaje de error).
    """
    try:
        os.makedirs(dest, exist_ok=True)
        # Arg list, never a shell string; absolute System32 path so a planted
        # pnputil.exe next to the app cannot be picked up.
        result = subprocess.run(  # nosec B603 - arg list, no shell
            [system32_exe("pnputil.exe"), "/export-driver", "*", dest],
            capture_output=True, text=True, timeout=300, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    if result.returncode != 0:
        detail = (result.stdout or "") + (result.stderr or "")
        return False, detail.strip() or f"pnputil exit {result.returncode}"
    return True, ""


def prepare() -> SafetyReport:
    """Comprobar bloqueos y crear la red de seguridad completa.

    Returns:
        SafetyReport: ok=True solo si el punto de restauracion se creo. El
        backup es best-effort (se avisa con "backup_failed" si falla).
    """
    blockers = check_blockers()
    if blockers:
        return SafetyReport(ok=False, blockers=blockers)

    created, error = create_restore_point()
    if not created:
        audit.log_operation(
            operation="drivers", category="drivers", action="restore_point",
            result="failed", error_msg=error)
        return SafetyReport(ok=False, blockers=("restore_point",))

    dest = backup_dir()
    exported, export_error = export_drivers(dest)
    warnings = () if exported else ("backup_failed",)
    audit.log_operation(
        operation="drivers", category="drivers", action="restore_point",
        result="success",
        details={"backup_dir": dest if exported else "",
                 "backup_ok": exported,
                 "backup_error": export_error[:500]})
    return SafetyReport(ok=True, restore_point=True,
                        backup_dir=dest if exported else "",
                        warnings=warnings)

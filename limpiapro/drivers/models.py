"""Modelos del subsistema de drivers.

Datos inmutables que viajan del worker COM a la UI; sin Qt ni comtypes,
para poder testear la conversion y el orden sin tocar el sistema.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DriverUpdate:
    """Una actualizacion de controlador ofrecida por Windows Update.

    Attributes:
        update_id: Identificador estable de la actualizacion en WUAPI.
        title: Titulo que muestra Windows Update.
        device: Dispositivo/controlador (modelo detectado, si lo hay).
        provider: Fabricante del controlador.
        version: Version nueva que se instalaria.
        date: Fecha de publicacion (YYYY-MM-DD) o cadena vacia.
        size_bytes: Tamano de descarga estimado en bytes.
        category: Clase de driver (Display, Net, System, ...).
        is_critical: True para clases de riesgo (GPU, red, chipset, ...).
        requires_reboot: True si Windows pide reinicio tras instalarlo.
        is_downloaded: True si WUAPI ya lo tiene descargado.
        hardware_id: ID de hardware del dispositivo (para el rollback).
    """

    update_id: str
    title: str
    device: str
    provider: str
    version: str
    date: str
    size_bytes: int
    category: str
    is_critical: bool
    requires_reboot: bool
    is_downloaded: bool = False
    hardware_id: str = ""

    @property
    def display_name(self) -> str:
        """Nombre util para la lista (dispositivo o titulo como respaldo)."""
        return self.device or self.title


@dataclass(frozen=True)
class SafetyReport:
    """Resultado del preflight antes de instalar.

    Attributes:
        ok: True cuando se puede instalar.
        blockers: Claves estables de bloqueo ("admin", "battery", "disk",
            "reboot", "offline", "restore_point"); la UI las traduce.
        restore_point: True si se creo el punto de restauracion.
        backup_dir: Carpeta con los drivers exportados ("" si fallo).
        warnings: Claves de aviso no bloqueantes ("backup_failed").
    """

    ok: bool
    blockers: tuple[str, ...] = ()
    restore_point: bool = False
    backup_dir: str = ""
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class InstallOutcome:
    """Resultado de instalar una actualizacion concreta."""

    update_id: str
    device: str
    ok: bool
    error: str = ""
    reboot_required: bool = False


@dataclass(frozen=True)
class RollbackOutcome:
    """Resultado de revertir un dispositivo a su driver anterior."""

    hardware_id: str
    device: str
    ok: bool
    error: str = ""

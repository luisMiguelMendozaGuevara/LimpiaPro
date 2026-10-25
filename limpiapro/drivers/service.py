"""Fachada del subsistema de drivers (scan; instalar/rollback en F2/F3).

El backend es inyectable: los tests pasan un fake con la misma interfaz
(`scan() -> list[DriverUpdate]`) y nunca tocan COM ni Windows Update.
"""

from __future__ import annotations

from .models import DriverUpdate
from .wuapi import WuapiBackend


class DriverService:
    """Orquesta el backend WUAPI y normaliza el orden de los resultados."""

    def __init__(self, backend=None):
        self._backend = backend or WuapiBackend()

    def scan(self) -> list[DriverUpdate]:
        """Devolver las actualizaciones ordenadas: criticas primero.

        Returns:
            list[DriverUpdate]: Criticas primero; dentro de cada grupo, por
            dispositivo y version.
        """
        updates = list(self._backend.scan())
        updates.sort(key=lambda u: (
            not u.is_critical, u.device.lower(), u.version.lower()))
        return updates


def scan_drivers() -> list[DriverUpdate]:
    """Atajo para workers: una instancia nueva por escaneo."""
    return DriverService().scan()

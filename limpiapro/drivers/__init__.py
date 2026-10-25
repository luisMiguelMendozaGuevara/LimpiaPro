"""Subsistema de actualizacion de drivers (WUAPI).

Aislado del limpiador: no toca categorias ni la capa de borrado. F1 solo
detecta y lista; instalar (F2) y rollback (F3) llegan en fases posteriores.
"""

from .models import DriverUpdate
from .service import DriverService, scan_drivers
from .wuapi import WuaapiError

__all__ = ["DriverService", "DriverUpdate", "WuaapiError", "scan_drivers"]

"""Subsistema de actualizacion de drivers (WUAPI).

Aislado del limpiador: no toca categorias ni la capa de borrado. Incluye
deteccion (F1), instalacion con red de seguridad (F2), rollback nativo (F3)
y el historial persistente de drivers instalados (`history.py`).
"""

from .models import DriverUpdate
from .service import DriverService
from .wuapi import WuaapiError

__all__ = ["DriverService", "DriverUpdate", "WuaapiError"]

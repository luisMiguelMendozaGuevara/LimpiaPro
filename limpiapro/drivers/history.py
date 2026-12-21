"""Historial persistente de drivers instalados con LimpiaPro.

Sin el, el rollback (DiRollbackDriver, F3) solo veia los drivers instalados
en la sesion actual: al reiniciar la app el boton de revertir no tenia nada
que ofrecer aunque Windows siguiera guardando el driver anterior.

El historial vive en %LOCALAPPDATA%\\LimpiaPro\\driver_installs.json como una
lista de entradas {update_id, hardware_id, device, installed_at}. La escritura
es atomica (tmp + os.replace) y best-effort, igual que settings y la cache:
un fallo de disco nunca rompe una instalacion que ya ha terminado.

Modulo sin Qt ni COM para poder testearlo con tmp_path.
"""

from __future__ import annotations

import contextlib
import json
import os
import time

from ..paths import get_user_data_dir


def history_path() -> str:
    """Ruta del JSON del historial dentro del directorio de datos del usuario."""
    return os.path.join(get_user_data_dir(), "driver_installs.json")


def _clean(entry) -> dict | None:
    """Normaliza una entrada leida del disco; None si no sirve."""
    if not isinstance(entry, dict):
        return None
    update_id = str(entry.get("update_id") or "").strip()
    if not update_id:
        return None
    return {
        "update_id": update_id,
        "hardware_id": str(entry.get("hardware_id") or ""),
        "device": str(entry.get("device") or ""),
        "installed_at": str(entry.get("installed_at") or ""),
    }


def load_history(path: str | None = None) -> list[dict]:
    """Leer el historial; lista vacia si no existe o esta corrupto.

    Args:
        path: Ruta explicita (tests). Por defecto history_path().

    Returns:
        list[dict]: Entradas normalizadas, en orden de instalacion.
    """
    try:
        with open(path or history_path(), encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return []
    if not isinstance(raw, list):
        return []
    entries = [c for c in (_clean(item) for item in raw) if c is not None]
    # Un update_id repetido (reinstalacion) conserva la ultima entrada.
    dedup: dict[str, dict] = {}
    for entry in entries:
        dedup[entry["update_id"]] = entry
    return list(dedup.values())


def save_history(entries, path: str | None = None) -> None:
    """Persistir el historial de forma atomica (tmp + os.replace)."""
    target = path or history_path()
    payload = [c for c in (_clean(item) for item in entries) if c is not None]
    tmp = target + ".tmp"
    try:
        os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp, target)
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(tmp)


def record_install(update, path: str | None = None) -> list[dict]:
    """Anadir (o actualizar) la entrada de un driver recien instalado.

    Args:
        update: DriverUpdate (o cualquier objeto con update_id/hardware_id/
            device).
        path: Ruta explicita (tests).

    Returns:
        list[dict]: Historial resultante.
    """
    target = path or history_path()
    entry = {
        "update_id": str(getattr(update, "update_id", "") or ""),
        "hardware_id": str(getattr(update, "hardware_id", "") or ""),
        "device": str(getattr(update, "device", "") or ""),
        "installed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    if not entry["update_id"]:
        return load_history(target)
    entries = [e for e in load_history(target)
               if e["update_id"] != entry["update_id"]]
    entries.append(entry)
    save_history(entries, target)
    return entries


def drop_install(update_id: str, path: str | None = None) -> list[dict]:
    """Quitar una entrada del historial (driver revertido).

    Args:
        update_id: Identificador de la actualizacion revertida.
        path: Ruta explicita (tests).

    Returns:
        list[dict]: Historial resultante.
    """
    target = path or history_path()
    entries = [e for e in load_history(target) if e["update_id"] != update_id]
    save_history(entries, target)
    return entries

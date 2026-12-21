"""Backend Windows Update API (WUAPI) para actualizaciones de drivers.

Usa comtypes con la **interfaz tipada** generada desde `wuapi.dll`
(`IWindowsDriverUpdate`): la interfaz generica `IUpdate` no expone los
campos de driver (clase, fabricante, modelo, fecha). La conversion sigue
siendo testeable sin COM: `to_update()` acepta objetos duck-typed cuando no
se le pasa el modulo.

Limitacion real de WUAPI: **no publica la version** del driver. Cuando el
titulo la incluye ("... - 10.1.1.44") se extrae; si no, queda vacia y la UI
muestra "-".

F1 es solo lectura: busca y describe; descargar/instalar llega en F2.
"""

from __future__ import annotations

import contextlib
import os
import re
from datetime import date, datetime, timedelta

from .models import DriverUpdate, InstallOutcome

# Clases de driver que son firmware y NUNCA se ofrecen: un flasheo fallido
# deja el equipo inservible.
_FIRMWARE_CLASSES = frozenset({
    "firmware", "bios", "uefi", "systemfirmware",
})

# Clases de riesgo: un driver equivocado aqui puede dejar sin video, red o
# arranque. La UI las marca con aviso y la instalacion pedira confirmacion.
_CRITICAL_CLASSES = frozenset({
    "display", "net", "system", "hdc", "scsiadapter", "sdhost", "usb",
    "diskdrive", "volume", "fdc",
})

# Solo drivers instalables y visibles; WUAPI filtra por tipo.
_DRIVER_QUERY = "IsInstalled=0 and Type='Driver' and IsHidden=0"

# Version embebida al final del titulo ("... - 12.3.4.5").
_TITLE_VERSION = re.compile(r"-\s*(\d+(?:\.\d+){2,})\s*$")

_module = None


class WuaapiError(RuntimeError):
    """Fallo legible al consultar Windows Update."""


def _text(value) -> str:
    """Atributo COM -> str limpio (None/vacios -> "")."""
    if value is None:
        return ""
    return str(value).strip()


def _ole_date_text(value) -> str:
    """Fecha OLE Automation (float) / datetime -> "YYYY-MM-DD"."""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (int, float)):
        try:
            base = datetime(1899, 12, 30)
            return (base + timedelta(days=float(value))).date().isoformat()
        except (OverflowError, ValueError):
            return ""
    text = _text(value)
    return text[:10] if text else ""


def _dec_int(value) -> int:
    """COM DECIMAL (tagDEC) o numero -> int de bytes.

    `IUpdate.MaxDownloadSize` llega como `tagDEC` (Hi32/Lo64/scale/sign);
    `int()` sobre el objeto falla. Se decodifica a mano.
    """
    if value is None:
        return 0
    if hasattr(value, "Lo64"):
        hi = int(getattr(value, "Hi32", 0) or 0)
        lo = int(getattr(value, "Lo64", 0) or 0)
        scale = int(getattr(value, "scale", 0) or 0)
        sign = int(getattr(value, "sign", 0) or 0)
        number = (hi << 64) | lo
        if scale:
            number //= 10 ** scale
        return -number if sign else number
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _version_from_title(title: str) -> str:
    """Extraer la version del titulo si Windows la incluye; si no, ""."""
    match = _TITLE_VERSION.search(title or "")
    return match.group(1) if match else ""


def is_firmware(class_name: str, title: str = "") -> bool:
    """True si la actualizacion es firmware/BIOS y debe excluirse.

    Args:
        class_name: Valor de IWindowsDriverUpdate.DriverClass.
        title: Titulo de la actualizacion (respaldo por si falta la clase).

    Returns:
        bool: True cuando es firmware y no debe ofrecerse.
    """
    cls = _text(class_name).lower()
    if cls in _FIRMWARE_CLASSES:
        return True
    text = _text(title).lower()
    return any(word in text for word in ("firmware", "bios", "uefi"))


def is_critical(class_name: str) -> bool:
    """True para clases de driver consideradas de riesgo."""
    return _text(class_name).lower() in _CRITICAL_CLASSES


def _wuapi_module():
    """Modulo comtypes generado desde wuapi.dll (cacheado)."""
    global _module
    if _module is None:
        import comtypes.client

        system_root = (os.environ.get("SystemRoot")  # noqa: SIM112 - Windows name
                       or r"C:\Windows")
        dll = os.path.join(system_root, "System32", "wuapi.dll")
        _module = comtypes.client.GetModule(dll)
    return _module


def to_update(raw, module=None) -> DriverUpdate | None:
    """Convierte una actualizacion (COM o duck-typed) en DriverUpdate.

    Devuelve None para firmware/BIOS, que nunca se ofrecen.

    Args:
        raw: Item de `IUpdateCollection` (COM) o un objeto con los mismos
            atributos (tests).
        module: Modulo typelib de wuapi (`comtypes.gen.WUApiLib`). Con COM
            se usa para consultar la interfaz `IWindowsDriverUpdate`; en
            tests se omite y se leen los atributos directamente.

    Returns:
        DriverUpdate | None: La actualizacion normalizada, o None si es
        firmware.
    """
    source = raw
    if module is not None:
        with contextlib.suppress(Exception):
            source = raw.QueryInterface(module.IWindowsDriverUpdate)
    class_name = _text(getattr(source, "DriverClass", ""))
    title = _text(getattr(source, "Title", ""))
    if is_firmware(class_name, title):
        return None
    reboot = bool(getattr(source, "RebootRequired", False))
    if module is not None:
        with contextlib.suppress(Exception):
            driver2 = raw.QueryInterface(module.IWindowsDriverUpdate2)
            reboot = bool(driver2.RebootRequired)
    identity = getattr(source, "Identity", None)
    version = (_text(getattr(source, "DriverVerVersion", ""))
               or _version_from_title(title))
    return DriverUpdate(
        update_id=_text(getattr(identity, "UpdateID", "")),
        title=title,
        device=_text(getattr(source, "DriverModel", "")) or title,
        provider=(_text(getattr(source, "DriverProvider", ""))
                  or _text(getattr(source, "DriverManufacturer", ""))),
        version=version,
        date=_ole_date_text(getattr(source, "DriverVerDate", "")),
        size_bytes=_dec_int(getattr(source, "MaxDownloadSize", 0)),
        category=class_name,
        is_critical=is_critical(class_name),
        requires_reboot=reboot,
        is_downloaded=bool(getattr(source, "IsDownloaded", False)),
        hardware_id=_text(getattr(source, "DriverHardwareID", "")),
    )


class WuapiBackend:
    """Consulta WUAPI y devuelve DriverUpdate (solo lectura en F1)."""

    def scan(self) -> list[DriverUpdate]:
        """Buscar actualizaciones de driver instalables.

        Returns:
            list[DriverUpdate]: Actualizaciones (sin firmware), en el orden
            en que las devuelve Windows Update.

        Raises:
            WuaapiError: Si comtypes no esta disponible, el servicio
            Windows Update falla o COM devuelve error.
        """
        try:
            import comtypes
        except Exception as exc:  # pragma: no cover - depende del entorno
            raise WuaapiError(
                "comtypes no esta instalado (pip install comtypes)") from exc
        comtypes.CoInitialize()
        try:
            import comtypes.client

            module = _wuapi_module()
            session = comtypes.client.CreateObject(
                "Microsoft.Update.Session", interface=module.IUpdateSession)
            searcher = session.CreateUpdateSearcher()
            result = searcher.Search(_DRIVER_QUERY)
            updates: list[DriverUpdate] = []
            collection = result.Updates
            for index in range(collection.Count):
                item = to_update(collection.Item(index), module)
                if item is not None:
                    updates.append(item)
            return updates
        except WuaapiError:
            raise
        except Exception as exc:
            raise WuaapiError(_friendly_error(exc)) from exc
        finally:
            with contextlib.suppress(Exception):
                comtypes.CoUninitialize()


def _friendly_error(exc: Exception) -> str:
    """Traduce los fallos mas comunes de WUAPI a un mensaje claro."""
    text = str(exc) or exc.__class__.__name__
    lowered = text.lower()
    if "0x80070422" in lowered:
        return "El servicio Windows Update (wuauserv) esta deshabilitado."
    if ("0x8024402c" in lowered or "0x8024002e" in lowered
            or "0x80244019" in lowered):
        return "Windows Update no esta disponible (servicio detenido o sin red)."
    return text


def _op_result_ok(code) -> bool:
    """True when a WUAPI OperationResultCode means success.

    `IOperationResult.ResultCode` is shared by the downloader and the
    installer: orcSucceeded (2) and orcSucceededWithErrors (3) mean the
    operation went through; orcFailed (4) and orcAborted (5) do not.

    Args:
        code: ResultCode value (int or COM variant convertible to int).

    Returns:
        bool: True for 2/3, False for anything else.
    """
    try:
        return int(code) in (2, 3)
    except (TypeError, ValueError):
        return False


class WuapiInstallBackend:
    """Descarga e instala una actualizacion cada vez (COM).

    Se crea en el hilo del worker (COM se inicializa por hilo) y se cierra
    al terminar. La sesion y el catalogo se reutilizan entre drivers.
    """

    def __init__(self):
        import comtypes
        import comtypes.client

        self._comtypes = comtypes
        self._client = comtypes.client
        comtypes.CoInitialize()
        try:
            self._module = _wuapi_module()
            self._session = comtypes.client.CreateObject(
                "Microsoft.Update.Session",
                interface=self._module.IUpdateSession)
            self._items = self._search()
        except Exception:
            with contextlib.suppress(Exception):
                comtypes.CoUninitialize()
            raise

    def _search(self) -> dict:
        """Catalogo actual de drivers instalables, por UpdateID."""
        searcher = self._session.CreateUpdateSearcher()
        result = searcher.Search(_DRIVER_QUERY)
        items: dict = {}
        collection = result.Updates
        for index in range(collection.Count):
            item = collection.Item(index)
            with contextlib.suppress(Exception):
                items[_text(item.Identity.UpdateID).lower()] = item
        return items

    def install(self, update) -> tuple[bool, str, bool]:
        """Descargar e instalar `update`.

        Returns:
            tuple[bool, str, bool]: (exito, mensaje de error, requiere
            reinicio).
        """
        item = self._items.get(update.update_id.lower())
        if item is None:
            return False, "not_found", False
        collection = self._client.CreateObject(
            "Microsoft.Update.UpdateColl",
            interface=self._module.IUpdateCollection)
        collection.Add(item)
        downloader = self._session.CreateUpdateDownloader()
        downloader.Updates = collection
        download = downloader.Download()
        download_code = int(download.ResultCode)
        if not _op_result_ok(download_code):
            # A failed download must not reach Install(): it reported a
            # generic "ResultCode N" from the installer instead of the real
            # download failure.
            return False, f"download_failed:{download_code}", False
        installer = self._session.CreateUpdateInstaller()
        installer.Updates = collection
        result = installer.Install()
        code = int(result.ResultCode)
        ok = _op_result_ok(code)
        return ok, "" if ok else f"ResultCode {code}", bool(result.RebootRequired)

    def close(self) -> None:
        """Liberar COM en este hilo."""
        with contextlib.suppress(Exception):
            self._comtypes.CoUninitialize()


def install_updates(updates, on_progress=None, should_cancel=None,
                    backend=None) -> list[InstallOutcome]:
    """Descargar e instalar las actualizaciones seleccionadas, de una en una.

    Args:
        updates: Iterable de `DriverUpdate`.
        on_progress: callable(stage, index, total, device, ok); stage es
            "start" (ok None) o "done" (ok bool).
        should_cancel: callable() -> bool; se consulta entre drivers.
        backend: inyectable en tests (debe exponer `install(update)` y,
            opcionalmente, `close()`).

    Returns:
        list[InstallOutcome]: Un resultado por actualizacion intentada.
    """
    updates = list(updates)
    own = backend is None
    if own:
        backend = WuapiInstallBackend()
    outcomes: list[InstallOutcome] = []
    total = len(updates)
    try:
        for index, update in enumerate(updates, 1):
            if should_cancel and should_cancel():
                break
            if on_progress:
                on_progress("start", index, total, update.device, None)
            try:
                ok, error, reboot = backend.install(update)
            except Exception as exc:
                ok, error, reboot = False, str(exc), False
            outcomes.append(InstallOutcome(
                update_id=update.update_id, device=update.device,
                ok=ok, error=error, reboot_required=reboot))
            if on_progress:
                on_progress("done", index, total, update.device, ok)
        return outcomes
    finally:
        if own:
            backend.close()

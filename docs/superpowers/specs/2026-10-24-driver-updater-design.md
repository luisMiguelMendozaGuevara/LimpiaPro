# Diseno: actualizador de drivers (LimpiaPro)

Fecha: 2026-10-24
Estado: aprobado (diseno); implementacion por fases

## Objetivo

Anadir a LimpiaPro un modulo de actualizacion de drivers que detecte
actualizaciones disponibles e instale las elegidas, con protecciones
equivalentes a las de CCleaner pero usando solo el canal oficial de Windows.

## Decisiones (cerradas)

- **Fuente/canal:** Windows Update API (WUAPI) via `comtypes` (late binding
  sobre `Microsoft.Update.Session`). Sin base de datos propia ni descargas
  de terceros.
- **Alcance:** informe + instalacion. Se excluye **firmware/BIOS** siempre.
- **Control:** se muestran todos los drivers (salvo firmware) y la seleccion
  es manual; nada marcado por defecto. Las clases criticas (GPU, red,
  chipset, almacenamiento) llevan aviso.
- **Red de seguridad:** antes de instalar, punto de restauracion
  (`srclient.SRSetRestorePointW`, sin el limite de 24 h de
  `Checkpoint-Computer`) + exportacion de drivers (`pnputil /export-driver`)
  + instalacion de uno en uno. Nunca reinicia solo.
- **Deshacer:** rollback nativo `newdev.DiRollbackDriver` por dispositivo;
  si no hay driver anterior, ofrecer el punto de restauracion.
- **Arquitectura:** subsistema dedicado y aislado, inicializado solo al
  abrir su pagina. No toca `categories.py` ni la capa de borrado.

## Modulos

Paquete `limpiapro/drivers/`:

- `models.py`: `DriverUpdate`, `SafetyReport`, `InstallOutcome`.
- `wuapi.py`: backend COM (`comtypes`), busqueda, conversion y filtro de
  firmware. Funciones puras de conversion para poder testear sin COM.
- `safety.py`: preflight (restore point, backup, bloqueos: bateria, disco,
  reinicio pendiente, offline). F2.
- `rollback.py`: `DiRollbackDriver` + mapeo de errores. F3.
- `service.py`: fachada `DriverService` (scan/install/rollback).
- `ui/pages/drivers_page.py`: pagina lazy (lista, acciones, progreso).
- Integracion: `ui/pages/__init__.py`, `_NAV` y `_get_page` en
  `ui/main_window.py`, icono en `ui/icons.py`, claves en `i18n/{es,en}.py`.

## Flujos

1. **Scan** (hilo daemon via `run_async`): `CoInitialize`, crear sesion,
   `Search("IsInstalled=0 and Type='Driver' and IsHidden=0")`, convertir
   cada `IUpdate` a `DriverUpdate`, descartar firmware, `CoUninitialize`.
2. **Install** (F2, secuencial): preflight una vez; por cada seleccionado,
   descargar (`IUpdateDownloader`) e instalar (`IUpdateInstaller`); registrar
   resultado; marcar si requiere reinicio; no reiniciar automaticamente.
3. **Rollback** (F3): `DiRollbackDriver`; fallback al punto de restauracion.

## Seguridad

- Firmware/BIOS fuera de la lista.
- Seleccion manual; clases criticas marcadas.
- Restore point + backup obligatorios antes de instalar.
- Bloqueos: bateria, poco disco, reinicio pendiente, sin conexion.
- Reconfirmar `is_admin()` antes de instalar.
- Sin reinicios automaticos; aviso y boton explicito.

## Tests

- Conversion/filtro (`_to_update`, firmware, criticidad) con objetos fake.
- `DriverService` con backend falso (orden, errores).
- Paridad i18n (ya existe) y smoke de pagina con Qt offscreen.
- Guard: no se instala si el preflight falla (F2).

## Notas de implementacion (F1)

- La interfaz generica `IUpdate` NO expone los campos de driver: se genera
  el typelib (`comtypes.client.GetModule(wuapi.dll)`) y se consultan
  `IWindowsDriverUpdate` (clase, fabricante, modelo, fecha) e
  `IWindowsDriverUpdate2` (RebootRequired).
- WUAPI **no publica la version** del driver. Se extrae del titulo cuando
  aparece ("... - 10.1.1.44"); si no, queda vacia y la UI muestra "-".
- `MaxDownloadSize` llega como `tagDEC` y `DriverVerDate` como fecha OLE
  (float): ambos se decodifican a mano.

## Estado de implementacion

- **F1** deteccion (WUAPI tipado, firmware excluido) implementada.
- **F2** instalacion implementada: preflight (admin, bateria, disco,
  reinicio, conexion), punto de restauracion (`SRSetRestorePointW`), backup
  (`pnputil /export-driver`), descarga + instalacion de uno en uno, progreso,
  cancelacion entre drivers y sin reinicios automaticos.
- **F3** rollback implementado con `DiRollbackDriver` por hardware ID.
- Diagnostico headless anadido: `LimpiaPro.exe --drivers-scan`.
- Verificado en los tres binarios empaquetados (oneFile, OneDir, Debug):
  detecta 9 actualizaciones.

## Riesgos- `comtypes` en PyInstaller (hook/`comtypes.gen`): verificar en build (F4).
- `wuauserv` deshabilitado: detectar y avisar.
- Rollback depende de que Windows conserve el driver anterior.
- Windows sin activar puede bloquear la instalacion.
- Solo Windows 10/11.

## Fases

1. **F1 (read-only):** paquete + modelos + scan WUAPI + pagina + i18n + nav
   + tests. Sin instalar. Entregable seguro.
2. **F2:** preflight + instalar uno a uno + progreso + tests.
3. **F3:** rollback + avisos criticos + reinicio + auditoria.
4. **F4:** iconos/docs, requirements, build/verify + release.

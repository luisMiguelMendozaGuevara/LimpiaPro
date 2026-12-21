# LimpiaPro v2.13.4

## Mas pruebas sobre las partes criticas

Sin cambios visibles en el uso normal: esta version refuerza la red de
seguridad interna con 39 pruebas nuevas (cobertura 74 % -> 77 %) sobre el
codigo que toca el sistema:

- **Papelera**: tamano via API de Windows, respaldo recorriendo todas las
  unidades, y vaciado (exito, fallo y excepcion de la API).
- **Controladores**: comprobaciones previas (corriente, disco, reinicio
  pendiente, conexion, bloqueos) y la creacion del punto de restauracion,
  incluido el caso en que `srclient.dll` no existe.
- **Revertir driver**: busqueda del dispositivo por hardware ID y
  `DiRollbackDriver` (exito, error de Windows, dispositivo no encontrado).
- **Arranque**: entradas de la carpeta de inicio, renombrado `.disabled` de
  ida y vuelta, y errores al activar/desactivar entradas de registro.
- **Desinstalador**: listado de aplicaciones instaladas (deduplicado y
  ordenado) y busqueda de restos en disco y registro, respetando los
  namespaces protegidos y ofreciendo la carpeta de instalacion solo si la app
  ya no figura como instalada.
- **Tareas programadas**: lectura de la consulta verbosa y activar/desactivar.

Ademas se corrige una fuga de handle de registro en el desinstalador (las
claves se abren ahora con `with`) y documentacion menor de `tools/`.

## Verificacion

Cada descarga trae su hash SHA-256 en `SHA256SUMS.txt`.

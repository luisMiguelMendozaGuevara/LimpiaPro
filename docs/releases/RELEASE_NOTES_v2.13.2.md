# LimpiaPro v2.13.2

## Revision de codigo: segunda pasada de limpieza

Sin cambios visibles en el uso normal; esta version es una revision de calidad
interna.

- **Mas codigo muerto fuera**: se eliminan cuatro restos sin uso
  (`_iter_root_targets`, la referencia `_is_critical_file_target`, una rama
  muerta del arbol critico y una constante sin usar en rollback de drivers).
- **Los contratos se usan de verdad**: los Protocol de `contracts.py`
  (`CacheStore`, `CleanCategoryProtocol`) ya no son codigo suelto — estan en
  las anotaciones del controller y los valida Pyright.
- **Guardia automatica anti-codigo-muerto**: un test nuevo escanea el paquete
  con AST y falla si alguna funcion, clase o metodo no tiene ninguna
  referencia (codigo, tests, scripts de entrada o cadenas de `getattr`).
- **API de auditoria cubierta**: `AuditLogger.flush()` (checkpoint de
  durabilidad de `batched()`) pasa a tener tests.
- **README reescrito al dia**: ya describe la interfaz PySide6 (no
  CustomTkinter), las paginas reales, el instalador portable/setup, el modo
  papelera, donde estan los logs y las limitaciones actuales.

## Verificacion

Cada descarga trae su hash SHA-256 en `SHA256SUMS.txt`.

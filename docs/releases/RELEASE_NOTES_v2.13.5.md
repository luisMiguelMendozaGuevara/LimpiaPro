# LimpiaPro v2.13.5

## Red de pruebas ampliada (cobertura 77 % -> 79 %)

Sin cambios visibles en el uso normal: esta version suma 17 pruebas nuevas
(429 en total) sobre las piezas que hablan con Windows Update y con el disco:

- **Backend de drivers (WUAPI)** con COM simulado: el escaneo devuelve solo
  drivers instalables (el firmware se descarta), lanza la consulta exacta a
  Windows Update, inicializa y libera COM, traduce los errores tipicos
  (servicio Windows Update deshabilitado o sin red) y tolera interfaces COM
  que fallan.
- **Ciclo de vida de la instalacion**: busqueda del catalogo, cierre correcto
  de COM y liberacion si el arranque falla; `install_updates` informa de
  excepciones del backend y cierra su propio backend.
- **Duplicados**: cancelacion entre fases de hash, ficheros ilegibles
  contados como omitidos, y borrado que salta ficheros modificados desde el
  analisis e informa de exitos y fallos.
- **Borrado**: un fallo de listado (`scandir`) se reporta clasificado como
  acceso denegado en lugar de pasar desapercibido.

## Verificacion

Cada descarga trae su hash SHA-256 en `SHA256SUMS.txt`.

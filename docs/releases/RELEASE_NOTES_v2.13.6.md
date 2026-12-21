# LimpiaPro v2.13.6

## Correcciones

- **DISM desde System32**: la pagina de Windows Update lanzaba `dism` por su
  nombre. Windows busca ese nombre en la carpeta de la aplicacion y en el
  directorio actual antes que en System32, asi que un ejecutable plantado al
  lado del portable se habria ejecutado como administrador. Ahora se usa la
  ruta absoluta `%SystemRoot%\System32\dism.exe`, igual que el resto de
  herramientas del sistema.
- **Relleno de listas a prueba de cierre**: si la ventana se cierra o se
  reconstruye (cambio de idioma) mientras una lista grande se sigue pintando
  por lotes, el temporizador pendiente ya no lanza un error al intentar
  escribir en un widget destruido.

## Mas pruebas (cobertura 79 % -> 80 %, 441 tests)

- Pagina de Windows Update: forma exacta del comando DISM, timeout y sin
  ventana de consola, fallo del comando devuelto como texto, analisis que mide
  una sola vez, bloqueo mientras hay otro trabajo en marcha, confirmacion
  antes de limpiar y textos de estado.
- Utilidades de arbol: creacion, relleno por lotes con hijos y metadatos
  (color, icono, grupo abierto, clave/indice/ruta), vaciado con lista vacia y
  seleccion simple/multiple con datos invalidos.

## Verificacion

Cada descarga trae su hash SHA-256 en `SHA256SUMS.txt`.

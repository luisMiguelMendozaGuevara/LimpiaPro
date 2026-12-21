# LimpiaPro v2.13.0

## Seguridad: se corta el borrado a través de enlaces

Un **junction** (o symlink) es como un acceso directo de carpeta: si
`C:\Temp\enlace` apunta a `D:\MisFotos`, entonces
`C:\Temp\enlace\foto.jpg` *es* `D:\MisFotos\foto.jpg`.

Hasta ahora LimpiaPro rechazaba un archivo alcanzado a través de un enlace
solo si el destino caía en una carpeta protegida (Documentos, Escritorio,
Descargas...) o dentro de Windows. Si el enlace apuntaba a una carpeta
cualquiera (`D:\MisFotos`, `D:\Proyectos`), la capa de seguridad lo aceptaba:
una regla de `winapp2.ini` o una ruta que cruzara ese enlace borraba archivos
reales de allí.

- Ahora la política es **estricta**: si la ruta de un objetivo pasa por un
  junction o symlink, no se borra nunca, sea archivo o carpeta.
- El **enlace suelto** se sigue pudiendo borrar como enlace (nunca su destino).
- El análisis ya no mide ni lista carpetas que cruzan un enlace.
- **A tener en cuenta**: si has movido `Documents` o `%TEMP%` a otro disco con
  `mklink /J` (un truco habitual para ahorrar espacio en C:), esa carpeta
  deja de aparecer como limpiable. Es el precio de la política estricta.

## Seguridad: herramientas de Windows por ruta absoluta

`pnputil`, `shutdown`, `tasklist`, `taskkill` y `schtasks` se lanzaban por su
nombre. Windows busca ese nombre primero en la carpeta de la aplicación y en
el directorio actual, antes que en `System32`: un ejecutable plantado junto al
`LimpiaPro.exe` portable se ejecutaría con los permisos de administrador de la
app. Ahora se lanzan desde `%SystemRoot%\System32\...`.

## Otras mejoras de seguridad

- Las cachés de comprobación de enlaces se limpian al empezar cada análisis,
  vista previa y limpieza (no se reutiliza una cadena "limpia" si el disco
  cambió).
- Un `winapp2.ini` de más de 16 MiB se rechaza en vez de cargarse entero.
- El CI audita las dependencias con `pip-audit` (falla si hay un CVE conocido
  en las versiones exactas que se publican).

## Rendimiento

Medido en este equipo con el banco de la puerta de seguridad y un árbol
controlado:

- **Comprobación por archivo ≈7 veces más rápida** (42 → 5.7 µs por llamada),
  gracias a cachear el veredicto por directorio.
- **Recorrido de las reglas winapp2 en paralelo** para vista previa,
  snapshot y limpieza, y detección de junction sin syscalls extra.
  En el árbol controlado: vista previa 433 → 221 ms, escaneo 415 → 245 ms.
- **Duplicados**: un `os.stat` menos por archivo candidato.
- **Arranque**: el tema se aplica antes de pintar (un solo pase de estilos e
  iconos), los iconos del menú se cachean y el arranque registra tiempos por
  fase en `limpiapro_error.log`.

## Correcciones

- Un symlink a directorio dentro de una carpeta a limpiar ya no hace fallar el
  borrado: se elimina el enlace (solo el enlace) y la carpeta se borra entera.
- `_parallel_map(workers=1)` procesaba solo el primer elemento.

## Verificacion

Cada descarga trae su hash SHA-256 en `SHA256SUMS.txt`.

# LimpiaPro v2.12.0

## Actualizador de controladores (nuevo)

Pagina nueva en el menu lateral: **Controladores**. Usa solo el canal oficial
de Windows (Windows Update), sin bases de datos propias ni descargas de
terceros.

- **Buscar actualizaciones**: consulta Windows Update y lista los
  controladores disponibles con dispositivo, fabricante, version, fecha y
  tamano. El **firmware y la BIOS se excluyen siempre**.
- **Aviso en clases de riesgo**: GPU, red, chipset, almacenamiento y USB se
  marcan como criticos. La seleccion es siempre manual: nada viene marcado.
- **Instalar seleccionados**: antes de tocar nada se comprueba que puedes
  (administrador, corriente, espacio libre, sin reinicio pendiente, con
  conexion) y se crea la red de seguridad: **punto de restauracion del
  sistema** y **copia de los controladores actuales** con `pnputil`. Se
  instalan de uno en uno y **nunca se reinicia solo**: si hace falta, pregunta.
- **Revertir**: vuelve al controlador anterior del dispositivo (la misma
  operacion que "Volver al driver anterior" del Administrador de
  dispositivos). Los controladores que instala LimpiaPro se recuerdan entre
  sesiones, asi que siguen siendo revertibles tras cerrar y volver a abrir la
  app.

Si no se puede crear el punto de restauracion, no se instala nada.

## Numeros que ahora coinciden con el disco

- **Bytes liberados reales**: un archivo bloqueado que no se pudo borrar ya no
  se cuenta como espacio liberado, y un borrado parcial informa exactamente de
  lo que si se libero.
- **Menos ruido en el registro**: los fallos de borrado de una carpeta ya no se
  registran duplicados.
- **Barra de progreso**: al limpiar varias categorias el progreso usa los
  tamanos previos a la limpieza, asi que llega al 100% sin quedarse corta.
- **Papelera en todas las unidades**: el tamano de la papelera (y el recuento
  en todas las unidades, no solo en `C:`) se calcula bien.

## Reglas winapp2 mas fieles

- Las opciones de una regla se leen todas (`RECURSE`, `REMOVESELF` y ambas
  combinadas).
- Una opcion que LimpiaPro no implementa (por ejemplo `RemoveEmptyFoldersOnly`)
  ahora descarta la regla completa en vez de interpretarse como un patron de
  archivos.

## Correcciones en la pagina de Controladores

- La instalacion comprueba que la **descarga** termino bien antes de instalar
  (antes, si la descarga fallaba, el error que se veia no tenia relacion).
- Mientras se busca en Windows Update la pagina queda ocupada y no se puede
  lanzar otra operacion a la vez.
- El boton **Cancelar** solo aparece cuando de verdad puede detener la
  operacion.

## Verificacion

Cada descarga trae su hash SHA-256 en `SHA256SUMS.txt`.

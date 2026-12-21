# LimpiaPro v2.12.1

## Analisis automatico despues de limpiar

Al terminar una limpieza, LimpiaPro vuelve a analizar el sistema por su
cuenta, sin que tengas que pulsar "Analizar".

Los tamanos que quedaban en pantalla eran una resta aproximada de lo borrado:
si un archivo estaba en uso y sobrevivia, o aparecian temporales nuevos
mientras limpiabas, la cifra no coincidia con el disco. Ahora, en cuanto
termina la limpieza:

- las filas se refrescan al instante con lo borrado, y
- acto seguido se lanza un analisis completo que vuelve a medir cada
  categoria desde el disco.

El progreso lo ves en la barra de estado ("Analizando...", "Analisis
completado") y el aviso de "Limpieza completada - X liberados" sigue quedando
en el registro.

## Verificacion

Cada descarga trae su hash SHA-256 en `SHA256SUMS.txt`.

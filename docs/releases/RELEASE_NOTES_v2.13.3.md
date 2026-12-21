# LimpiaPro v2.13.3

## Analisis y limpieza de winapp2 aun mas rapidos

Los archivos que no casan con ninguna mascara de la regla ya no pasan por la
comprobacion de seguridad completa (que resuelve rutas reales contra el disco).
Solo se comprueban los candidatos que de verdad se van a borrar.

Medido en este equipo con el winapp2.ini incluido (17.910 objetivos):

- Vista previa (`list_files`): **4.84 s -> 1.74 s** (-64 %)
- Analisis (`scan`): **4.35 s -> 1.84 s** (-58 %)
- Mismo recuento de objetivos y mismo tamano calculado (comprobado)

## Calidad interna

- Un solo recorrido para categorias normales: el analisis y la vista previa
  comparten exactamente la misma funcion (`_iter_location_targets`), asi no
  pueden divergir de lo que se borra.
- Guardia anti-codigo-muerto ampliada: ahora tambien falla si una constante de
  modulo no se usa.
- Guia de `audit.jsonl` actualizada con las operaciones y categorias reales.

## Verificacion

Cada descarga trae su hash SHA-256 en `SHA256SUMS.txt`.

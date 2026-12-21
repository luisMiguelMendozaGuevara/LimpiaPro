# LimpiaPro v2.13.1

## Analisis y limpieza mas rapidos con winapp2.ini

Muchas reglas de `winapp2.ini` apuntan a la misma carpeta (un perfil de
navegador llega a tener 6-8 reglas sobre el mismo arbol). Antes se recorria
esa carpeta una vez por regla; ahora se recorre **una sola vez por raiz** y
cada archivo se contrasta con todas las mascaras y exclusiones de las reglas
que comparten esa raiz.

Medido en este equipo con el winapp2.ini incluido (17.8k objetivos):

- Vista previa (`list_files`): **4.08 s -> 2.96 s** (-27%)
- Analisis (`scan`): **4.41 s -> 3.01 s** (-32%)
- Mismo recuento de objetivos y mismo tamano calculado (comprobado)

Ademas: menos trabajo por ruta al normalizar y una sola expresion regular
para las reglas con varias mascaras.

## Firma de la release: ahora si se aplica

El script de publicacion tenia la funcion de firma Authenticode pero nunca la
llamaba: configurar un certificado (`LIMPIAPRO_SIGN_PFX` o
`LIMPIAPRO_SIGN_THUMBPRINT`) no hacia nada. Ahora firma los tres ejecutables
(antes de empaquetarlos en zip) y el instalador, y los checksums se calculan
sobre los bytes ya firmados. Pasos en `docs/CODE_SIGNING.md`. Sin certificado
la release se publica igual, sin firmar.

## Limpieza de codigo muerto

Se han eliminado 13 funciones/clases/constantes sin ningun uso y 41 claves de
traduccion huerfanas (sobre todo de las paginas Inicio/Resultados y del
antiguo dialogo de confirmacion). Se aaden dos tests que impiden que vuelvan:
uno amplia la lista de simbolos prohibidos y otro comprueba que toda clave de
traduccion se use en la interfaz. Docstrings puestas al dia (ya no hablan de
la entrada `--qt` ni de paginas que no existen).

## Verificacion

Cada descarga trae su hash SHA-256 en `SHA256SUMS.txt`.

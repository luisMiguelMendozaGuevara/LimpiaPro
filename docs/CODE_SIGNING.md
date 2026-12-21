# Firma de codigo (Authenticode)

Firmar los ejecutables es lo que elimina los avisos de SmartScreen y los
falsos positivos de antivirus para quien descarga. Sin certificado la release
funciona igual: los archivos salen sin firmar.

## Configuracion

Define **una** de estas variables de entorno antes de ejecutar
`upload_release.py`:

| Variable | Uso |
| --- | --- |
| `LIMPIAPRO_SIGN_PFX` | Ruta a un certificado `.pfx` / `.p12` |
| `LIMPIAPRO_SIGN_PFX_PASS` | Contrasena del `.pfx` (opcional) |
| `LIMPIAPRO_SIGN_THUMBPRINT` | SHA-1 de un certificado instalado en el almacen |

Requiere `signtool.exe` (Windows SDK). El script lo busca primero en el
`PATH` y despues en `%ProgramFiles(x86)%\Windows Kits\10\bin\*\x64`.

## Que firma

`upload_release.py` firma, en este orden:

1. `LimpiaPro.exe` (one-file)
2. `LimpiaProDebug.exe` (consola)
3. `LimpiaProPortable\LimpiaPro.exe` (OneDir, antes de zipearlo)
4. `LimpiaProSetup.exe` (instalador Inno Setup)

Los checksums `SHA256SUMS.txt` se calculan **despues** de firmar, asi que
cubren los bytes firmados que se publican.

Si hay certificado configurado pero `signtool.exe` no aparece, el script avisa
y continua sin firmar la release (no rompe la publicacion).

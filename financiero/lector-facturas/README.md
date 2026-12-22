# lector-facturas

Skill de Hermes Agent para registrar gastos desde fotos de facturas o mensajes de texto.
Hermes lee la foto o el texto; el script valida y guarda en SQLite. Solo necesita Python 3.10+.

## Instalar
Sigue el [README del repositorio](../../README.md). Luego reemplaza el contenido de
`~/.hermes/profiles/financiero/SOUL.md` por:

    Eres mi asistente financiero. Cuando te envíe una foto de una factura o mencione un gasto,
    regístralo siempre con la skill lector-facturas, sin esperar a que te lo pida.
    Nunca inventes datos. La moneda por defecto es COP.

El modelo del perfil debe leer imágenes, o necesitas uno auxiliar de visión.

## Fotos en Google Drive (opcional)
1. `sudo apt install rclone`
2. Crea tu propio client ID de Google: https://rclone.org/drive/#making-your-own-client-id
   En la pantalla de consentimiento publica la app ("In production"): en modo de prueba, Google
   hace caducar la autorización a los 7 días.
3. `rclone config`: remoto nuevo llamado `gdrive`, tipo `drive`, alcance `drive.file`. Como la Pi
   no tiene navegador, responde `n` a la autenticación automática y sigue las instrucciones.
4. Agrega a `~/.hermes/profiles/financiero/.env`:

       EXPENSES_DRIVE_REMOTE=gdrive:Facturas

Las fotos quedan en `Facturas/AAAA/MM/`. Si una subida falla, se conserva en la carpeta `pending/`
junto a la base de datos hasta que `expenses.py sync` la suba. Corregir un gasto no renombra
el archivo en Drive, y borrarlo no borra la foto.

## Datos
Se guardan en `~/.local/share/lector-facturas/expenses.db` (se cambia con `EXPENSES_DB`).
Si Hermes ejecuta los comandos en un contenedor, esa ruta debe ser persistente.

## Pruebas
    python3 -m unittest discover -s tests

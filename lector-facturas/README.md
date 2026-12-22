# lector-facturas

Skill de Hermes Agent para registrar gastos desde fotos de facturas o mensajes de texto.
Hermes lee la foto o el texto; el script valida y guarda en SQLite. Solo necesita Python 3.10+.

## Instalar en un perfil "financiero"
En la máquina donde corre Hermes, desde la carpeta que contiene `lector-facturas/`:

    hermes profile create financiero --clone   # copia modelo y claves del perfil actual
    mkdir -p ~/.hermes/profiles/financiero/skills/finance
    cp -r lector-facturas ~/.hermes/profiles/financiero/skills/finance/

Reemplaza el contenido de `~/.hermes/profiles/financiero/SOUL.md` por:

    Eres mi asistente financiero. Cuando te envíe una foto de una factura o mencione un gasto,
    regístralo siempre con la skill lector-facturas, sin esperar a que te lo pida.
    Nunca inventes datos. La moneda por defecto es COP.

Configura en Discord un bot propio para este perfil (`financiero setup`); no reutilices el token
de otro perfil. Los perfiles comparten un solo gateway, que se maneja desde el perfil principal
(`hermes gateway start`).

Prueba antes en la terminal con `financiero chat`. El modelo del perfil debe leer imágenes,
o necesitas uno auxiliar de visión.

## Datos
Se guardan en `~/.local/share/lector-facturas/expenses.db` (se cambia con `EXPENSES_DB`).
Si Hermes ejecuta los comandos en un contenedor, esa ruta debe ser persistente.

## Pruebas
    python3 -m unittest discover -s tests

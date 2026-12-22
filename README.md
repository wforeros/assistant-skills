# assistant-skills

Skills para mis agentes de Hermes. Una carpeta por agente; cada subcarpeta con un `SKILL.md`
es una skill.

    financiero/          skills del perfil "financiero"
      lector-facturas/
    compartidas/         (cuando haga falta) skills para todos los perfiles

## Instalar en la máquina de Hermes
1. Clonar una sola vez:

       git clone git@github.com:wforeros/assistant-skills.git ~/assistant-skills

2. Crear el perfil, si no existe:

       hermes profile create financiero --clone

3. En `~/.hermes/profiles/financiero/config.yaml`, agregar dentro de `skills:`
   (sin crear una segunda sección):

       skills:
         external_dirs:
           - ~/assistant-skills/financiero
           - ~/assistant-skills/compartidas

   Las carpetas que no existan se ignoran.

4. Configurar un token de Discord propio (`financiero setup`) y abrir una sesión nueva.

Si antes copiaste una skill dentro de `~/.hermes/profiles/financiero/skills/`, borra esa copia.

## Actualizar

    git -C ~/assistant-skills pull

Después abre una sesión nueva.

## Reglas del repositorio
No guardar claves ni datos aquí: las claves van en el `.env` del perfil y los datos fuera del repo.

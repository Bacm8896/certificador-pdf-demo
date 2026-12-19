#!/usr/bin/env sh
# Ejecutar en un equipo CON Internet, con el mismo SO y versión de Python que el destino.
set -eu
cd "$(dirname "$0")"
python3 -m pip download -r requirements.txt -d wheelhouse
cat <<'TXT'

Listo. Copie esta carpeta completa (incluida wheelhouse/) al equipo sin conexión y ejecute:
    python3 -m venv .venv
    .venv/bin/python -m pip install --no-index --find-links wheelhouse -r requirements.txt
    ./iniciar.sh
(iniciar.sh realiza estos pasos automáticamente si no existe .venv)
TXT

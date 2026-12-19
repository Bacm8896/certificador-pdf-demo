#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
    if [ ! -d wheelhouse ]; then
        echo "[ERROR] No existe .venv ni wheelhouse. Ejecute ./preparar_offline.sh en un equipo con Internet." >&2
        exit 1
    fi
    echo "Creando entorno virtual e instalando dependencias SIN conexión..."
    python3 -m venv .venv
    .venv/bin/python -m pip install --no-index --find-links wheelhouse -r requirements.txt
fi
pkill -f "streamlit run app.py" 2>/dev/null || true  # cerrar instancia anterior
echo "Aplicación en http://127.0.0.1:8765 (Ctrl+C para detener)"
exec .venv/bin/python -m streamlit run app.py

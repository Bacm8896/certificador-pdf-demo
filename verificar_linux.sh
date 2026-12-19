#!/usr/bin/env bash
# Verificaciones a nivel de sistema operativo (solo Linux): strace, unshare, ss, qpdf.
# Requiere: strace, util-linux (unshare), iproute2 (ss), qpdf, entorno con requirements-dev.txt.
set -euo pipefail
cd "$(dirname "$0")"
PY=${PY:-python3}
SALIDA=$(mktemp -d)

echo "== 1. pyflakes + py_compile"
$PY -m pyflakes app.py certificador tests verificar.py
$PY -m py_compile app.py certificador/*.py tests/*.py verificar.py && echo OK

echo "== 2/4. pytest bajo strace (archivos .pdf/.png/.zip creados)"
strace -f -qq -e trace=openat,creat -o "$SALIDA/strace.log" $PY -m pytest -q -p no:cacheprovider
grep -E 'O_CREAT|O_WRONLY|O_RDWR|creat\(' "$SALIDA/strace.log" | grep -Ei '\.(pdf|png|zip)"' \
  && { echo "FALLO: se crearon archivos de documentos"; exit 1; } || echo "OK: cero .pdf/.png/.zip creados"

echo "== 3/6. qpdf --check y render de muestra"
$PY verificar.py "$SALIDA/muestras"   # usa qpdf --check si está en el PATH

echo "== 5. App sin red (unshare -n) y sockets en escucha"
unshare -rn sh -c "ip link set lo up; $PY -m streamlit run app.py >\"$SALIDA/app.log\" 2>&1 & sleep 8; ss -tlnp; \
  curl -s -o /dev/null -w 'HTTP %{http_code}\n' http://127.0.0.1:8765/_stcore/health; kill %1"
echo "Muestras y registros en: $SALIDA"

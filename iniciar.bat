@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    if not exist "wheelhouse" (
        echo [ERROR] No existe .venv ni la carpeta wheelhouse.
        echo Ejecute preparar_offline.bat en un equipo con Internet y copie la carpeta completa.
        pause
        exit /b 1
    )
    echo Creando entorno virtual e instalando dependencias SIN conexion...
    python -m venv .venv || goto :error
    ".venv\Scripts\python.exe" -m pip install --no-index --find-links wheelhouse -r requirements.txt || goto :error
)
REM Cerrar una instancia anterior de esta app (si quedo abierta, seguiria con la version vieja)
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'streamlit run app.py' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
echo Abriendo http://127.0.0.1:8765  (cierre esta ventana para detener la aplicacion)
REM Abrir el navegador solo cuando la app ya responda (espera hasta 60 s en segundo plano)
start "" /b powershell -NoProfile -WindowStyle Hidden -Command "for ($i = 0; $i -lt 60; $i++) { try { Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8765/_stcore/health -TimeoutSec 1 | Out-Null; Start-Process http://127.0.0.1:8765; break } catch { Start-Sleep 1 } }"
".venv\Scripts\python.exe" -m streamlit run app.py
exit /b 0
:error
echo [ERROR] No se pudo preparar el entorno.
pause
exit /b 1

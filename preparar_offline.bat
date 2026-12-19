@echo off
REM Ejecutar en un equipo CON Internet, con el mismo sistema operativo y version de Python
REM que el equipo destino (las ruedas de PyMuPDF/Pillow dependen de la plataforma).
cd /d "%~dp0"
python -m pip download -r requirements.txt -d wheelhouse || exit /b 1
echo.
echo Listo. Copie esta carpeta completa (incluida "wheelhouse") al equipo sin conexion y ejecute:
echo     python -m venv .venv
echo     .venv\Scripts\python.exe -m pip install --no-index --find-links wheelhouse -r requirements.txt
echo     iniciar.bat
echo (iniciar.bat realiza estos pasos automaticamente si no existe .venv)
